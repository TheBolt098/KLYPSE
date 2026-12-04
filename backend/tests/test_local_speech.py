"""Run with KLYPSE_TEST_WHISPER_MODEL=/path/to/installed/tiny.en and faster-whisper.

Needs FFmpeg with Flite for speech synthesis. Starts an isolated local HTTP API
and worker. Uses CPU inference, local files, and the offline model cache.
"""
import importlib.util
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
from contextlib import contextmanager

import httpx
import pytest


def eventually(read, ready, seconds=120):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        try:
            value = read()
        except httpx.ConnectError:
            time.sleep(.2)
            continue
        if ready(value):
            return value
        time.sleep(.25)
    pytest.fail("Timed out waiting for the local worker")


@contextmanager
def process(args, env, folder):
    proc = subprocess.Popen([sys.executable, "-m", *args], env=env, cwd=folder)
    try:
        yield
    finally:
        proc.terminate()
        try:
            proc.wait(12)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()


@pytest.mark.skipif(not os.getenv("KLYPSE_TEST_WHISPER_MODEL"), reason="Requires an installed local Whisper model")
def test_local_speech_to_captioned_export(tmp_path):
    model = Path(os.environ["KLYPSE_TEST_WHISPER_MODEL"]).resolve(strict=True)
    assert importlib.util.find_spec("faster_whisper") is not None, "Install faster-whisper for the speech test"
    source = tmp_path / "speech.mp4"
    sentence = "We are making a short video about the mountains. The morning light is beautiful."
    subprocess.run([
        "ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=black:s=320x180:r=15",
        "-f", "lavfi", "-i", f"flite=text='{sentence}':voice=slt",
        "-shortest", "-threads", "1", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(source)
    ], check=True, timeout=30)
    # Start with a clean deployment configuration. No hosted API keys are inherited.
    env = {"PATH": os.environ["PATH"], "KLYPSE_DATA_DIR": str(tmp_path / "api"),
           "KLYPSE_WHISPER_MODEL": str(model), "KLYPSE_SOURCE_CATALOG": str(tmp_path / "catalog.json"),
           "HF_HUB_OFFLINE": "1", "OMP_NUM_THREADS": "2", "OPENBLAS_NUM_THREADS": "1"}
    repo = Path(__file__).resolve().parents[2]
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    origin = f"http://127.0.0.1:{port}"
    with process(["uvicorn", "backend.main:app", "--port", str(port), "--host", "127.0.0.1", "--no-access-log"], env, repo):
        with httpx.Client(base_url=origin, timeout=15, trust_env=False) as client:
            eventually(lambda: client.get("/health"), lambda r: r.is_success, 15)
            def api(method, path, **kwargs):
                response = client.request(method, "/api/v1" + path, **kwargs)
                response.raise_for_status()
                return response.json()
            bundle = api("POST", "/auth/register", json={"email": "speech@example.com",
                         "password": "test-password-123!", "display_name": "Speech test"})
            client.headers["authorization"] = "Bearer " + bundle["access_token"]
            wid = bundle["user"]["active_workspace_id"]
            pid = api("POST", "/projects", json={"workspace_id": wid, "title": "Spoken footage", "source": "upload"})["id"]
            with source.open("rb") as file:
                media = api("POST", "/media/upload", data={"project_id": pid}, files={"file": ("speech.mp4", file, "video/mp4")})
            assert media["duration"] > 2
            # This link represents a creator-authorized platform original supplied by the operator.
            link = "https://youtu.be/sample-test"
            (tmp_path / "catalog.json").write_text(json.dumps({link: {"workspace_id": wid, "media_file": str(source)}}))
            assert api("POST", "/imports/validate", json={"url": link, "workspace_id": wid})["is_accessible"]
            linked = api("POST", "/projects", json={"workspace_id": wid, "title": "Authorized original",
                         "source": "url", "source_url": link})
            assert api("POST", f"/imports/{linked['id']}/materialize")["media_id"]

            with process(["backend.worker"], env, repo):
                api("POST", f"/projects/{pid}/analyze")
                finished = eventually(lambda: api("GET", f"/projects/{pid}/status"),
                                      lambda data: data["project_status"] in ("ready", "failed"))
                assert finished["project_status"] == "ready", finished
                transcript = api("GET", f"/transcription/{pid}")
                words = transcript["transcript"]["full_text"].lower()
                assert "video" in words and "mountain" in words, words
                clip = api("GET", "/clips", params={"workspace_id": wid, "project_id": pid})["clips"][0]
                caption = api("GET", f"/captions/{clip['id']}")["segments"][0]
                assert clip["start"] <= caption["start_time"] < caption["end_time"] <= clip["end"]
                job = api("POST", "/exports", json={"clip_id": clip["id"], "resolution": "360p", "quality": "low"})
                done = eventually(lambda: api("GET", f"/exports/{job['id']}"), lambda j: j["status"] in ("completed", "failed"))
                assert done["status"] == "completed", done
                downloaded = client.get(done["download_url"])
                downloaded.raise_for_status()
                movie = tmp_path / "captioned.mp4"
                movie.write_bytes(downloaded.content)
                mid = (caption["start_time"] + caption["end_time"]) / 2 - clip["start"]
                pixels = subprocess.check_output(["ffmpeg", "-v", "error", "-ss", str(mid), "-i", str(movie),
                          "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "gray", "pipe:1"], timeout=15)
                assert len(pixels) == 360 * 640
                # The original source is pure black. Light pixels here are burned-in subtitles.
                assert sum(value > 200 for value in pixels) > 50
