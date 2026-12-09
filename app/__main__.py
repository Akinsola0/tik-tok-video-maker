"""Start GucciClips.

    python -m app            desktop window (falls back to browser if needed)
    python -m app --browser  open in your normal web browser instead
"""

import os
import sys
import threading
import webbrowser


def run_browser() -> None:
    import uvicorn

    from . import paths

    paths.setup_path()
    host = os.environ.get("GUCCICLIPS_HOST", "127.0.0.1")
    port = int(os.environ.get("GUCCICLIPS_PORT", "8765"))
    url = f"http://{'localhost' if host in ('127.0.0.1', '0.0.0.0') else host}:{port}"
    print(f"\n  GucciClips is running → {url}\n")
    if os.environ.get("GUCCICLIPS_NO_BROWSER") != "1":
        threading.Timer(1.2, lambda: webbrowser.open(url)).start()
    from .main import app

    uvicorn.run(app, host=host, port=port, log_level="warning")


def main() -> None:
    if "--browser" in sys.argv or os.environ.get("GUCCICLIPS_NO_BROWSER") == "1":
        return run_browser()
    try:
        from . import desktop
        desktop.main()
    except Exception as exc:  # no pywebview, or no GUI backend (e.g. Linux without Qt/GTK)
        print(f"Desktop window unavailable ({exc}); opening in your browser instead.")
        run_browser()


if __name__ == "__main__":
    main()
