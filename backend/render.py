"""Immutable edit versions and durable FFmpeg renders for a shared studio."""

import json
import math
import os
import re
import selectors
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Literal
from urllib.parse import quote, urlsplit

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field, ValidationError

from .core import data_dir, db, get, listing, now, put, seal, uid, unseal
from .identity import current_user, require_access
from .projects import check_quota, source_path

router = APIRouter()
RATIOS = {"9:16": (9, 16), "16:9": (16, 9), "1:1": (1, 1), "4:5": (4, 5)}
LEASE = 120


def init():
    (data_dir() / "exports").mkdir(parents=True, exist_ok=True)


class CaptionStyle(BaseModel):
    preset: Literal["minimal", "creator", "dynamic"] = "dynamic"
    enabled: bool = True
    font: Literal["Geist", "Georgia", "Monospace"] = "Geist"
    size: int = Field(28, ge=5, le=120)
    weight: int = Field(700, ge=100, le=1000)
    color: str = Field("#ffffff", pattern=r"^#[0-9a-fA-F]{6}$")
    highlight: str = Field("#dcf66b", pattern=r"^#[0-9a-fA-F]{6}$")
    position: Literal["top", "middle", "bottom"] = "bottom"
    alignment: Literal["left", "center", "right"] = "center"
    background: bool = False
    outline: bool = False
    shadow: bool = True


class Edit(BaseModel):
    title: str = Field(min_length=1, max_length=300)
    hook: str = Field("", max_length=4000)
    start_time: float = Field(ge=0, allow_inf_nan=False)
    end_time: float = Field(gt=0, allow_inf_nan=False)
    aspect_ratio: Literal["9:16", "16:9", "4:5", "1:1"] = "9:16"
    crop_mode: Literal["center", "fit", "blur", "smart"] = "center"
    position_x: float = Field(50, ge=0, le=100)
    position_y: float = Field(50, ge=0, le=100)
    safe_zone: bool = True
    volume: float = Field(100, ge=0, le=100)
    muted: bool = False
    caption_text: str = Field("", max_length=40000)
    caption_style: CaptionStyle = Field(default_factory=CaptionStyle)


class ExportSpec(BaseModel):
    clip_id: str
    resolution: Literal["360p", "480p", "720p", "1080p"] = "1080p"
    quality: Literal["low", "medium", "high"] = "high"
    format: Literal["mp4"] = "mp4"


def _authorized(kind, item_id, user, write=False):
    doc = get(kind, item_id)
    require_access(user, doc["workspace_id"], write)
    return doc


def _versions(clip):
    return sorted(
        (
            v
            for v in listing("edit_version", clip["workspace_id"])
            if v["clip_id"] == clip["id"]
        ),
        key=lambda v: v["version_number"],
        reverse=True,
    )


def _apply(clip, version):
    clip.update(
        title=version["title"],
        hook=version["hook"],
        start=version["start_time"],
        end=version["end_time"],
        active_version_id=version["id"],
        settings={
            "aspect": version["aspect_ratio"],
            "crop": version["crop_mode"],
            "positionX": version["position_x"],
            "positionY": version["position_y"],
            "safeZone": version["safe_zone"],
            "volume": version["volume"],
            "muted": version["muted"],
            "caption": version["caption_text"],
            "captionStyle": version["caption_style"],
        },
    )
    put("clip", clip["workspace_id"], clip)


@router.get("/editor/{clip_id}")
def load_editor(clip_id: str, user: str = Depends(current_user)):
    clip = _authorized("clip", clip_id, user)
    active = clip.get("active_version_id")
    return {
        "clip": clip,
        "active_version": get("edit_version", active) if active else None,
    }


@router.put("/editor/{clip_id}")
def save_editor(clip_id: str, body: Edit, user: str = Depends(current_user)):
    _authorized("clip", clip_id, user, True)
    with db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        clip = get("clip", clip_id)
        project = get("project", clip["projectId"])
        if (
            body.end_time <= body.start_time
            or body.end_time > project["duration"] + 0.04
        ):
            raise HTTPException(422, "Select a nonempty interval within the source")
        count = conn.execute(
            "SELECT COUNT(*) FROM documents WHERE kind='edit_version' AND json_extract(data,'$.clip_id')=?",
            (clip_id,),
        ).fetchone()[0]
        version = dict(
            body.model_dump(),
            id=uid(),
            workspace_id=clip["workspace_id"],
            clip_id=clip_id,
            created_at=now(),
            version_number=count + 1,
        )
        put("edit_version", version["workspace_id"], version)
        _apply(clip, version)
    return {"saved": True, "version": version}


