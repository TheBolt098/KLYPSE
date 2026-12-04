import json
import time
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend import core, identity, live, projects


def test_authorized_import_and_rolling_capture(tmp_path, monkeypatch):
    monkeypatch.setenv("KLYPSE_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("SUPABASE_URL", raising=False)
    identity.init()
    core.init()
    projects.init()
    live.init()
    app = FastAPI()
    for module in [identity, live, projects]:
        app.include_router(module.router)
    client = TestClient(app)
    owner = client.post("/auth/register", json={"email": "film@example.com", "password": "pass-record-123",
                                                "display_name": "Film"}).json()
    wid = owner["user"]["active_workspace_id"]
    client.headers["Authorization"] = "Bearer " + owner["access_token"]
    link = "https://www.twitch.tv/fieldrecording"
    video = str(Path(__file__).resolve().parents[2] / "public/media/sample.mp4")
    path = tmp_path / "sources.json"
    path.write_text(json.dumps({link: {"workspace_id": wid, "stream_file": video, "media_file": video}}))
    monkeypatch.setenv("KLYPSE_SOURCE_CATALOG", str(path))
    assert client.post("/imports/validate", json={"url": link, "workspace_id": wid}).json()["is_accessible"]
    project = client.post("/projects", json={"title": "Imported", "source": "url", "source_url": link, "workspace_id": wid}).json()
    imported = client.post("/imports/" + project["id"] + "/materialize")
    assert imported.status_code == 200, imported.text
    session_input = {"workspace_id": wid, "stream_url": link, "buffer_seconds": 10, "show_transcript": False}
    assert client.post("/live/sessions", json={**session_input, "stream_url": "http://localhost/internal"}).status_code == 409
    sid = client.post("/live/sessions", json=session_input).json()["id"]
    url = "/live/sessions/" + sid
    try:
        live.process_one()
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            state = client.get(url).json()
            if state["buffer_filled_seconds"] >= 2 or state["status"] == "failed":
                break
            time.sleep(.25)
        assert state["status"] == "active", state
        result = client.post(url + "/capture", json={"duration_seconds": 1.5, "title": "Field moment"})
        assert result.status_code == 200, result.text
        assert 1 <= result.json()["duration"] <= 2
        clip = core.get("clip", result.json()["clip_id"])
        assert core.get("project", clip["projectId"])["mediaId"]
        assert client.post(url + "/stop").is_success
    finally:
        live.shutdown()


def test_catalog_isolation_and_hls_origin(monkeypatch, tmp_path):
    from contextlib import contextmanager
    from io import BytesIO
    from threading import Event

    import pytest
    from backend import sources

    path = tmp_path / "sources.json"
    link = "https://kick.com/camera"
    path.write_text(json.dumps({link: {"workspace_id": "team-a", "media_file": "/owned/camera.mp4"}}))
    monkeypatch.setenv("KLYPSE_SOURCE_CATALOG", str(path))
    assert sources.source_for(link, "team-b") == {}
    assert sources.source_for(link + "?other", "team-a") == {}
    requests = []

    @contextmanager
    def playlist(url):
        requests.append(url)
        yield BytesIO(b"#EXTM3U\n#EXTINF:2,\nhttps://different.example/segment.ts\n#EXT-X-ENDLIST")

    monkeypatch.setattr(sources, "open_https", playlist)
    with pytest.raises(ValueError, match="same-origin"):
        sources.stream_bytes("https://approved.example/live.m3u8", BytesIO(), Event())
    assert requests == ["https://approved.example/live.m3u8"]
