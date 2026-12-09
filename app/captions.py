"""Auto-captions: Whisper transcription -> caption chunks -> styled ASS / SRT.

Runs fully offline after the speech model is downloaded once (free, open
source: OpenAI Whisper weights via faster-whisper / CTranslate2).
"""

from __future__ import annotations

import os
import re
import subprocess
import threading
from dataclasses import dataclass
from pathlib import Path

from . import paths

MODEL_SIZES = {
    "base": "Fast (base, ~145 MB download)",
    "small": "Balanced (small, ~480 MB download)",
    "medium": "Most accurate (medium, ~1.5 GB download, slow)",
}

LANGUAGES = {
    "": "Auto-detect", "en": "English", "es": "Spanish", "fr": "French", "pt": "Portuguese",
    "de": "German", "it": "Italian", "nl": "Dutch", "yo": "Yoruba", "ha": "Hausa",
    "sw": "Swahili", "ar": "Arabic", "hi": "Hindi", "zh": "Chinese", "ja": "Japanese",
    "ko": "Korean", "ru": "Russian", "tr": "Turkish", "pl": "Polish",
}


@dataclass(frozen=True)
class CaptionStyle:
    key: str
    label: str
    font: str          # family/full name inside the bundled TTF
    size: float        # fraction of frame height
    outline: float     # fraction of frame height
    shadow: float
    uppercase: bool
    max_words: int
    max_chars: int
    box: bool          # translucent box behind text
    highlight: bool    # colour the word being spoken
    strip_punct: bool


STYLES = {
    "pop": CaptionStyle("pop", "Pop: 2-3 words, active word highlighted", "Montserrat Black",
                        0.064, 0.0068, 0.002, True, 3, 16, False, True, True),
    "bold": CaptionStyle("bold", "Punch: one big word at a time", "Anton",
                         0.085, 0.0065, 0.003, True, 1, 14, False, False, True),
    "clean": CaptionStyle("clean", "Clean: sentence on a soft box", "Poppins ExtraBold",
                          0.043, 0.013, 0.0, False, 6, 28, True, False, False),
}

HIGHLIGHTS = {  # name -> hex RGB
    "pink": "FF3E9A", "yellow": "FFD60A", "green": "39FF88", "white": "FFFFFF",
    "navy": "091A39",
}
POSITIONS = {"bottom": "Lower third", "middle": "Center", "top": "Top"}


# ------------------------------------------------------------ transcription

_models: dict[str, object] = {}
_model_lock = threading.Lock()


def _load_model(size: str):
    from faster_whisper import WhisperModel  # heavy import, keep lazy

    with _model_lock:
        if size not in _models:
            paths.MODELS.mkdir(parents=True, exist_ok=True)
            _models[size] = WhisperModel(
                size, device="cpu", compute_type="int8",
                cpu_threads=max(1, (os.cpu_count() or 4) - 1),
                download_root=str(paths.MODELS),
            )
        return _models[size]


def model_is_downloaded(size: str) -> bool:
    return any(paths.MODELS.glob(f"models--Systran--faster-whisper-{size}/snapshots/*/model.bin"))


def _read_audio(source: Path, start: float, duration: float):
    import numpy as np

    cmd = ["ffmpeg", "-nostdin", "-v", "error", "-ss", f"{start:.3f}", "-t", f"{duration:.3f}",
           "-i", str(source), "-vn", "-ac", "1", "-ar", "16000", "-f", "s16le", "-"]
    raw = subprocess.run(cmd, capture_output=True, check=True).stdout
    return np.frombuffer(raw, np.int16).astype(np.float32) / 32768.0


