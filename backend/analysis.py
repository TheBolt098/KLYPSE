"""Workspace-scoped analysis jobs, timed captions, and video subject tracking."""
import json
import math
import os
import subprocess
import tempfile
import threading
import time
import wave
from functools import lru_cache
from pathlib import Path

import cv2
import numpy as np
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from . import ai_providers as ai
from . import core
from .identity import current_user, require_access
from .projects import source_path
from .render import CaptionStyle

router = APIRouter()
# Only local containers. Do not allow demuxers such as concat, HLS, or playlists
# to make nested requests when decoding uploaded material.
INPUT_FLAGS = ["-protocol_whitelist", "file,pipe", "-format_whitelist",
               "mov,matroska,webm,avi,mpegts,mpeg,ogg,mp3,wav,flac,aac"]
_lock = threading.BoundedSemaphore(2)
_model_load_lock = threading.Lock()


def init():
    ai.init()
    core.init_schema("""
    CREATE TABLE IF NOT EXISTS analysis_jobs(
      id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
      workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
      user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE, status TEXT NOT NULL,
      stage TEXT NOT NULL, progress INTEGER NOT NULL, error_message TEXT, queued_at REAL NOT NULL,
      started_at REAL, completed_at REAL, lease TEXT, renewed_at REAL);
    CREATE UNIQUE INDEX IF NOT EXISTS analysis_one_active ON analysis_jobs(project_id)
      WHERE status IN ('queued','processing');
    CREATE TABLE IF NOT EXISTS analysis_transcripts(
      project_id TEXT PRIMARY KEY REFERENCES documents(id) ON DELETE CASCADE,
      segments TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS analysis_caption_tracks(
      clip_id TEXT PRIMARY KEY REFERENCES documents(id) ON DELETE CASCADE,
      track TEXT NOT NULL, segments TEXT);
    CREATE TABLE IF NOT EXISTS analysis_crop_tracks(
      clip_id TEXT PRIMARY KEY REFERENCES documents(id) ON DELETE CASCADE,
      points TEXT NOT NULL);
    """)


def owned(kind, identifier, user, write=False):
    document = core.get(kind, identifier)
    require_access(user, document["workspace_id"], write=write)
    return document


@router.get("/ai/providers")
def providers(user: str = Depends(current_user)):
    states = []
    for name in [*ai.HOSTED, *ai.CUSTOM]:
        try:
            base = ai.endpoint(name)
        except HTTPException:
            base = ""
        states.append({"name": name, "available": False, "models": [], "base_url": base,
                       "message": "Test the connection to verify model availability."})
    return {"providers": states, "ollama": next(p for p in states if p["name"] == "Ollama")}


@router.post("/ai/providers/test")
def test_provider(body: ai.Settings, user: str = Depends(current_user)):
    return ai.test(user, body)


@router.put("/ai/settings")
def settings(body: ai.Settings, user: str = Depends(current_user)):
    ai.save(user, body)
    return {"saved": True}


def media_command(args, *, timeout=150):
    try:
        return subprocess.run(args, capture_output=True, timeout=timeout, check=True).stdout
    except (OSError, subprocess.SubprocessError):
        raise HTTPException(422, "Could not decode the media within the processing limit") from None


def media_info(path):
    info = json.loads(media_command(["ffprobe", "-v", "error", *INPUT_FLAGS, "-show_entries",
                                     "stream=codec_type:format=duration", "-of", "json", str(path)]))
    duration = float(info.get("format", {}).get("duration", 0))
    if not math.isfinite(duration) or not 0 < duration <= 6 * 3600:
        raise HTTPException(422, "Source must have a known duration of up to six hours")
    return duration, any(s.get("codec_type") == "audio" for s in info.get("streams", []))


@lru_cache(maxsize=1)
def _load_local_model(directory: Path):
    if not directory.is_dir():
        raise HTTPException(503, "Configure an installed Whisper model directory")
    try:
        from faster_whisper import WhisperModel
    except ImportError:
        raise HTTPException(503, "Install faster-whisper for local speech recognition") from None
    return WhisperModel(str(directory), device="cpu", compute_type="int8", local_files_only=True)


