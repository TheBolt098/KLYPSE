"""Regression coverage against the assembled ASGI application, including startup."""
import asyncio
import time

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocket, WebSocketDisconnect

from backend import core
from backend.main import app, changes


@pytest.fixture
def api(tmp_path, monkeypatch):
    monkeypatch.setenv("KLYPSE_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("SUPABASE_URL", raising=False)
    with TestClient(app) as client:
        yield client


def account(api, name):
    res = api.post("/api/v1/auth/register", json={
        "email": name + "@example.test", "display_name": name, "password": "test-passphrase-1234"})
    assert res.status_code == 201, res.text
    return res.json()


def headers(account):
    return {"Authorization": "Bearer " + account["access_token"]}


def test_workspace_activity_and_independent_notification_receipts(api):
    owner = account(api, "owner")
    viewer = account(api, "viewer")
    wid = owner["user"]["active_workspace_id"]
    ow, vw = headers(owner), headers(viewer)
    scope = {"workspace_id": wid}

    assert api.get("/health").json() == {"status": "ok"}
    path = "/api/v1/analytics/overview"
    assert api.get(path, params=scope).status_code == 401
    assert api.get(path, headers=vw, params=scope).status_code == 404
    assert api.get(path, headers=ow, params={**scope, "range": "8d"}).status_code == 422

    invite = api.post(f"/api/v1/workspaces/{wid}/members", headers=ow,
                      json={"email": viewer["user"]["email"], "role": "viewer"})
    response = api.post("/api/v1/workspaces/invitations/accept", headers=vw,
                        json={"token": invite.json()["invitation_token"]})
    assert response.status_code == 200, response.text
    body = {**scope, "source": "sample", "title": "Field test"}
    assert api.post("/api/v1/projects", headers=vw, json=body).status_code == 403
    project = api.post("/api/v1/projects", headers=ow, json=body).json()
    clip = api.post("/api/v1/clips", headers=ow, json={
        "project_id": project["id"], "title": "Cut", "start": 0, "end": 1}).json()
    export = api.post("/api/v1/exports", headers=ow,
                      json={"clip_id": clip["id"], "resolution": "360p"})
    assert export.status_code == 201, export.text
    # Simulate job finalization directly; test_render covers the FFmpeg worker.
    job = core.get("export", export.json()["id"])
    core.put("export", wid, {**job, "status": "completed", "output_size_bytes": 1200})

    # Exercise the other workers' terminal-event triggers without external providers.
    stamp = time.time()
    with core.db() as conn:
        conn.execute("""INSERT INTO analysis_jobs(id,project_id,workspace_id,user_id,status,stage,
          progress,queued_at,started_at) VALUES(?,?,?,?,'processing','Testing',50,?,?)""",
          ("analysis", project["id"], wid, owner["user"]["id"], stamp, stamp))
        conn.execute("UPDATE analysis_jobs SET status='completed',completed_at=? WHERE id='analysis'", (stamp+1,))
        conn.execute("""INSERT INTO social_posts(id,workspace_id,clip_id,platform,title,description,audience,
           scheduled_at,due,status,binding,artifact,created_at)
           VALUES('scheduled-post',?,?,'youtube','Clip','Caption','private',?,?,'published','account','test.mp4',?)""",
           (wid,clip["id"],core.now(),stamp,core.now()))
        conn.execute("INSERT INTO social_events VALUES(?,?,?,NULL)",("scheduled-post",core.now(),"published"))

    stats = api.get(path, params=scope, headers=vw)
    assert stats.status_code == 200, stats.text
    data = stats.json()
    assert data["totals"] == dict(total_projects=1, videos_processed=1, total_clips=1,
                                  total_exports=1, successful_exports=1, failed_exports=0)
    assert data["storage"]["used_bytes"] == 1200
    assert data["publishing"]["published"] == 1
    assert data["pipeline"]["avg_processing_ms"] == 1000
    assert len(data["series"]) == 7
    assert data["series"][-1]["videos"] == data["series"][-1]["clips"] == 1

    notes = "/api/v1/notifications"
    assert {n["kind"] for n in api.get(notes, headers=vw).json()["notifications"]} == {"analysis", "export", "publishing"}
    assert api.post(notes + "/read", headers=vw).json()["marked_read"] == 3
    assert api.get(notes,headers=vw).json()["unread_count"] == 0
    assert api.get(notes,headers=ow).json()["unread_count"] == 3
    assert api.delete(f"/api/v1/workspaces/{wid}/members/{viewer['user']['id']}",headers=ow).status_code == 200
    assert api.get(notes,headers=vw).json()["notifications"] == []
    assert api.get(path,headers=vw,params=scope).status_code == 404


def test_websocket_has_origin_and_workspace_boundaries(api):
    owner = account(api,"owner")
    viewer = account(api,"viewer")
    wid = owner["user"]["active_workspace_id"]
    url = "/api/v1/ws?workspace_id=" + wid
    with pytest.raises(WebSocketDisconnect) as cross_origin:
        with api.websocket_connect(url, headers={"Origin":"https://unrelated.example.test"}):
            pass
    assert cross_origin.value.code == 1008
    with api.websocket_connect(url) as ws:
        ws.send_json({"access_token": viewer["access_token"]})
        with pytest.raises(WebSocketDisconnect) as cross_workspace:
            ws.receive_json()
        assert cross_workspace.value.code == 1008
    with api.websocket_connect(url) as ws:
        ws.send_json({"access_token":owner["access_token"]})
        assert ws.receive_json() == {"type":"workspace_changed","workspace_id":wid}
        assert ws.receive_json() == {"type":"heartbeat"}


def test_json_body_limit_precedes_validation(api):
    body = b'{"x":"' + b"a" * (2 * 1024**2) + b'"}'
    response = api.post("/api/v1/auth/login",content=body,headers={"Content-Type":"application/json"})
    assert response.status_code == 413
    response = api.post("/api/v1/auth/login",content=iter([body[:1000],body[1000:]]),
                        headers={"Content-Type":"application/json"})
    assert response.status_code == 413


def test_closed_socket_during_session_revocation(api):
    events = iter([
        {"type": "websocket.connect"},
        {"type": "websocket.receive", "text": '{"access_token":"expired"}'},
    ])
    sent = []

    async def receive():
        return next(events)

    async def send(message):
        sent.append(message)
        if message["type"] == "websocket.close":
            raise OSError("Peer already closed")

    ws = WebSocket({"type": "websocket", "headers": []}, receive, send)
    asyncio.run(changes(ws, "workspace"))
    assert sent[0]["type"] == "websocket.accept"
    assert sent[-1]["code"] == 1008


def test_unread_and_pipeline_counts_cover_unpaginated_records(api):
    owner = account(api, "owner")
    user = headers(owner)
    wid = owner["user"]["active_workspace_id"]
    project = api.post("/api/v1/projects", headers=user,
                       json={"title": "Older work", "workspace_id": wid, "source": "upload"}).json()
    stamp = core.now()
    with core.db() as conn:
        conn.execute("UPDATE documents SET created_at='2000-01-01T00:00:00+00:00' WHERE id=?", (project["id"],))
        conn.executemany("""INSERT INTO notices(workspace_id,kind,title,body,link,created_at)
                            VALUES(?, 'export','Render completed','Cut','/editor/',?)""",
                         [(wid, stamp)] * 105)
    notes = api.get("/api/v1/notifications", headers=user).json()
    assert len(notes["notifications"]) == 100
    assert notes["unread_count"] == 105
    assert api.post("/api/v1/notifications/read", headers=user).json()["marked_read"] == 105
    stats = api.get("/api/v1/analytics/overview", params={"workspace_id":wid}, headers=user).json()
    assert stats["totals"]["total_projects"] == 0
    assert stats["pipeline"]["draft_sources"] == 1


def test_readiness_requires_worker_on_same_volume(api):
    import os

    marker = core.data_dir() / "worker.heartbeat"
    assert api.get("/health").status_code == 200
    assert api.get("/ready").status_code == 503
    marker.touch()
    assert api.get("/ready").json() == {"status": "ready"}
    stale = time.time() - 60
    os.utime(marker, (stale, stale))
    assert api.get("/ready").status_code == 503
