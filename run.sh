#!/usr/bin/env bash
# GucciClips launcher for macOS / Linux (run from source).
# Prefer the ready-made installers from the GitHub Releases page.
set -e
cd "$(dirname "$0")"
if ! command -v ffmpeg >/dev/null; then
  echo "ffmpeg is required. Install it first:"
  echo "  macOS:  brew install ffmpeg"
  echo "  Ubuntu: sudo apt install ffmpeg"
  exit 1
fi
if [ ! -d .venv ]; then
  echo "First run: setting up GucciClips (this takes a minute)…"
  python3 -m venv .venv
  .venv/bin/pip install -q --upgrade pip
  .venv/bin/pip install -q -r requirements.txt
fi
# Keep yt-dlp current; YouTube changes often and old versions break.
.venv/bin/pip install -q --upgrade "yt-dlp[default]" || true
exec .venv/bin/python -m app "$@"
