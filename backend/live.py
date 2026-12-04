"""Workspace-owned media imports and supervised rolling stream buffers."""
import base64
import json
import logging
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from . import core, identity
from .sources import platform, source_for, stream_bytes, transfer

router = APIRouter()
User = Depends(identity.current_user)
log = logging.getLogger(__name__)
MAX_MEDIA_BYTES = 350 * 1024**2
SEGMENT = 2
_workers = {}
_guard = threading.Lock()


def init():
    core.init_schema("""
      CREATE TABLE IF NOT EXISTS live_sessions(
        id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
        user_id TEXT NOT NULL, source_url TEXT NOT NULL, platform TEXT NOT NULL, status TEXT NOT NULL,
        buffer_seconds INTEGER NOT NULL, show_transcript INTEGER NOT NULL, error TEXT, speech_error TEXT,
        transcript TEXT NOT NULL DEFAULT '[]', moments TEXT NOT NULL DEFAULT '[]');
      CREATE UNIQUE INDEX IF NOT EXISTS live_one_per_workspace ON live_sessions(workspace_id)
        WHERE status IN ('starting','active','stopping');
    """)


class Link(BaseModel):
    url: str = Field(min_length=1, max_length=4096)
    workspace_id: str | None = None


def view_entry(url, wid):
    entry = source_for(url, wid)
    accessible = bool(entry.get("media_file") or entry.get("media_url"))
    return {"url": url, "platform": platform(url), "title": entry.get("title") or f"{platform(url)} video",
            "is_direct_media": False, "is_accessible": accessible,
            "access_status": "authorized" if accessible else "reference",
            "access_note": ("Authorized original available for import." if accessible else
                            "This link can be saved as a reference. Add an authorized original to analyze the video.")}


@router.post("/imports/validate")
def validate(body: Link, user: str = User):
    if body.workspace_id:
        identity.require_access(user, body.workspace_id)
    return view_entry(body.url, body.workspace_id or "")


@router.post("/imports/{project_id}/materialize")
def materialize(project_id: str, user: str = User):
    from .projects import register_media
    project = core.get("project", project_id)
    wid = project["workspace_id"]
    identity.require_access(user, wid, write=True)
    if project.get("mediaId"):
        return {"media_id": project["mediaId"]}
    entry = source_for(project.get("sourceUrl") or "", wid)
    try:
        if entry.get("media_file"):
            media = register_media(project_id, Path(entry["media_file"]))
        elif entry.get("media_url"):
            with tempfile.NamedTemporaryFile(dir=core.data_dir()) as video:
                transfer(entry["media_url"], video, MAX_MEDIA_BYTES, time.monotonic() + 300)
                video.flush()
                media = register_media(project_id, Path(video.name))
        else:
            raise HTTPException(409, "An authorized original is required.")
        return {"media_id": media["id"]}
    except (OSError, ValueError) as exc:
        raise HTTPException(422, "The authorized media could not be retrieved.") from exc


class Start(BaseModel):
    workspace_id: str
    stream_url: str = Field(max_length=4096)
    buffer_seconds: int = Field(default=45, ge=5, le=90)
    show_transcript: bool = True


class Settings(BaseModel):
    buffer_seconds: int | None = Field(default=None, ge=5, le=90)
    show_transcript: bool | None = None


class Capture(BaseModel):
    duration_seconds: float = Field(default=12, gt=0, le=90)
    end_seconds: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    title: str = Field(default="Live capture", min_length=1, max_length=100)


def folder(sid):
    return core.data_dir() / "live" / sid


def session(sid):
    with core.db() as conn:
        row = conn.execute("SELECT * FROM live_sessions WHERE id=?", (sid,)).fetchone()
    if not row:
        raise HTTPException(404, "Live session unavailable.")
    return dict(row)


def allowed(sid, user, write=False):
    row = session(sid)
    identity.require_access(user, row["workspace_id"], write=write)
    return row


def segments(sid, window):
    """Read only finalized segments published by the atomic HLS muxer."""
    try:
        lines = (folder(sid) / "buffer.m3u8").read_text().splitlines()
    except FileNotFoundError:
        return []
    result = []
    length = None
    for line in lines:
        if line.startswith("#EXTINF:"):
            length = float(line[8:].split(",")[0])
        elif length and re.fullmatch(r"s\d+\.ts", line):
            index = int(line[1:-3])
            start = SEGMENT * index
            result.append((start, start + length, folder(sid) / line))
            length = None
    if not result:
        return []
    cutoff = result[-1][1] - window
    return [seg for seg in result if seg[1] > cutoff]


