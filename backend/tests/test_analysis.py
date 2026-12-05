import json
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend import ai_providers as ai
from backend import analysis, core, identity, projects


@pytest.fixture
def studio(tmp_path, monkeypatch):
    monkeypatch.setenv("KLYPSE_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("SUPABASE_URL", raising=False)
    monkeypatch.delenv("KLYPSE_WHISPER_MODEL", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    identity.init()
    core.init()
    projects.init()
    analysis.init()
    app = FastAPI()
    for router in (identity.router, analysis.router, projects.router):
        app.include_router(router)
    with TestClient(app) as client:
        r = client.post("/auth/register", json={"email":"film@example.com", "password":"test-password-123",
                                                "display_name":"Film"}).json()
        client.headers["authorization"] = "Bearer " + r["access_token"]
        yield client, r["user"]["active_workspace_id"], r["user"]["id"]


def video(tmp_path, include_audio):
    file = tmp_path / "sample.mp4"
    cmd = ["ffmpeg","-v","error","-f","lavfi","-i","testsrc2=s=128x96:r=12:d=2"]
    if include_audio:
        cmd += ["-f","lavfi","-i","sine=frequency=300:duration=2", "-c:a", "aac"]
    subprocess.run([*cmd, "-c:v","libx264","-threads","1",str(file)],check=True)
    return file


def attach(tmp_path, wid, audio=False):
    project = projects.create_project_record(wid, "Test film")
    projects.register_media(project["id"], video(tmp_path, audio))
    return project["id"]


def test_visual_analysis_queue_and_tracking(studio, tmp_path, monkeypatch):
    client, wid, _ = studio
    pid = attach(tmp_path, wid)
    endpoint = "/projects/" + pid + "/analyze"
    first = client.post(endpoint)
    assert first.status_code == 202, first.text
    assert client.post(endpoint).json()["job_id"] == first.json()["job_id"]
    probes = []
    probe = analysis.media_info

    def count_probe(path):
        probes.append(path)
        return probe(path)

    monkeypatch.setattr(analysis, "media_info", count_probe)
    assert analysis.process_one() and not analysis.process_one()
    assert len(probes) == 1
    status = client.get(f"/projects/{pid}/status").json()
    assert status["project_status"] == "ready", status
    assert status["job"]["progress"] == 100
    assert client.get(f"/transcription/{pid}").json()["segments"] == []
    [clip] = core.listing("clip", wid)
    tracking = client.post(f"/reframing/{clip['id']}/analyze", json={"aspect_ratio":"9:16"})
    assert tracking.status_code == 200, tracking.text
    assert len(analysis.crop_points(clip)) > 1


def test_parallel_live_and_project_transcriptions_share_model(studio, tmp_path, monkeypatch):
    _, wid, user = studio
    media = video(tmp_path, include_audio=True)
    loads = []
    start = threading.Barrier(2)

    class Model:
        def __init__(self, directory, **kwargs):
            loads.append(directory)
            time.sleep(0.05)

        def transcribe(self, samples, **kwargs):
            return [SimpleNamespace(start=0, end=.5, text="hello")], None

    monkeypatch.setitem(sys.modules, "faster_whisper", SimpleNamespace(WhisperModel=Model))
    monkeypatch.setenv("KLYPSE_WHISPER_MODEL", str(tmp_path))

    def recognize(offset):
        start.wait(timeout=5)
        return analysis.transcribe_file(media, wid, user, offset, source_info=(2, True))

    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            first, second = pool.map(recognize, (0, 10))
        assert loads == [str(tmp_path)]
        assert first[0]["start_time"] == 0 and second[0]["start_time"] == 10
        replacement = tmp_path / "replacement"
        replacement.mkdir()
        monkeypatch.setenv("KLYPSE_WHISPER_MODEL", str(replacement))
        assert analysis.transcribe_file(media, wid, user)[0]["text"] == "hello"
        assert loads == [str(tmp_path), str(replacement)]
    finally:
        analysis._load_local_model.cache_clear()


def test_status_is_consistent_when_analysis_finishes_during_poll(studio, tmp_path, monkeypatch):
    client, wid, _ = studio
    pid = attach(tmp_path, wid)
    status_url = f"/projects/{pid}/status"
    assert client.post(f"/projects/{pid}/analyze").status_code == 202
    owned = analysis.owned

    def finish_after_project_read(kind, identifier, user, write=False):
        project = owned(kind, identifier, user, write)
        if not write:
            with ThreadPoolExecutor(max_workers=1) as worker:
                assert worker.submit(analysis.process_one).result(timeout=20)
        return project

    with monkeypatch.context() as patch:
        patch.setattr(analysis, "owned", finish_after_project_read)
        during = client.get(status_url).raise_for_status().json()
    assert (during["project_status"], during["job"]["status"]) == ("analyzing", "queued")
    after = client.get(status_url).raise_for_status().json()
    assert (after["project_status"], after["job"]["status"]) == ("ready", "completed")


def test_speech_ranking_captions_and_secure_preferences(studio, tmp_path, monkeypatch):
    client, wid, user = studio
    pid = attach(tmp_path, wid, audio=True)
    body = {"provider":"OpenAI","model":"GPT-4.1 mini","base_url":"","api_key":"unit-secret"}
    assert client.put("/ai/settings",json=body).is_success
    assert "unit-secret" not in ai.saved(user)["secret"]
    assert ai.connection(user).key == "unit-secret"
    assert client.post("/ai/providers/test",json={**body,"base_url":"https://other.example"}).status_code == 422
    calls = []
    def request(config, method, path, **kwargs):
        calls.append(path)
        if path == "/audio/transcriptions":
            assert kwargs["files"]["file"][1].read(4) == b"RIFF"
            return {"segments":[{"text":"Spoken words.", "start":0.2, "end":1.1}]}
        if path == "/models":
            return {"data":[{"id":"gpt-4.1-mini"}]}
        result = [{"index":0, "score":93, "title":"The opening", "hook":"Listen closely."}]
        return {"choices":[{"message":{"content":json.dumps(result)}}],"usage":{"total_tokens":54}}
    monkeypatch.setattr(ai, "request",request)
    assert client.post("/ai/providers/test",json=body).json()["available"]
    assert client.post(f"/projects/{pid}/analyze").status_code == 202
    assert analysis.process_one()
    assert client.get(f"/projects/{pid}/status").json()["project_status"] == "ready"
    [clip] = core.listing("clip",wid)
    assert (clip["score"],clip["title"]) == (93,"The opening")
    target = f"/captions/{clip['id']}"
    assert client.get(target).json()["segments"][0]["start_time"] == .2
    assert client.put(target,json={"text":"Spoken words."}).json()["segments"][0]["end_time"] == 1.1
    edited = client.put(target,json={"text":"Updated."}).json()["segments"]
    assert edited[0]["start_time"] == 0 and edited[0]["text"] == "Updated."
    with core.db() as conn:
        assert conn.execute("SELECT SUM(billed_tokens) FROM ai_usage").fetchone()[0] == 54
    monkeypatch.setenv("KLYPSE_AI_REQUESTS_PER_HOUR","3")
    assert client.post("/ai/providers/test", json=body).status_code == 429
    assert calls == ["/models","/audio/transcriptions","/chat/completions"]


def test_failure_is_recorded_without_credentials(studio,tmp_path):
    client, wid, _ = studio
    pid = attach(tmp_path,wid,True)
    assert client.post(f"/projects/{pid}/analyze").status_code == 202
    assert analysis.process_one()
    state = client.get(f"/projects/{pid}/status").json()
    assert state["project_status"] == "failed" and "key" in state["error_message"]
    assert core.listing("clip",wid) == []
