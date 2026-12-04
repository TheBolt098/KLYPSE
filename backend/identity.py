"""Accounts, revocable sessions and workspace membership for the studio API."""

import hashlib
import hmac
import json
import os
import secrets
import smtplib
import sqlite3
import ssl
import time
from email.message import EmailMessage
from typing import Annotated, Literal
from uuid import UUID

import httpx
from fastapi import APIRouter, Depends, Header, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from .core import db, init_schema, uid

router = APIRouter()
Text = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=128)
]
Password = Annotated[str, Field(min_length=8, max_length=256)]
Token = Annotated[str, Field(min_length=1, max_length=4096)]
Email = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        min_length=3,
        max_length=254,
        pattern=r"^[^\s@<>]+@[^\s@<>]+\.[^\s@<>]+$",
    ),
]


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class EmailBody(Model):
    email: Email


class Login(EmailBody):
    password: Password


class Registration(Login):
    display_name: Text


class Refresh(Model):
    refresh_token: Token


class Reset(Model):
    token: Token
    new_password: Password


class Profile(Model):
    display_name: Text | None = None
    email: Email | None = None
    active_workspace_id: Text | None = None


class WorkspacePatch(Model):
    name: Text | None = None
    avatar: Annotated[str, Field(min_length=1, max_length=8)] | None = None
    color: Annotated[str, Field(pattern=r"^#[0-9a-fA-F]{6}$")] | None = None
    language: Text | None = None
    caption_style: Text | None = None
    aspect_ratio: Literal["9:16", "1:1", "16:9", "4:5"] | None = None
    clip_duration: int | None = Field(None, gt=0, le=3600)
    ai_preference: Text | None = None
    publishing_preference: Text | None = None


class WorkspaceNew(WorkspacePatch):
    name: Text


class Invite(EmailBody):
    role: Literal["viewer", "editor"]


class Accept(Model):
    token: Token


class Preferences(Model):
    theme: Literal["light", "dark", "system"] | None = None
    reducedMotion: bool | None = None
    notifyProjects: bool | None = None
    notifyPublishing: bool | None = None
    language: Text | None = None
    ratio: Literal["9:16", "1:1", "16:9", "4:5"] | None = None
    remember: bool | None = None
    speechModel: Text | None = None
    speechLanguage: Text | None = None


def init():
    init_schema("""
    CREATE TABLE IF NOT EXISTS users (
        id TEXT PRIMARY KEY, email TEXT NOT NULL UNIQUE COLLATE NOCASE, display_name TEXT NOT NULL,
        password_hash TEXT, active_workspace_id TEXT, preferences TEXT NOT NULL DEFAULT '{}'
    );
    CREATE TABLE IF NOT EXISTS workspaces (
        id TEXT PRIMARY KEY, owner_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        settings TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS memberships (
        workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
        user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        role TEXT NOT NULL CHECK(role IN ('owner','editor','viewer')), PRIMARY KEY(workspace_id,user_id)
    );
    CREATE TABLE IF NOT EXISTS sessions (
        access_hash TEXT PRIMARY KEY, refresh_hash TEXT UNIQUE NOT NULL,
        user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE, expires INTEGER NOT NULL,
        refresh_expires INTEGER NOT NULL
    );
    CREATE TABLE IF NOT EXISTS recovery (
        user_id TEXT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE, token_hash TEXT UNIQUE NOT NULL,
        expires INTEGER NOT NULL
    );
    CREATE TABLE IF NOT EXISTS invitations (
        workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE, email TEXT NOT NULL COLLATE NOCASE,
        role TEXT NOT NULL, token_hash TEXT UNIQUE NOT NULL, expires INTEGER NOT NULL,
        PRIMARY KEY(workspace_id,email)
    );
    CREATE TABLE IF NOT EXISTS auth_rate (bucket TEXT PRIMARY KEY, count INTEGER NOT NULL, expires INTEGER NOT NULL);
    """)


