"""GucciClips desktop app: the same UI in a native window (pywebview).

Windows uses the built-in Edge WebView2, macOS uses WebKit, Linux uses
GTK or Qt. The local server runs in a background thread on a free port.
"""

from __future__ import annotations

import os
import socket
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

import uvicorn

from . import paths
from . import processing as proc


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _open_folder(path: Path) -> None:
    if not path.exists() and not path.suffix:
        path.mkdir(parents=True, exist_ok=True)
    if sys.platform == "win32":
        if path.is_file():
            subprocess.Popen(["explorer", "/select,", str(path)])
        else:
            os.startfile(str(path))  # noqa: S606
    elif sys.platform == "darwin":
        subprocess.Popen(["open", "-R", str(path)] if path.is_file() else ["open", str(path)])
    else:
        subprocess.Popen(["xdg-open", str(path.parent if path.is_file() else path)])


class Api:
    """Functions the page can call as window.pywebview.api.<name>()."""

    def __init__(self):
        self.window = None

    def pick_video(self):
        import webview

        result = self.window.create_file_dialog(
            webview.OPEN_DIALOG, allow_multiple=False,
            file_types=("Video files (*.mp4;*.mov;*.mkv;*.webm;*.m4v;*.avi)", "All files (*.*)"),
        )
        if not result:
            return None
        path = Path(result[0] if isinstance(result, (list, tuple)) else result)
        try:
            # Use the file where it is: no copy, so huge 4K files load instantly.
            src = proc.register_source(path, path.stem, owned=False)
        except proc.UserError as exc:
            return {"error": str(exc)}
        return {"source_id": src.id, "name": src.name, "source": src.info.public(),
                "media_url": f"/api/sources/{src.id}/media"}

    def reveal(self, job_id: str, filename: str):
        job = proc.JOBS.get(job_id)
        path = job and job.files.get(filename)
        if path and Path(path).exists():
            _open_folder(Path(path))
            return True
        return False

    def reveal_path(self, path: str):
        """Show a clip saved in an earlier session (only inside the clips folder)."""
        p = Path(path).resolve()
        if p.is_file() and paths.export_dir().resolve() in p.parents:
            _open_folder(p)
            return True
        return False

    def open_export_folder(self):
        _open_folder(paths.export_dir())
        return str(paths.export_dir())


def main() -> None:
    import webview

    paths.setup_path()
    proc.SETTINGS["export_to_videos"] = True
    port = _free_port()
    from .main import app as fastapi_app

    config = uvicorn.Config(fastapi_app, host="127.0.0.1", port=port, log_level="warning")
    server = uvicorn.Server(config)
    threading.Thread(target=server.run, daemon=True).start()
    url = f"http://127.0.0.1:{port}/"
    for _ in range(100):  # wait up to ~10 s for the server
        try:
            urllib.request.urlopen(url + "api/config", timeout=0.5)
            break
        except OSError:
            time.sleep(0.1)

    api = Api()
    api.window = webview.create_window(
        "GucciClips", url, js_api=api, width=1320, height=900, min_size=(900, 640),
        background_color="#14060E",
    )
    from .updater import UPDATER

    UPDATER.on_quit = api.window.destroy
    UPDATER.start_background()
    webview.start(private_mode=False)
    # Window closed: if an update finished downloading, install it quietly now.
    UPDATER.install_on_exit()
    server.should_exit = True