def transcribe_file(path: Path, wid: str, user: str, offset: float = 0, *, source_info: tuple[float, bool] | None = None):
    duration, audio = source_info if source_info is not None else media_info(path)
    if not audio:
        return []
    model_path = os.getenv("KLYPSE_WHISPER_MODEL")
    local = None
    remote = None
    if model_path:
        # A live window and a queued clip may request the same model simultaneously.
        with _model_load_lock:
            local = _load_local_model(Path(model_path).resolve())
    else:
        remote = ai.connection(user, ai.Settings(provider="OpenAI", model="whisper-1"))
    segments = []
    with tempfile.TemporaryDirectory() as folder:
        wav = Path(folder) / "speech.wav"
        for start in range(0, math.ceil(duration), 480):
            media_command(["ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-ss", str(start),
                           *INPUT_FLAGS, "-i", str(path), "-t", "480", "-map", "0:a:0", "-vn",
                           "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", str(wav)])
            with ai.metered(user, wid, "transcription"):
                if local:
                    # FFmpeg already produced mono 16 kHz signed 16-bit PCM.
                    # Pass normalized samples directly to avoid decoding the WAV twice.
                    with wave.open(str(wav), "rb") as pcm:
                        samples = np.frombuffer(pcm.readframes(pcm.getnframes()), dtype="<i2").astype(np.float32)
                    samples /= 32768.0
                    words, _ = local.transcribe(samples, vad_filter=True)
                    raw = [{"start": w.start, "end": w.end, "text": w.text} for w in words]
                else:
                    with wav.open("rb") as stream:
                        reply = ai.request(remote, "POST", "/audio/transcriptions",
                                           files={"file": ("audio.wav", stream, "audio/wav")},
                                           data={"model": "whisper-1", "response_format": "verbose_json",
                                                 "timestamp_granularities[]": "segment"})
                    raw = reply.get("segments")
                    if not isinstance(raw, list):
                        raise HTTPException(502, "Speech provider omitted segment timing")
            for segment in raw:
                a, b = max(start, start + float(segment["start"])), min(duration, start + float(segment["end"]))
                text = str(segment["text"]).strip()
                if text and math.isfinite(a) and math.isfinite(b) and b > a:
                    segments.append({"index": len(segments), "start_time": offset + a,
                                     "end_time": offset + b, "text": text[:5000]})
    return segments


def frames(path, start, end, *, maximum, width, height, interval):
    span = max(0.05, end - start)
    interval = max(interval, span / maximum)
    raw = media_command(["ffmpeg", "-loglevel", "error", "-nostdin", "-threads", "2", "-ss", str(start),
                         *INPUT_FLAGS, "-i", str(path), "-t", str(span), "-map", "0:v:0", "-an",
                         "-filter_threads", "1", "-vf",
                         f"fps={1/interval:.7f}:round=up,scale={width}:{height},format=gray",
                         "-frames:v", str(maximum), "-threads", "1", "-f", "rawvideo", "pipe:1"])
    if not raw:
        raise HTTPException(422, "No video frames available")
    for i, frame in enumerate(np.frombuffer(raw, np.uint8).reshape(-1, height, width)):
        yield start + i * interval, frame


def scene_activity(path, duration):
    previous = None
    timeline = []
    for at, frame in frames(path, 0, duration, maximum=1200, width=96, height=54, interval=0.5):
        difference = np.mean(cv2.absdiff(frame, previous)) / 255 if previous is not None else 0
        timeline.append((at, float(difference)))
        previous = frame
    return timeline