def _digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def _throttle(request, action, limit):
    key = _digest(action + ":" + (request.client.host if request.client else "unknown"))
    now = int(time.time())
    with db() as c:
        c.execute("DELETE FROM auth_rate WHERE expires<=?", (now,))
        row = c.execute(
            """INSERT INTO auth_rate VALUES(?,1,?) ON CONFLICT(bucket) DO UPDATE
            SET count=count+1 RETURNING count,expires""",
            (key, now + 300),
        ).fetchone()
    if row["count"] > limit:
        raise HTTPException(
            429,
            "Too many requests. Try again later.",
            headers={"Retry-After": str(row["expires"] - now)},
        )


def _password(password, salt=None):
    salt = salt or secrets.token_hex(16)
    key = hashlib.scrypt(
        password.encode(),
        salt=bytes.fromhex(salt),
        n=2**15,
        r=8,
        p=1,
        maxmem=64 * 1024**2,
    )
    return salt + ":" + key.hex()


def _workspace(c, user, settings):
    wid = uid()
    values = {
        "name": "My studio",
        "color": "#dcf66b",
        "language": "English",
        "captionStyle": "Dynamic",
        "aspectRatio": "9:16",
        "clipDuration": 30,
        "aiPreference": "Balanced",
        "publishingPreference": "Manual review",
    }
    values.update(settings)
    values.setdefault("avatar", values["name"][:1].upper())
    c.execute("INSERT INTO workspaces VALUES(?,?,?)", (wid, user, json.dumps(values)))
    c.execute("INSERT INTO memberships VALUES(?,?,'owner')", (wid, user))
    c.execute("UPDATE users SET active_workspace_id=? WHERE id=?", (wid, user))
    return {"id": wid, **values, "role": "owner"}


def _spaces(c, user):
    rows = c.execute(
        """SELECT w.id,w.settings,m.role FROM memberships m JOIN workspaces w ON w.id=m.workspace_id
        WHERE m.user_id=? ORDER BY w.rowid""",
        (user,),
    )
    return [
        {"id": r["id"], **json.loads(r["settings"]), "role": r["role"]} for r in rows
    ]


def _bundle(c, user):
    row = c.execute("SELECT * FROM users WHERE id=?", (user,)).fetchone()
    if not row:
        raise HTTPException(401, "Account no longer exists.")
    spaces = _spaces(c, user)
    active = row["active_workspace_id"]
    if active not in {s["id"] for s in spaces}:
        active = spaces[0]["id"] if spaces else None
    return {
        "id": user,
        "display_name": row["display_name"],
        "email": row["email"],
        "active_workspace_id": active,
        "preferences": json.loads(row["preferences"]),
        "workspaces": spaces,
    }


def _session(c, user):
    access = "ka_" + secrets.token_urlsafe(32)
    refresh = "kr_" + secrets.token_urlsafe(48)
    now = int(time.time())
    c.execute("DELETE FROM sessions WHERE refresh_expires<=?", (now,))
    c.execute(
        "INSERT INTO sessions VALUES(?,?,?,?,?)",
        (_digest(access), _digest(refresh), user, now + 900, now + 30 * 86400),
    )
    return {"access_token": access, "refresh_token": refresh, "user": _bundle(c, user)}


def _supabase():
    return os.environ.get("SUPABASE_URL", "").rstrip("/")


def _local_only():
    if _supabase():
        raise HTTPException(
            409, "Use your configured Supabase identity provider for this operation."
        )


def authenticate_token(token: str) -> str:
    if not token or len(token) > 16384:
        raise HTTPException(401, "A valid access token is required.")
    if not _supabase():
        with db() as c:
            row = c.execute(
                "SELECT user_id FROM sessions WHERE access_hash=? AND expires>?",
                (_digest(token), int(time.time())),
            ).fetchone()
        if not row:
            raise HTTPException(401, "Session expired or invalid.")
        return row["user_id"]
    key = os.getenv("SUPABASE_PUBLISHABLE_KEY") or os.getenv("SUPABASE_ANON_KEY")
    if not key:
        raise HTTPException(503, "Supabase authentication is not configured.")
    try:
        response = httpx.get(
            _supabase() + "/auth/v1/user",
            headers={"apikey": key, "Authorization": "Bearer " + token},
            timeout=7,
        )
        if response.status_code in (401, 403):
            raise HTTPException(401, "Session expired or invalid.")
        response.raise_for_status()
        external = response.json()
        user = str(UUID(external["id"]))
        email = EmailBody(email=external["email"]).email.lower()
        display = str(
            (external.get("user_metadata") or {}).get("display_name")
            or email.split("@")[0]
        )[:128]
    except (httpx.HTTPError, KeyError, ValueError, TypeError) as exc:
        raise HTTPException(503, "Identity verification is unavailable.") from exc
    with db() as c:
        existing = c.execute(
            "SELECT password_hash,email FROM users WHERE id=?", (user,)
        ).fetchone()
        try:
            if not existing:
                created = c.execute(
                    """INSERT INTO users(id,email,display_name) VALUES(?,?,?)
                    ON CONFLICT(id) DO NOTHING""",
                    (user, email, display),
                )
                if created.rowcount:
                    _workspace(c, user, {})
            elif existing["password_hash"] is not None:
                raise HTTPException(403, "Account identity conflict.")
            elif email != existing["email"]:
                c.execute("UPDATE users SET email=? WHERE id=?", (email, user))
        except sqlite3.IntegrityError as exc:
            raise HTTPException(409, "This email belongs to another account.") from exc
    return user