def describe(row):
    parts = segments(row["id"], row["buffer_seconds"]) if row["status"] == "active" else []
    end = parts[-1][1] if parts else 0
    filled = min(row["buffer_seconds"], end - parts[0][0]) if parts else 0
    preview = None
    if parts:
        try:
            preview = "data:image/jpeg;base64," + base64.b64encode((folder(row["id"]) / "frame.jpg").read_bytes()).decode("ascii")
        except FileNotFoundError:
            pass
    return {"id": row["id"], "preview": preview, "buffer_seconds": row["buffer_seconds"],
            "show_transcript": bool(row["show_transcript"]), "status": row["status"], "platform": row["platform"],
            "error_message": row["error"] or row["speech_error"], "elapsed_seconds": end,
            "buffer_filled_seconds": filled, "transcript": json.loads(row["transcript"]),
            "moments": [m for m in json.loads(row["moments"]) if m["start"] >= end - filled]}


@router.post("/live/sessions")
def start(body: Start, user: str = User):
    identity.require_access(user, body.workspace_id, write=True)
    entry = source_for(body.stream_url, body.workspace_id)
    if not (entry.get("stream_url") or entry.get("stream_file")):
        raise HTTPException(409, "An authorized stream for this workspace is required.")
    sid = core.uid()
    with core.db() as conn:
        result = conn.execute("""INSERT OR IGNORE INTO live_sessions
          (id,workspace_id,user_id,source_url,platform,status,buffer_seconds,show_transcript)
          VALUES(?,?,?,?,?,'starting',?,?)""", (sid, body.workspace_id, user, body.stream_url,
                                               platform(body.stream_url), body.buffer_seconds, body.show_transcript))
        if not result.rowcount:
            raise HTTPException(409, "Stop the current workspace stream first.")
    return describe(session(sid))


@router.get("/live/sessions")
def current_session(workspace_id: str, user: str = User):
    identity.require_access(user, workspace_id)
    with core.db() as conn:
        row = conn.execute("""SELECT * FROM live_sessions WHERE workspace_id=?
            AND status IN ('starting','active','stopping') LIMIT 1""", (workspace_id,)).fetchone()
    return {"session": describe(dict(row)) if row else None}


@router.get("/live/sessions/{sid}")
def get_session(sid: str, user: str = User):
    return describe(allowed(sid, user))


@router.patch("/live/sessions/{sid}")
def change(sid: str, body: Settings, user: str = User):
    allowed(sid, user, True)
    with core.db() as conn:
        conn.execute("""UPDATE live_sessions SET buffer_seconds=COALESCE(?,buffer_seconds),
          show_transcript=COALESCE(?,show_transcript) WHERE id=?""", (body.buffer_seconds, body.show_transcript, sid))
    return describe(session(sid))


@router.post("/live/sessions/{sid}/stop")
def stop(sid: str, user: str = User):
    allowed(sid, user, True)
    with core.db() as conn:
        conn.execute("UPDATE live_sessions SET status='stopping' WHERE id=? AND status IN ('starting','active')", (sid,))
    return describe(session(sid))


def snapshot(parts, work):
    for i, (_, _, src) in enumerate(parts):
        os.link(src, work / f"{i}.ts")
    playlist = work / "input.txt"
    playlist.write_text("".join(f"file '{i}.ts'\n" for i in range(len(parts))))
    return ["-protocol_whitelist", "file", "-f", "concat", "-safe", "1", "-i", str(playlist)]