def candidates(duration, activity, speech):
    windows = []
    start = 0.0
    while start < duration:
        end = min(start + 30, duration)
        if duration - end < 4:
            end = duration
        # Align the cut with a nearby speech end or significant visual cut.
        if end < duration:
            boundaries = [s["end_time"] for s in speech if end - 5 <= s["end_time"] <= end]
            boundaries += [at for at, change in activity if end - 5 <= at <= end and change >= .15]
            if boundaries:
                end = max(boundaries)
        changes = sum(value >= .15 for at, value in activity if start <= at < end)
        motion = [v for at, v in activity if start <= at < end]
        text = " ".join(s["text"] for s in speech if s["start_time"] < end and s["end_time"] > start)
        score = round(min(99, 35 + (sum(motion) / max(1, len(motion))) * 120
                          + min(22, changes * 4) + min(25, len(text.split()) * .5)))
        title = " ".join(text.split()[:8]).strip(".,!?") or f"Scene at {int(start)//60}:{int(start)%60:02d}"
        windows.append({"start": start, "end": end, "transcript": text, "changes": changes,
                        "score": score, "title": title, "hook": text.split(". ")[0][:300] if text else ""})
        start = end
    return sorted(windows, key=lambda c: c["score"], reverse=True)[:24]


def job_record(row):
    return {key: row[key] for key in ("id", "status", "stage", "progress", "error_message")} if row else None


def project_status(conn, project_id, state, error=None):
    conn.execute("""
      UPDATE documents SET data=json_set(data,'$.status',?,'$.errorMessage',?),updated_at=?
      WHERE kind='project' AND id=?
    """, (state, error, core.now(), project_id))


@router.post("/projects/{project_id}/analyze", status_code=202)
def enqueue(project_id: str, user: str = Depends(current_user)):
    project = owned("project", project_id, user, True)
    source_path(project)
    with core.db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT * FROM analysis_jobs WHERE project_id=? AND status IN ('queued','processing')",
                           (project_id,)).fetchone()
        if row:
            return {"project_id": project_id, "job_id": row["id"], "status": row["status"]}
        outstanding = conn.execute("SELECT COUNT(*) FROM analysis_jobs WHERE user_id=? AND status IN ('queued','processing')",
                                   (user,)).fetchone()[0]
        if outstanding >= 5:
            raise HTTPException(429, "Finish pending analyses before starting another")
        job = core.uid()
        conn.execute("""INSERT INTO analysis_jobs(id,project_id,workspace_id,user_id,status,stage,progress,queued_at)
                      VALUES(?,?,?,?,'queued','Queued',0,?)""",
                     (job, project_id, project["workspace_id"], user, time.time()))
        project_status(conn, project_id, "analyzing")
    return {"project_id": project_id, "job_id": job, "status": "queued"}


@router.get("/projects/{project_id}/status")
def status(project_id: str, user: str = Depends(current_user)):
    with core.db() as conn:
        # The worker commits the job and project together. Read both from the same snapshot.
        conn.execute("BEGIN")
        p = owned("project", project_id, user)
        job = conn.execute("SELECT * FROM analysis_jobs WHERE project_id=? ORDER BY queued_at DESC LIMIT 1",
                           (project_id,)).fetchone()
    return {"project_id": project_id, "project_status": p["status"], "error_message": p.get("errorMessage"),
            "job": job_record(job)}