@router.get("/editor/{clip_id}/versions")
def versions(clip_id: str, user: str = Depends(current_user)):
    clip = _authorized("clip", clip_id, user)
    return {
        "active_version_id": clip.get("active_version_id"),
        "versions": _versions(clip),
    }


@router.post("/editor/{clip_id}/versions/{version_id}/restore")
def restore(clip_id: str, version_id: str, user: str = Depends(current_user)):
    _authorized("clip", clip_id, user, True)
    with db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        clip = get("clip", clip_id)
        version = get("edit_version", version_id)
        if (
            version["clip_id"] != clip_id
            or version["workspace_id"] != clip["workspace_id"]
        ):
            raise HTTPException(404, "Version unavailable")
        _apply(clip, version)
    return {"restored": True, "version": version}


def _output(job):
    return data_dir() / "exports" / (job["id"] + ".mp4")


def _signed(job, seconds):
    payload = json.dumps(["export-download", job["id"], int(time.time()) + seconds])
    return (
        f"/api/v1/exports/{job['id']}/download?ticket={quote(seal(payload), safe='')}"
    )


def _complete_job(clip_id, wid):
    jobs = sorted(
        listing("export", wid), key=lambda job: job["created_at"], reverse=True
    )
    for job in jobs:
        if (
            job["clip_id"] == clip_id
            and job["status"] == "completed"
            and _output(job).is_file()
        ):
            return job
    raise HTTPException(409, "Render this clip before publishing")


def published_artifact(clip_id, workspace_id):
    return _output(_complete_job(clip_id, workspace_id))


def artifact_url(clip_id, workspace_id):
    base = os.getenv("KLYPSE_PUBLIC_API_URL", "").rstrip("/")
    if urlsplit(base).scheme != "https" or not urlsplit(base).hostname:
        raise HTTPException(
            503, "Configure the public HTTPS API URL for provider downloads"
        )
    return base + _signed(_complete_job(clip_id, workspace_id), 26 * 3600)


def _public(job):
    fields = {k: v for k, v in job.items() if k not in {"plan", "worker", "lease"}}
    fields["download_url"] = (
        _signed(job, 3600) if job["status"] == "completed" else None
    )
    return fields


@router.get("/exports")
def exports(workspace_id: str, user: str = Depends(current_user)):
    require_access(user, workspace_id)
    jobs = sorted(
        listing("export", workspace_id), key=lambda j: j["created_at"], reverse=True
    )
    return {"exports": [_public(job) for job in jobs]}


@router.post("/exports", status_code=201)
def enqueue(body: ExportSpec, user: str = Depends(current_user)):
    with db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        clip = _authorized("clip", body.clip_id, user, True)
        try:
            return _enqueue_snapshot(body, clip)
        except ValidationError:
            raise HTTPException(
                422, "Check the clip trim and caption settings"
            ) from None


def _enqueue_snapshot(body, clip):
    from .analysis import clip_captions, crop_points

    project = get("project", clip["projectId"])
    if project["workspace_id"] != clip["workspace_id"]:
        raise HTTPException(404, "Media unavailable")
    source_path(project)
    version_id = clip.get("active_version_id")
    version = (
        get("edit_version", version_id)
        if version_id
        else Edit(
            title=clip["title"],
            hook=clip.get("hook", ""),
            start_time=clip["start"],
            end_time=clip["end"],
            caption_text=clip.get("transcript", ""),
        ).model_dump()
    )
    start, end = version["start_time"], version["end_time"]
    if not 0 <= start < end <= project["duration"] + 0.04:
        raise HTTPException(422, "Clip bounds exceed the source")
    cap = clip_captions(clip)
    segments = cap.get("segments", [])
    if cap.get("track"):
        track = cap["track"]
        version["caption_style"] = CaptionStyle(
            **{**track.get("style", {}), "enabled": track.get("enabled", True)}
        ).model_dump()
    job = dict(
        body.model_dump(),
        id=uid(),
        workspace_id=clip["workspace_id"],
        clip_title=clip["title"],
        edit_version_id=version_id,
        status="queued",
        progress=0,
        output_size_bytes=0,
        output_duration=0,
        error_message=None,
        created_at=now(),
        completed_at=None,
        plan={
            "project_id": project["id"],
            "media_id": project.get("mediaId"),
            "edit": version,
            "segments": segments,
            "points": crop_points(clip) if version["crop_mode"] == "smart" else [],
        },
    )
    put("export", job["workspace_id"], job)
    return _public(job)


