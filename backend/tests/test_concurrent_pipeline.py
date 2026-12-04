"""Black-box load smoke for a real API/worker pair sharing an isolated SQLite volume."""

import hashlib
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack

import httpx
import pytest

ROOT = Path(__file__).resolve().parents[2]
USERS = 4


def spawn(stack, command, env, logfile, **kwargs):
    log = stack.enter_context(logfile.open("wb"))
    proc = subprocess.Popen(
        command, cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT, **kwargs
    )

    def stop():
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)

    stack.callback(stop)
    return proc


def wait_for_endpoint(url, process, log):
    deadline = time.monotonic() + 30
    with httpx.Client(trust_env=False) as client:
        while time.monotonic() < deadline:
            if process.poll() is not None:
                pytest.fail(log.read_text()[-4000:])
            try:
                if client.get(url, timeout=1).status_code == 200:
                    return
            except httpx.TransportError:
                pass
            time.sleep(0.1)
    pytest.fail(f"Timed out waiting for {url}")


def request(client, method, path, **kwargs):
    response = client.request(method, path, **kwargs)
    assert response.is_success, (path, response.status_code, response.text[:800])
    return response.json()


def complete(client, path, *, project=False):
    deadline = time.monotonic() + 120
    result = {}
    while time.monotonic() < deadline:
        result = request(client, "GET", path)
        job = result["job"] if project else result
        assert job["status"] != "failed", job.get("error_message")
        if job["status"] == "completed":
            assert job["progress"] == 100
            return result
        time.sleep(0.2)
    pytest.fail(f"Job did not complete: {path}: {result.get('status')}")


def workflow(index, api, source, barrier, tmp_path):
    with httpx.Client(base_url=api, trust_env=False, timeout=30) as client:
        session = request(
            client,
            "POST",
            "/auth/register",
            json={
                "email": f"creator-{index}@example.test",
                "password": "pipeline-test-123",
                "display_name": f"Creator {index}",
            },
        )
        token = session["access_token"]
        client.headers["Authorization"] = "Bearer " + token
        wid = session["user"]["active_workspace_id"]
        project = request(
            client,
            "POST",
            "/projects",
            json={"workspace_id": wid, "title": f"Film {index}", "source": "upload"},
        )
        pid = project["id"]
        barrier.wait(timeout=30)
        start = time.monotonic()
        with source.open("rb") as file:
            request(
                client,
                "POST",
                "/media/upload",
                data={"project_id": pid},
                files={"file": ("footage.mp4", file, "video/mp4")},
            )
        uploaded = time.monotonic()
        request(client, "POST", f"/projects/{pid}/analyze")
        status = complete(client, f"/projects/{pid}/status", project=True)
        assert status["project_status"] == "ready"
        clips = request(
            client, "GET", "/clips", params={"workspace_id": wid, "project_id": pid}
        )["clips"]
        assert len(clips) == 1
        analyzed = time.monotonic()
        job = request(
            client,
            "POST",
            "/exports",
            json={"clip_id": clips[0]["id"], "resolution": "360p", "quality": "low"},
        )
        export = complete(client, f"/exports/{job['id']}")
        with httpx.Client(trust_env=False) as guest:
            asset = guest.get(
                str(client.base_url).split("/api/v1")[0] + export["download_url"]
            )
        assert (
            asset.status_code == 200
            and len(asset.content) == export["output_size_bytes"]
        )
        output = tmp_path / f"cut-{index}.mp4"
        output.write_bytes(asset.content)
        streams = json.loads(
            subprocess.check_output(
                ["ffprobe", "-v", "error", "-show_streams", "-of", "json", str(output)],
                timeout=10,
            )
        )["streams"]
        assert streams[0]["codec_name"] == "h264"
        assert (streams[0]["width"], streams[0]["height"]) == (360, 640)
        assert 1.9 <= float(streams[0]["duration"]) <= 2.1
        stored = request(
            client, "GET", "/storage/summary", params={"workspace_id": wid}
        )
        assert stored["used_bytes"] >= output.stat().st_size + source.stat().st_size
        return dict(
            token=token,
            wid=wid,
            pid=pid,
            export_id=job["id"],
            start=start,
            uploaded=uploaded,
            analyzed=analyzed,
            finished=time.monotonic(),
            rendered_bytes=output.stat().st_size,
            digest=hashlib.sha256(asset.content).digest(),
        )


