import shutil
import subprocess

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend import core, identity, projects


@pytest.fixture
def studio(tmp_path, monkeypatch):
    monkeypatch.setenv("KLYPSE_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.delenv("SUPABASE_URL", raising=False)
    identity.init()
    core.init()
    projects.init()
    app = FastAPI()
    for router in (projects.router, identity.router):
        app.include_router(router, prefix="/api/v1")
    with TestClient(app, base_url="http://testserver/api/v1/") as client:
        def register(name):
            account = client.post("auth/register", json={"email": name + "@example.com", "display_name": name,
                                                          "password": "correct-test-password"}).json()
            return ({"Authorization": "Bearer " + account["access_token"]}, account["user"]["active_workspace_id"])
        owner, wid = register("owner")
        peer, _ = register("peer")
        yield client, owner, wid, peer


@pytest.fixture
def video(tmp_path):
    if not (shutil.which("ffmpeg") and shutil.which("ffprobe")):
        pytest.skip("Requires the FFmpeg media runtime")
    path = tmp_path / "actual.mp4"
    subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "color=blue:s=96x64:r=8",
                    "-f", "lavfi", "-i", "sine=frequency=440", "-t", "1", "-c:v", "libx264",
                    "-threads", "1", "-c:a", "aac", str(path)], check=True)
    return path.read_bytes()


def test_upload_waveform_clip_and_duplicate_lifecycle(studio, video):
    client, auth, wid, peer = studio
    project = client.post("projects", headers=auth, json={"workspace_id":wid, "source":"upload","title":"Film"}).json()
    pid = project["id"]
    upload = client.post("media/upload", headers=auth, data={"project_id":pid}, files={"file":("film.mp4",video)})
    assert upload.status_code == 200, upload.text
    meta = upload.json()
    assert meta["size_bytes"] == len(video)
    assert meta["width"] == 96
    mid = meta["id"]
    assert client.get(f"projects/{pid}",headers=peer).status_code == 404
    assert client.get(f"media/{mid}/waveform",headers=peer).status_code == 404
    levels = client.get(f"media/{mid}/waveform",headers=auth).json()["peaks"]
    assert max(levels) == 85
    # Signed URLs carry their absolute API prefix; TestClient prepends the configured base path.
    asset = meta["stream_url"].removeprefix("/api/v1/")
    response = client.get(asset,headers={"range":"bytes=0-3"})
    assert response.status_code == 206
    assert response.content == video[:4]
    assert client.get(asset + "0").status_code == 403
    assert client.get(meta["thumbnail_url"].removeprefix("/api/v1/")).headers["content-type"] == "image/jpeg"
    clip = client.post("clips", headers=auth, json={"project_id":pid,"title":"Selection","start":0,"end":0.5}).json()
    assert clip["projectId"] == pid
    assert client.patch(f"clips/{clip['id']}", headers=auth,json={"start":1}).status_code == 422
    assert client.patch(f"clips/{clip['id']}", headers=auth,json={"end":"bad"}).status_code == 422
    duplicate = client.post(f"projects/{pid}/duplicate",headers=auth).json()
    assert duplicate["mediaId"] == mid
    summary = client.get(f"storage/summary?workspace_id={wid}",headers=auth).json()
    assert summary["used_bytes"] > len(video)
    assert client.delete(f"projects/{pid}",headers=auth).status_code == 200
    assert client.get(asset).status_code == 200
    assert client.get(f"clips?workspace_id={wid}",headers=auth).json()["clips"] == []
    assert client.delete(f"projects/{duplicate['id']}",headers=auth).status_code == 200
    assert client.get(asset).status_code == 404
    assert client.get(f"storage/summary?workspace_id={wid}",headers=auth).json()["used_bytes"] == 0
    assert not list((core.data_dir() / "media").rglob("*.video"))


def test_invalid_upload_and_quota_leave_project_unmodified(studio, video, monkeypatch):
    client, auth, wid, _ = studio
    project = client.post("projects", headers=auth,json={"workspace_id":wid,"source":"upload","title":"Test"}).json()
    path = "media/upload"
    data = {"project_id":project["id"]}
    assert client.post(path,headers=auth,data=data,files={"file":("broken.mp4",b"broken")}).status_code == 422
    monkeypatch.setenv("KLYPSE_WORKSPACE_QUOTA_BYTES", "32")
    assert client.post(path,headers=auth,data=data,files={"file":("clip.mp4",video)}).status_code == 413
    assert "mediaId" not in core.get("project",project["id"])
    assert core.listing("media",wid) == []


def test_cleanup_after_deleting_own_workspace(studio, video):
    client, owner, _, _ = studio
    created = client.post("workspaces",headers=owner,json={"name":"Extra"}).json()
    wid = created["id"]
    project = projects.create_project_record(wid, "Scratch")
    meta = client.post("media/upload",headers=owner,data={"project_id":project["id"]},
                       files={"file":("one.mp4",video)}).json()
    file = projects.source_path(core.get("project", project["id"]))
    assert file.exists()
    assert client.delete(f"workspaces/{wid}",headers=owner).status_code == 200
    assert client.get(meta["stream_url"].removeprefix("/api/v1/")).status_code == 404
    count, reclaimed = projects.reap_files()
    assert count == 1 and reclaimed >= len(video)
    assert not file.exists()


def test_concurrent_media_commits_respect_final_quota(studio, video, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from fastapi import HTTPException

    _, _, wid, _ = studio
    project_ids = [projects.create_project_record(wid, title)["id"] for title in ("First","Second")]
    monkeypatch.setenv("KLYPSE_WORKSPACE_QUOTA_BYTES",str(len(video) + 4000))
    source = core.data_dir() / "original.mp4"
    source.write_bytes(video)

    def attach(pid):
        try:
            return projects.register_media(pid, source)["size_bytes"]
        except HTTPException as exc:
            return exc.status_code

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(attach,project_ids)) == sorted([413,len(video)])
    assert len(core.listing("media",wid)) == 1
    assert len(list((core.data_dir()/"media").rglob("*.video"))) == 1
