import time
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend import core, identity, social
from backend import social_providers as p


@pytest.fixture
def studio(tmp_path,monkeypatch):
    monkeypatch.setenv("KLYPSE_DATA_DIR",str(tmp_path))
    monkeypatch.setenv("KLYPSE_PUBLIC_API_URL","https://api.example.test")
    for names in p.PREFIX.values():
        for var in names:
            monkeypatch.setenv(var,"test-value")
    identity.init()
    core.init()
    social.init()
    app = FastAPI()
    for router in (identity.router,social.router):
        app.include_router(router,prefix="/api/v1")
    client = TestClient(app,base_url="https://api.example.test",follow_redirects=False)
    result = client.post("/api/v1/auth/register",json={"display_name":"Creator","email":"creator@example.test","password":"example-password"})
    assert result.status_code == 201, result.text
    auth = result.json()
    client.headers["Authorization"] = "Bearer "+auth["access_token"]
    wid = auth["user"]["active_workspace_id"]
    clip = core.put("clip",wid,{"title":"Original"})
    path = tmp_path / "final.mp4"
    path.write_bytes(b"test artifact")
    monkeypatch.setattr(social,"published_artifact", lambda clip_id,wid: path)
    monkeypatch.setattr(social,"artifact_url", lambda clip_id,wid: "https://api.example.test/scoped-media")
    return client,wid,clip["id"]


def connect(studio,key,monkeypatch):
    client,wid,_ = studio
    base = "/api/v1/integrations/" + key
    link = client.post(base+"/connect",params={"workspace_id":wid})
    assert link.status_code == 200,link.text
    start = client.get(link.json()["auth_url"])
    assert start.status_code == 303
    state = parse_qs(urlsplit(start.headers["location"]).query)["state"][0]
    monkeypatch.setattr(p,"exchange", lambda *args, **kwargs: {"access_token":"creator-token", "expires_at":time.time()+3600, "account_id":"123", "page_token":"page-token"})
    response = client.get(base+"/callback",params={"code":"code","state":state})
    assert response.status_code == 200, response.text
    assert client.get(base+"/callback",params={"code":"code","state":state}).status_code == 400
    assert "creator-token" not in social.account(wid,key)["secret"]


@pytest.mark.parametrize("key",["youtube","instagram","tiktok"])
def test_oauth_schedule_and_confirmed_delivery(studio,monkeypatch,key):
    client,wid,clip = studio
    connect(studio,key,monkeypatch)
    received=[]
    def route(req):
        received.append(req)
        path = req.url.path
        if path == "/upload/youtube/v3/videos":
            return httpx.Response(200,headers={"Location":"https://www.googleapis.com/upload/slot"})
        if path == "/upload/slot":
            assert req.content == b"test artifact"
            return httpx.Response(200,json={"id":"confirmed"})
        if path.endswith("/123/media"):
            return httpx.Response(200,json={"id":"container"})
        if path.endswith("/container"):
            return httpx.Response(200,json={"status_code":"FINISHED"})
        if path.endswith("/123/media_publish"):
            return httpx.Response(200,json={"id":"reel"})
        if path.endswith("/creator_info/query/"):
            return httpx.Response(200,json={"data":{"privacy_level_options":["SELF_ONLY"]},"error":{"code":"ok"}})
        if path.endswith("/video/init/"):
            return httpx.Response(200,json={"data":{"publish_id":"video","upload_url":"https://open-upload.tiktokapis.com/slot"}})
        if path == "/slot":
            assert req.content == b"test artifact"
            return httpx.Response(201)
        if path.endswith("/status/fetch/"):
            return httpx.Response(200,json={"data":{"status":"PUBLISH_COMPLETE"}})
        raise AssertionError(path)
    transport = httpx.Client(transport=httpx.MockTransport(route))
    monkeypatch.setattr(httpx,"request",transport.request)
    body = {"clip_id":clip,"platform":p.NAMES[key],"title":"Original","scheduled_at":(datetime.now(timezone.utc)+timedelta(hours=1)).isoformat(),
            "audience":{"youtube":"private","instagram":"","tiktok":"SELF_ONLY"}[key]}
    created = client.post("/api/v1/publishing/posts",json=body)
    assert created.status_code == 201, created.text
    assert social.process_one() is False
    trigger = "/api/v1/publishing/posts/" + created.json()["id"] + "/publish"
    assert client.post(trigger).status_code == 202
    assert social.process_one()
    if key != "youtube":
        assert client.post(trigger).status_code == 409
        with core.db() as c:
            c.execute("UPDATE social_posts SET due=0")
        assert social.process_one()
    rows = client.get("/api/v1/publishing/posts",params={"workspace_id":wid}).json()
    assert rows["posts"][0]["status"] == "published"
    assert rows["history"][0]["status"] == "published"
    assert client.post(trigger).status_code == 409
    assert received


def test_platform_status_does_not_claim_unconfirmed_upload(studio,monkeypatch):
    client,wid,clip = studio
    connect(studio,"youtube",monkeypatch)
    body = {"clip_id":clip,"platform":"YouTube","title":"Original","scheduled_at":(datetime.now(timezone.utc)+timedelta(minutes=1)).isoformat()}
    pid = client.post("/api/v1/publishing/posts",json=body).json()["id"]
    def interrupted(*args):
        raise p.ProviderError("Platform connection interrupted.")
    monkeypatch.setattr(p,"submit",interrupted)
    path = f"/api/v1/publishing/posts/{pid}/publish"
    assert client.post(path).status_code == 202
    social.process_one()
    row = client.get("/api/v1/publishing/posts",params={"workspace_id":wid}).json()["posts"][0]
    assert row["status"] == "failed" and not row["retryable"]
    assert client.post(path).status_code == 409


def test_explicit_rejection_can_be_retried(studio,monkeypatch):
    client,wid,clip = studio
    connect(studio,"youtube",monkeypatch)
    body = {"clip_id":clip,"platform":"YouTube","title":"Original","scheduled_at":(datetime.now(timezone.utc)+timedelta(minutes=1)).isoformat()}
    pid = client.post("/api/v1/publishing/posts",json=body).json()["id"]
    def rate_limited(*args):
        raise p.Rejected("Content rejected (quota).")
    monkeypatch.setattr(p,"submit",rate_limited)
    trigger = f"/api/v1/publishing/posts/{pid}/publish"
    client.post(trigger)
    social.process_one()
    result = client.get("/api/v1/publishing/posts",params={"workspace_id":wid}).json()["posts"][0]
    assert result["status"] == "failed" and result["retryable"]
    assert client.post(trigger).status_code == 202
    monkeypatch.setattr(p,"submit",lambda *args: ("confirmed","done"))
    assert social.process_one()
    assert social.post_totals(wid,"2000-01-01")["published"] == 1


def test_expired_token_refresh_not_exposed(studio,monkeypatch):
    _,wid,_ = studio
    connect(studio,"youtube",monkeypatch)
    stale = {"access_token":"old","refresh_token":"renew-me","expires_at":time.time()-5}
    import json
    with core.db() as c:
        c.execute("UPDATE social_accounts SET secret=? WHERE workspace_id=?", (core.seal(json.dumps(stale)),wid))
    def refresh(key, *,previous):
        assert key == "youtube" and previous["refresh_token"] == "renew-me"
        return {"access_token":"new","expires_at":time.time()+3600}
    monkeypatch.setattr(p,"exchange",refresh)
    assert social.valid_tokens(social.account(wid,"youtube"))["access_token"]=="new"
    assert json.loads(core.unseal(social.account(wid,"youtube")["secret"]))["access_token"]=="new"
