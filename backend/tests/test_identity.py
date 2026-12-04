import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from backend import core, identity


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("KLYPSE_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("SUPABASE_URL", raising=False)
    identity.init()
    core.init()
    app = FastAPI()
    app.include_router(identity.router)
    with TestClient(app) as test_client:
        yield test_client


def register(client, name):
    result = client.post(
        "/auth/register",
        json={
            "email": name + "@example.com",
            "display_name": name,
            "password": "test-password-123",
        },
    )
    assert result.status_code == 201, result.text
    return result.json()


def headers(bundle):
    return {"Authorization": "Bearer " + bundle["access_token"]}


def test_sessions_rotate_and_logout_revokes(client):
    account = register(client, "owner")
    assert (
        client.get("/auth/me", headers=headers(account)).json()["id"]
        == account["user"]["id"]
    )
    response = client.post(
        "/auth/refresh", json={"refresh_token": account["refresh_token"]}
    )
    assert response.status_code == 200
    assert client.get("/auth/me", headers=headers(account)).status_code == 401
    assert (
        client.post(
            "/auth/refresh", json={"refresh_token": account["refresh_token"]}
        ).status_code
        == 401
    )
    rotated = response.json()
    assert client.post("/auth/logout", headers=headers(rotated)).status_code == 200
    assert (
        client.post(
            "/auth/refresh", json={"refresh_token": rotated["refresh_token"]}
        ).status_code
        == 401
    )


def test_recovery_requires_delivered_code(client, monkeypatch):
    account = register(client, "owner")
    address = {"email": "owner@example.com"}
    monkeypatch.delenv("SMTP_HOST", raising=False)
    assert client.post("/auth/forgot-password", json=address).status_code == 503
    monkeypatch.setenv("SMTP_HOST", "smtp.example.com")
    monkeypatch.setenv("SMTP_FROM", "studio@example.com")
    mail = {}
    monkeypatch.setattr(
        identity, "_send_recovery", lambda email, token: mail.update({email: token})
    )
    response = client.post("/auth/forgot-password", json=address)
    assert response.status_code == 200
    code = mail["owner@example.com"]
    assert code not in response.text
    new_password = "long-new-password"
    body = {"token": code, "new_password": new_password}
    assert client.post("/auth/reset-password", json=body).status_code == 200
    assert client.post("/auth/reset-password", json=body).status_code == 400
    assert client.get("/auth/me", headers=headers(account)).status_code == 401
    assert (
        client.post(
            "/auth/login", json={**address, "password": new_password}
        ).status_code
        == 200
    )


def test_workspace_invitation_role_and_persistence(client):
    owner, peer, stranger = [
        register(client, name) for name in ("owner", "peer", "stranger")
    ]
    wid = owner["user"]["active_workspace_id"]
    target = f"/workspaces/{wid}/members"
    assert client.get(target, headers=headers(peer)).status_code == 404
    invitation = client.post(
        target,
        headers=headers(owner),
        json={"email": "peer@example.com", "role": "viewer"},
    ).json()
    body = {"token": invitation["invitation_token"]}
    assert (
        client.post(
            "/workspaces/invitations/accept", headers=headers(stranger), json=body
        ).status_code
        == 400
    )
    assert (
        client.post(
            "/workspaces/invitations/accept", headers=headers(peer), json=body
        ).status_code
        == 200
    )
    assert (
        client.post(
            "/workspaces/invitations/accept", headers=headers(peer), json=body
        ).status_code
        == 400
    )
    assert len(client.get(target, headers=headers(peer)).json()["members"]) == 2
    assert (
        client.patch(
            f"/workspaces/{wid}", headers=headers(peer), json={"name": "Unauthorized"}
        ).status_code
        == 403
    )
    with pytest.raises(HTTPException) as forbidden:
        identity.require_access(peer["user"]["id"], wid, write=True)
    assert forbidden.value.status_code == 403
    assert (
        client.patch(
            "/users/me", headers=headers(peer), json={"active_workspace_id": wid}
        ).status_code
        == 200
    )
    assert (
        client.put(
            "/users/me/preferences", headers=headers(peer), json={"theme": "light"}
        ).status_code
        == 200
    )
    assert (
        client.put(
            "/users/me/preferences",
            headers=headers(peer),
            json={"notifyProjects": False},
        ).status_code
        == 200
    )
    bundle = client.get("/auth/me", headers=headers(peer)).json()
    assert bundle["preferences"] == {"theme": "light", "notifyProjects": False}
    assert bundle["active_workspace_id"] == wid
    assert (
        client.delete(
            f"{target}/{peer['user']['id']}", headers=headers(owner)
        ).status_code
        == 200
    )
    assert client.get(target, headers=headers(peer)).status_code == 404
    assert (
        client.get("/auth/me", headers=headers(peer)).json()["active_workspace_id"]
        == peer["user"]["active_workspace_id"]
    )


def test_account_deletion_cascades_owned_data_only(client):
    first, second = register(client, "first"), register(client, "second")
    first_doc = core.put(
        "project", first["user"]["active_workspace_id"], {"title": "First"}
    )
    second_doc = core.put(
        "project", second["user"]["active_workspace_id"], {"title": "Second"}
    )
    assert client.delete("/users/me", headers=headers(first)).status_code == 200
    assert client.get("/auth/me", headers=headers(first)).status_code == 401
    with pytest.raises(HTTPException):
        core.get("project", first_doc["id"])
    assert core.get("project", second_doc["id"])["title"] == "Second"


def test_supabase_uses_verified_external_identity(client, monkeypatch):
    from uuid import uuid4
    import httpx

    external_id = str(uuid4())
    calls = []

    def lookup(url, headers, timeout):
        calls.append((url, headers))
        request = httpx.Request("GET", url)
        if headers["Authorization"] != "Bearer verified-access":
            return httpx.Response(401, request=request)
        return httpx.Response(
            200,
            json={
                "id": external_id,
                "email": "external@example.com",
                "user_metadata": {"display_name": "External"},
            },
            request=request,
        )

    monkeypatch.setenv("SUPABASE_URL", "https://example.supabase.co")
    monkeypatch.setenv("SUPABASE_PUBLISHABLE_KEY", "test-publishable-key")
    monkeypatch.setattr(identity.httpx, "get", lookup)
    assert (
        client.get("/auth/me", headers={"Authorization": "Bearer invalid"}).status_code
        == 401
    )
    valid = {"Authorization": "Bearer verified-access"}
    bundle = client.get("/auth/me", headers=valid).json()
    assert calls[-1] == (
        "https://example.supabase.co/auth/v1/user",
        {"Authorization": "Bearer verified-access", "apikey": "test-publishable-key"},
    )
    assert bundle["id"] == external_id and bundle["display_name"] == "External"
    assert len(client.get("/auth/me", headers=valid).json()["workspaces"]) == 1
    assert (
        client.patch(
            "/users/me", headers=valid, json={"email": "other@example.com"}
        ).status_code
        == 409
    )