def current_user(authorization: str | None = Header(None)) -> str:
    scheme, _, value = (authorization or "").partition(" ")
    if scheme.lower() != "bearer":
        raise HTTPException(
            401, "Sign in to continue.", headers={"WWW-Authenticate": "Bearer"}
        )
    return authenticate_token(value)


User = Annotated[str, Depends(current_user)]


def _role(c, user, wid):
    row = c.execute(
        "SELECT role FROM memberships WHERE user_id=? AND workspace_id=?", (user, wid)
    ).fetchone()
    if not row:
        raise HTTPException(404, "Workspace not found.")
    return row["role"]


def workspace_role(user: str, wid: str) -> str:
    with db() as c:
        return _role(c, user, wid)


def require_access(user: str, wid: str, write: bool = False) -> None:
    if workspace_role(user, wid) == "viewer" and write:
        raise HTTPException(403, "An editor or owner role is required.")


def _owner(c, user, wid):
    if _role(c, user, wid) != "owner":
        raise HTTPException(403, "Only the workspace owner can manage this setting.")


@router.post("/auth/register", status_code=201)
def register(body: Registration, request: Request):
    _local_only()
    _throttle(request, "register", 20)
    user = uid()
    hashed = _password(body.password)
    with db() as c:
        try:
            c.execute(
                "INSERT INTO users(id,email,display_name,password_hash) VALUES(?,?,?,?)",
                (user, body.email.lower(), body.display_name, hashed),
            )
        except sqlite3.IntegrityError as exc:
            raise HTTPException(409, "This email is already registered.") from exc
        _workspace(c, user, {})
        return _session(c, user)


@router.post("/auth/login")
def login(body: Login, request: Request):
    _local_only()
    _throttle(request, "login", 40)
    with db() as c:
        row = c.execute(
            "SELECT id,password_hash FROM users WHERE email=?", (body.email.lower(),)
        ).fetchone()
        stored = (
            row["password_hash"]
            if row and row["password_hash"]
            else "00" * 16 + ":" + "00" * 64
        )
        if (
            not hmac.compare_digest(
                stored, _password(body.password, stored.split(":")[0])
            )
            or not row
        ):
            raise HTTPException(401, "Invalid email or password.")
        return _session(c, row["id"])


@router.post("/auth/refresh")
def refresh(body: Refresh):
    _local_only()
    with db() as c:
        row = c.execute(
            "DELETE FROM sessions WHERE refresh_hash=? AND refresh_expires>? RETURNING user_id",
            (_digest(body.refresh_token), int(time.time())),
        ).fetchone()
        if not row:
            raise HTTPException(401, "Refresh token expired or invalid.")
        return _session(c, row["user_id"])


@router.post("/auth/logout")
def logout(user: User, authorization: str = Header()):
    if not _supabase():
        with db() as c:
            c.execute(
                "DELETE FROM sessions WHERE access_hash=? AND user_id=?",
                (_digest(authorization.partition(" ")[2]), user),
            )
    return {"ok": True}