@router.get("/exports/{job_id}")
def get_export(job_id: str, user: str = Depends(current_user)):
    return _public(_authorized("export", job_id, user))


@router.get("/exports/{job_id}/download")
def download(job_id: str, ticket: str):
    try:
        action, item, expires = json.loads(unseal(ticket))
        if action != "export-download" or item != job_id or expires <= time.time():
            raise ValueError()
    except Exception:
        raise HTTPException(403, "Download link is invalid or expired") from None
    job = get("export", job_id)
    if job["status"] != "completed" or not _output(job).is_file():
        raise HTTPException(404, "Export unavailable")
    return FileResponse(
        _output(job),
        media_type="video/mp4",
        filename=f"klypse-{job_id}.mp4",
        headers={
            "Cache-Control": "private, no-store",
            "Referrer-Policy": "no-referrer",
        },
    )


def _transition(job_id, user, allowed, status):
    _authorized("export", job_id, user, True)
    with db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        job = get("export", job_id)
        if job["status"] not in allowed:
            raise HTTPException(409, "This export has already changed state")
        job.update(status=status, progress=0, error_message=None, worker=None, lease=0)
        put("export", job["workspace_id"], job)
    return _public(job)


@router.post("/exports/{job_id}/retry")
def retry(job_id: str, user: str = Depends(current_user)):
    return _transition(job_id, user, {"failed", "cancelled"}, "queued")


@router.post("/exports/{job_id}/cancel")
def cancel(job_id: str, user: str = Depends(current_user)):
    return _transition(job_id, user, {"queued", "processing"}, "cancelled")


@router.delete("/exports/{job_id}")
def delete(job_id: str, user: str = Depends(current_user)):
    _authorized("export", job_id, user, True)
    with db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        job = get("export", job_id)
        conn.execute("DELETE FROM documents WHERE id=? AND kind='export'", (job_id,))
        _output(job).unlink(missing_ok=True)
    return {"deleted": True}


def _claim():
    with db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            """SELECT data FROM documents WHERE kind='export'
            AND (json_extract(data,'$.status')='queued' OR
                 (json_extract(data,'$.status')='processing' AND json_extract(data,'$.lease')<?))
            ORDER BY created_at LIMIT 1""",
            (time.time(),),
        ).fetchone()
        if row:
            job = json.loads(row["data"])
            job.update(
                worker=uid(), progress=0, status="processing", lease=time.time() + LEASE
            )
            put("export", job["workspace_id"], job)
            return job
    return None


class Superseded(Exception):
    pass


def _update(job, changes, output=None):
    with db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        current = get("export", job["id"])
        if current["status"] != "processing" or current["worker"] != job["worker"]:
            raise Superseded()
        if output:
            check_quota(conn, job["workspace_id"], output.stat().st_size)
            output.replace(_output(job))
        current.update(changes, lease=time.time() + LEASE)
        put("export", current["workspace_id"], current)


def _ass_time(t):
    ticks = max(0, round(float(t) * 100))
    return f"{ticks//360000}:{ticks//6000%60:02}:{ticks//100%60:02}.{ticks%100:02}"


def _color(hex_value):
    h = hex_value.lstrip("#")
    return f"&H00{h[4:6]}{h[2:4]}{h[0:2]}"


