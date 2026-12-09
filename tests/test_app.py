"""End-to-end tests: generate a small landscape video, upload it, render it."""

import json
import subprocess
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import processing as proc
from app.main import app


@pytest.fixture(scope="session")
def sample(tmp_path_factory) -> Path:
    path = tmp_path_factory.mktemp("media") / "sample.mp4"
    subprocess.run([
        "ffmpeg", "-y", "-loglevel", "error",
        "-f", "lavfi", "-i", "testsrc2=size=1280x720:rate=30:duration=6",
        "-f", "lavfi", "-i", "sine=frequency=440:duration=6",
        "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", "-shortest", str(path),
    ], check=True)
    return path


@pytest.fixture()
def client():
    with TestClient(app) as c:
        yield c


def ffprobe(path: Path) -> dict:
    out = subprocess.run(["ffprobe", "-v", "error", "-print_format", "json", "-show_streams",
                          "-show_format", str(path)], capture_output=True, text=True, check=True).stdout
    return json.loads(out)


def test_parse_timecode():
    assert proc.parse_timecode("75") == 75
    assert proc.parse_timecode("1:15") == 75
    assert proc.parse_timecode("01:01:15.5") == 3675.5
    assert proc.parse_timecode("") is None
    with pytest.raises(proc.UserError):
        proc.parse_timecode("1:75")
    with pytest.raises(proc.UserError):
        proc.parse_timecode("abc")


@pytest.mark.parametrize("url,vid", [
    ("https://www.youtube.com/watch?v=dQw4w9WgXcQ&t=10", "dQw4w9WgXcQ"),
    ("https://youtu.be/dQw4w9WgXcQ?si=x", "dQw4w9WgXcQ"),
    ("https://youtube.com/shorts/dQw4w9WgXcQ", "dQw4w9WgXcQ"),
])
def test_youtube_id(url, vid):
    assert proc.youtube_video_id(url) == vid


def test_rejects_non_youtube():
    with pytest.raises(proc.UserError):
        proc.youtube_video_id("https://evil.example.com/watch?v=dQw4w9WgXcQ")


def wait(client, job_id, timeout=300):
    end = time.time() + timeout
    while time.time() < end:
        job = client.get(f"/api/jobs/{job_id}").json()
        if job["status"] in ("done", "error"):
            return job
        time.sleep(0.3)
    raise TimeoutError


@pytest.mark.parametrize("quality,framing,size,upscaled", [
    ("1080p", "blur", (1080, 1920), False),  # 1280 wide fits into 1080: downscale
    ("1080p", "crop", (1080, 1920), True),   # 720 tall must fill 1920
    ("4k", "bars", (2160, 3840), True),
])
def test_render(client, sample, quality, framing, size, upscaled):
    with sample.open("rb") as fh:
        up = client.post("/api/uploads", files={"file": ("my video.mp4", fh, "video/mp4")})
    assert up.status_code == 200, up.text
    assert up.json()["source"]["width"] == 1280

    r = client.post("/api/jobs", json={
        "upload_id": up.json()["upload_id"], "start": "00:00:01", "end": "3.5",
        "platforms": ["tiktok", "instagram"], "quality": quality, "framing": framing,
        "preset": "veryfast",
    })
    assert r.status_code == 200, r.text
    job = wait(client, r.json()["id"])
    assert job["status"] == "done", job["message"]
    assert {o["platform"] for o in job["outputs"]} == {"tiktok", "instagram"}
    assert any("upscaled" in w for w in job["warnings"]) == upscaled

    for o in job["outputs"]:
        path = proc.OUTPUTS / job["id"] / o["file"]
        info = ffprobe(path)
        v = next(s for s in info["streams"] if s["codec_type"] == "video")
        a = next(s for s in info["streams"] if s["codec_type"] == "audio")
        assert (v["width"], v["height"]) == size
        assert v["codec_name"] == "h264" and v["pix_fmt"] == "yuv420p"
        assert a["codec_name"] == "aac" and a["sample_rate"] == "48000"
        assert abs(float(info["format"]["duration"]) - 2.5) < 0.15
        dl = client.get(o["url"])
        assert dl.status_code == 200 and len(dl.content) == o["bytes"]


def test_validation(client, sample):
    with sample.open("rb") as fh:
        up = client.post("/api/uploads", files={"file": ("a.mp4", fh, "video/mp4")}).json()
    bad = client.post("/api/jobs", json={"upload_id": up["upload_id"], "start": "5", "end": "2"})
    assert bad.status_code == 400 and "after start" in bad.json()["detail"]
    job = client.post("/api/jobs", json={"upload_id": up["upload_id"], "start": "30", "end": "40",
                                         "quality": "1080p"}).json()
    job = wait(client, job["id"])
    assert job["status"] == "error" and "past the end" in job["message"]
    assert client.post("/api/uploads", files={"file": ("a.txt", b"hi", "text/plain")}).status_code == 400
    assert client.post("/api/jobs", json={"url": "https://example.com/x"}).status_code == 400
