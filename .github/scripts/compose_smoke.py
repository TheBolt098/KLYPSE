"""Exercise the running HTTP API and background worker using their bundled media."""
import json
import os
import secrets
import subprocess
import time

import httpx


def main():
    origin = os.environ.get("KLYPSE_TEST_URL", "http://127.0.0.1:8000").rstrip("/")
    with httpx.Client(base_url=origin, timeout=10) as client:
        def post(path, body):
            return client.post("/api/v1/" + path, json=body).raise_for_status().json()

        assert client.get("/ready").raise_for_status().json()["status"] == "ready"
        session = post("auth/register", {
            "email": f"smoke-{secrets.token_hex(8)}@example.com",
            "password": secrets.token_urlsafe(24),
            "display_name": "Compose smoke",
        })
        client.headers["Authorization"] = "Bearer " + session["access_token"]
        project = post("projects", {
            "workspace_id": session["user"]["active_workspace_id"],
            "title": "Bundled recording", "source": "sample",
        })
        clip = post("clips", {"project_id": project["id"], "title": "First second", "start": 0, "end": 1})
        job = post("exports", {"clip_id": clip["id"], "resolution": "360p"})
        deadline = time.monotonic() + 90
        while job["status"] in {"queued", "pending", "processing"} and time.monotonic() < deadline:
            time.sleep(1)
            job = client.get("/api/v1/exports/" + job["id"]).raise_for_status().json()
        assert job["status"] == "completed", f"Worker ended in {job['status']}: {job.get('error_message')}"
        del client.headers["Authorization"]
        video = client.get(job["download_url"]).raise_for_status().content
        assert len(video) == job["output_size_bytes"] > 0
        result = subprocess.run(
            ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
             "stream=codec_name,width,height,duration", "-of", "json", "pipe:0"],
            input=video, stdout=subprocess.PIPE, check=True, timeout=15,
        )
        stream = json.loads(result.stdout)["streams"][0]
        assert (stream["codec_name"], stream["width"], stream["height"]) == ("h264", 360, 640)
        assert abs(float(stream["duration"]) - 1) <= 0.1
        print("API, worker, and signed download verified with a one-second portrait MP4.")


if __name__ == "__main__":
    main()
