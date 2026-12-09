"""End-to-end tests: generate small videos, load them, caption them, render them."""

import json
import subprocess
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import captions as cap
from app import paths
from app import processing as proc
from app.main import app

SPEECH = ("Welcome back to the channel. Today I am going to show you how to turn "
          "one long video into ten short clips.")


def _make(path: Path, *inputs: str, size="1280x720", duration=6) -> Path:
    cmd = ["ffmpeg", "-y", "-loglevel", "error",
           "-f", "lavfi", "-i", f"testsrc2=size={size}:rate=30:duration={duration}", *inputs,
           "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", "-shortest", str(path)]
    subprocess.run(cmd, check=True)
    return path


@pytest.fixture(scope="session")
def sample(tmp_path_factory) -> Path:
    return _make(tmp_path_factory.mktemp("media") / "sample.mp4",
                 "-f", "lavfi", "-i", "sine=frequency=440:duration=6")


@pytest.fixture(scope="session")
def speech_sample(tmp_path_factory) -> Path:
    return _make(tmp_path_factory.mktemp("media") / "speech.mp4",
                 "-f", "lavfi", "-i", f"flite=text='{SPEECH}':voice=slt", duration=9)


@pytest.fixture()
def client():
    with TestClient(app) as c:
        yield c


def ffprobe(path: Path) -> dict:
    out = subprocess.run(["ffprobe", "-v", "error", "-print_format", "json", "-show_streams",
                          "-show_format", str(path)], capture_output=True, text=True, check=True).stdout
    return json.loads(out)


def upload(client, path: Path, name="my video.mp4") -> dict:
    with path.open("rb") as fh:
        r = client.post("/api/uploads", files={"file": (name, fh, "video/mp4")})
    assert r.status_code == 200, r.text
    return r.json()


def wait(client, job_id, timeout=600):
    end = time.time() + timeout
    while time.time() < end:
        job = client.get(f"/api/jobs/{job_id}").json()
        if job["status"] in ("done", "error"):
            return job
        time.sleep(0.3)
    raise TimeoutError


# ------------------------------------------------------------------ units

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


WORDS = [{"w": w, "s": i * 0.4, "e": i * 0.4 + 0.35}
         for i, w in enumerate("Welcome back, today I'm showing you how to go viral.".split())]


def test_grouping_per_style():
    pop = cap.group_words(WORDS, cap.STYLES["pop"])
    assert [c["text"] for c in pop][:2] == ["Welcome back,", "today I'm"]
    assert all(len(c["words"]) <= 3 for c in pop)
    assert all(len(c["words"]) == 1 for c in cap.group_words(WORDS, cap.STYLES["bold"]))
    for a, b in zip(pop, pop[1:]):  # no overlaps, no flicker gaps beyond 0.6 s
        assert a["end"] <= b["start"] + 1e-6


def test_edited_text_gets_even_timing():
    chunks = cap.group_words(WORDS, cap.STYLES["pop"])
    chunks[0]["text"] = "Hey there friends"
    chunks[1]["text"] = "   "  # cleared = removed
    out = cap.normalize_chunks(chunks, 100)
    assert out[0]["text"] == "Hey there friends" and len(out[0]["words"]) == 3
    assert out[0]["words"][0]["s"] == out[0]["start"]
    assert abs(out[0]["words"][-1]["e"] - out[0]["end"]) < 1e-6
    assert "today" not in " ".join(c["text"] for c in out)


def test_ass_and_srt():
    chunks = cap.group_words(WORDS, cap.STYLES["pop"])
    ass = cap.build_ass(chunks, "pop", 2160, 3840, "bottom", "pink")
    assert "PlayResY: 3840" in ass and "Montserrat Black" in ass
    assert "TODAY" in ass and "&H009A3EFF" in ass  # uppercase + pink highlight (BGR)
    srt = cap.build_srt(chunks)
    assert srt.startswith("1\n00:00:00,000 --> ") and "Welcome back," in srt
    # braces/backslashes from user text can't inject ASS override tags
    evil = cap.build_ass([{"start": 0, "end": 1, "text": r"{\fs999}hi", "words": []}], "clean", 1080, 1920)
    assert r"{\fs999}" not in evil


def test_fonts_bundled():
    for f in ("Montserrat-Black.ttf", "Anton-Regular.ttf", "Poppins-ExtraBold.ttf"):
        assert (paths.FONTS / f).is_file()


# -------------------------------------------------------------- end to end

