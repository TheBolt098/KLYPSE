"""Shared durable state for the API and its worker."""
import json
import os
import sqlite3
import tempfile
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from threading import local

from cryptography.fernet import Fernet
from fastapi import HTTPException

_local = local()


def uid():
    return str(uuid.uuid4())


def now():
    return datetime.now(timezone.utc).isoformat()


def data_dir():
    root = Path(os.getenv("KLYPSE_DATA_DIR", "backend/var")).resolve()
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    return root


@contextmanager
def db():
    active = getattr(_local, "connection", None)
    if active is not None:
        yield active
        return
    conn = sqlite3.connect(data_dir() / "studio.sqlite3", timeout=20)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    _local.connection = conn
    try:
        with conn:
            yield conn
    finally:
        _local.connection = None
        conn.close()


def init_schema(sql):
    with db() as conn:
        conn.executescript(sql)


def init():
    init_schema("""
    PRAGMA journal_mode=WAL;
    CREATE TABLE IF NOT EXISTS documents(
        id TEXT PRIMARY KEY, kind TEXT NOT NULL, workspace_id TEXT NOT NULL
        REFERENCES workspaces(id) ON DELETE CASCADE, data TEXT NOT NULL,
        created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
    CREATE INDEX IF NOT EXISTS doc_lookup ON documents(workspace_id,kind);
    CREATE TABLE IF NOT EXISTS revisions(workspace_id TEXT PRIMARY KEY REFERENCES workspaces(id) ON DELETE CASCADE, revision INTEGER NOT NULL);
    CREATE TABLE IF NOT EXISTS notification_reads(user_id TEXT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE, read_at TEXT NOT NULL);
    """)
    for operation in ("INSERT", "UPDATE", "DELETE"):
        ref = "OLD" if operation == "DELETE" else "NEW"
        init_schema(f"""CREATE TRIGGER IF NOT EXISTS revision_{operation} AFTER {operation} ON documents
          WHEN EXISTS (SELECT 1 FROM workspaces WHERE id={ref}.workspace_id)
          BEGIN INSERT INTO revisions VALUES({ref}.workspace_id,1) ON CONFLICT(workspace_id)
          DO UPDATE SET revision=revision+1; END;""")


def put(kind, wid, data):
    stamp = now()
    identifier = data.get("id") or uid()
    record = {**data, "workspace_id": wid, "id": identifier}
    with db() as conn:
        changed = conn.execute("""INSERT INTO documents VALUES(?,?,?,?,?,?)
          ON CONFLICT(id) DO UPDATE SET data=excluded.data,updated_at=excluded.updated_at
          WHERE kind=excluded.kind AND workspace_id=excluded.workspace_id""",
          (identifier, kind, wid, json.dumps(record, allow_nan=False), stamp, stamp))
        if not changed.rowcount:
            raise HTTPException(409, "The identifier is already in use.")
    return record


def get(kind, identifier):
    with db() as conn:
        row = conn.execute("SELECT data FROM documents WHERE kind=? AND id=?", (kind, identifier)).fetchone()
    if row is None:
        raise HTTPException(404, "Record unavailable.")
    return json.loads(row[0])


def listing(kind, wid):
    with db() as conn:
        return [json.loads(r[0]) for r in conn.execute(
            "SELECT data FROM documents WHERE kind=? AND workspace_id=? ORDER BY created_at DESC", (kind, wid))]


def remove(kind, identifier):
    with db() as conn:
        conn.execute("DELETE FROM documents WHERE kind=? AND id=?", (kind, identifier))


def worker_ready():
    """The API and worker share this volume, including across separate containers."""
    marker = data_dir() / "worker.heartbeat"
    try:
        age = time.time() - marker.stat().st_mtime
    except FileNotFoundError:
        return False
    return 0 <= age < 20


def _cipher():
    configured = os.environ.get("KLYPSE_ENCRYPTION_KEY")
    if configured:
        return Fernet(configured.encode())
    path = data_dir() / "encryption.key"
    if not path.exists():
        # Publish a complete key atomically across simultaneous API/worker starts.
        with tempfile.NamedTemporaryFile(dir=path.parent) as candidate:
            candidate.write(Fernet.generate_key())
            candidate.flush()
            try:
                os.link(candidate.name, path)
            except FileExistsError:
                pass
    return Fernet(path.read_bytes())


def seal(value: str) -> str:
    return _cipher().encrypt(value.encode()).decode()


def unseal(value: str) -> str:
    return _cipher().decrypt(value.encode()).decode()
