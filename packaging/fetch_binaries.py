"""Download the helper programs bundled inside the desktop app.

    python packaging/fetch_binaries.py

Puts into packaging/bin/:
  * ffmpeg + ffprobe  (static builds via the static-ffmpeg package)
  * deno              (JavaScript runtime yt-dlp needs for YouTube)

Then checks ffmpeg can burn captions (libass) and encode H.264 (libx264),
and fails loudly if not, so a broken build never ships.
"""

from __future__ import annotations

import io
import platform
import shutil
import stat
import subprocess
import sys
import urllib.request
import zipfile
from pathlib import Path

BIN = Path(__file__).resolve().parent / "bin"
EXE = ".exe" if sys.platform == "win32" else ""


def deno_target() -> str:
    machine = platform.machine().lower()
    arm = machine in ("arm64", "aarch64")
    if sys.platform == "win32":
        return "x86_64-pc-windows-msvc"
    if sys.platform == "darwin":
        return "aarch64-apple-darwin" if arm else "x86_64-apple-darwin"
    return "aarch64-unknown-linux-gnu" if arm else "x86_64-unknown-linux-gnu"


def make_executable(p: Path) -> None:
    p.chmod(p.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def fetch_ffmpeg() -> None:
    import static_ffmpeg.run as sf

    ffmpeg, ffprobe = sf.get_or_fetch_platform_executables_else_raise()
    for src in (ffmpeg, ffprobe):
        dest = BIN / Path(src).name
        shutil.copy2(src, dest)
        make_executable(dest)
    print("ffmpeg/ffprobe ->", BIN)


def fetch_deno() -> None:
    url = f"https://github.com/denoland/deno/releases/latest/download/deno-{deno_target()}.zip"
    print("downloading", url)
    with urllib.request.urlopen(url) as r:
        data = r.read()
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        z.extract(f"deno{EXE}", BIN)
    make_executable(BIN / f"deno{EXE}")
    print("deno ->", BIN)


def verify() -> None:
    ff = str(BIN / f"ffmpeg{EXE}")
    filters = subprocess.run([ff, "-hide_banner", "-filters"], capture_output=True, text=True).stdout
    encoders = subprocess.run([ff, "-hide_banner", "-encoders"], capture_output=True, text=True).stdout
    problems = []
    if " ass " not in filters:
        problems.append("ffmpeg has no 'ass' filter (libass): captions can't be burned in")
    if "libx264" not in encoders:
        problems.append("ffmpeg has no libx264 encoder")
    subprocess.run([str(BIN / f"ffprobe{EXE}"), "-version"], check=True, capture_output=True)
    subprocess.run([str(BIN / f"deno{EXE}"), "--version"], check=True, capture_output=True)
    if problems:
        sys.exit("Bundled binaries are not good enough:\n  - " + "\n  - ".join(problems))
    print("verified: libass + libx264 present, ffprobe and deno run")


if __name__ == "__main__":
    BIN.mkdir(parents=True, exist_ok=True)
    fetch_ffmpeg()
    fetch_deno()
    verify()