@pytest.mark.parametrize("quality,framing,size,upscaled", [
    ("1080p", "blur", (1080, 1920), False),  # 1280 wide fits into 1080: downscale
    ("1080p", "crop", (1080, 1920), True),   # 720 tall must fill 1920
    ("4k", "bars", (2160, 3840), True),
])
def test_render(client, sample, quality, framing, size, upscaled):
    up = upload(client, sample)
    assert up["source"]["width"] == 1280

    r = client.post("/api/jobs", json={
        "source_id": up["source_id"], "start": "00:00:01", "end": "3.5",
        "platforms": ["tiktok", "instagram"], "quality": quality, "framing": framing,
        "preset": "veryfast",
    })
    assert r.status_code == 200, r.text
    job = wait(client, r.json()["id"])
    assert job["status"] == "done", job["message"]
    assert {o["platform"] for o in job["outputs"]} == {"tiktok", "instagram"}
    assert any("upscaled" in w for w in job["warnings"]) == upscaled

    for o in job["outputs"]:
        info = ffprobe(proc.JOBS[job["id"]].files[o["file"]])
        v = next(s for s in info["streams"] if s["codec_type"] == "video")
        a = next(s for s in info["streams"] if s["codec_type"] == "audio")
        assert (v["width"], v["height"]) == size
        assert v["codec_name"] == "h264" and v["pix_fmt"] == "yuv420p"
        assert a["codec_name"] == "aac" and a["sample_rate"] == "48000"
        assert abs(float(info["format"]["duration"]) - 2.5) < 0.15
        dl = client.get(o["url"])
        assert dl.status_code == 200 and len(dl.content) == o["bytes"]


def test_render_with_given_captions(client, sample):
    """Burn-in path without needing the speech model."""
    up = upload(client, sample)
    chunks = cap.group_words(WORDS, cap.STYLES["pop"])
    r = client.post("/api/jobs", json={
        "source_id": up["source_id"], "start": "0", "end": "5", "platforms": ["tiktok"],
        "quality": "1080p", "preset": "veryfast",
        "captions": {"chunks": chunks, "style": "pop", "position": "middle", "highlight": "yellow"},
    })
    job = wait(client, r.json()["id"])
    assert job["status"] == "done", job["message"]
    out = job["outputs"][0]
    assert out["captions"] is True and "_captions_" in out["file"]
    srt = client.get(out["srt_url"])
    assert srt.status_code == 200 and "today I'm" in srt.text


def _model_available() -> bool:
    try:
        cap._load_model("base")
        return True
    except Exception:
        return False


def test_auto_captions_end_to_end(client, speech_sample):
    if not _model_available():
        pytest.skip("Whisper model not downloadable here")
    up = upload(client, speech_sample, "speech.mp4")
    r = client.post("/api/captions", json={"source_id": up["source_id"], "start": "0", "end": "9",
                                           "model": "base", "style": "pop"})
    assert r.status_code == 200, r.text
    job = wait(client, r.json()["id"])
    assert job["status"] == "done", job["message"]
    res = job["result"]
    assert res["language"] == "en"
    text = " ".join(c["text"] for c in res["chunks"]).lower()
    for word in ("welcome", "channel", "video", "short"):
        assert word in text
    for c in res["chunks"]:
        assert 0 <= c["start"] < c["end"] <= 9.7

    regrouped = client.post("/api/captions/regroup", json={"chunks": res["chunks"], "style": "bold"}).json()
    assert all(len(c["words"]) == 1 for c in regrouped["chunks"])

    r = client.post("/api/jobs", json={
        "source_id": up["source_id"], "start": "0", "end": "9", "platforms": ["instagram"],
        "quality": "1080p", "preset": "veryfast",
        "captions": {"chunks": res["chunks"], "style": "pop"},
    })
    job = wait(client, r.json()["id"])
    assert job["status"] == "done", job["message"]


def test_validation(client, sample):
    up = upload(client, sample, "a.mp4")
    bad = client.post("/api/jobs", json={"source_id": up["source_id"], "start": "5", "end": "2"})
    assert bad.status_code == 400 and "after start" in bad.json()["detail"]
    job = client.post("/api/jobs", json={"source_id": up["source_id"], "start": "30", "end": "40",
                                         "quality": "1080p"}).json()
    job = wait(client, job["id"])
    assert job["status"] == "error" and "past the end" in job["message"]
    assert client.post("/api/uploads", files={"file": ("a.txt", b"hi", "text/plain")}).status_code == 400
    assert client.post("/api/jobs", json={"url": "https://example.com/x"}).status_code == 400
    assert client.post("/api/jobs", json={"source_id": up["source_id"], "captions": {
        "chunks": [], "style": "nope"}}).status_code in (400, 422)


def test_cross_site_requests_refused(client, sample):
    r = client.post("/api/jobs", json={}, headers={"Origin": "https://evil.example.com"})
    assert r.status_code == 403
