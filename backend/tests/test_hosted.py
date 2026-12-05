"""Exercise the single-container entry point with a real API, worker and data directory."""
import fcntl
import os
import socket
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path

import httpx
import pytest

SITE_ORIGIN = "https://spliceform-studio.kirti-hooda547214.chatgpt.site"


@pytest.fixture
def host(tmp_path):
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    env = {k: v for k, v in os.environ.items() if not k.startswith(("SUPABASE_", "KLYPSE_", "OPENAI_"))}
    env.update(PORT=str(port), KLYPSE_DATA_DIR=str(tmp_path), KLYPSE_WEB_ORIGINS=SITE_ORIGIN)
    return {
        "args": [sys.executable, "-m", "backend.hosted"],
        "cwd": Path(__file__).resolve().parents[2],
        "env": env,
    }, f"http://127.0.0.1:{port}"


@contextmanager
def running_host(host):
    args, origin = host
    with subprocess.Popen(**args) as process, httpx.Client(base_url=origin, timeout=5, trust_env=False) as client:
        try:
            deadline = time.monotonic() + 30
            while time.monotonic() < deadline:
                assert process.poll() is None
                try:
                    response = client.get("/ready")
                    if response.is_success:
                        assert response.json() == {"status": "ready"}
                        break
                except httpx.ConnectError:
                    pass
                time.sleep(0.1)
            else:
                pytest.fail("Hosted API and worker did not become ready")
            yield client
        finally:
            process.terminate()
            assert process.wait(timeout=35) == 0
        with pytest.raises(httpx.TransportError):
            client.get("/health")


def test_hosted_site_origin_and_persistent_projects(host, tmp_path):
    credentials = {"email": "creator@example.test", "password": "testing-persistence-1234"}
    with running_host(host) as client:
        preflight = client.options("/api/v1/projects", headers={
            "Origin": SITE_ORIGIN, "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "authorization,content-type",
        })
        assert preflight.is_success and preflight.headers["access-control-allow-origin"] == SITE_ORIGIN
        session = client.post("/api/v1/auth/register", json={**credentials, "display_name": "Creator"}).raise_for_status().json()
        auth = {"Authorization": "Bearer " + session["access_token"], "Origin": SITE_ORIGIN}
        reply = client.post("/api/v1/projects", headers=auth, json={
            "workspace_id": session["user"]["active_workspace_id"], "title": "Persistent cut", "source": "sample",
        }).raise_for_status()
        assert reply.headers["access-control-allow-origin"] == SITE_ORIGIN
        project_id = reply.json()["id"]
    assert not (tmp_path / "worker.heartbeat").exists()
    with running_host(host) as client:
        session = client.post("/api/v1/auth/login", json=credentials).raise_for_status().json()
        project = client.get(f"/api/v1/projects/{project_id}", headers={
            "Origin": SITE_ORIGIN, "Authorization": "Bearer " + session["access_token"],
        }).raise_for_status()
        assert project.json()["title"] == "Persistent cut"


def test_hosted_stops_api_if_worker_cannot_start(host, tmp_path):
    args, origin = host
    with (tmp_path / "worker.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        result = subprocess.run(**args, timeout=30)
    assert result.returncode == 1
    with httpx.Client(timeout=1, trust_env=False) as client, pytest.raises(httpx.ConnectError):
        client.get(origin + "/health")
