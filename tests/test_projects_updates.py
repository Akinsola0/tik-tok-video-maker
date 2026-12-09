"""Saved projects and auto-update."""

import hashlib
import io
import json
import os
import time

import pytest
from fastapi.testclient import TestClient

from app import processing as proc
from app import projects, updater
from app.main import app
from tests.test_app import _make, upload


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(projects, "PROJECTS", tmp_path / "projects")
    with TestClient(app) as c:
        yield c


@pytest.fixture(scope="module")
def video(tmp_path_factory):
    return _make(tmp_path_factory.mktemp("m") / "clip.mp4", "-f", "lavfi", "-i", "sine=duration=4", duration=4)


STATE = {"start": "00:00:01", "end": "00:00:03", "quality": "1080p", "framing": "crop",
         "cap_style": "bold", "highlight": "navy",
         "caps": {"chunks": [{"start": 0, "end": 1, "text": "hello there", "words": []}], "valid": True},
         "clips": [{"label": "TikTok", "file": "a.mp4", "saved_to": "/nope/a.mp4", "date": 1}]}


def test_save_and_reopen_project(client, video):
    up = upload(client, video, "My Vlog.mp4")
    pid = client.post("/api/projects/new").json()["id"]
    r = client.put(f"/api/projects/{pid}", json={"name": "My Vlog", "source_id": up["source_id"], "state": STATE})
    assert r.status_code == 200, r.text

    # Simulate an app restart: forget every loaded source.
    proc.SOURCES.clear()
    lst = client.get("/api/projects").json()["projects"]
    assert lst[0]["id"] == pid and lst[0]["name"] == "My Vlog" and lst[0]["clips"] == 1

    res = client.post(f"/api/projects/{pid}/open").json()
    assert res["project"]["state"]["highlight"] == "navy"
    assert res["project"]["state"]["caps"]["chunks"][0]["text"] == "hello there"
    assert res["source"]["source"]["duration"] > 3          # video re-opened
    assert client.get(res["source"]["media_url"]).status_code == 200
    assert res["project"]["state"]["clips"][0]["exists"] is False


def test_page_cannot_store_arbitrary_paths(client):
    pid = client.post("/api/projects/new").json()["id"]
    client.put(f"/api/projects/{pid}", json={"name": "x", "source_id": "doesnotexist", "state": {"path": "/etc/passwd"}})
    assert json.loads((projects.PROJECTS / f"{pid}.json").read_text())["source"] == {}


def test_missing_video_keeps_everything_else(client, video, tmp_path):
    moved = tmp_path / "will-move.mp4"
    moved.write_bytes(video.read_bytes())
    src = proc.register_source(moved, "will-move", owned=False)
    pid = projects.new_id()
    client.put(f"/api/projects/{pid}", json={"name": "Moved", "source_id": src.id, "state": STATE})
    proc.SOURCES.clear()
    moved.unlink()
    res = client.post(f"/api/projects/{pid}/open").json()
    assert res["source_missing"] is True and res["missing_name"] == "will-move"
    assert res["project"]["state"]["start"] == "00:00:01"


def test_youtube_project(client):
    pid = projects.new_id()
    url = "https://youtu.be/dQw4w9WgXcQ"
    client.put(f"/api/projects/{pid}", json={"name": "yt", "url": url, "state": STATE})
    assert client.post(f"/api/projects/{pid}/open").json()["url"] == url
    assert client.put(f"/api/projects/{pid}", json={"name": "bad", "url": "https://evil.example/x", "state": {}}).status_code == 400


def test_delete_and_bad_ids(client):
    pid = projects.new_id()
    client.put(f"/api/projects/{pid}", json={"name": "gone", "state": {}})
    assert client.delete(f"/api/projects/{pid}").status_code == 200
    assert client.post(f"/api/projects/{pid}/open").status_code == 404
    assert client.post("/api/projects/..%2f..%2fetc/open").status_code in (400, 404, 405)
    assert client.post("/api/projects/NOT-AN-ID/open").status_code == 400


def test_atomic_save_never_leaves_partial_files(client):
    pid = projects.new_id()
    for i in range(20):
        projects.save(pid, name=f"v{i}", source={}, state={"n": i})
    assert projects.load(pid)["state"] == {"n": 19}
    assert not list(projects.PROJECTS.glob(".tmp-*"))


def test_cleanup_keeps_uploads_used_by_projects(client, video, monkeypatch):
    up = upload(client, video)
    path = proc.SOURCES[up["source_id"]].path
    pid = projects.new_id()
    client.put(f"/api/projects/{pid}", json={"name": "keep", "source_id": up["source_id"], "state": {}})
    old = time.time() - 3 * 86400
    os.utime(path, (old, old))
    proc.cleanup_old()
    assert path.exists()


# ------------------------------------------------------------------ updater

class FakeResp(io.BytesIO):
    def __init__(self, data: bytes):
        super().__init__(data)
        self.headers = {"Content-Length": str(len(data))}

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def fake_github(monkeypatch, tag, installer=b"NEW INSTALLER", checksum=None):
    name = "GucciClips-Windows-Setup.exe"
    monkeypatch.setattr(updater, "asset_name", lambda: name)
    sha = checksum or hashlib.sha256(installer).hexdigest()
    release = {"tag_name": tag, "body": "notes", "assets": [
        {"name": name, "browser_download_url": f"https://github.com/x/releases/download/{tag}/{name}"},
        {"name": "SHA256SUMS.txt", "browser_download_url": f"https://github.com/x/releases/download/{tag}/SHA256SUMS.txt"},
    ]}

    def get(self, url, timeout=30):
        if url == updater.API:
            return FakeResp(json.dumps(release).encode())
        if url.endswith("SHA256SUMS.txt"):
            return FakeResp(f"{sha}  {name}\n".encode())
        return FakeResp(installer)
    monkeypatch.setattr(updater.Updater, "_get", get)


@pytest.fixture()
def upd(tmp_path, monkeypatch):
    monkeypatch.setattr(updater, "UPDATES", tmp_path / "updates")
    monkeypatch.setattr(updater, "__version__", "1.0.0")
    u = updater.Updater()
    u.enabled = True
    u.state = "idle"
    return u


def test_versions():
    assert updater.parse_version("v1.10.0") > updater.parse_version("v1.9.3")
    assert updater.parse_version("1.0.0") == (1, 0, 0)


def test_update_downloads_and_verifies(upd, monkeypatch):
    fake_github(monkeypatch, "v1.2.0")
    st = upd.check()
    assert st["state"] == "ready" and st["latest"] == "1.2.0"
    assert upd.installer.read_bytes() == b"NEW INSTALLER"


def test_damaged_download_is_rejected(upd, monkeypatch):
    fake_github(monkeypatch, "v1.2.0", checksum="0" * 64)
    st = upd.check()
    assert st["state"] == "error" and "damaged" in st["error"]
    assert upd.installer is None


def test_up_to_date(upd, monkeypatch):
    fake_github(monkeypatch, "v1.0.0")
    assert upd.check()["state"] == "uptodate"


def test_update_api_in_dev_mode(client):
    st = client.get("/api/update").json()
    assert st["state"] == "disabled" and st["current"]
    assert client.post("/api/update/restart").status_code == 400
