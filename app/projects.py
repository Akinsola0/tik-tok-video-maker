"""Projects: your work, saved automatically on your computer.

Each project is one JSON file in <data dir>/projects/. The data dir is in
your user profile (e.g. %LOCALAPPDATA%\\GucciClips), separate from the
installed program, so updates and reinstalls never touch it.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
import threading
import time
import uuid
from pathlib import Path

from . import paths

PROJECTS = paths.WORKSPACE / "projects"
MAX_BYTES = 5 * 1024 * 1024
ID_RE = re.compile(r"[0-9a-f]{12}")
_lock = threading.Lock()


class ProjectError(Exception):
    pass


def new_id() -> str:
    return uuid.uuid4().hex[:12]


def _path(pid: str) -> Path:
    if not ID_RE.fullmatch(pid or ""):
        raise ProjectError("Bad project id.")
    return PROJECTS / f"{pid}.json"


def _write_atomic(path: Path, data: dict) -> None:
    """Write to a temp file then rename, so a crash or power cut mid-save
    can never leave a half-written (corrupt) project."""
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(data, ensure_ascii=False, indent=1)
    if len(text.encode()) > MAX_BYTES:
        raise ProjectError("Project is too large to save.")
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def load(pid: str) -> dict:
    p = _path(pid)
    if not p.is_file():
        raise ProjectError("Project not found.")
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ProjectError("This project file is damaged and can't be opened.") from exc


def save(pid: str, *, name: str, source: dict, state: dict) -> dict:
    with _lock:
        try:
            existing = load(pid)
        except ProjectError:
            existing = {"id": pid, "created": time.time()}
        data = {
            **existing,
            "id": pid,
            "version": 1,
            "name": (name or "Untitled clip")[:120],
            "updated": time.time(),
            "source": source,
            "state": state,
        }
        _write_atomic(_path(pid), data)
        return data


def delete(pid: str) -> None:
    _path(pid).unlink(missing_ok=True)


def list_all() -> list[dict]:
    out = []
    if not PROJECTS.is_dir():
        return out
    for p in PROJECTS.glob("*.json"):
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        state = d.get("state") or {}
        out.append({
            "id": d.get("id"), "name": d.get("name"), "updated": d.get("updated"),
            "source_name": (d.get("source") or {}).get("name"),
            "source_kind": (d.get("source") or {}).get("kind"),
            "clips": len(state.get("clips") or []),
            "start": state.get("start"), "end": state.get("end"),
        })
    out.sort(key=lambda x: x.get("updated") or 0, reverse=True)
    return out


def referenced_files() -> set[Path]:
    """Source files that saved projects still point at (kept by cleanup)."""
    refs = set()
    if PROJECTS.is_dir():
        for p in PROJECTS.glob("*.json"):
            try:
                src = json.loads(p.read_text(encoding="utf-8")).get("source") or {}
            except (OSError, json.JSONDecodeError):
                continue
            if src.get("path"):
                refs.add(Path(src["path"]).resolve())
    return refs
