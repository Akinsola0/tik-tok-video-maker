"""GucciClips local web server (used by both the desktop app and browser mode)."""

from __future__ import annotations

import re
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlparse

from fastapi import FastAPI, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import captions as cap
from . import paths
from . import processing as proc
from . import projects
from .specs import FRAMINGS, PLATFORMS, QUALITIES
from .updater import UPDATER
from .version import __version__

MAX_UPLOAD_BYTES = 20 * 1024 ** 3  # 20 GB
ID_RE = re.compile(r"[0-9a-f]{12}")


@asynccontextmanager
async def lifespan(_app):
    paths.setup_path()
    for d in (paths.UPLOADS, paths.DOWNLOADS, paths.OUTPUTS):
        d.mkdir(parents=True, exist_ok=True)
    proc.cleanup_old()
    yield


app = FastAPI(title="GucciClips", docs_url="/api/docs", lifespan=lifespan)


@app.middleware("http")
async def same_origin_only(request: Request, call_next):
    """The server only listens on localhost, but a web page in your normal
    browser could still try to call it. Refuse cross-site requests."""
    origin = request.headers.get("origin")
    if origin and request.method != "GET":
        host = urlparse(origin).hostname
        if host not in ("127.0.0.1", "localhost") or urlparse(origin).netloc != request.headers.get("host"):
            return JSONResponse({"detail": "Cross-site request refused."}, status_code=403)
    return await call_next(request)


def _bad(exc: Exception) -> HTTPException:
    return HTTPException(status_code=400, detail=str(exc))


@app.get("/api/config")
def config():
    return {
        "platforms": {k: {"label": p.label, "max_seconds": p.max_seconds,
                          "recommended_seconds": p.recommended_seconds} for k, p in PLATFORMS.items()},
        "qualities": {k: {"label": q.label, "width": q.width, "height": q.height} for k, q in QUALITIES.items()},
        "framings": FRAMINGS,
        "captions": {
            "models": {k: {"label": v, "downloaded": cap.model_is_downloaded(k)} for k, v in cap.MODEL_SIZES.items()},
            "languages": cap.LANGUAGES,
            "styles": {k: s.label for k, s in cap.STYLES.items()},
            "positions": cap.POSITIONS,
            "highlights": cap.HIGHLIGHTS,
            "can_burn": cap.ffmpeg_can_burn(),
        },
        "desktop": proc.SETTINGS["export_to_videos"],
        "version": __version__,
        "export_dir": str(paths.export_dir()),
    }


def _source_payload(src: proc.Source) -> dict:
    return {"source_id": src.id, "name": src.name, "source": src.info.public()}


@app.post("/api/uploads")
async def upload(file: UploadFile = File(...)):
    ext = Path(file.filename or "").suffix.lower()
    if ext not in proc.VIDEO_EXTS:
        raise HTTPException(400, f"Unsupported file type '{ext}'. Use MP4, MOV, MKV, WEBM, M4V or AVI.")
    paths.UPLOADS.mkdir(parents=True, exist_ok=True)
    dest = paths.UPLOADS / f"{uuid.uuid4().hex[:12]}{ext}"
    written = 0
    with dest.open("wb") as fh:
        while chunk := await file.read(8 * 1024 * 1024):
            written += len(chunk)
            if written > MAX_UPLOAD_BYTES:
                fh.close()
                dest.unlink(missing_ok=True)
                raise HTTPException(413, "File is larger than 20 GB.")
            fh.write(chunk)
    try:
        src = proc.register_source(dest, Path(file.filename).stem, owned=True)
    except proc.UserError as exc:
        dest.unlink(missing_ok=True)
        raise _bad(exc)
    return _source_payload(src)


@app.get("/api/sources/{source_id}/media")
def source_media(source_id: str):
    """Stream a loaded source (used to preview files opened from the desktop picker)."""
    src = proc.SOURCES.get(source_id)
    if not src or not src.path.is_file():
        raise HTTPException(404, "Not found.")
    return FileResponse(src.path)


class CaptionRequest(BaseModel):
    source_id: str | None = None
    url: str | None = None
    start: str | float | None = None
    end: str | float | None = None
    model: str = "small"
    language: str = ""
    style: str = "pop"


@app.post("/api/captions")
def create_captions(req: CaptionRequest):
    try:
        job = proc.create_caption_job(source_id=req.source_id, url=None if req.source_id else req.url,
                                      start=req.start, end=req.end, model=req.model,
                                      language=req.language, style=req.style)
    except proc.UserError as exc:
        raise _bad(exc)
    return job.public()


class FramingRequest(BaseModel):
    source_id: str | None = None
    url: str | None = None
    start: str | float | None = None
    end: str | float | None = None


@app.post("/api/framing")
def analyze_framing(req: FramingRequest):
    try:
        job = proc.create_framing_job(source_id=req.source_id, url=None if req.source_id else req.url,
                                      start=req.start, end=req.end)
    except proc.UserError as exc:
        raise _bad(exc)
    return job.public()


class RegroupRequest(BaseModel):
    chunks: list[dict]
    style: str


@app.post("/api/captions/regroup")
def regroup(req: RegroupRequest):
    """Re-split captions for a different style (e.g. 1 word vs a full sentence)."""
    if req.style not in cap.STYLES:
        raise HTTPException(400, "Unknown caption style.")
    # normalize first so hand-edited text keeps (evenly spread) word timings
    words = [w for c in cap.normalize_chunks(req.chunks, 1e9) for w in c["words"]]
    return {"chunks": cap.group_words(words, cap.STYLES[req.style])}


