"""Check that an installed/built GucciClips app starts and is healthy.

    python packaging/smoke_test.py
Waits for the app (started with GUCCICLIPS_NO_BROWSER=1) on port 8765.
"""
import json
import sys
import time
import urllib.request

BASE = "http://127.0.0.1:8765"


def get(path):
    with urllib.request.urlopen(BASE + path, timeout=5) as r:
        return json.load(r)


for _ in range(90):
    try:
        cfg = get("/api/config")
        break
    except OSError:
        time.sleep(2)
else:
    sys.exit("the app did not start")

upd = get("/api/update")
page = urllib.request.urlopen(BASE + "/", timeout=5).read().decode()
print(f"version {cfg['version']} | captions can burn: {cfg['captions']['can_burn']} | "
      f"updater enabled: {upd['enabled']} ({upd['state']})")
problems = []
if not cfg["captions"]["can_burn"]:
    problems.append("captions can't be burned in")
if not upd["enabled"]:
    problems.append("auto-update is not enabled")
if "GucciClips" not in page:
    problems.append("the page did not load")
if problems:
    sys.exit("; ".join(problems))
print("smoke test passed")