def process_one():
    cutoff = time.time() - 180
    lease = core.uid()
    with core.db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        job = conn.execute("""SELECT * FROM analysis_jobs WHERE status='queued'
            OR (status='processing' AND renewed_at<?) ORDER BY queued_at LIMIT 1""", (cutoff,)).fetchone()
        if not job:
            return False
        conn.execute("""UPDATE analysis_jobs SET lease=?,started_at=COALESCE(started_at,?),renewed_at=?,
                     status='processing' WHERE id=?""", (lease, time.time(), time.time(), job["id"]))
    args = (job["id"], lease)
    stop = threading.Event()

    def heartbeat():
        while not stop.wait(45):
            with core.db() as conn:
                if not conn.execute("UPDATE analysis_jobs SET renewed_at=? WHERE id=? AND lease=?",
                                    (time.time(), *args)).rowcount:
                    return

    def stage(name, pct):
        with core.db() as conn:
            if not conn.execute("UPDATE analysis_jobs SET stage=?,progress=? WHERE id=? AND lease=?",
                                (name, pct, *args)).rowcount:
                raise RuntimeError("Analysis no longer active")

    thread = threading.Thread(target=heartbeat, daemon=True)
    thread.start()
    try:
        wid, user, pid = job["workspace_id"], job["user_id"], job["project_id"]
        p = owned("project", pid, user, True)
        path = source_path(p)
        source_info = media_info(path)
        duration, _ = source_info
        stage("Transcribing speech", 15)
        speech = transcribe_file(path, wid, user, source_info=source_info)
        stage("Detecting scene changes", 55)
        ranked = candidates(duration, scene_activity(path, duration), speech)
        stage("Ranking highlights", 82)
        if ai.saved(user) or os.getenv("OPENAI_API_KEY"):
            ranked = ai.rank(user, wid, ranked)
        else:
            ranked = ranked[:5]
        # Complete atomically. A worker that lost its lease cannot append clips.
        with core.db() as conn:
            conn.execute("BEGIN IMMEDIATE")
            if not conn.execute("UPDATE analysis_jobs SET status='completed',stage='Ready',progress=100,completed_at=? WHERE id=? AND lease=?",
                                (time.time(), *args)).rowcount:
                return True
            conn.execute("INSERT OR REPLACE INTO analysis_transcripts VALUES(?,?)", (pid, json.dumps(speech)))
            for item in ranked:
                identifier = core.uid()
                clip = {**{k: v for k, v in item.items() if k != "changes"}, "id": identifier, "projectId": pid,
                        "category": "Speech" if item["transcript"] else "Visual", "selected": False,
                        "thumbnail": p.get("thumbnail", ""), "workspace_id": wid}
                conn.execute("INSERT INTO documents(id,kind,workspace_id,data,created_at,updated_at) VALUES(?,'clip',?,?,?,?)",
                             (identifier, wid, json.dumps(clip), core.now(), core.now()))
            project_status(conn, pid, "ready")
    except Exception as exc:
        message = exc.detail if isinstance(exc, HTTPException) and isinstance(exc.detail, str) else "Analysis could not finish processing this source"
        with core.db() as conn:
            changed = conn.execute("UPDATE analysis_jobs SET status='failed',stage='Failed',error_message=?,completed_at=? WHERE id=? AND lease=?",
                                   (message, time.time(), *args)).rowcount
            if changed:
                project_status(conn, job["project_id"], "failed", message)
    finally:
        stop.set()
        thread.join()
    return True


def transcript_segments(project_id):
    with core.db() as conn:
        row = conn.execute("SELECT segments FROM analysis_transcripts WHERE project_id=?", (project_id,)).fetchone()
    return json.loads(row[0]) if row else None


@router.get("/transcription/{project_id}")
def transcription(project_id: str, user: str = Depends(current_user)):
    owned("project", project_id, user)
    segments = transcript_segments(project_id)
    return {"project_id": project_id, "segments": segments or [],
            "transcript": None if segments is None else {"id": project_id, "status": "completed",
                                                         "full_text": " ".join(s["text"] for s in segments)}}


def clip_captions(clip):
    with core.db() as conn:
        row = conn.execute("SELECT * FROM analysis_caption_tracks WHERE clip_id=?", (clip["id"],)).fetchone()
    track = json.loads(row["track"]) if row else {"id": clip["id"], "enabled": True, "preset": "minimal", "style": {}}
    custom = json.loads(row["segments"]) if row and row["segments"] is not None else None
    settings = clip.get("settings") or {}
    if not row and settings.get("captionStyle"):
        style = settings["captionStyle"]
        track.update(enabled=style.get("enabled", True), preset=style.get("preset", "minimal"), style=style)
    source = custom if custom is not None else transcript_segments(clip["projectId"]) or []
    text = settings.get("caption")
    joined = " ".join(s["text"] for s in source if s["start_time"] < clip["end"] and s["end_time"] > clip["start"])
    if not row and text is not None and text.strip() not in {joined.strip(), clip.get("transcript", "").strip()}:
        source = [{"index": 0, "text": text.strip(), "start_time": clip["start"], "end_time": clip["end"]}] if text.strip() else []
    segs = [{**s, "start_time": max(clip["start"], s["start_time"]),
             "end_time": min(clip["end"], s["end_time"])} for s in source
            if s["start_time"] < clip["end"] and s["end_time"] > clip["start"]]
    return {"track": track, "segments": segs}