@router.post("/live/sessions/{sid}/capture")
def capture(sid: str, body: Capture, user: str = User):
    from .projects import create_project_record, delete_project, register_media
    row = allowed(sid, user, True)
    parts = segments(sid, row["buffer_seconds"])
    if row["status"] != "active" or not parts:
        raise HTTPException(409, "Wait for the stream to fill the buffer.")
    latest = parts[-1][1]
    earliest = max(parts[0][0], latest - row["buffer_seconds"])
    end = latest if body.end_seconds is None else body.end_seconds
    if not earliest < end <= latest:
        raise HTTPException(409, "This moment is outside the current buffer.")
    start_time = max(earliest, end - body.duration_seconds)
    selected = [p for p in parts if p[1] > start_time and p[0] < end]
    wid = row["workspace_id"]
    try:
        with tempfile.TemporaryDirectory(dir=core.data_dir()) as tmp:
            work = Path(tmp)
            output = work / "capture.mp4"
            subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", *snapshot(selected, work),
                            "-ss", str(start_time - selected[0][0]), "-t", str(end - start_time),
                            "-c:v", "libx264", "-threads", "2", "-preset", "veryfast", "-c:a", "aac",
                            "-movflags", "+faststart", str(output)], timeout=120, check=True, capture_output=True)
            project = create_project_record(wid, body.title)
            try:
                media = register_media(project["id"], output)
                transcript = " ".join(x["text"] for x in json.loads(row["transcript"]) if start_time <= x["at"] <= end)
                clip = core.put("clip", wid, {"projectId": project["id"], "title": body.title, "category": "Live capture",
                                             "hook": "", "transcript": transcript, "start": 0, "end": media["duration"],
                                             "score": 0, "selected": False, "thumbnail": media.get("thumbnail_url", "")})
            except Exception:
                delete_project(project["id"], user)
                raise
    except (OSError, subprocess.SubprocessError) as exc:
        raise HTTPException(409, "The buffered range is no longer available.") from exc
    return {"clip_id": clip["id"], "title": body.title, "duration": clip["end"]}


def analyze_window(row, parts):
    from .analysis import transcribe_file
    sid = row["id"]
    with tempfile.TemporaryDirectory(dir=core.data_dir()) as tmp:
        work = Path(tmp)
        source = work / "speech.ts"
        with source.open("wb") as out:
            for _, _, path in parts:
                with path.open("rb") as fragment:
                    shutil.copyfileobj(fragment, out)
        frame = work / "preview.jpg"
        preview = subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-protocol_whitelist", "file",
                                  "-f", "mpegts", "-i", str(source), "-frames:v", "1", "-vf", "scale=480:-2",
                                  "-threads", "1", "-q:v", "5", str(frame)], timeout=8, capture_output=True)
        if preview.returncode == 0 and frame.exists():
            frame.replace(folder(sid) / "frame.jpg")
        detection = subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "info", "-protocol_whitelist", "file",
                                     "-f", "mpegts", "-i", str(source), "-vf", "select='gt(scene,0.38)',showinfo",
                                     "-an", "-f", "null", "-"], timeout=20, capture_output=True)
        cuts = re.findall(rb"\bpts_time:([\d.]+)", detection.stderr)
        moments = [{"at": round(parts[0][0] + float(t), 2), "start": parts[0][0],
                    "title": "Scene change", "kind": "Visual cut"} for t in cuts]
        lines = []
        error = None
        if row["show_transcript"]:
            try:
                lines = [{"at": round(s["start_time"], 2), "text": s["text"]}
                         for s in transcribe_file(source, row["workspace_id"], row["user_id"], offset=parts[0][0])]
                for line in lines:
                    if "?" in line["text"] or "!" in line["text"]:
                        moments.append({"at": min(parts[-1][1], line["at"]+2), "start": max(parts[0][0], line["at"]-2),
                                        "title": line["text"][:90], "kind": "Speech highlight"})
            except Exception:
                error = "Transcription unavailable. Check the workspace speech provider."
        with core.db() as conn:
            current = conn.execute("SELECT transcript,moments FROM live_sessions WHERE id=?", (sid,)).fetchone()
            if current:
                conn.execute("UPDATE live_sessions SET transcript=?,moments=?,speech_error=? WHERE id=?",
                             (json.dumps((json.loads(current[0])+lines)[-100:]),
                              json.dumps((json.loads(current[1])+moments)[-100:]), error, sid))