def transcribe(source: Path, start: float, duration: float, model_size: str = "small",
               language: str | None = None, on_status=None, cancel: threading.Event | None = None):
    """Return (language, words) with word times relative to the clip start."""
    if model_size not in MODEL_SIZES:
        raise ValueError("unknown model size")
    if on_status:
        on_status(0.0, "Loading speech model…" if model_is_downloaded(model_size)
                  else f"Downloading speech model ({MODEL_SIZES[model_size].split('(')[1].rstrip(')')}), first time only…")
    model = _load_model(model_size)
    audio = _read_audio(source, start, duration)
    if on_status:
        on_status(0.05, "Listening…")
    segments, info = model.transcribe(
        audio, language=language or None, word_timestamps=True,
        vad_filter=True, vad_parameters={"min_silence_duration_ms": 400},
        condition_on_previous_text=False,
    )
    words = []
    for seg in segments:
        if cancel and cancel.is_set():
            raise InterruptedError
        for w in seg.words or []:
            text = w.word.strip()
            if text:
                words.append({"w": text, "s": round(float(w.start), 3), "e": round(float(w.end), 3)})
        if on_status:
            on_status(min(0.05 + 0.95 * seg.end / max(duration, 0.1), 1.0),
                      f"Transcribing… {seg.end:.0f}s / {duration:.0f}s")
    return info.language, words


# --------------------------------------------------------------- chunking

def group_words(words: list[dict], style: CaptionStyle) -> list[dict]:
    """Group words into on-screen captions."""
    chunks: list[dict] = []
    cur: list[dict] = []

    def flush():
        if cur:
            chunks.append({"start": cur[0]["s"], "end": cur[-1]["e"],
                           "text": " ".join(w["w"] for w in cur), "words": list(cur)})
            cur.clear()

    for w in words:
        if cur:
            chars = sum(len(x["w"]) + 1 for x in cur) + len(w["w"])
            gap = w["s"] - cur[-1]["e"]
            ends_sentence = re.search(r"[.!?…]$", cur[-1]["w"])
            soft_break = style.max_words <= 3 and cur[-1]["w"].endswith(",")
            if (len(cur) >= style.max_words or chars > style.max_chars or gap > 0.7
                    or ends_sentence or soft_break):
                flush()
        cur.append(w)
    flush()

    # Hold each caption until the next starts (max +0.6 s) to avoid flicker.
    for i, c in enumerate(chunks):
        nxt = chunks[i + 1]["start"] if i + 1 < len(chunks) else c["end"] + 0.6
        c["end"] = round(max(c["end"], min(nxt, c["end"] + 0.6)), 3)
    return chunks


def normalize_chunks(chunks: list[dict], clip_duration: float) -> list[dict]:
    """Validate chunks coming back from the editor. If the user rewrote the
    text, spread the new words evenly over the caption's time span."""
    out = []
    for c in chunks:
        text = re.sub(r"\s+", " ", str(c.get("text", ""))).strip()
        if not text:
            continue
        start = max(0.0, float(c.get("start", 0)))
        end = min(float(c.get("end", start + 1)), clip_duration)
        if end - start < 0.1:
            continue
        orig = c.get("words") or []
        if " ".join(w.get("w", "") for w in orig) == text:
            words = [{"w": w["w"], "s": float(w["s"]), "e": float(w["e"])} for w in orig]
        else:
            toks = text.split(" ")
            step = (end - start) / len(toks)
            words = [{"w": t, "s": start + i * step, "e": start + (i + 1) * step} for i, t in enumerate(toks)]
        out.append({"start": start, "end": end, "text": text, "words": words})
    out.sort(key=lambda c: c["start"])
    return out


# ---------------------------------------------------------------- writers

def _ass_time(t: float) -> str:
    t = max(0.0, t)
    cs = int(round(t * 100))
    return f"{cs // 360000}:{cs // 6000 % 60:02d}:{cs // 100 % 60:02d}.{cs % 100:02d}"


def _srt_time(t: float) -> str:
    ms = int(round(max(0.0, t) * 1000))
    return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"


def _ass_color(rgb_hex: str, alpha: int = 0) -> str:
    r, g, b = rgb_hex[0:2], rgb_hex[2:4], rgb_hex[4:6]
    return f"&H{alpha:02X}{b}{g}{r}".upper()


def _clean(word: str, style: CaptionStyle) -> str:
    word = word.replace("\\", "/").replace("{", "(").replace("}", ")")
    if style.strip_punct:
        word = re.sub(r"[.,;:]+$", "", word)
    return word.upper() if style.uppercase else word


