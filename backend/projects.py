"""Workspace-owned project, clip and media library."""
import array
import hashlib
import hmac
import json
import math
import os
import re
import secrets
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field, ValidationError

from .core import data_dir, db, get, listing, now, put, uid
from .identity import current_user, require_access

router = APIRouter()
SAMPLE = Path(__file__).resolve().parents[1] / "public/media/sample.mp4"
_decoders = threading.BoundedSemaphore(2)
FORMATS = "mov,matroska,webm,ogg,avi,mpegts"
INPUT_FLAGS = ["-protocol_whitelist", "file,pipe", "-format_whitelist", FORMATS]


def init():
    (data_dir() / "media").mkdir(parents=True, exist_ok=True)
    with db() as conn:
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS media_garbage(
                id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL, kind TEXT NOT NULL
            );
            CREATE TRIGGER IF NOT EXISTS media_cleanup AFTER DELETE ON documents
            WHEN OLD.kind IN ('media','export')
            BEGIN
                INSERT OR IGNORE INTO media_garbage VALUES(OLD.id,OLD.workspace_id,OLD.kind);
            END;
        """)


def upload_limit():
    return int(os.environ.get("KLYPSE_UPLOAD_LIMIT_BYTES", 350 * 1024**2))


def quota():
    return int(os.environ.get("KLYPSE_WORKSPACE_QUOTA_BYTES", 5 * 1024**3))


def usage(conn, wid):
    rows = conn.execute("""
        SELECT kind, COALESCE(SUM(CASE WHEN kind = 'media'
            THEN COALESCE(json_extract(data, '$.size_bytes'),0)
                 + COALESCE(json_extract(data, '$.poster_bytes'),0)
            ELSE COALESCE(json_extract(data, '$.output_size_bytes'),0) END),0) AS bytes
        FROM documents WHERE workspace_id=? AND kind IN ('media','export') GROUP BY kind
    """, (wid,))
    counts = dict(rows.fetchall())
    return {"uploads": counts.get("media", 0), "exports": counts.get("export", 0)}


def check_quota(conn, wid, additional_bytes):
    if sum(usage(conn, wid).values()) + additional_bytes > quota():
        raise HTTPException(413, "Workspace storage quota exceeded.")


def _path(wid, media_id, suffix):
    if not all(re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", part) for part in (wid, media_id)):
        raise HTTPException(404, "Media unavailable.")
    return data_dir() / "media" / wid / (media_id + suffix)


def source_path(project):
    if project.get("mediaId"):
        media = get("media", project["mediaId"])
        if media["workspace_id"] != project["workspace_id"]:
            raise HTTPException(404, "Media unavailable.")
        path = _path(media["workspace_id"], media["id"], ".video")
        if path.is_file():
            return path
    elif project.get("source") == "sample" and SAMPLE.is_file():
        return SAMPLE
    raise HTTPException(409, "Attach authorized video footage to this project first.")


def _signature(media, asset, expiry):
    msg = f"{media['id']}:{asset}:{expiry}".encode()
    return hmac.new(media["signing_key"].encode(), msg, hashlib.sha256).hexdigest()


def _asset_url(media, asset):
    expiry = int(time.time()) + 6 * 3600
    return f"/api/v1/media/{media['id']}/{asset}?expires={expiry}&signature={_signature(media, asset, expiry)}"


def public_project(project):
    if project.get("mediaId"):
        media = get("media", project["mediaId"])
        return {**project, "mediaStreamUrl": _asset_url(media, "stream"), "thumbnail": _asset_url(media, "thumbnail")}
    return project


def _owned(kind, object_id, user, write=False):
    item = get(kind, object_id)
    require_access(user, item["workspace_id"], write=write)
    return item


def _load(conn, kind, object_id):
    row = conn.execute("SELECT data FROM documents WHERE kind=? AND id=?", (kind, object_id)).fetchone()
    if not row:
        raise HTTPException(404, f"{kind.title()} not found.")
    return json.loads(row["data"])


def _change(conn, kind, data):
    conn.execute("UPDATE documents SET data=?,updated_at=? WHERE kind=? AND id=?",
                 (json.dumps(data), now(), kind, data["id"]))


def _insert(conn, kind, wid, data):
    stamp = now()
    conn.execute("INSERT INTO documents (id,kind,workspace_id,data,created_at,updated_at) VALUES (?,?,?,?,?,?)",
                 (data["id"], kind, wid, json.dumps(data), stamp, stamp))


def _run(args, timeout):
    if not _decoders.acquire(timeout=3):
        raise HTTPException(503, "Video processors are busy. Retry shortly.")
    try:
        return subprocess.run(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL, check=True, timeout=timeout).stdout
    except FileNotFoundError as error:
        raise HTTPException(503, "FFmpeg and ffprobe are required on this server.") from error
    except (subprocess.TimeoutExpired, subprocess.CalledProcessError) as error:
        raise HTTPException(422, "Unable to decode this video within the processing limits.") from error
    finally:
        _decoders.release()


def _probe(path):
    output = _run(["ffprobe", "-v", "error", *INPUT_FLAGS, "-show_entries",
                   "format=format_name,duration:stream=codec_type,width,height", "-of", "json", str(path)], 30)
    info = json.loads(output)
    video = next((s for s in info.get("streams", []) if s.get("codec_type") == "video"), {})
    try:
        duration = float(info["format"]["duration"])
        width, height = int(video["width"]), int(video["height"])
        if not (0 < duration <= 14400 and 0 < width <= 8192 and 0 < height <= 8192 and width * height <= 33554432):
            raise ValueError
    except (TypeError, KeyError, ValueError) as error:
        raise HTTPException(422, "Use a playable video up to four hours and 32 megapixels.") from error
    container = info["format"]["format_name"]
    mime = next((m for f, m in (("mov", "video/mp4"), ("matroska", "video/webm"), ("avi", "video/x-msvideo"),
                                ("ogg", "video/ogg"), ("mpegts", "video/mp2t")) if f in container), "application/octet-stream")
    return {"duration": duration, "width": width, "height": height, "content_type": mime,
            "has_audio": any(s["codec_type"] == "audio" for s in info["streams"])}


def _attach(project_id, source, user=None):
    project = get("project", project_id)
    if project.get("mediaId"):
        raise HTTPException(409, "This project already has media.")
    wid, mid = project["workspace_id"], uid()
    destination = _path(wid, mid, ".video")
    poster = _path(wid, mid, ".jpg")
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=destination.parent) as staging:
        staged = Path(staging) / "video"
        size = 0
        with db() as conn:
            available = quota() - sum(usage(conn, wid).values())
        with staged.open("wb") as output:
            while chunk := source.read(1024 * 1024):
                size += len(chunk)
                if size > upload_limit():
                    raise HTTPException(413, "Video exceeds the upload limit.")
                if size > available:
                    raise HTTPException(413, "Workspace storage quota exceeded.")
                output.write(chunk)
        info = _probe(staged)
        thumb = Path(staging) / "poster.jpg"
        _run(["ffmpeg", "-v", "error", "-nostdin", "-threads", "2", *INPUT_FLAGS, "-i", str(staged), "-map", "0:v:0",
              "-frames:v", "1", "-vf", "scale=480:-2", "-threads", "1", str(thumb)], 60)
        if not thumb.is_file():
            raise HTTPException(422, "Video contains no decodable frame.")
        media = {**info, "id": mid, "workspace_id": wid, "size_bytes": size,
                 "poster_bytes": thumb.stat().st_size, "signing_key": secrets.token_hex(32)}
        try:
            with db() as conn:
                conn.execute("BEGIN IMMEDIATE")
                if user is not None:
                    require_access(user, wid, write=True)
                current = _load(conn, "project", project_id)
                if current.get("mediaId"):
                    raise HTTPException(409, "This project already has media.")
                check_quota(conn, wid, size + media["poster_bytes"])
                _insert(conn, "media", wid, media)
                _change(conn, "project", {**current, "mediaId": mid, "duration": info["duration"], "size": size})
                staged.replace(destination)
                thumb.replace(poster)
        except BaseException:
            destination.unlink(missing_ok=True)
            poster.unlink(missing_ok=True)
            raise
    return {**info, "id": mid, "size_bytes": size, "stream_url": _asset_url(media, "stream"),
            "thumbnail_url": _asset_url(media, "thumbnail")}


def register_media(project_id: str, file: Path):
    """Attach a trusted worker-owned local file. The caller retains the input file."""
    with Path(file).open("rb") as source:
        return _attach(project_id, source)


@router.post("/media/upload")
def upload(project_id: str = Form(...), file: UploadFile = File(...), user: str = Depends(current_user)):
    _owned("project", project_id, user, write=True)
    return _attach(project_id, file.file, user)


@router.get("/media/{media_id}/waveform")
def waveform(media_id: str, user: str = Depends(current_user)):
    media = _owned("media", media_id, user)
    peaks = media.get("peaks")
    if peaks is None and media["has_audio"]:
        path = _path(media["workspace_id"], media_id, ".video")
        raw = _run(["ffmpeg", "-v", "error", "-nostdin", "-threads", "2", *INPUT_FLAGS, "-i", str(path),
                    "-vn", "-ac", "1", "-af", "aeval=abs(val(0))", "-ar", "128", "-t", "14400",
                    "-f", "s16le", "pipe:1"], 120)
        samples = array.array("h")
        samples.frombytes(raw)
        size = max(1, math.ceil(len(samples) / 160))
        levels = [max(map(abs, samples[i:i + size])) for i in range(0, len(samples), size)]
        maximum = max(max(levels, default=0), 1)
        peaks = [round(85 * value / maximum) for value in levels]
        with db() as conn:
            conn.execute("UPDATE documents SET data=json_set(data,'$.peaks',json(?)) WHERE kind='media' AND id=?",
                         (json.dumps(peaks), media_id))
    return {"media_id": media_id, "peaks": peaks or []}


@router.get("/media/{media_id}/{asset}")
def read_asset(media_id: str, asset: str, expires: int, signature: str):
    media = get("media", media_id)
    if (asset not in {"stream", "thumbnail"} or expires <= int(time.time()) or
            not re.fullmatch(r"[a-f0-9]{64}", signature) or
            not hmac.compare_digest(signature, _signature(media, asset, expires))):
        raise HTTPException(403, "Asset link is invalid or expired.")
    is_video = asset == "stream"
    path = _path(media["workspace_id"], media_id, ".video" if is_video else ".jpg")
    if not path.is_file():
        raise HTTPException(404, "Media file unavailable.")
    return FileResponse(path, media_type=media["content_type"] if is_video else "image/jpeg",
                        headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"})


class ProjectCreate(BaseModel):
    workspace_id: str
    title: str = Field(min_length=1, max_length=160)
    source: str = Field(pattern="^(sample|url|upload)$")
    source_url: str | None = Field(default=None, max_length=4096)


def create_project_record(wid: str, title: str, source="upload", source_url=None):
    title = title.strip()
    if not title or len(title) > 160:
        raise HTTPException(422, "Enter a project title up to 160 characters.")
    if source == "url":
        try:
            parsed = urlsplit(source_url or "")
            if parsed.scheme not in ("https", "http") or not parsed.hostname or parsed.username or parsed.password:
                raise ValueError
        except ValueError as error:
            raise HTTPException(422, "Enter an HTTP or HTTPS source URL.") from error
    project = {"title": title, "workspace_id": wid, "creatorId": wid, "source": source, "duration": 0,
               "size": 0, "createdAt": now(), "status": "draft", "thumbnail": ""}
    if source == "sample":
        project.update(duration=_probe(SAMPLE)["duration"], thumbnail="/media/hero.webp", mediaStreamUrl="/media/sample.mp4")
    if source == "url":
        project["sourceUrl"] = source_url
    return put("project", wid, project)


@router.post("/projects")
def create_project(body: ProjectCreate, user: str = Depends(current_user)):
    require_access(user, body.workspace_id, write=True)
    return create_project_record(body.workspace_id, body.title, body.source, body.source_url)


@router.get("/projects")
def projects(workspace_id: str, user: str = Depends(current_user)):
    require_access(user, workspace_id)
    rows = [public_project(p) for p in listing("project", workspace_id)]
    return {"projects": rows, "total": len(rows)}


@router.get("/projects/{project_id}")
def project_detail(project_id: str, user: str = Depends(current_user)):
    return public_project(_owned("project", project_id, user))


@router.patch("/projects/{project_id}")
def edit_project(project_id: str, body: dict, user: str = Depends(current_user)):
    _owned("project", project_id, user, write=True)
    with db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        project = _load(conn, "project", project_id)
        if "title" in body:
            title = body["title"]
            if not isinstance(title, str) or not 1 <= len(title.strip()) <= 160:
                raise HTTPException(422, "Invalid project title.")
            project["title"] = title.strip()
            _change(conn, "project", project)
    return public_project(project)


@router.post("/projects/{project_id}/duplicate")
def duplicate_project(project_id: str, user: str = Depends(current_user)):
    project = _owned("project", project_id, user, write=True)
    with db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        project = _load(conn, "project", project_id)
        duplicate = {**project, "id": uid(), "title": project["title"][:153] + " (copy)",
                     "status": "draft", "createdAt": now(), "errorMessage": None, "latestJob": None}
        _insert(conn, "project", project["workspace_id"], duplicate)
    return public_project(duplicate)


class ClipCreate(BaseModel):
    project_id: str
    title: str = Field(min_length=1, max_length=160)
    hook: str = Field(default="", max_length=2000)
    category: str = Field(default="", max_length=100)
    transcript: str = Field(default="", max_length=100000)
    start: float = Field(ge=0, allow_inf_nan=False)
    end: float = Field(gt=0, allow_inf_nan=False)
    selected: bool = False


def _valid_times(clip, project):
    if not 0 <= clip["start"] < clip["end"] <= project["duration"] + 0.001:
        raise HTTPException(422, "Clip range must fit inside the project.")


@router.post("/clips")
def create_clip(body: ClipCreate, user: str = Depends(current_user)):
    project = _owned("project", body.project_id, user, write=True)
    item = {**body.model_dump(exclude={"project_id"}), "projectId": project["id"], "id": uid(),
            "workspace_id": project["workspace_id"], "thumbnail": project["thumbnail"], "score": 0}
    with db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        _valid_times(item, _load(conn, "project", project["id"]))
        _insert(conn, "clip", project["workspace_id"], item)
    return item


@router.get("/clips")
def clips(workspace_id: str, project_id: str | None = None, user: str = Depends(current_user)):
    require_access(user, workspace_id)
    rows = [clip for clip in listing("clip", workspace_id) if project_id is None or clip["projectId"] == project_id]
    lookup = {p["id"]: p for p in listing("project", workspace_id)}
    for clip in rows:
        project = lookup.get(clip["projectId"])
        if project and project.get("mediaId"):
            clip["thumbnail"] = public_project(project)["thumbnail"]
    return {"clips": rows}


@router.patch("/clips/{clip_id}")
def edit_clip(clip_id: str, body: dict, user: str = Depends(current_user)):
    _owned("clip", clip_id, user, write=True)
    with db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        clip = _load(conn, "clip", clip_id)
        data = {**clip, **{k: body[k] for k in ClipCreate.model_fields if k in body and k != "project_id"}}
        try:
            validated = ClipCreate.model_validate({**data, "project_id": clip["projectId"]})
        except ValidationError as error:
            raise HTTPException(422, "Invalid clip attributes.") from error
        clip.update(validated.model_dump(exclude={"project_id"}))
        _valid_times(clip, _load(conn, "project", clip["projectId"]))
        _change(conn, "clip", clip)
    return clip


def reap_files(wid=None):
    """Unlink files after document deletions commit, including cascading workspace deletes."""
    count = size = 0
    with db() as conn:
        rows = conn.execute("SELECT * FROM media_garbage WHERE (? IS NULL OR workspace_id=?) LIMIT 256",
                            (wid, wid)).fetchall()
        for row in rows:
            wid_path, mid = row["workspace_id"], row["id"]
            if row["kind"] == "media":
                paths = [_path(wid_path, mid, ext) for ext in (".video", ".jpg")]
            else:
                if not re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", mid):
                    continue
                paths = [data_dir() / "exports" / (mid + ".mp4")]
            for path in paths:
                try:
                    length = path.stat().st_size
                    path.unlink()
                    size += length
                except FileNotFoundError:
                    pass
            conn.execute("DELETE FROM media_garbage WHERE id=?", (mid,))
            count += 1
    return count, size


def _delete_clip(conn, wid, clip_id):
    conn.execute("""DELETE FROM documents WHERE workspace_id=? AND (id=? OR
        json_extract(data, '$.clip_id')=? OR json_extract(data, '$.clipId')=?)""",
                 (wid, clip_id, clip_id, clip_id))


@router.delete("/clips/{clip_id}")
def delete_clip(clip_id: str, user: str = Depends(current_user)):
    clip = _owned("clip", clip_id, user, write=True)
    with db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        _delete_clip(conn, clip["workspace_id"], clip_id)
    reap_files(clip["workspace_id"])
    return {"deleted": True}


@router.delete("/projects/{project_id}")
def delete_project(project_id: str, user: str = Depends(current_user)):
    project = _owned("project", project_id, user, write=True)
    wid = project["workspace_id"]
    with db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        project = _load(conn, "project", project_id)
        clips = conn.execute("""SELECT id FROM documents WHERE workspace_id=? AND kind='clip'
                                AND json_extract(data, '$.projectId')=?""", (wid, project_id)).fetchall()
        for row in clips:
            _delete_clip(conn, wid, row["id"])
        conn.execute("""DELETE FROM documents WHERE workspace_id=? AND (id=? OR
            json_extract(data, '$.project_id')=? OR json_extract(data, '$.projectId')=?)""",
                     (wid, project_id, project_id, project_id))
        mid = project.get("mediaId")
        if mid:
            conn.execute("""DELETE FROM documents WHERE kind='media' AND id=? AND workspace_id=?
                AND NOT EXISTS (SELECT 1 FROM documents WHERE kind='project' AND workspace_id=?
                                AND json_extract(data, '$.mediaId')=?)""", (mid, wid, wid, mid))
    reap_files(wid)
    return {"deleted": True}


@router.get("/storage/summary")
def storage_summary(workspace_id: str, user: str = Depends(current_user)):
    require_access(user, workspace_id)
    with db() as conn:
        breakdown = usage(conn, workspace_id)
    fields = ("id", "title", "source", "status", "size", "mediaId")
    projects = [{k: p[k] for k in fields if k in p} for p in listing("project", workspace_id)]
    return {"used_bytes": sum(breakdown.values()), "quota_bytes": quota(), "provider": "filesystem",
            "breakdown": breakdown, "projects": projects}


@router.post("/storage/cleanup")
def cleanup(workspace_id: str, user: str = Depends(current_user)):
    require_access(user, workspace_id, write=True)
    # Only unreferenced media are eligible, including artifacts of interrupted imports.
    with db() as conn:
        conn.execute("""DELETE FROM documents AS media WHERE kind='media' AND workspace_id=? AND
                    NOT EXISTS (SELECT 1 FROM documents AS p WHERE p.kind='project' AND
                                p.workspace_id=media.workspace_id AND json_extract(p.data,'$.mediaId')=media.id)""",
                     (workspace_id,))
    count, reclaimed = reap_files(workspace_id)
    return {"cleaned_records": count, "reclaimed_bytes": reclaimed}
