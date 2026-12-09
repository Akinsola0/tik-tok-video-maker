import os
import webbrowser
import threading

import uvicorn


def main() -> None:
    host = os.environ.get("CLIPSHIFT_HOST", "127.0.0.1")
    port = int(os.environ.get("CLIPSHIFT_PORT", "8765"))
    url = f"http://{'localhost' if host in ('127.0.0.1', '0.0.0.0') else host}:{port}"
    print(f"\n  ClipShift is running → {url}\n")
    if os.environ.get("CLIPSHIFT_NO_BROWSER") != "1":
        threading.Timer(1.2, lambda: webbrowser.open(url)).start()
    uvicorn.run("app.main:app", host=host, port=port, log_level="warning")


if __name__ == "__main__":
    main()
