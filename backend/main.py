"""Run from the repository root with uvicorn backend.main:app."""
import asyncio
import os
from contextlib import asynccontextmanager, suppress

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from . import analysis, core, identity, live, projects, render, reporting, social

modules = (identity, core, projects, analysis, render, live, social, reporting)


def initialize():
    for module in modules:
        module.init()


@asynccontextmanager
async def lifespan(_app):
    initialize()
    yield


app = FastAPI(title="KLYPSE Studio API", version="1.0", lifespan=lifespan)
origins = [url.strip().rstrip("/") for url in os.getenv("KLYPSE_WEB_ORIGINS", "http://localhost:3000,http://127.0.0.1:3000").split(",") if url.strip()]


class BodyLimit:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        limit = projects.upload_limit() + 65536 if scope["path"] == "/api/v1/media/upload" else 2 * 1024**2
        size = 0
        headers = dict(scope["headers"])
        length = headers.get(b"content-length", b"0")
        normalized_length = length.lstrip(b"0") or b"0"
        maximum = str(limit).encode()
        if not length.isdigit() or (len(normalized_length), normalized_length) > (len(maximum), maximum):
            return await JSONResponse({"detail": "Request body exceeds limit."}, 413)(scope, receive, send)

        async def limited():
            nonlocal size
            message = await receive()
            size += len(message.get("body", b""))
            if size > limit:
                raise HTTPException(413, "Request body exceeds limit.")
            return message
        await self.app(scope, limited, send)


app.add_middleware(BodyLimit)
app.add_middleware(CORSMiddleware, allow_origins=origins, allow_methods=["GET","POST","PUT","PATCH","DELETE"], allow_headers=["Content-Type","Authorization"])
for component in modules:
    if hasattr(component, "router"):
        app.include_router(component.router, prefix="/api/v1")


@app.get("/health")
def health():
    with core.db() as conn:
        conn.execute("SELECT 1 FROM users LIMIT 1")
    return {"status": "ok"}


@app.get("/ready")
def ready():
    health()
    if not core.worker_ready():
        raise HTTPException(503, "Waiting for the background worker.")
    return {"status": "ready"}


def revision(user, wid):
    identity.require_access(user, wid)
    with core.db() as conn:
        row = conn.execute("SELECT revision FROM revisions WHERE workspace_id=?", (wid,)).fetchone()
        return row[0] if row else 0


@app.websocket("/api/v1/ws")
async def changes(ws: WebSocket, workspace_id: str):
    origin = ws.headers.get("origin")
    if origin and origin not in origins:
        await ws.close(code=1008)
        return
    await ws.accept()
    try:
        auth = await asyncio.wait_for(ws.receive_json(), timeout=5)
        token = auth["access_token"]
        if not isinstance(token, str) or len(token) > 8192:
            raise ValueError()
        user = await run_in_threadpool(identity.authenticate_token, token)
        previous = None
        while True:
            value = await run_in_threadpool(revision, user, workspace_id)
            if value != previous:
                await ws.send_json({"type": "workspace_changed", "workspace_id": workspace_id})
                previous = value
            # A heartbeat detects closed sockets and expires revoked sessions.
            await ws.send_json({"type": "heartbeat"})
            await asyncio.sleep(4)
            user = await run_in_threadpool(identity.authenticate_token, token)
    except WebSocketDisconnect:
        return
    except (HTTPException, TimeoutError, ValueError, KeyError, TypeError):
        # Signing out can revoke the session and disconnect the socket in either order.
        with suppress(WebSocketDisconnect):
            await ws.close(code=1008)