def _record(row, ending):
    sid = row["id"]
    work = folder(sid)
    proc = None
    failed = None
    status = "stopped"
    started = time.monotonic()
    monitor = None
    try:
        work.mkdir(parents=True, exist_ok=False)
        entry = source_for(row["source_url"], row["workspace_id"])
        local = entry.get("stream_file")
        if local:
            source = ["-re", "-protocol_whitelist", "file", "-format_whitelist", "mov,matroska,webm,mpegts,flv",
                      "-i", str(Path(local).resolve(strict=True))]
        else:
            if not entry.get("stream_url"):
                raise ValueError("Stream authorization unavailable")
            source = ["-protocol_whitelist", "pipe", "-format_whitelist", "mpegts,flv,matroska,webm,mov", "-i", "pipe:0"]
        proc = subprocess.Popen(["ffmpeg", "-nostdin", "-loglevel", "error", "-threads", "2", *source,
                                 "-map", "0:v:0", "-map", "0:a:0?", "-vf", "fps=25,scale='min(iw,960)':-2",
                                 "-c:v", "libx264", "-pix_fmt", "yuv420p", "-threads", "2", "-preset", "veryfast",
                                 "-g", "50", "-sc_threshold", "0", "-b:v", "1400k", "-maxrate", "1700k", "-bufsize", "2M",
                                 "-c:a", "aac", "-b:a", "96k", "-t", "86400", "-f", "hls", "-hls_time", "2",
                                 "-hls_list_size", "46", "-hls_flags", "delete_segments+temp_file+independent_segments",
                                 "-hls_segment_filename", str(work / "s%08d.ts"), str(work / "buffer.m3u8")],
                                stdin=subprocess.DEVNULL if local else subprocess.PIPE,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if not local:
            def feed():
                try:
                    with proc.stdin as pipe:
                        stream_bytes(entry["stream_url"], pipe, ending)
                except Exception:
                    if not ending.is_set():
                        proc.terminate()
            threading.Thread(target=feed, daemon=True).start()
        analyzed = 0
        activated = False
        last_frame = 0
        last_progress = started
        reauthorize_at = started
        while not ending.wait(.25):
            row = session(sid)
            if time.monotonic() >= reauthorize_at:
                identity.require_access(row["user_id"], row["workspace_id"], write=True)
                if source_for(row["source_url"], row["workspace_id"]) != entry:
                    raise ValueError("The source grant has changed.")
                reauthorize_at = time.monotonic() + 10
            if row["status"] == "stopping":
                break
            parts = segments(sid, row["buffer_seconds"])
            if parts and not activated:
                with core.db() as conn:
                    conn.execute("UPDATE live_sessions SET status='active' WHERE id=? AND status='starting'", (sid,))
                activated = True
            if parts and parts[-1][1] != last_frame:
                last_progress = time.monotonic()
                last_frame = parts[-1][1]
            if time.monotonic() - last_progress > 45:
                raise TimeoutError("Stream stopped producing media.")
            if parts and last_frame >= analyzed + 6 and not (monitor and monitor.is_alive()):
                batch = [p for p in parts if p[0] >= analyzed][-5:]
                if batch:
                    def run_scan(row=row, batch=batch):
                        try:
                            analyze_window(row, batch)
                        except (FileNotFoundError, subprocess.SubprocessError, OSError):
                            log.info("Live analysis window expired for %s", sid)
                    monitor = threading.Thread(target=run_scan, daemon=True)
                    monitor.start()
                    analyzed = batch[-1][1]
            if proc.poll() is not None:
                if proc.returncode or not activated:
                    raise RuntimeError("Unable to decode authorized stream.")
                status = "ended"
                break
    except Exception:
        status, failed = "failed", "The authorized stream could not be opened or stopped producing playable video."
    finally:
        ending.set()
        if proc is not None and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=4)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
        shutil.rmtree(work, ignore_errors=True)
        with core.db() as conn:
            conn.execute("UPDATE live_sessions SET status=?,error=? WHERE id=?", (status, failed, sid))


def process_one():
    """Called once per second by a single supervisor. Recording happens on bounded threads."""
    with _guard:
        for sid in list(_workers):
            if not _workers[sid][0].is_alive():
                del _workers[sid]
        with core.db() as conn:
            rows = conn.execute("SELECT * FROM live_sessions WHERE status IN ('starting','stopping','active') ORDER BY rowid").fetchall()
            for item in rows:
                row = dict(item)
                sid = row["id"]
                if sid in _workers:
                    continue
                if row["status"] != "starting" or folder(sid).exists():
                    ended = row["status"] == "stopping"
                    conn.execute("UPDATE live_sessions SET status=?,error=? WHERE id=?",
                                 ("stopped" if ended else "failed", None if ended else "Capture worker restarted.", sid))
                    shutil.rmtree(folder(sid), ignore_errors=True)
                elif len(_workers) < 4:
                    event = threading.Event()
                    thread = threading.Thread(target=_record, args=(row, event), daemon=True)
                    _workers[sid] = (thread, event)
                    thread.start()
    return False


def shutdown():
    with _guard:
        workers = list(_workers.values())
    for _, event in workers:
        event.set()
    for thread, _ in workers:
        thread.join(timeout=6)