def build_ass(chunks: list[dict], style_key: str, width: int, height: int,
              position: str = "bottom", highlight: str = "pink") -> str:
    st = STYLES[style_key]
    hl_hex = HIGHLIGHTS.get(highlight, HIGHLIGHTS["pink"])
    hl = _ass_color(hl_hex)
    # Dark highlight colours (navy) would vanish against the black outline,
    # so the highlighted word gets a white outline instead.
    r, g, b = (int(hl_hex[i:i + 2], 16) for i in (0, 2, 4))
    dark = 0.2126 * r + 0.7152 * g + 0.0722 * b < 90
    hl_on = rf"{{\c{hl}\3c&HFFFFFF&}}" if dark else rf"{{\c{hl}}}"
    hl_off = r"{\c&HFFFFFF&\3c&H000000&}" if dark else r"{\c&HFFFFFF&}"
    size = round(height * st.size)
    outline = max(1, round(height * (st.outline if not st.box else st.outline)))
    shadow = round(height * st.shadow)
    align, margin_v = {"bottom": (2, round(height * 0.24)),
                       "middle": (5, 0),
                       "top": (8, round(height * 0.14))}.get(position, (2, round(height * 0.24)))
    margin_h = round(width * 0.09)
    if st.box:  # BorderStyle 3 = opaque box drawn with OutlineColour
        border_style, primary, outline_col, back = 3, _ass_color("FFFFFF"), _ass_color("000000", 0x60), _ass_color("000000", 0x60)
    else:
        border_style, primary, outline_col, back = 1, _ass_color("FFFFFF"), _ass_color("000000"), _ass_color("000000", 0x70)
    header = (
        "[Script Info]\nScriptType: v4.00+\nWrapStyle: 0\nScaledBorderAndShadow: yes\n"
        f"PlayResX: {width}\nPlayResY: {height}\nYCbCr Matrix: TV.709\n\n"
        "[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, "
        "Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n"
        f"Style: Cap,{st.font},{size},{primary},{primary},{outline_col},{back},0,0,0,0,100,100,"
        f"{round(size * 0.02)},0,{border_style},{outline},{shadow},{align},{margin_h},{margin_h},{margin_v},1\n\n"
        "[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    )
    lines = []
    pop_in = r"{\fscx92\fscy92\t(0,90,\fscx100\fscy100)}"
    for c in chunks:
        words = c["words"]
        if not st.highlight or len(words) < 2:
            text = " ".join(_clean(w["w"], st) for w in words) if words else _clean(c["text"], st)
            if st.highlight:  # single word: whole word in highlight colour
                text = hl_on + text
            lines.append(f"Dialogue: 0,{_ass_time(c['start'])},{_ass_time(c['end'])},Cap,,0,0,0,,"
                         f"{pop_in if not st.box else ''}{text}")
            continue
        # One event per spoken word, with that word coloured.
        for i, w in enumerate(words):
            s = c["start"] if i == 0 else w["s"]
            e = words[i + 1]["s"] if i + 1 < len(words) else c["end"]
            if e - s < 0.02:
                continue
            parts = []
            for j, x in enumerate(words):
                t = _clean(x["w"], st)
                parts.append(f"{hl_on}{t}{hl_off}" if j == i else t)
            lines.append(f"Dialogue: 0,{_ass_time(s)},{_ass_time(e)},Cap,,0,0,0,,"
                         f"{pop_in if i == 0 else ''}{' '.join(parts)}")
    return header + "\n".join(lines) + "\n"


def build_srt(chunks: list[dict]) -> str:
    out = []
    for i, c in enumerate(chunks, 1):
        out.append(f"{i}\n{_srt_time(c['start'])} --> {_srt_time(c['end'])}\n{c['text']}\n")
    return "\n".join(out)


_ass_ok: bool | None = None


def ffmpeg_can_burn() -> bool:
    """True if this ffmpeg build has libass (needed to burn captions in)."""
    global _ass_ok
    if _ass_ok is None:
        try:
            out = subprocess.run(["ffmpeg", "-hide_banner", "-filters"], capture_output=True, text=True).stdout
            _ass_ok = bool(re.search(r"^\s*\S+\s+ass\s", out, re.M))
        except OSError:
            _ass_ok = False
    return _ass_ok