def _send_recovery(email, token):
    message = EmailMessage()
    message["Subject"] = "Reset your KLYPSE password"
    message["From"] = os.environ["SMTP_FROM"]
    message["To"] = email
    message.set_content(
        "Enter this one-time recovery code in KLYPSE within 15 minutes:\n\n" + token
    )
    with smtplib.SMTP_SSL(
        os.environ["SMTP_HOST"],
        int(os.getenv("SMTP_PORT", "465")),
        timeout=10,
        context=ssl.create_default_context(),
    ) as client:
        if os.getenv("SMTP_USER"):
            client.login(os.environ["SMTP_USER"], os.environ["SMTP_PASSWORD"])
        client.send_message(message)


@router.post("/auth/forgot-password")
def forgot(body: EmailBody, request: Request):
    _local_only()
    _throttle(request, "recover", 8)
    if not os.getenv("SMTP_HOST") or not os.getenv("SMTP_FROM"):
        raise HTTPException(503, "Password recovery email is not configured.")
    token = secrets.token_urlsafe(32)
    with db() as c:
        row = c.execute(
            "SELECT id FROM users WHERE email=? AND password_hash IS NOT NULL",
            (body.email.lower(),),
        ).fetchone()
        if row:
            c.execute(
                "INSERT OR REPLACE INTO recovery VALUES(?,?,?)",
                (row["id"], _digest(token), int(time.time()) + 900),
            )
    if row:
        try:
            _send_recovery(body.email, token)
        except (OSError, smtplib.SMTPException, KeyError) as exc:
            raise HTTPException(503, "The mail service is unavailable.") from exc
    return {
        "ok": True,
        "message": "If the account exists, enter the recovery code sent to your email.",
    }


@router.post("/auth/reset-password")
def reset(body: Reset, request: Request):
    _local_only()
    _throttle(request, "reset", 16)
    with db() as c:
        row = c.execute(
            "DELETE FROM recovery WHERE token_hash=? AND expires>? RETURNING user_id",
            (_digest(body.token), int(time.time())),
        ).fetchone()
        if not row:
            raise HTTPException(400, "Recovery code expired or invalid.")
        c.execute(
            "UPDATE users SET password_hash=? WHERE id=?",
            (_password(body.new_password), row["user_id"]),
        )
        c.execute("DELETE FROM sessions WHERE user_id=?", (row["user_id"],))
    return {"ok": True, "message": "Password updated. Sign in with your new password."}


@router.get("/auth/me")
def me(user: User):
    with db() as c:
        return _bundle(c, user)


@router.patch("/users/me")
def profile(body: Profile, user: User):
    with db() as c:
        if body.active_workspace_id:
            _role(c, user, body.active_workspace_id)
            c.execute(
                "UPDATE users SET active_workspace_id=? WHERE id=?",
                (body.active_workspace_id, user),
            )
        if body.display_name:
            c.execute(
                "UPDATE users SET display_name=? WHERE id=?", (body.display_name, user)
            )
        if body.email:
            email = body.email.lower()
            if (
                _supabase()
                and email
                != c.execute("SELECT email FROM users WHERE id=?", (user,)).fetchone()[
                    "email"
                ]
            ):
                raise HTTPException(
                    409, "Change your email through your identity provider."
                )
            try:
                c.execute("UPDATE users SET email=? WHERE id=?", (email, user))
            except sqlite3.IntegrityError as exc:
                raise HTTPException(409, "This email is already registered.") from exc
        return _bundle(c, user)


@router.put("/users/me/preferences")
def preferences(body: Preferences, user: User):
    with db() as c:
        patch = json.dumps(body.model_dump(exclude_none=True))
        c.execute(
            "UPDATE users SET preferences=json_patch(preferences, ?) WHERE id=?",
            (patch, user),
        )
        return {"preferences": _bundle(c, user)["preferences"]}


@router.delete("/users/me")
def delete_account(user: User):
    if _supabase():
        key = os.getenv("SUPABASE_SERVICE_ROLE_KEY")
        if not key:
            raise HTTPException(
                503, "Account deletion requires the Supabase admin integration."
            )
        try:
            response = httpx.delete(
                _supabase() + "/auth/v1/admin/users/" + user,
                headers={"apikey": key, "Authorization": "Bearer " + key},
                timeout=10,
            )
            response.raise_for_status()
        except httpx.HTTPError as exc:
            raise HTTPException(
                503, "Could not delete the account at its identity provider."
            ) from exc
    with db() as c:
        c.execute("DELETE FROM users WHERE id=?", (user,))
    return {"deleted": True}


