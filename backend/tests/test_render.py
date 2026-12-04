import json
import shutil
import subprocess

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend import analysis, core, identity, projects, render


@pytest.fixture
def studio(tmp_path, monkeypatch):
    monkeypatch.setenv("KLYPSE_DATA_DIR", str(tmp_path))
    identity.init()
    core.init()
    projects.init()
    render.init()
    analysis.init()
    app = FastAPI()
    for module in (identity, projects, render):
        app.include_router(module.router, prefix="/api/v1")
    with TestClient(app, base_url="http://testserver/api/v1/") as client:
        credentials = {
            "email": "creator@example.com",
            "password": "Twelve45!characters",
            "display_name": "Creator",
        }
        session = client.post("auth/register", json=credentials).json()
        client.headers["Authorization"] = "Bearer " + session["access_token"]
        wid = session["user"]["active_workspace_id"]
        project = client.post(
            "projects",
            json={"workspace_id": wid, "title": "Sample", "source": "sample"},
        ).json()
        clip = client.post(
            "clips",
            json={
                "project_id": project["id"],
                "title": "Test clip",
                "start": 0,
                "end": 1,
                "transcript": "The quiet miles",
            },
        ).json()
        yield client, wid, clip


@pytest.mark.skipif(
    not shutil.which("ffmpeg") or not shutil.which("ffprobe"),
    reason="FFmpeg binaries required",
)
def test_render_real_video_and_signed_download(studio, tmp_path):
    client, wid, clip = studio
    clip_id = clip["id"]
    edit = {
        "title": "First cut",
        "hook": "The ridge",
        "start_time": 0,
        "end_time": 1,
        "caption_text": "Quoted {text} in a caption",
        "aspect_ratio": "9:16",
        "crop_mode": "blur",
        "muted": True,
    }
    first = client.put(f"editor/{clip_id}", json=edit).json()["version"]
    second = client.put(
        f"editor/{clip_id}", json={**edit, "title": "Later cut", "crop_mode": "fit"}
    ).json()["version"]
    assert second["version_number"] == 2
    assert (
        client.post(f"editor/{clip_id}/versions/{first['id']}/restore").status_code
        == 200
    )
    assert client.get(f"editor/{clip_id}").json()["clip"]["title"] == "First cut"
    result = client.post(
        "exports", json={"clip_id": clip_id, "resolution": "360p", "quality": "low"}
    )
    assert result.status_code == 201, result.text
    job_id = result.json()["id"]
    assert client.post(f"exports/{job_id}/cancel").json()["status"] == "cancelled"
    assert render.process_one() is False
    assert client.post(f"exports/{job_id}/retry").json()["status"] == "queued"
    assert render.process_one() is True
    job = client.get(f"exports/{job_id}").json()
    assert job["status"] == "completed", job
    assert job["progress"] == 100
    url = job["download_url"].replace("/api/v1/", "")
    assert client.get(url.split("?")[0] + "?ticket=invalid").status_code == 403
    client.headers.pop("authorization")
    result = client.get(url)
    assert result.status_code == 200
    target = tmp_path / "downloaded.mp4"
    target.write_bytes(result.content)
    tracks = json.loads(
        subprocess.check_output(
            ["ffprobe", "-v", "error", "-show_streams", "-of", "json", str(target)]
        )
    )["streams"]
    assert [(s["codec_name"], s["width"], s["height"]) for s in tracks] == [
        ("h264", 360, 640)
    ]
    assert 0.9 <= float(tracks[0]["duration"]) <= 1.1
    assert (
        render.published_artifact(clip_id, wid).stat().st_size == target.stat().st_size
    )


def test_export_access_and_failure_recovery(studio):
    client, wid, clip = studio
    job = client.post(
        "exports", json={"clip_id": clip["id"], "resolution": "360p"}
    ).json()
    tmp_token = client.headers["Authorization"]
    other = client.post(
        "auth/register",
        json={
            "email": "other@example.com",
            "password": "Another-12456!",
            "display_name": "Other",
        },
    ).json()
    client.headers["Authorization"] = "Bearer " + other["access_token"]
    for url in (
        f"editor/{clip['id']}",
        f"exports/{job['id']}",
        f"exports?workspace_id={wid}",
    ):
        assert client.get(url).status_code in (403, 404)
    assert client.post("exports", json={"clip_id": clip["id"]}).status_code in (
        403,
        404,
    )
    client.headers["Authorization"] = tmp_token
    project = core.get("project", clip["projectId"])
    core.put("project", wid, {**project, "source": "upload"})
    assert render.process_one()
    assert client.get(f"exports/{job['id']}").json()["status"] == "failed"
    core.put("project", wid, project)
    assert client.post(f"exports/{job['id']}/retry").status_code == 200
    assert render.process_one()
    assert client.get(f"exports/{job['id']}").json()["status"] == "completed"
    path = render.published_artifact(clip["id"], wid)
    streams = json.loads(
        subprocess.check_output(
            [
                "ffprobe",
                "-v",
                "error",
                "-show_entries",
                "stream=codec_name",
                "-of",
                "json",
                str(path),
            ]
        )
    )["streams"]
    assert [s["codec_name"] for s in streams] == ["h264", "aac"]