class CaptionSettings(BaseModel):
    chunks: list[dict]
    style: str = "pop"
    position: str = "bottom"
    highlight: str = "pink"


class JobRequest(BaseModel):
    source_id: str | None = None
    url: str | None = None
    start: str | float | None = None
    end: str | float | None = None
    platforms: list[str] = Field(default_factory=lambda: ["tiktok", "instagram"])
    quality: str = "4k"
    framing: str = "blur"
    crop_position: float = 0.5
    preset: str = "medium"
    zoom: float | None = None
    name: str | None = None
    captions: CaptionSettings | None = None


@app.post("/api/jobs")
def create_job(req: JobRequest):
    name = req.name
    try:
        if req.source_id:
            name = name or proc.get_source(req.source_id).name
        elif req.url:
            name = name or f"youtube-{proc.youtube_video_id(req.url)}"
        job = proc.create_job(
            source_id=req.source_id, url=None if req.source_id else req.url,
            start=req.start, end=req.end, platforms=req.platforms,
            quality_key=req.quality, framing=req.framing,
            crop_position=req.crop_position, preset=req.preset, name=name or "clip", zoom=req.zoom,
            captions=req.captions.model_dump() if req.captions else None,
        )
    except proc.UserError as exc:
        raise _bad(exc)
    return job.public()


def _job(job_id: str) -> proc.Job:
    job = proc.JOBS.get(job_id)
    if not job:
        raise HTTPException(404, "Job not found.")
    return job


@app.get("/api/jobs/{job_id}")
def get_job(job_id: str):
    return _job(job_id).public()


@app.post("/api/jobs/{job_id}/cancel")
def cancel_job(job_id: str):
    job = _job(job_id)
    job.cancel.set()
    return job.public()


@app.get("/api/outputs/{job_id}/{filename}")
def download(job_id: str, filename: str):
    if not ID_RE.fullmatch(job_id):
        raise HTTPException(400, "Bad path.")
    path = _job(job_id).files.get(filename)
    if not path or not Path(path).is_file():
        raise HTTPException(404, "File not found.")
    media = "video/mp4" if filename.endswith(".mp4") else "application/x-subrip"
    return FileResponse(path, media_type=media, filename=filename)



# ------------------------------------------------------------------ projects

class ProjectSave(BaseModel):
    name: str = ""
    source_id: str | None = None
    url: str | None = None
    state: dict = Field(default_factory=dict)


def _project_error(exc: Exception) -> HTTPException:
    return HTTPException(404 if "not found" in str(exc).lower() else 400, str(exc))


@app.get("/api/projects")
def list_projects():
    return {"projects": projects.list_all()}


@app.post("/api/projects/new")
def new_project():
    return {"id": projects.new_id()}


@app.put("/api/projects/{pid}")
def save_project(pid: str, req: ProjectSave):
    # The server records file paths itself from the loaded source, so the
    # page never sends a path.
    if req.source_id and req.source_id in proc.SOURCES:
        src = proc.SOURCES[req.source_id]
        source = {"kind": "upload" if src.owned else "file", "path": str(src.path), "name": src.name}
    elif req.url:
        try:
            proc.youtube_video_id(req.url)
        except proc.UserError as exc:
            raise _bad(exc)
        source = {"kind": "url", "url": req.url, "name": req.name}
    else:
        source = {}
    try:
        data = projects.save(pid, name=req.name, source=source, state=req.state)
    except projects.ProjectError as exc:
        raise _project_error(exc)
    return {"id": pid, "updated": data["updated"]}


@app.post("/api/projects/{pid}/open")
def open_project(pid: str):
    """Load a saved project and re-open its video if it's still there."""
    try:
        data = projects.load(pid)
    except projects.ProjectError as exc:
        raise _project_error(exc)
    src = data.get("source") or {}
    result = {"project": {k: data.get(k) for k in ("id", "name", "updated", "state")},
              "source_kind": src.get("kind"), "source": None, "source_missing": False}
    if src.get("kind") in ("file", "upload"):
        path = Path(src.get("path", ""))
        existing = next((s for s in proc.SOURCES.values() if s.path == path), None)
        try:
            s = existing or proc.register_source(path, src.get("name") or path.stem, owned=src["kind"] == "upload")
            result["source"] = {**_source_payload(s), "media_url": f"/api/sources/{s.id}/media"}
        except proc.UserError:
            result["source_missing"] = True
            result["missing_name"] = src.get("name") or path.name
    elif src.get("kind") == "url":
        result["url"] = src.get("url")
    # Which previously exported clips are still on disk?
    for clip in (result["project"]["state"] or {}).get("clips") or []:
        clip["exists"] = bool(clip.get("saved_to")) and Path(clip["saved_to"]).is_file()
    return result


@app.delete("/api/projects/{pid}")
def delete_project(pid: str):
    try:
        projects.delete(pid)
    except projects.ProjectError as exc:
        raise _project_error(exc)
    return {"ok": True}


# ------------------------------------------------------------------- updates

@app.get("/api/update")
def update_status():
    return UPDATER.public()


@app.post("/api/update/check")
def update_check():
    import threading
    if UPDATER.enabled and UPDATER.state not in ("checking", "downloading", "ready"):
        threading.Thread(target=UPDATER.check, daemon=True).start()
    return UPDATER.public()


@app.post("/api/update/restart")
def update_restart():
    if not UPDATER.restart_to_update():
        raise HTTPException(400, "No update is ready to install yet.")
    return UPDATER.public()


app.mount("/fonts", StaticFiles(directory=paths.FONTS), name="fonts")
app.mount("/", StaticFiles(directory=paths.STATIC, html=True), name="static")