@router.get("/workspaces")
def list_spaces(user: User):
    with db() as c:
        return {"workspaces": _spaces(c, user)}


def _settings(body):
    keys = {
        "caption_style": "captionStyle",
        "aspect_ratio": "aspectRatio",
        "clip_duration": "clipDuration",
        "ai_preference": "aiPreference",
        "publishing_preference": "publishingPreference",
    }
    return {keys.get(k, k): v for k, v in body.model_dump(exclude_none=True).items()}


@router.post("/workspaces", status_code=201)
def create_workspace(body: WorkspaceNew, user: User):
    with db() as c:
        return _workspace(c, user, _settings(body))


@router.patch("/workspaces/{wid}")
def update_workspace(wid: str, body: WorkspacePatch, user: User):
    with db() as c:
        _owner(c, user, wid)
        row = c.execute(
            "UPDATE workspaces SET settings=json_patch(settings,?) WHERE id=? RETURNING settings",
            (json.dumps(_settings(body)), wid),
        ).fetchone()
        return {"id": wid, **json.loads(row["settings"]), "role": "owner"}


@router.delete("/workspaces/{wid}")
def delete_workspace(wid: str, user: User):
    with db() as c:
        _owner(c, user, wid)
        if (
            c.execute(
                "SELECT count(*) FROM workspaces WHERE owner_id=?", (user,)
            ).fetchone()[0]
            <= 1
        ):
            raise HTTPException(
                409, "Create a second workspace before deleting your last one."
            )
        c.execute("DELETE FROM workspaces WHERE id=?", (wid,))
        return {
            "deleted": True,
            "active_workspace_id": _bundle(c, user)["active_workspace_id"],
        }


@router.post("/workspaces/{wid}/members", status_code=201)
def invite(wid: str, body: Invite, user: User):
    with db() as c:
        _owner(c, user, wid)
        existing = c.execute(
            """SELECT 1 FROM users u JOIN memberships m ON m.user_id=u.id
            WHERE m.workspace_id=? AND u.email=?""",
            (wid, body.email.lower()),
        ).fetchone()
        if existing:
            raise HTTPException(409, "This account is already a workspace member.")
        token = secrets.token_urlsafe(32)
        c.execute(
            "INSERT OR REPLACE INTO invitations VALUES(?,?,?,?,?)",
            (
                wid,
                body.email.lower(),
                body.role,
                _digest(token),
                int(time.time()) + 7 * 86400,
            ),
        )
        return {
            "invitation_token": token,
            "role": body.role,
            "email": body.email,
            "workspace_id": wid,
        }


@router.post("/workspaces/invitations/accept")
def accept(body: Accept, user: User):
    with db() as c:
        row = c.execute(
            """DELETE FROM invitations WHERE token_hash=? AND expires>?
            AND email=(SELECT email FROM users WHERE id=?) RETURNING workspace_id,role""",
            (_digest(body.token), int(time.time()), user),
        ).fetchone()
        if not row:
            raise HTTPException(
                400, "Invitation invalid, expired, or addressed to another account."
            )
        c.execute(
            "INSERT INTO memberships VALUES(?,?,?)",
            (row["workspace_id"], user, row["role"]),
        )
        return {"workspace_id": row["workspace_id"], "role": row["role"]}


@router.get("/workspaces/{wid}/members")
def members(wid: str, user: User):
    with db() as c:
        _role(c, user, wid)
        items = c.execute(
            """SELECT u.id,u.display_name,m.role FROM users u JOIN memberships m ON u.id=m.user_id
            WHERE workspace_id=? ORDER BY u.display_name""",
            (wid,),
        )
        return {"members": [dict(row) for row in items]}


@router.delete("/workspaces/{wid}/members/{member}")
def revoke(wid: str, member: str, user: User):
    with db() as c:
        _owner(c, user, wid)
        if member == user:
            raise HTTPException(409, "The owner must retain workspace access.")
        if not c.execute(
            "DELETE FROM memberships WHERE workspace_id=? AND user_id=?", (wid, member)
        ).rowcount:
            raise HTTPException(404, "Member not found.")
        return {"removed": True}
