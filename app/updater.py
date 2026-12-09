"""Auto-update from GitHub Releases.

Flow (desktop app only):
  1. On start and every 6 hours, ask GitHub for the latest release.
  2. If it's newer, download the installer for this computer in the
     background and check its SHA-256 against the release's SHA256SUMS.txt.
  3. "Restart to update" (or simply closing the app) runs the installer.
     Windows: silent Inno Setup install, then GucciClips reopens itself.
     macOS:   the new .dmg is opened so you can drag it to Applications.

Your projects live in the user data folder, not the program folder, so an
update never touches your saved work.
"""

from __future__ import annotations

import hashlib
import json
import os
import platform
import re
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path

from . import paths
from .version import __version__

REPO = "Akinsola0/tik-tok-video-maker"
API = f"https://api.github.com/repos/{REPO}/releases/latest"
CHECK_EVERY = 6 * 3600
ALLOWED_HOSTS = ("github.com", "objects.githubusercontent.com", "release-assets.githubusercontent.com")
UPDATES = paths.WORKSPACE / "updates"


def asset_name() -> str | None:
    if sys.platform == "win32":
        return "GucciClips-Windows-Setup.exe"
    if sys.platform == "darwin":
        arm = platform.machine().lower() in ("arm64", "aarch64")
        return "GucciClips-macOS-AppleSilicon.dmg" if arm else "GucciClips-macOS-Intel.dmg"
    return None  # Linux runs from source


def parse_version(tag: str) -> tuple[int, ...]:
    nums = re.findall(r"\d+", tag or "")
    return tuple(int(n) for n in nums[:3]) or (0,)


class Updater:
    def __init__(self):
        self.enabled = paths.FROZEN and asset_name() is not None and not os.environ.get("GUCCICLIPS_NO_UPDATE")
        self.state = "idle" if self.enabled else "disabled"  # idle|checking|downloading|ready|uptodate|error|disabled
        self.latest: str | None = None
        self.notes = ""
        self.progress = 0.0
        self.error = ""
        self.installer: Path | None = None
        self._lock = threading.Lock()
        self.on_quit = None  # set by the desktop window: closes the app

    def public(self) -> dict:
        return {"current": __version__, "latest": self.latest, "state": self.state,
                "progress": round(self.progress, 3), "error": self.error,
                "notes": self.notes[:2000], "enabled": self.enabled}

    # ------------------------------------------------------------- network
    def _get(self, url: str, timeout=30):
        req = urllib.request.Request(url, headers={"User-Agent": f"GucciClips/{__version__}",
                                                   "Accept": "application/vnd.github+json"})
        return urllib.request.urlopen(req, timeout=timeout)

    def check(self, download: bool = True) -> dict:
        if not self.enabled:
            return self.public()
        with self._lock:
            if self.state in ("downloading", "ready"):
                return self.public()
            self.state, self.error = "checking", ""
        try:
            with self._get(API) as r:
                rel = json.load(r)
            tag = rel.get("tag_name", "")
            self.latest = tag.lstrip("v")
            self.notes = rel.get("body") or ""
            if parse_version(tag) <= parse_version(__version__):
                self.state = "uptodate"
                return self.public()
            assets = {a["name"]: a["browser_download_url"] for a in rel.get("assets", [])}
            url = assets.get(asset_name())
            sums_url = assets.get("SHA256SUMS.txt")
            if not url or not sums_url:
                self.state, self.error = "error", "The new version's files aren't ready yet. Try again later."
                return self.public()
            if download:
                self._download(url, sums_url, tag)
            else:
                self.state = "available"
        except Exception as exc:  # offline, rate limited, etc.: try again later
            self.state, self.error = "error", f"Couldn't check for updates: {exc}"
        return self.public()

    def _download(self, url: str, sums_url: str, tag: str) -> None:
        for u in (url, sums_url):
            if urllib.parse.urlparse(u).hostname not in ALLOWED_HOSTS:
                raise ValueError("unexpected download host")
        UPDATES.mkdir(parents=True, exist_ok=True)
        name = asset_name()
        dest = UPDATES / f"{tag}-{name}"
        with self._get(sums_url) as r:
            sums = r.read().decode()
        m = re.search(rf"^([0-9a-f]{{64}})\s+\*?{re.escape(name)}\s*$", sums, re.M)
        if not m:
            raise ValueError("no checksum for this download")
        expected = m.group(1)

        if not (dest.is_file() and _sha256(dest) == expected):
            self.state, self.progress = "downloading", 0.0
            part = dest.with_suffix(dest.suffix + ".part")
            h = hashlib.sha256()
            with self._get(url, timeout=60) as r, part.open("wb") as fh:
                total = int(r.headers.get("Content-Length") or 0)
                done = 0
                while chunk := r.read(1024 * 1024):
                    fh.write(chunk)
                    h.update(chunk)
                    done += len(chunk)
                    if total:
                        self.progress = done / total
            if h.hexdigest() != expected:
                part.unlink(missing_ok=True)
                raise ValueError("download was damaged (checksum mismatch)")
            os.replace(part, dest)
        # drop older downloaded installers
        for old in UPDATES.iterdir():
            if old != dest:
                old.unlink(missing_ok=True)
        self.installer, self.state, self.progress = dest, "ready", 1.0

    # ------------------------------------------------------------- install
    def install(self, relaunch: bool = True) -> bool:
        """Run the downloaded installer. Returns True if the app should quit."""
        if self.state != "ready" or not self.installer or not self.installer.is_file():
            return False
        if sys.platform == "win32":
            args = [str(self.installer), "/SILENT" if relaunch else "/VERYSILENT",
                    "/SUPPRESSMSGBOXES", "/NORESTART", "/CLOSEAPPLICATIONS"]
            if relaunch:
                args.append("/RELAUNCH=1")
            # Detached so it keeps running after GucciClips exits.
            flags = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
            subprocess.Popen(args, creationflags=flags, close_fds=True)
            self.state = "installing"
            return True
        if sys.platform == "darwin" and relaunch:
            subprocess.Popen(["open", str(self.installer)])
            return False  # user drags the new app over; keep running until they quit
        return False

    def restart_to_update(self) -> bool:
        if self.install(relaunch=True):
            if self.on_quit:
                threading.Timer(0.5, self.on_quit).start()
            return True
        return False

    def install_on_exit(self) -> None:
        """Called when the window closes: apply a ready update silently."""
        if self.state == "ready" and sys.platform == "win32":
            self.install(relaunch=False)

    def start_background(self) -> None:
        if not self.enabled:
            return

        def loop():
            time.sleep(8)  # let the app finish starting first
            while True:
                self.check(download=True)
                time.sleep(CHECK_EVERY)
        threading.Thread(target=loop, daemon=True, name="updater").start()


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while chunk := fh.read(1024 * 1024):
            h.update(chunk)
    return h.hexdigest()


UPDATER = Updater()
