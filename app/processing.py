"""Sources, probing, captioning and rendering jobs for GucciClips."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import tempfile
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from . import captions as cap
from . import paths
from .paths import DOWNLOADS, OUTPUTS, UPLOADS
from .specs import FRAMINGS, PLATFORMS, QUALITIES, Quality

YOUTUBE_HOSTS = {
    "youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com",
    "youtu.be", "www.youtu.be",
}
VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".webm", ".m4v", ".avi"}

# Desktop mode saves finished clips straight into ~/Videos/GucciClips.
SETTINGS = {"export_to_videos": False}


class UserError(Exception):
    """An error whose message is safe and useful to show the user."""


# ---------------------------------------------------------------- time utils

def parse_timecode(value: str | float | int | None) -> float | None:
    """Accept '75', '75.5', '1:15', '01:01:15.250'. Empty -> None."""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip()
    if not text:
        return None
    if not re.fullmatch(r"\d+(?::\d{1,2}){0,2}(?:\.\d+)?", text):
        raise UserError(f"'{text}' is not a valid time. Use seconds (75) or HH:MM:SS (00:01:15).")
    parts = text.split(":")
    seconds = 0.0
    for part in parts:
        seconds = seconds * 60 + float(part)
    if len(parts) > 1 and any(float(p) >= 60 for p in parts[1:]):
        raise UserError(f"'{text}': minutes and seconds must be below 60.")
    return seconds


def format_timecode(seconds: float) -> str:
    seconds = max(0.0, seconds)
    h = int(seconds // 3600)
    m = int(seconds % 3600 // 60)
    s = seconds % 60
    return f"{h:02d}:{m:02d}:{s:06.3f}"


# ------------------------------------------------------------- youtube utils

def youtube_video_id(url: str) -> str:
    parsed = urlparse(url.strip())
    if parsed.scheme not in ("http", "https") or parsed.hostname not in YOUTUBE_HOSTS:
        raise UserError("Please paste a youtube.com or youtu.be link.")
    if parsed.hostname.endswith("youtu.be"):
        vid = parsed.path.lstrip("/").split("/")[0]
    elif parsed.path.startswith(("/shorts/", "/live/", "/embed/")):
        vid = parsed.path.split("/")[2]
    else:
        vid = parse_qs(parsed.query).get("v", [""])[0]
    if not re.fullmatch(r"[A-Za-z0-9_-]{11}", vid or ""):
        raise UserError("Couldn't find a video ID in that YouTube link.")
    return vid


_download_locks: dict[str, threading.Lock] = {}


def download_youtube(url: str, on_progress=None) -> Path:
    """Download best quality up to 2160p. Cached per video ID so cutting
    several clips (or captioning then rendering) only downloads once."""
    import yt_dlp  # imported lazily so the app starts even if missing

    vid = youtube_video_id(url)
    DOWNLOADS.mkdir(parents=True, exist_ok=True)
    lock = _download_locks.setdefault(vid, threading.Lock())
    with lock:
        cached = [p for p in DOWNLOADS.glob(f"{vid}.*") if p.suffix in VIDEO_EXTS]
        if cached:
            return cached[0]

        def hook(d):
            if on_progress and d.get("status") == "downloading":
                total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
                if total:
                    on_progress(d.get("downloaded_bytes", 0) / total)

        opts = {
            # Best video up to 4K + best audio; fall back to best muxed file.
            "format": "bv*[height<=2160]+ba/b[height<=2160]/bv*+ba/b",
            "merge_output_format": "mkv",
            "outtmpl": str(DOWNLOADS / f"{vid}.%(ext)s"),
            "noplaylist": True,
            "quiet": True,
            "no_warnings": True,
            "progress_hooks": [hook],
            # YouTube needs a JS runtime for full format lists; use whichever exists.
            "js_runtimes": {rt: {} for rt in ("deno", "node", "bun") if shutil.which(rt)} or {"deno": {}},
        }
        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                ydl.download([f"https://www.youtube.com/watch?v={vid}"])
        except Exception as exc:  # yt-dlp raises many types
            raise UserError(f"YouTube download failed: {exc}") from exc

        files = [p for p in DOWNLOADS.glob(f"{vid}.*") if p.suffix in VIDEO_EXTS]
        if not files:
            raise UserError("YouTube download finished but no video file was produced.")
        return files[0]


# ------------------------------------------------------------------- probing

@dataclass
class MediaInfo:
    width: int
    height: int
    fps: float
    duration: float
    has_audio: bool
    rotation: int = 0

    @property
    def display_size(self) -> tuple[int, int]:
        if abs(self.rotation) in (90, 270):
            return self.height, self.width
        return self.width, self.height

    def public(self) -> dict:
        w, h = self.display_size
        return {"width": w, "height": h, "fps": round(self.fps, 3),
                "duration": round(self.duration, 3), "has_audio": self.has_audio}


def probe(path: Path) -> MediaInfo:
    cmd = [
        "ffprobe", "-v", "error", "-print_format", "json",
        "-show_streams", "-show_format", str(path),
    ]
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, check=True).stdout
    except subprocess.CalledProcessError as exc:
        raise UserError("That file doesn't look like a video ffmpeg can read.") from exc
    except FileNotFoundError as exc:
        raise UserError("ffprobe (part of ffmpeg) isn't installed.") from exc
    data = json.loads(out)
    video = next((s for s in data.get("streams", []) if s.get("codec_type") == "video"), None)
    if not video:
        raise UserError("No video track found in that file.")
    has_audio = any(s.get("codec_type") == "audio" for s in data["streams"])

    num, _, den = (video.get("avg_frame_rate") or "0/1").partition("/")
    fps = float(num) / float(den or 1) if float(den or 1) else 0.0
    if fps <= 0:
        num, _, den = (video.get("r_frame_rate") or "30/1").partition("/")
        fps = float(num) / float(den or 1)

    duration = float(data.get("format", {}).get("duration") or video.get("duration") or 0)

    rotation = 0
    for sd in video.get("side_data_list", []) or []:
        if "rotation" in sd:
            rotation = int(sd["rotation"])
    if not rotation and "rotate" in (video.get("tags") or {}):
        rotation = int(video["tags"]["rotate"])

    return MediaInfo(int(video["width"]), int(video["height"]), fps, duration, has_audio, rotation)


# ------------------------------------------------------------------- sources

@dataclass
class Source:
    id: str
    path: Path
    name: str
    info: MediaInfo
    owned: bool  # True = our copy (upload), delete on cleanup; False = user's own file


SOURCES: dict[str, Source] = {}


def register_source(path: Path, name: str, owned: bool) -> Source:
    path = Path(path)
    if path.suffix.lower() not in VIDEO_EXTS:
        raise UserError(f"Unsupported file type '{path.suffix}'. Use MP4, MOV, MKV, WEBM, M4V or AVI.")
    if not path.is_file():
        raise UserError("File not found.")
    info = probe(path)
    src = Source(uuid.uuid4().hex[:12], path, name, info, owned)
    SOURCES[src.id] = src
    return src


def get_source(source_id: str) -> Source:
    src = SOURCES.get(source_id)
    if not src:
        # Uploads survive a restart on disk; re-register them on demand.
        if re.fullmatch(r"[0-9a-f]{12}", source_id or ""):
            matches = [p for p in UPLOADS.glob(f"{source_id}.*") if p.suffix in VIDEO_EXTS]
            if matches:
                src = Source(source_id, matches[0], "clip", probe(matches[0]), True)
                SOURCES[source_id] = src
                return src
        raise UserError("That video is no longer loaded. Please add it again.")
    return src


def _resolve(job: "Job", source_id: str | None, url: str | None, progress_share: float) -> tuple[Path, MediaInfo]:
    if source_id:
        src = get_source(source_id)
        return src.path, src.info
    job.status, job.message = "downloading", "Downloading from YouTube (best quality up to 4K)…"

    def dl_progress(frac):
        job.progress = progress_share * frac
        job.message = f"Downloading from YouTube… {frac * 100:.0f}%"
    path = download_youtube(url, dl_progress)
    return path, probe(path)


def _check_range(job: "Job", info: MediaInfo, start: float, end: float | None) -> tuple[float, float]:
    end = end if end is not None else info.duration
    if start >= info.duration:
        raise UserError(f"Start time {format_timecode(start)} is past the end of the video "
                        f"({format_timecode(info.duration)}).")
    if end > info.duration + 0.05:
        job.warnings.append(f"End time was past the end of the video; using {format_timecode(info.duration)}.")
        end = info.duration
    if end - start < 1:
        raise UserError("Clip must be at least 1 second long.")
    return start, end


# ----------------------------------------------------------------- rendering

def _even(x: float) -> int:
    return max(2, int(round(x / 2)) * 2)


def layout(w: int, h: int, W: int, H: int, zoom: float) -> tuple[int, int, int, int]:
    """Scale the source between 'fit' (zoom 0, whole frame visible) and
    'fill' (zoom 1, frame filled), then return (scaled_w, scaled_h,
    visible_w, visible_h). Geometric interpolation keeps the slider even."""
    zoom = min(max(zoom, 0.0), 1.0)
    fit, fill = min(W / w, H / h), max(W / w, H / h)
    s = fit * (fill / fit) ** zoom
    vw, vh = _even(w * s), _even(h * s)
    return vw, vh, min(vw, W), min(vh, H)


def _blur_bg(label_in: str, W: int, H: int, label_out: str) -> str:
    """Blurred, slightly darkened fill. Blurred at 1/8 size for speed."""
    bw, bh = _even(W / 8), _even(H / 8)
    return (f"[{label_in}]scale={bw}:{bh}:force_original_aspect_ratio=increase,crop={bw}:{bh},"
            f"boxblur=12:2,eq=brightness=-0.08:saturation=1.15,scale={W}:{H}:flags=bicubic[{label_out}]")


def build_filter(quality: Quality, framing: str, crop_position: float, fps: float,
                 subtitles: str | None = None, src: tuple[int, int] = (1920, 1080),
                 zoom: float | None = None, follow: bool = False) -> str:
    """Return an ffmpeg -filter_complex graph producing [v] at the target size.

    framing: blur | bars | crop | smart | split
    follow:  move the crop window from a sendcmd script (track.cmd)
    """
    W, H = quality.width, quality.height
    w, h = src
    pos = min(max(crop_position, 0.0), 1.0)
    burn = f"{subtitles}," if subtitles else ""
    tail = f"{burn}setsar=1,fps={fps:g},format=yuv420p[v]"
    cmd = "sendcmd=f=track.cmd," if follow else ""

    if framing == "split":
        # Top: the whole shot. Bottom: a close-up that follows the subject.
        Ht = _even(H / 2)
        Hb = H - Ht
        tw, th = _even(W), _even(h * W / w)
        if th > Ht:  # tall sources: fit the top panel by height instead
            tw, th = _even(w * Ht / h), Ht
        z = 1.35  # close-up zoom beyond "fill" for the bottom panel
        bs = max(W / w, Hb / h) * z
        bw, bh = _even(w * bs), _even(h * bs)
        x0 = int((bw - W) * pos) // 2 * 2
        y0 = _even((bh - Hb) * 0.35) if bh > Hb else 0  # favour the upper part (faces)
        return (
            f"[0:v]split=3[a][b][c];"
            + _blur_bg("a", W, Ht, "abg") + ";"
            f"[b]scale={tw}:{th}:flags=lanczos[top];"
            f"[abg][top]overlay=(W-w)/2:(H-h)/2[toppanel];"
            f"[c]{cmd}scale={bw}:{bh}:flags=lanczos,crop@follow={W}:{Hb}:{x0}:{y0}[bottom];"
            f"[toppanel][bottom]vstack,{tail}"
        )

    if zoom is None:
        zoom = {"crop": 1.0, "smart": 1.0}.get(framing, 0.0)
    if framing == "crop":
        zoom = 1.0
    vw, vh, cw, ch = layout(w, h, W, H, zoom)
    x0 = int((vw - cw) * pos) // 2 * 2
    y0 = (vh - ch) // 2 // 2 * 2
    fg = f"scale={vw}:{vh}:flags=lanczos,crop@follow={cw}:{ch}:{x0}:{y0}"

    if cw >= W and ch >= H:  # frame completely filled: no background needed
        return f"[0:v]{cmd}{fg},{tail}"
    if framing == "bars":
        return f"[0:v]{cmd}{fg},pad={W}:{H}:(ow-iw)/2:(oh-ih)/2:color=black,{tail}"
    return (
        f"[0:v]split=2[bg][fg];"
        + _blur_bg("bg", W, H, "bgb") + ";"
        f"[fg]{cmd}{fg}[fgs];"
        f"[bgb][fgs]overlay=(W-w)/2:(H-h)/2,{tail}"
    )


def follow_script(framing: str, track: dict, duration: float, fps: float, quality: Quality,
                  src: tuple[int, int], zoom: float | None) -> str:
    """sendcmd text that pans the crop to follow the subject."""
    from .framing import sendcmd_script

    W, H = quality.width, quality.height
    w, h = src
    if framing == "split":
        Hb = H - _even(H / 2)
        bs = max(W / w, Hb / h) * 1.35
        return sendcmd_script(track, duration, fps, _even(w * bs), W)
    vw, vh, cw, ch = layout(w, h, W, H, 1.0 if zoom is None else zoom)
    return sendcmd_script(track, duration, fps, vw, cw)


def pick_fps(source_fps: float) -> float:
    """Keep the source frame rate, clamped to what both platforms accept."""
    if source_fps <= 0:
        return 30.0
    for target in (23.976, 24, 25, 29.97, 30, 50, 59.94, 60):
        if abs(source_fps - target) < 0.05:
            source_fps = target
            break
    if source_fps > 60:
        return 60.0
    if source_fps < 30:
        return 30.0  # Instagram requires >= 30 fps
    return source_fps


def render(source: Path, dest: Path, start: float, duration: float, quality: Quality,
           framing: str, crop_position: float, info: MediaInfo, preset: str = "medium",
           on_progress=None, cancel_event: threading.Event | None = None,
           ass_text: str | None = None, zoom: float | None = None,
           track: dict | None = None) -> None:
    fps = pick_fps(info.fps)
    gop = int(round(fps * 2))
    src = info.display_size
    with tempfile.TemporaryDirectory(prefix="gucciclips-") as tmp:
        follow = False
        if track and framing in ("smart", "split"):
            script = follow_script(framing, track, duration, fps, quality, src, zoom)
            if script.strip():
                (Path(tmp) / "track.cmd").write_text(script, encoding="utf-8")
                follow = True
        subtitles = None
        if ass_text:
            # Run ffmpeg inside tmp and use relative names: avoids filter-graph
            # escaping problems with Windows drive letters and spaces in paths.
            (Path(tmp) / "captions.ass").write_text(ass_text, encoding="utf-8")
            shutil.copytree(paths.FONTS, Path(tmp) / "fonts")
            subtitles = "ass=captions.ass:fontsdir=fonts"
        cmd = [
            "ffmpeg", "-hide_banner", "-nostdin", "-y",
            "-ss", f"{start:.3f}", "-i", str(source), "-t", f"{duration:.3f}",
            "-filter_complex", build_filter(quality, framing, crop_position, fps, subtitles,
                                            src, zoom, follow),
            "-map", "[v]", "-map", "0:a:0?",
            "-c:v", "libx264", "-preset", preset, "-profile:v", "high",
            "-crf", str(quality.crf), "-maxrate", quality.maxrate, "-bufsize", quality.bufsize,
            "-g", str(gop), "-keyint_min", str(gop), "-sc_threshold", "0",
            "-pix_fmt", "yuv420p",
            "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709",
            "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2",
            "-movflags", "+faststart",
            "-progress", "pipe:1", "-nostats", "-loglevel", "error",
            str(dest.resolve()),
        ]
        popen_kw = {}
        if hasattr(subprocess, "CREATE_NO_WINDOW"):  # no console flash on Windows
            popen_kw["creationflags"] = subprocess.CREATE_NO_WINDOW
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                cwd=tmp, **popen_kw)
        stderr_lines: list[str] = []
        t = threading.Thread(target=lambda: stderr_lines.extend(proc.stderr), daemon=True)
        t.start()
        for line in proc.stdout:
            if cancel_event and cancel_event.is_set():
                proc.kill()
                break
            key, _, val = line.strip().partition("=")
            if key == "out_time_us" and on_progress and val.isdigit():
                on_progress(min(int(val) / 1e6 / duration, 1.0))
        proc.wait()
        t.join(timeout=2)
    if cancel_event and cancel_event.is_set():
        dest.unlink(missing_ok=True)
        raise UserError("Cancelled.")
    if proc.returncode != 0:
        dest.unlink(missing_ok=True)
        detail = "".join(stderr_lines[-5:]).strip()
        raise UserError(f"ffmpeg failed: {detail or 'unknown error'}")


# ---------------------------------------------------------------------- jobs

@dataclass
class Job:
    id: str
    kind: str = "render"       # render | captions
    status: str = "queued"     # queued | downloading | transcribing | rendering | done | error
    progress: float = 0.0
    message: str = "Waiting to start…"
    outputs: list = field(default_factory=list)
    warnings: list = field(default_factory=list)
    source: dict = field(default_factory=dict)
    result: dict | None = None
    files: dict = field(default_factory=dict, repr=False)  # filename -> Path
    created: float = field(default_factory=time.time)
    cancel: threading.Event = field(default_factory=threading.Event, repr=False)

    def public(self) -> dict:
        return {
            "id": self.id, "kind": self.kind, "status": self.status,
            "progress": round(self.progress, 4), "message": self.message,
            "outputs": self.outputs, "warnings": self.warnings, "source": self.source,
            "result": self.result,
        }


JOBS: dict[str, Job] = {}
_render_lock = threading.Semaphore(1)   # one encode at a time; 4K is CPU heavy
_caption_lock = threading.Semaphore(1)  # one transcription at a time


def slug(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "-", text).strip("-")[:40] or "clip"


def _validate_source_args(source_id, url):
    if not source_id and not url:
        raise UserError("Add a video file or paste a YouTube link.")
    if source_id:
        get_source(source_id)
    else:
        youtube_video_id(url)


def _start(job: Job, target, *args) -> Job:
    JOBS[job.id] = job
    threading.Thread(target=target, args=(job, *args), daemon=True).start()
    return job


def _run_safely(job: Job, fn):
    try:
        fn()
    except UserError as exc:
        job.status, job.message = "error", str(exc)
    except InterruptedError:
        job.status, job.message = "error", "Cancelled."
    except Exception as exc:  # pragma: no cover - unexpected
        job.status, job.message = "error", f"Unexpected error: {exc}"


# --- captions ---------------------------------------------------------------

def create_caption_job(*, source_id=None, url=None, start=None, end=None,
                       model="small", language="", style="pop") -> Job:
    _validate_source_args(source_id, url)
    start_s = parse_timecode(start) or 0.0
    end_s = parse_timecode(end)
    if end_s is not None and end_s <= start_s:
        raise UserError("End time must be after start time.")
    if model not in cap.MODEL_SIZES:
        raise UserError("Unknown speech model.")
    if language not in cap.LANGUAGES:
        raise UserError("Unknown language.")
    if style not in cap.STYLES:
        raise UserError("Unknown caption style.")
    job = Job(id=uuid.uuid4().hex[:12], kind="captions")
    return _start(job, _run_caption_job, dict(source_id=source_id, url=url, start=start_s, end=end_s,
                                              model=model, language=language, style=style))


def _run_caption_job(job: Job, a: dict) -> None:
    def work():
        path, info = _resolve(job, a["source_id"], a["url"], 0.4)
        job.source = info.public()
        if not info.has_audio:
            raise UserError("This video has no audio track, so there's nothing to caption.")
        start, end = _check_range(job, info, a["start"], a["end"])
        base = job.progress
        job.status = "transcribing"

        def status(frac, msg):
            job.progress = base + (0.99 - base) * frac
            job.message = msg
        job.message = "Queued for transcription…"
        with _caption_lock:
            lang, words = cap.transcribe(path, start, end - start, a["model"], a["language"] or None,
                                         status, job.cancel)
        chunks = cap.group_words(words, cap.STYLES[a["style"]])
        if not chunks:
            job.warnings.append("No speech was detected in this part of the video.")
        job.result = {"language": lang, "language_name": cap.LANGUAGES.get(lang, lang),
                      "chunks": chunks, "clip_start": start, "clip_end": end, "style": a["style"]}
        job.progress, job.status = 1.0, "done"
        job.message = f"Found {len(chunks)} captions ({cap.LANGUAGES.get(lang, lang)})."
    _run_safely(job, work)


# --- smart framing analysis (for the live preview) --------------------------

def create_framing_job(*, source_id=None, url=None, start=None, end=None) -> Job:
    _validate_source_args(source_id, url)
    start_s = parse_timecode(start) or 0.0
    end_s = parse_timecode(end)
    if end_s is not None and end_s <= start_s:
        raise UserError("End time must be after start time.")
    job = Job(id=uuid.uuid4().hex[:12], kind="framing")
    return _start(job, _run_framing_job, dict(source_id=source_id, url=url, start=start_s, end=end_s))


def _run_framing_job(job: Job, a: dict) -> None:
    from . import framing as fr

    def work():
        path, info = _resolve(job, a["source_id"], a["url"], 0.5)
        job.source = info.public()
        start, end = _check_range(job, info, a["start"], a["end"])
        base = job.progress
        job.status = "analyzing"

        def status(frac, msg):
            job.progress = base + (0.99 - base) * frac
            job.message = msg
        w, h = info.display_size
        track = fr.analyze(path, start, end - start, w, h, status, job.cancel)
        job.result = {**track, "clip_start": start, "clip_end": end, "width": w, "height": h}
        scenes = len(track["cuts"]) + 1
        job.progress, job.status = 1.0, "done"
        job.message = (f"Following the main subject across {scenes} scene{'s' if scenes > 1 else ''}"
                       + (f" ({track['faces_found']} face detections)." if track["faces_found"] else "."))
    _run_safely(job, work)


# --- render -----------------------------------------------------------------

def create_job(*, source_id=None, url=None, start=None, end=None, platforms=(),
               quality_key="4k", framing="blur", crop_position=0.5, preset="medium",
               name="clip", captions: dict | None = None, zoom: float | None = None) -> Job:
    _validate_source_args(source_id, url)
    start_s = parse_timecode(start) or 0.0
    end_s = parse_timecode(end)
    if end_s is not None and end_s <= start_s:
        raise UserError("End time must be after start time.")
    platforms = [p for p in platforms if p in PLATFORMS]
    if not platforms:
        raise UserError("Pick at least one platform: TikTok or Instagram.")
    if quality_key not in QUALITIES:
        raise UserError("Unknown quality setting.")
    if framing not in FRAMINGS:
        raise UserError("Unknown framing setting.")
    if preset not in ("veryfast", "medium", "slow"):
        raise UserError("Unknown encoder speed setting.")
    if captions:
        if captions.get("style") not in cap.STYLES:
            raise UserError("Unknown caption style.")
        if captions.get("position", "bottom") not in cap.POSITIONS:
            raise UserError("Unknown caption position.")
        if captions.get("highlight", "pink") not in cap.HIGHLIGHTS:
            raise UserError("Unknown highlight colour.")
        if not isinstance(captions.get("chunks"), list):
            raise UserError("Captions are missing. Generate them first.")
    job = Job(id=uuid.uuid4().hex[:12])
    return _start(job, _run_job, dict(source_id=source_id, url=url, start=start_s, end=end_s,
                                      platforms=platforms, quality=QUALITIES[quality_key],
                                      framing=framing, crop_position=crop_position, preset=preset,
                                      name=name, captions=captions,
                                      zoom=None if zoom is None else min(max(float(zoom), 0.0), 1.0)))


def _unique(path: Path) -> Path:
    if not path.exists():
        return path
    for i in range(2, 1000):
        cand = path.with_name(f"{path.stem} ({i}){path.suffix}")
        if not cand.exists():
            return cand
    return path


def _run_job(job: Job, a: dict) -> None:
    def work():
        source, info = _resolve(job, a["source_id"], a["url"], 0.35)
        job.progress = max(job.progress, 0.02)
        w, h = info.display_size
        job.source = info.public()
        start, end = _check_range(job, info, a["start"], a["end"])
        duration = end - start

        q: Quality = a["quality"]
        for key in a["platforms"]:
            p = PLATFORMS[key]
            if duration > p.max_seconds:
                raise UserError(f"{p.label} doesn't accept clips longer than {p.max_seconds // 60} minutes. "
                                f"This clip is {format_timecode(duration)}.")
            if duration > p.recommended_seconds:
                job.warnings.append(
                    f"{p.label}: clips over {p.recommended_seconds // 60} min "
                    + ("can only be uploaded from desktop/web, not the in-app camera."
                       if key == "tiktok" else "aren't recommended to non-followers.")
                )

        if a["framing"] == "split":
            factor = max(q.width / w, (q.height / 2) / h) * 1.35
        else:
            z = a["zoom"] if a["zoom"] is not None else {"crop": 1.0, "smart": 1.0}.get(a["framing"], 0.0)
            factor = layout(w, h, q.width, q.height, 1.0 if a["framing"] == "crop" else z)[0] / w
        if factor > 1.05:
            job.warnings.append(
                f"Source is {w}x{h}, so it's upscaled ~{factor:.1f}x to fill {q.width}x{q.height}. "
                "The file is genuine 4K/HD resolution, but it can't add detail the source doesn't have."
            )
        if not info.has_audio:
            job.warnings.append("Source has no audio track; output will be silent.")

        # Captions: chunks are relative to the requested clip start.
        ass_text = srt_text = None
        c = a["captions"]
        if c:
            chunks = cap.normalize_chunks(c["chunks"], duration)
            if chunks:
                srt_text = cap.build_srt(chunks)
                if cap.ffmpeg_can_burn():
                    ass_text = cap.build_ass(chunks, c["style"], q.width, q.height,
                                             c.get("position", "bottom"), c.get("highlight", "pink"))
                else:
                    job.warnings.append("This ffmpeg can't draw captions (no libass). "
                                        "Saved them as an .srt file to upload alongside the video instead.")

        track = None
        if a["framing"] in ("smart", "split"):
            from . import framing as fr
            job.status = "analyzing"
            base = job.progress

            def f_status(frac, msg):
                job.progress = base + 0.15 * frac
                job.message = msg
            track = fr.analyze(source, start, duration, w, h, f_status, job.cancel)

        job.status = "rendering"
        job.message = "Queued for encoder (one render at a time)…"
        out_dir = paths.export_dir() if SETTINGS["export_to_videos"] else OUTPUTS / job.id
        out_dir.mkdir(parents=True, exist_ok=True)
        tag = format_timecode(start).replace(":", "-")[:8]
        base = f"{slug(a['name'])}_{tag}_{q.key}{'_captions' if ass_text else ''}"
        master = OUTPUTS / job.id / f"{base}_master.mp4"
        master.parent.mkdir(parents=True, exist_ok=True)
        base_progress = job.progress

        def r_progress(frac):
            job.progress = base_progress + (0.97 - base_progress) * frac
            job.message = f"Rendering {q.label} · {frac * 100:.0f}%"

        with _render_lock:
            job.message = "Rendering…"
            render(source, master, start, duration, q, a["framing"], a["crop_position"],
                   info, a["preset"], r_progress, job.cancel, ass_text, a["zoom"], track)

        size = master.stat().st_size
        for i, key in enumerate(a["platforms"]):
            p = PLATFORMS[key]
            dest = _unique(out_dir / f"{base}_{key}.mp4")
            if i == len(a["platforms"]) - 1:
                shutil.move(str(master), dest)
            else:
                shutil.copyfile(master, dest)
            job.files[dest.name] = dest
            entry = {
                "platform": key, "label": p.label, "file": dest.name,
                "url": f"/api/outputs/{job.id}/{dest.name}", "bytes": size,
                "width": q.width, "height": q.height, "fps": pick_fps(info.fps),
                "duration": round(duration, 3), "captions": bool(ass_text),
                "warnings": [msg for limit, msg in p.size_warnings if size > limit][-1:],
                "saved_to": str(dest) if SETTINGS["export_to_videos"] else None,
            }
            if srt_text:
                srt = dest.with_suffix(".srt")
                srt.write_text(srt_text, encoding="utf-8")
                job.files[srt.name] = srt
                entry["srt_url"] = f"/api/outputs/{job.id}/{srt.name}"
            job.outputs.append(entry)

        job.progress, job.status, job.message = 1.0, "done", "Ready."
    _run_safely(job, work)


def cleanup_old(max_age_hours: float = 24) -> None:
    """Remove old working files. Never touches exported clips, and keeps
    uploads that a saved project still uses. YouTube downloads are kept a
    week (they're re-downloaded automatically if a project needs them)."""
    from .projects import referenced_files

    keep = referenced_files()
    now = time.time()
    for folder, hours in ((OUTPUTS, max_age_hours), (UPLOADS, max_age_hours), (DOWNLOADS, 7 * 24)):
        if not folder.exists():
            continue
        for p in folder.iterdir():
            if p.resolve() in keep or p.stat().st_mtime >= now - hours * 3600:
                continue
            shutil.rmtree(p, ignore_errors=True) if p.is_dir() else p.unlink(missing_ok=True)