@router.get("/captions/{clip_id}")
def captions(clip_id: str, user: str = Depends(current_user)):
    return clip_captions(owned("clip", clip_id, user))


class CaptionEdit(BaseModel):
    enabled: bool = True
    preset: str = Field(default="minimal", max_length=40)
    style: CaptionStyle = Field(default_factory=CaptionStyle)
    text: str | None = Field(default=None, max_length=12000)


@router.put("/captions/{clip_id}")
def update_captions(clip_id: str, body: CaptionEdit, user: str = Depends(current_user)):
    clip = owned("clip", clip_id, user, True)
    raw = transcript_segments(clip["projectId"]) or []
    words = " ".join(x["text"] for x in raw if x["start_time"] < clip["end"] and x["end_time"] > clip["start"])
    track = {"id": clip_id, "enabled": body.enabled, "preset": body.preset, "style": body.style.model_dump()}
    if len(json.dumps(track)) > 16000:
        raise HTTPException(422, "Caption style exceeds the size limit")
    custom = None
    if body.text is not None and body.text.strip() not in {words.strip(), clip.get("transcript", "").strip()}:
        custom = json.dumps([{"index": 0, "start_time": clip["start"], "end_time": clip["end"],
                              "text": body.text.strip()}] if body.text.strip() else [])
    with core.db() as conn:
        conn.execute("INSERT INTO analysis_caption_tracks VALUES(?,?,?) ON CONFLICT(clip_id) DO UPDATE SET "
                     "track=excluded.track,segments=CASE WHEN ? THEN excluded.segments ELSE analysis_caption_tracks.segments END",
                     (clip_id, json.dumps(track), custom, body.text is not None))
    return clip_captions(clip)


def crop_points(clip):
    with core.db() as conn:
        row = conn.execute("SELECT points FROM analysis_crop_tracks WHERE clip_id=?", (clip["id"],)).fetchone()
    return json.loads(row[0]) if row else []


class Ratio(BaseModel):
    aspect_ratio: str = Field(pattern="^(9:16|1:1|16:9|4:5)$")


@router.post("/reframing/{clip_id}/analyze")
def reframe(clip_id: str, body: Ratio, user: str = Depends(current_user)):
    clip = owned("clip", clip_id, user, True)
    p = owned("project", clip["projectId"], user)
    if not _lock.acquire(blocking=False):
        raise HTTPException(429, "Another reframe is running. Retry shortly.")
    try:
        cascade = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
        path = source_path(p)
        samples = frames(path, clip["start"], clip["end"], maximum=180, width=256, height=144, interval=.6)
        points, face_count, previous = [], 0, None
        x, y = 50., 50.
        for at, frame in samples:
            faces = cascade.detectMultiScale(frame, 1.12, 4, minSize=(14, 14))
            target = None
            if len(faces):
                l, t, w, h = max(faces, key=lambda box: int(box[2]) * int(box[3]))
                target = ((l + w / 2) / 256 * 100, (t + h / 2) / 144 * 100)
                face_count += 1
            elif previous is not None:
                diff = cv2.absdiff(frame, previous)
                ys, xs = np.where(diff > 28)
                if 16 < len(xs) < diff.size * .55:
                    target = (xs.mean()/256*100, ys.mean()/144*100)
            if target:
                blend = .65 if points else 1.
                x, y = x + (target[0]-x)*blend, y + (target[1]-y)*blend
            points.append({"at": round(at, 3), "x": round(x, 2), "y": round(y, 2)})
            previous = frame
    finally:
        _lock.release()
    with core.db() as conn:
        conn.execute("INSERT OR REPLACE INTO analysis_crop_tracks VALUES(?,?)", (clip_id, json.dumps(points)))
    return {"clip_id": clip_id, "reframing": {"avg_center_x": sum(v["x"] for v in points)/len(points),
            "avg_center_y": sum(v["y"] for v in points)/len(points), "faces_detected": face_count, "points": points}}