def _captions(path, plan, w, h):
    edit = plan["edit"]
    style = CaptionStyle(**edit["caption_style"])
    if not style.enabled:
        return False
    start, end = edit["start_time"], edit["end_time"]
    segments = plan["segments"] or [
        {"start_time": start, "end_time": end, "text": edit["caption_text"]}
    ]
    font = {
        "Georgia": "DejaVu Serif",
        "Geist": "DejaVu Sans",
        "Monospace": "DejaVu Sans Mono",
    }[style.font]
    align = (
        1
        + ["left", "center", "right"].index(style.alignment)
        + 3 * ["bottom", "middle", "top"].index(style.position)
    )
    size = max(10, round(style.size * w / 300))
    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {w}
PlayResY: {h}
WrapStyle: 0
[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Main,{font},{size},{_color(style.color)},{_color(style.highlight)},&H80202020,&H80000000,{-int(style.weight>=600)},0,0,0,100,100,0,0,{3 if style.background else 1},{2 if style.outline or style.background else 0},{2 if style.shadow else 0},{align},{w//16},{w//16},{h//12},1
[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    events = []
    for s in segments:
        a, b = max(start, s["start_time"]), min(end, s["end_time"])
        words = re.sub(r"[\x00-\x1f\\{}]", " ", s["text"]).split()
        if a >= b or not words:
            continue
        for i in range(0, len(words), 6):
            line = " ".join(words[i : i + 6])
            t0 = a - start + (b - a) * i / len(words)
            t1 = a - start + (b - a) * min(i + 6, len(words)) / len(words)
            events.append(
                f"Dialogue: 0,{_ass_time(t0)},{_ass_time(t1)},Main,,0,0,0,,{line}\n"
            )
    path.write_text(header + "".join(events), encoding="utf-8")
    return bool(events)


def _axis(points, axis, default, start, end):
    selected = [p for p in points if start <= p["at"] <= end]
    if not selected:
        return f"{default/100:.5f}"
    # Keep filter expressions bounded even for long clips.
    samples = selected[:: max(1, math.ceil(len(selected) / 48))]
    expr = f"{max(0,min(100,samples[-1][axis]))/100:.5f}"
    for left, right in reversed(list(zip(samples, samples[1:]))):
        t0, t1 = left["at"] - start, right["at"] - start
        if t1 <= t0:
            continue
        x0, x1 = (max(0, min(100, p[axis])) / 100 for p in (left, right))
        expr = f"if(lt(t,{t1:.3f}),{x0:.5f}+({x1-x0:.5f})*clip((t-{t0:.3f})/{t1-t0:.3f},0,1),{expr})"
    return expr


def _command(job, source, directory):
    plan, edge = job["plan"], int(job["resolution"][:-1])
    edit = plan["edit"]
    a, b = RATIOS[edit["aspect_ratio"]]
    w, h = round(edge * a / min(a, b) / 2) * 2, round(edge * b / min(a, b) / 2) * 2
    base = f"scale={w}:{h}:force_original_aspect_ratio="
    fit = base + "decrease:force_divisible_by=2,setsar=1"
    fill = base + "increase:force_divisible_by=2,setsar=1"
    if edit["crop_mode"] == "fit":
        graph = f"[0:v]{fit},pad={w}:{h}:(ow-iw)/2:(oh-ih)/2"
    elif edit["crop_mode"] == "blur":
        graph = f"[0:v]split[bg][fg];[bg]{fill},crop={w}:{h},gblur=sigma=18[back];[fg]{fit}[front];[back][front]overlay=(W-w)/2:(H-h)/2"
    else:
        x, y = (
            _axis(
                plan["points"],
                axis,
                edit["position_" + axis],
                edit["start_time"],
                edit["end_time"],
            )
            for axis in ("x", "y")
        )
        if plan["points"] and edit["crop_mode"] == "smart":
            graph = f"[0:v]{fill},crop={w}:{h}:x='clip(iw*({x})-ow/2,0,iw-ow)':y='clip(ih*({y})-oh/2,0,ih-oh)'"
        else:
            graph = f"[0:v]{fill},crop={w}:{h}:x='(iw-ow)*({x})':y='(ih-oh)*({y})'"
    if _captions(directory / "captions.ass", plan, w, h):
        graph += ",ass=captions.ass"
    duration = edit["end_time"] - edit["start_time"]
    args = [
        "ffmpeg",
        "-nostdin",
        "-hide_banner",
        "-loglevel",
        "error",
        "-progress",
        "pipe:1",
        "-protocol_whitelist",
        "file,pipe",
        "-format_whitelist",
        "mov,matroska,webm,avi,ogg,mpegts",
        "-threads",
        "2",
        "-ss",
        str(edit["start_time"]),
        "-i",
        str(source),
        "-t",
        str(duration),
        "-filter_complex_threads",
        "1",
        "-filter_complex",
        graph + ",format=yuv420p[v]",
        "-map",
        "[v]",
    ]
    if edit["muted"]:
        args += ["-an"]
    else:
        args += [
            "-map",
            "0:a:0?",
            "-af",
            f"volume={edit['volume']/100:.3f}",
            "-c:a",
            "aac",
            "-b:a",
            "128k",
        ]
    return args + [
        "-c:v",
        "libx264",
        "-threads",
        "2",
        "-preset",
        "veryfast",
        "-crf",
        {"high": "18", "medium": "23", "low": "28"}[job["quality"]],
        "-movflags",
        "+faststart",
        "render.mp4",
    ]


def _render(job):
    project = get("project", job["plan"]["project_id"])
    if (
        project["workspace_id"] != job["workspace_id"]
        or project.get("mediaId") != job["plan"]["media_id"]
    ):
        raise ValueError("Source footage has changed; queue a new export")
    source = source_path(project).resolve()
    edit = job["plan"]["edit"]
    duration = edit["end_time"] - edit["start_time"]
    with tempfile.TemporaryDirectory(dir=data_dir() / "exports") as tmp:
        directory = Path(tmp)
        # Read progress as raw chunks so buffered I/O cannot hide FFmpeg updates.
        with tempfile.TemporaryFile() as errors, selectors.DefaultSelector() as selector:
            proc = subprocess.Popen(
                _command(job, source, directory),
                cwd=tmp,
                stdout=subprocess.PIPE,
                stderr=errors,
            )
            try:
                selector.register(proc.stdout, selectors.EVENT_READ)
                started = last_update = time.monotonic()
                progress, pending = 0, b""
                while proc.poll() is None:
                    if selector.select(timeout=1):
                        pending += os.read(proc.stdout.fileno(), 4096)
                        *lines, pending = pending.split(b"\n")
                        for line in lines:
                            if line.startswith(b"out_time_us="):
                                value = line.partition(b"=")[2]
                                if value.isdigit():
                                    progress = min(
                                        99, int(int(value) / 10000 / duration)
                                    )
                    elapsed = time.monotonic()
                    if elapsed - last_update >= 1:
                        output = directory / "render.mp4"
                        if output.exists():
                            with db() as conn:
                                check_quota(
                                    conn, job["workspace_id"], output.stat().st_size
                                )
                        _update(job, {"progress": progress})
                        last_update = elapsed
                    if elapsed - started > max(120, 4 * duration + 60):
                        raise ValueError("Render exceeded its time limit")
                if proc.returncode:
                    raise ValueError(
                        "FFmpeg could not render the source with these settings"
                    )
            finally:
                if proc.poll() is None:
                    proc.kill()
                proc.wait()
                proc.stdout.close()
        output = directory / "render.mp4"
        # ffprobe verifies a real video stream and reports actual encoded duration.
        probe = subprocess.run(
            [
                "ffprobe",
                "-v",
                "error",
                "-select_streams",
                "v:0",
                "-show_entries",
                "stream=codec_name:format=duration",
                "-of",
                "json",
                str(output),
            ],
            check=True,
            capture_output=True,
            timeout=20,
        )
        metadata = json.loads(probe.stdout)
        if not metadata["streams"]:
            raise ValueError("Rendered file contains no video")
        _update(
            job,
            {
                "status": "completed",
                "progress": 100,
                "completed_at": now(),
                "output_duration": float(metadata["format"]["duration"]),
                "output_size_bytes": output.stat().st_size,
            },
            output,
        )


def process_one():
    job = _claim()
    if not job:
        return False
    try:
        _render(job)
    except Superseded:
        pass
    except Exception as exc:
        detail = exc.detail if isinstance(exc, HTTPException) else str(exc)
        try:
            _update(job, {"status": "failed", "error_message": str(detail)[:400]})
        except (Superseded, HTTPException):
            pass
    return True