@pytest.mark.skipif(
    not shutil.which("ffmpeg") or not shutil.which("ffprobe"),
    reason="Requires FFmpeg and FFprobe",
)
def test_concurrent_uploaded_projects_complete_with_real_worker(tmp_path):
    footage = []
    for index in range(USERS):
        source = tmp_path / f"fixture-{index}.mp4"
        subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-f",
                "lavfi",
                "-i",
                "testsrc2=s=320x180:r=24:d=2",
                "-vf",
                f"hue=h={index * 45}",
                "-c:v",
                "libx264",
                "-threads",
                "1",
                str(source),
            ],
            check=True,
            timeout=15,
        )
        footage.append(source)
    # Use local auth and visual analysis. Never inherit provider credentials or remote integrations.
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith(("SUPABASE_", "KLYPSE_", "OPENAI_"))
    }
    env["KLYPSE_DATA_DIR"] = str(tmp_path / "state")
    with ExitStack() as stack:
        sock = stack.enter_context(socket.socket())
        sock.bind(("127.0.0.1", 0))
        sock.listen()
        base = f"http://127.0.0.1:{sock.getsockname()[1]}"
        api_log = tmp_path / "api.log"
        api = spawn(
            stack,
            [
                sys.executable,
                "-m",
                "uvicorn",
                "backend.main:app",
                "--fd",
                str(sock.fileno()),
                "--no-access-log",
            ],
            env,
            api_log,
            pass_fds=(sock.fileno(),),
        )
        wait_for_endpoint(base + "/health", api, api_log)
        worker_log = tmp_path / "worker.log"
        worker = spawn(
            stack,
            [sys.executable, "-m", "backend.worker"],
            env,
            worker_log,
        )
        wait_for_endpoint(base + "/ready", worker, worker_log)
        barrier = threading.Barrier(USERS)
        with ThreadPoolExecutor(max_workers=USERS) as pool:
            tasks = [
                pool.submit(
                    workflow, i, base + "/api/v1", footage[i], barrier, tmp_path
                )
                for i in range(USERS)
            ]
            results = [task.result() for task in tasks]
        assert api.poll() is None and worker.poll() is None
        with httpx.Client(base_url=base + "/api/v1", trust_env=False) as client:
            for current, other in zip(results, results[1:] + results[:1]):
                client.headers["Authorization"] = "Bearer " + current["token"]
                for path in (
                    f"/projects/{other['pid']}",
                    f"/exports/{other['export_id']}",
                    f"/clips?workspace_id={other['wid']}",
                ):
                    assert client.get(path).status_code in (403, 404)
        assert len({r["digest"] for r in results}) == USERS
        latest_upload_start = max(r["start"] for r in results)
        earliest_upload_finish = min(r["uploaded"] for r in results)
        assert (
            latest_upload_start < earliest_upload_finish
        ), "Expected overlapping HTTP uploads"
        first = min(r["start"] for r in results)
        last = max(r["finished"] for r in results)
        print(
            f"{USERS} independent uploads, analysis jobs and MP4 renders completed in {last-first:.2f}s"
        )
        for i, r in enumerate(results):
            print(
                f"User {i+1}: upload {r['uploaded']-r['start']:.2f}s, "
                f"analysis {r['analyzed']-r['uploaded']:.2f}s, "
                f"render/download/probe {r['finished']-r['analyzed']:.2f}s, {r['rendered_bytes']} bytes"
            )
