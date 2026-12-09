"""Where GucciClips keeps its files, in dev mode and as an installed desktop app."""

from __future__ import annotations

import os
import sys
from pathlib import Path

APP_NAME = "GucciClips"
FROZEN = getattr(sys, "frozen", False)

# Read-only resources (static UI, fonts, bundled binaries).
RESOURCES = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
STATIC = RESOURCES / "static"
FONTS = RESOURCES / "app" / "assets" / "fonts"
BUNDLED_BIN = RESOURCES / "bin"


def _data_dir() -> Path:
    override = os.environ.get("GUCCICLIPS_DATA")
    if override:
        return Path(override)
    if not FROZEN:
        return RESOURCES / "workspace"
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share"))
    return base / APP_NAME


WORKSPACE = _data_dir()
DOWNLOADS = WORKSPACE / "downloads"
UPLOADS = WORKSPACE / "uploads"
OUTPUTS = WORKSPACE / "outputs"
MODELS = WORKSPACE / "models"


def export_dir() -> Path:
    """Default folder for finished clips: ~/Movies (mac) or ~/Videos, /GucciClips."""
    home = Path.home()
    base = home / ("Movies" if sys.platform == "darwin" else "Videos")
    if not base.exists():
        base = home / "Downloads" if (home / "Downloads").exists() else home
    return base / APP_NAME


def setup_path() -> None:
    """Put bundled ffmpeg/ffprobe/deno first on PATH when running as an app."""
    if BUNDLED_BIN.is_dir():
        os.environ["PATH"] = str(BUNDLED_BIN) + os.pathsep + os.environ.get("PATH", "")
