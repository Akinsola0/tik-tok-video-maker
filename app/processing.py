"""Download, probe, trim and reframe videos for vertical platforms."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from .specs import FRAMINGS, PLATFORMS, QUALITIES, Quality

ROOT = Path(__file__).resolve().parent.parent
WORKSPACE = ROOT / "workspace"
DOWNLOADS = WORKSPACE / "downloads"
UPLOADS = WORKSPACE / "uploads"
OUTPUTS = WORKSPACE / "outputs"

YOUTUBE_HOSTS = {
    "youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com",
    "youtu.be", "www.youtu.be",
}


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


def download_youtube(url: str, on_progress=None) -> Path:
    """Download best quality up to 2160p. Cached per video ID so cutting
    several clips from one video only downloads it once."""
    import yt_dlp  # imported lazily so the app starts even if missing

    vid = youtube_video_id(url)
    DOWNLOADS.mkdir(parents=True, exist_ok=True)
    cached = sorted(DOWNLOADS.glob(f"{vid}.*"))
    cached = [p for p in cached if p.suffix in (".mp4", ".mkv", ".webm")]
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

    files = [p for p in DOWNLOADS.glob(f"{vid}.*") if p.suffix in (".mp4", ".mkv", ".webm")]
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


def probe(path: Path) -> MediaInfo:
    cmd = [
        "ffprobe", "-v", "error", "-print_format", "json",
        "-show_streams", "-show_format", str(path),
    ]
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, check=True).stdout
    except subprocess.CalledProcessError as exc:
        raise UserError("That file doesn't look like a video ffmpeg can read.") from exc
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


# ----------------------------------------------------------------- rendering

def build_filter(quality: Quality, framing: str, crop_position: float, fps: float) -> str:
    """Return an ffmpeg -filter_complex graph producing [v] at the target size."""
    W, H = quality.width, quality.height
    pos = min(max(crop_position, 0.0), 1.0)
    tail = f"setsar=1,fps={fps:g},format=yuv420p[v]"

    if framing == "crop":
        return (
            f"[0:v]scale={W}:{H}:force_original_aspect_ratio=increase:flags=lanczos,"
            f"crop={W}:{H}:(iw-{W})*{pos:.4f}:(ih-{H})/2,{tail}"
        )
    if framing == "bars":
        return (
            f"[0:v]scale={W}:{H}:force_original_aspect_ratio=decrease:flags=lanczos,"
            f"pad={W}:{H}:(ow-iw)/2:(oh-ih)/2:color=black,{tail}"
        )
    # blur: blurred, zoomed copy behind a fitted copy. Blur at 1/8 size for speed.
    bw, bh = W // 8, H // 8
    return (
        f"[0:v]split=2[bg][fg];"
        f"[bg]scale={bw}:{bh}:force_original_aspect_ratio=increase,crop={bw}:{bh},"
        f"boxblur=12:2,eq=brightness=-0.08:saturation=1.15,scale={W}:{H}:flags=bicubic[bgb];"
        f"[fg]scale={W}:{H}:force_original_aspect_ratio=decrease:flags=lanczos[fgs];"
        f"[bgb][fgs]overlay=(W-w)/2:(H-h)/2,{tail}"
    )


def pick_fps(source_fps: float) -> float:
    """Keep the source frame rate, clamped to what both platforms accept."""
    if source_fps <= 0:
        return 30.0
    # Snap common NTSC rates to their exact values.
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
           on_progress=None, cancel_event: threading.Event | None = None) -> None:
    fps = pick_fps(info.fps)
    gop = int(round(fps * 2))
    cmd = [
        "ffmpeg", "-hide_banner", "-nostdin", "-y",
        "-ss", f"{start:.3f}", "-i", str(source), "-t", f"{duration:.3f}",
        "-filter_complex", build_filter(quality, framing, crop_position, fps),
        "-map", "[v]", "-map", "0:a:0?",
        "-c:v", "libx264", "-preset", preset, "-profile:v", "high",
        "-crf", str(quality.crf), "-maxrate", quality.maxrate, "-bufsize", quality.bufsize,
        "-g", str(gop), "-keyint_min", str(gop), "-sc_threshold", "0",
        "-pix_fmt", "yuv420p",
        "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709",
        "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2",
        "-movflags", "+faststart",
        "-progress", "pipe:1", "-nostats", "-loglevel", "error",
        str(dest),
    ]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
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
    status: str = "queued"     # queued | downloading | rendering | done | error
    progress: float = 0.0      # 0..1 overall
    message: str = "Waiting to start…"
    outputs: list = field(default_factory=list)
    warnings: list = field(default_factory=list)
    source: dict = field(default_factory=dict)
    created: float = field(default_factory=time.time)
    cancel: threading.Event = field(default_factory=threading.Event, repr=False)

    def public(self) -> dict:
        return {
            "id": self.id, "status": self.status, "progress": round(self.progress, 4),
            "message": self.message, "outputs": self.outputs, "warnings": self.warnings,
            "source": self.source,
        }


JOBS: dict[str, Job] = {}
_render_lock = threading.Semaphore(1)  # one encode at a time; 4K is CPU heavy


def slug(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "-", text).strip("-")[:40] or "clip"


def create_job(*, upload_path: Path | None, url: str | None, start, end,
               platforms: list[str], quality_key: str, framing: str,
               crop_position: float, preset: str, name: str) -> Job:
    # Validate everything we can before starting work.
    if not upload_path and not url:
        raise UserError("Upload a video file or paste a YouTube link.")
    if url:
        youtube_video_id(url)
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

    job = Job(id=uuid.uuid4().hex[:12])
    JOBS[job.id] = job
    args = dict(upload_path=upload_path, url=url, start=start_s, end=end_s,
                platforms=platforms, quality=QUALITIES[quality_key], framing=framing,
                crop_position=crop_position, preset=preset, name=name)
    threading.Thread(target=_run_job, args=(job, args), daemon=True).start()
    return job


def _run_job(job: Job, a: dict) -> None:
    try:
        # 1. Source
        if a["url"]:
            job.status, job.message = "downloading", "Downloading from YouTube (best quality up to 4K)…"

            def dl_progress(frac):
                job.progress = 0.35 * frac
            source = download_youtube(a["url"], dl_progress)
        else:
            source = a["upload_path"]
        job.progress = 0.35 if a["url"] else 0.05

        info = probe(source)
        w, h = info.display_size
        job.source = {"width": w, "height": h, "fps": round(info.fps, 3),
                      "duration": round(info.duration, 3), "has_audio": info.has_audio}

        # 2. Validate the time range against the real duration.
        start = a["start"]
        end = a["end"] if a["end"] is not None else info.duration
        if start >= info.duration:
            raise UserError(f"Start time {format_timecode(start)} is past the end of the video "
                            f"({format_timecode(info.duration)}).")
        if end > info.duration + 0.05:
            job.warnings.append(f"End time was past the end of the video; using {format_timecode(info.duration)}.")
            end = info.duration
        duration = end - start
        if duration < 1:
            raise UserError("Clip must be at least 1 second long.")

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

        # Honest upscale warning: how much is the source enlarged to fill the frame?
        sx, sy = q.width / w, q.height / h
        factor = max(sx, sy) if a["framing"] == "crop" else min(sx, sy)
        if factor > 1.05:
            job.warnings.append(
                f"Source is {w}x{h}, so it's upscaled ~{factor:.1f}x to fill {q.width}x{q.height}. "
                "The file is genuine 4K/HD resolution, but it can't add detail the source doesn't have."
            )
        if not info.has_audio:
            job.warnings.append("Source has no audio track; output will be silent.")

        # 3. Render once, then name a copy per platform (specs are identical:
        #    9:16 H.264/AAC MP4), so 4K jobs don't encode twice.
        job.status = "rendering"
        job.message = "Queued for encoder (one render at a time)…"
        out_dir = OUTPUTS / job.id
        out_dir.mkdir(parents=True, exist_ok=True)
        base = f"{slug(a['name'])}_{format_timecode(start).replace(':', '-')[:8]}_{q.key}"
        master = out_dir / f"{base}_master.mp4"
        base_progress = job.progress

        def r_progress(frac):
            job.progress = base_progress + (0.97 - base_progress) * frac
            job.message = f"Rendering {q.label} · {frac * 100:.0f}%"

        with _render_lock:
            job.message = "Rendering…"
            render(source, master, start, duration, q, a["framing"], a["crop_position"],
                   info, a["preset"], r_progress, job.cancel)

        size = master.stat().st_size
        for i, key in enumerate(a["platforms"]):
            p = PLATFORMS[key]
            dest = out_dir / f"{base}_{key}.mp4"
            if i == len(a["platforms"]) - 1:
                master.rename(dest)
            else:
                shutil.copyfile(master, dest)
            out_warn = [msg for limit, msg in p.size_warnings if size > limit]
            job.outputs.append({
                "platform": key, "label": p.label, "file": dest.name,
                "url": f"/api/outputs/{job.id}/{dest.name}", "bytes": size,
                "width": q.width, "height": q.height, "fps": pick_fps(info.fps),
                "duration": round(duration, 3), "warnings": out_warn[-1:],
            })

        job.progress, job.status, job.message = 1.0, "done", "Ready to download."
    except UserError as exc:
        job.status, job.message = "error", str(exc)
    except Exception as exc:  # pragma: no cover - unexpected
        job.status, job.message = "error", f"Unexpected error: {exc}"


def cleanup_old(max_age_hours: float = 24) -> None:
    """Remove old outputs/uploads/downloads so the disk doesn't fill up."""
    cutoff = time.time() - max_age_hours * 3600
    for folder in (OUTPUTS, UPLOADS, DOWNLOADS):
        if not folder.exists():
            continue
        for p in folder.iterdir():
            if p.stat().st_mtime < cutoff:
                shutil.rmtree(p, ignore_errors=True) if p.is_dir() else p.unlink(missing_ok=True)
