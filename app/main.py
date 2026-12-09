"""ClipShift web server: run with `python -m app` (see README)."""

from __future__ import annotations

import re
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import processing as proc
from .specs import FRAMINGS, PLATFORMS, QUALITIES

STATIC = proc.ROOT / "static"
ALLOWED_EXT = {".mp4", ".mov", ".mkv", ".webm", ".m4v", ".avi"}
MAX_UPLOAD_BYTES = 20 * 1024 ** 3  # 20 GB

UPLOAD_NAMES: dict[str, str] = {}


@asynccontextmanager
async def lifespan(_app):
    for d in (proc.UPLOADS, proc.DOWNLOADS, proc.OUTPUTS):
        d.mkdir(parents=True, exist_ok=True)
    proc.cleanup_old()
    yield


app = FastAPI(title="ClipShift", docs_url="/api/docs", lifespan=lifespan)


def _bad(exc: Exception) -> HTTPException:
    return HTTPException(status_code=400, detail=str(exc))


@app.get("/api/config")
def config():
    return {
        "platforms": {k: {"label": p.label, "max_seconds": p.max_seconds,
                          "recommended_seconds": p.recommended_seconds} for k, p in PLATFORMS.items()},
        "qualities": {k: {"label": q.label, "width": q.width, "height": q.height} for k, q in QUALITIES.items()},
        "framings": FRAMINGS,
    }


@app.post("/api/uploads")
async def upload(file: UploadFile = File(...)):
    ext = Path(file.filename or "").suffix.lower()
    if ext not in ALLOWED_EXT:
        raise HTTPException(400, f"Unsupported file type '{ext}'. Use MP4, MOV, MKV, WEBM, M4V or AVI.")
    upload_id = uuid.uuid4().hex[:12]
    dest = proc.UPLOADS / f"{upload_id}{ext}"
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
        info = proc.probe(dest)
    except proc.UserError as exc:
        dest.unlink(missing_ok=True)
        raise _bad(exc)
    UPLOAD_NAMES[upload_id] = Path(file.filename).stem
    w, h = info.display_size
    return {"upload_id": upload_id, "name": Path(file.filename).stem,
            "source": {"width": w, "height": h, "fps": round(info.fps, 3),
                       "duration": round(info.duration, 3), "has_audio": info.has_audio}}


class JobRequest(BaseModel):
    upload_id: str | None = None
    url: str | None = None
    start: str | float | None = None
    end: str | float | None = None
    platforms: list[str] = Field(default_factory=lambda: ["tiktok", "instagram"])
    quality: str = "4k"
    framing: str = "blur"
    crop_position: float = 0.5
    preset: str = "medium"
    name: str | None = None


@app.post("/api/jobs")
def create_job(req: JobRequest):
    upload_path = None
    name = req.name
    if req.upload_id:
        if not re.fullmatch(r"[0-9a-f]{12}", req.upload_id):
            raise HTTPException(400, "Bad upload id.")
        matches = list(proc.UPLOADS.glob(f"{req.upload_id}.*"))
        if not matches:
            raise HTTPException(404, "Upload not found (it may have expired). Please upload again.")
        upload_path = matches[0]
        name = name or UPLOAD_NAMES.get(req.upload_id, "clip")
    elif req.url:
        try:
            name = name or f"youtube-{proc.youtube_video_id(req.url)}"
        except proc.UserError as exc:
            raise _bad(exc)
    try:
        job = proc.create_job(
            upload_path=upload_path, url=None if upload_path else req.url,
            start=req.start, end=req.end, platforms=req.platforms,
            quality_key=req.quality, framing=req.framing,
            crop_position=req.crop_position, preset=req.preset, name=name or "clip",
        )
    except proc.UserError as exc:
        raise _bad(exc)
    return job.public()


@app.get("/api/jobs/{job_id}")
def get_job(job_id: str):
    job = proc.JOBS.get(job_id)
    if not job:
        raise HTTPException(404, "Job not found.")
    return job.public()


@app.post("/api/jobs/{job_id}/cancel")
def cancel_job(job_id: str):
    job = proc.JOBS.get(job_id)
    if not job:
        raise HTTPException(404, "Job not found.")
    job.cancel.set()
    return job.public()


@app.get("/api/outputs/{job_id}/{filename}")
def download(job_id: str, filename: str):
    if not re.fullmatch(r"[0-9a-f]{12}", job_id) or "/" in filename or ".." in filename:
        raise HTTPException(400, "Bad path.")
    path = proc.OUTPUTS / job_id / filename
    if not path.is_file():
        raise HTTPException(404, "File not found.")
    return FileResponse(path, media_type="video/mp4", filename=filename)


app.mount("/", StaticFiles(directory=STATIC, html=True), name="static")
