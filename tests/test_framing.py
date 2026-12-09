"""Smart framing: the crop must keep a moving character in shot."""

import subprocess
import time
from pathlib import Path

import pytest

from app import framing
from app import processing as proc
from app.specs import QUALITIES


@pytest.fixture(scope="module")
def walk(tmp_path_factory) -> Path:
    """A character walks left→right for 6 s, then a scene cut to a shot
    with the character standing on the left."""
    out = tmp_path_factory.mktemp("walk") / "walk.mp4"
    subprocess.run([
        "ffmpeg", "-y", "-v", "error",
        "-f", "lavfi", "-i", "color=c=0x6a8caf:s=1280x720:r=30:d=6",
        "-f", "lavfi", "-i", "testsrc2=s=200x280:r=30:d=6",
        "-f", "lavfi", "-i", "color=c=0xb07a4a:s=1280x720:r=30:d=4",
        "-f", "lavfi", "-i", "testsrc=s=200x280:r=30:d=4",
        "-filter_complex",
        "[0][1]overlay=x='100+t*153':y=300[s1];[2][3]overlay=x=167:y=267[s2];[s1][s2]concat=n=2:v=1[v]",
        "-map", "[v]", "-c:v", "libx264", "-preset", "ultrafast", str(out),
    ], check=True)
    return out


def actual_center(t: float) -> float:
    return (200 + t * 153) / 1280 if t < 6 else 267 / 1280


def test_tracks_character_and_cuts(walk):
    framing._cache.clear()
    r = framing.analyze(walk, 0, 10, 1280, 720)
    assert len(r["cuts"]) == 1 and abs(r["cuts"][0] - 6.0) < 0.3
    half_window = (9 / 16) / (16 / 9) / 2       # full-height 9:16 crop
    char_half = 100 / 1280
    missed = 0
    for i in range(100):
        t = i / 10
        c = framing.center_at(r, t)
        lo, hi = max(0, c - half_window), min(1, c + half_window)
        a = actual_center(t)
        if a - char_half < lo - 0.01 or a + char_half > hi + 0.01:
            missed += 1
    assert missed <= 5, f"character out of frame in {missed}/100 samples"
    # no panning across the cut: just before and after differ a lot
    assert abs(framing.center_at(r, 5.9) - framing.center_at(r, 6.1)) > 0.2


def test_sendcmd_script_is_bounded(walk):
    r = framing.analyze(walk, 0, 10, 1280, 720)
    script = framing.sendcmd_script(r, 10, 30, 3414, 1080)
    xs = [int(line.split(" x ")[1].rstrip(";")) for line in script.strip().splitlines()]
    assert xs and all(0 <= x <= 3414 - 1080 and x % 2 == 0 for x in xs)
    assert framing.sendcmd_script(r, 10, 30, 1080, 1080) == ""  # nothing to move


def test_layout_zoom_range():
    W, H = 1080, 1920
    assert proc.layout(1920, 1080, W, H, 0.0)[:2] == (1080, 608)    # whole frame
    vw, vh, cw, ch = proc.layout(1920, 1080, W, H, 1.0)
    assert (vh, cw, ch) == (1920, 1080, 1920) and vw > 3000          # fills screen
    mid = proc.layout(1920, 1080, W, H, 0.5)
    assert 608 < mid[1] < 1920 and mid[2] == 1080                    # in between


@pytest.mark.parametrize("framing_mode,zoom", [("smart", 1.0), ("smart", 0.5), ("split", None), ("bars", 0.4)])
def test_render_new_modes(walk, framing_mode, zoom):
    src = proc.register_source(walk, "walk", owned=False)
    job = proc.create_job(source_id=src.id, start="0", end="10", platforms=["tiktok"],
                          quality_key="1080p", framing=framing_mode, preset="veryfast", zoom=zoom)
    end = time.time() + 240
    while job.status not in ("done", "error") and time.time() < end:
        time.sleep(0.3)
    assert job.status == "done", job.message
    out = next(iter(job.files.values()))
    dims = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v", "-show_entries",
                           "stream=width,height", "-of", "csv=p=0", str(out)],
                          capture_output=True, text=True).stdout.strip()
    assert dims == "1080,1920"


def test_filter_graphs_for_every_mode():
    q = QUALITIES["4k"]
    for mode in ("smart", "split", "blur", "crop", "bars"):
        for follow in (False, True):
            g = proc.build_filter(q, mode, 0.5, 30, None, (1920, 1080), None, follow)
            assert g.endswith("format=yuv420p[v]") and "crop@follow" in g
            assert ("sendcmd=f=track.cmd" in g) == follow
