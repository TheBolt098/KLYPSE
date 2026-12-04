"""OAuth connections, workspace publishing calendar and durable delivery states."""
import hashlib
import json
import secrets
import time
from datetime import datetime, timezone
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import PlainTextResponse, RedirectResponse
from pydantic import AwareDatetime, BaseModel, Field, StringConstraints

from . import social_providers as provider
from .core import db, get, init_schema, now, seal, uid, unseal
from .identity import current_user, require_access, workspace_role
from .render import artifact_url, published_artifact

router = APIRouter()
User = Annotated[str, Depends(current_user)]
Platform = Literal["YouTube", "Instagram", "TikTok"]
Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]


def init():
    init_schema("""
    CREATE TABLE IF NOT EXISTS social_accounts(
       workspace_id TEXT REFERENCES workspaces(id) ON DELETE CASCADE, platform TEXT, binding TEXT NOT NULL,
       secret TEXT NOT NULL, label TEXT, PRIMARY KEY(workspace_id,platform));
    CREATE TABLE IF NOT EXISTS social_states(
       state TEXT PRIMARY KEY, workspace_id TEXT REFERENCES workspaces(id) ON DELETE CASCADE,
       user_id TEXT REFERENCES users(id) ON DELETE CASCADE, platform TEXT, expires REAL NOT NULL, cookie TEXT);
    CREATE TABLE IF NOT EXISTS social_posts(
       id TEXT PRIMARY KEY, workspace_id TEXT REFERENCES workspaces(id) ON DELETE CASCADE,
       clip_id TEXT REFERENCES documents(id) ON DELETE CASCADE, platform TEXT NOT NULL, title TEXT NOT NULL,
       description TEXT NOT NULL, audience TEXT NOT NULL, scheduled_at TEXT NOT NULL, due REAL NOT NULL,
       status TEXT NOT NULL, error TEXT, remote_id TEXT, binding TEXT NOT NULL, artifact TEXT NOT NULL,
       claimed REAL, uncertain INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL);
    CREATE INDEX IF NOT EXISTS social_due ON social_posts(status,due);
    CREATE TABLE IF NOT EXISTS social_events(
       post_id TEXT REFERENCES social_posts(id) ON DELETE CASCADE, stamp TEXT, status TEXT, message TEXT);
    """)


def platform_key(name):
    key = name.lower()
    if key not in provider.NAMES:
        raise HTTPException(404, "Unknown publishing platform.")
    return key


def owner(user, wid):
    if workspace_role(user, wid) != "owner":
        raise HTTPException(403, "Only the workspace owner can connect publishing accounts.")


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def account(wid, key):
    with db() as c:
        row = c.execute("SELECT * FROM social_accounts WHERE workspace_id=? AND platform=?", (wid,key)).fetchone()
    if row is None:
        raise HTTPException(409, f"Connect {provider.NAMES[key]} to this workspace first.")
    return row


def valid_tokens(row):
    tokens = json.loads(unseal(row["secret"]))
    if tokens["expires_at"] > time.time() + 90:
        return tokens
    refreshed = provider.exchange(row["platform"], previous=tokens)
    with db() as c:
        changed = c.execute("UPDATE social_accounts SET secret=? WHERE binding=? AND secret=?",
                            (seal(json.dumps(refreshed)),row["binding"],row["secret"])).rowcount
    if not changed:
        raise provider.ProviderError("The account connection changed. Reload and try again.")
    return refreshed


@router.get("/integrations/accounts")
def accounts(workspace_id: str, user: User):
    require_access(user,workspace_id)
    with db() as c:
        rows = {r["platform"]: r for r in c.execute("SELECT platform,label FROM social_accounts WHERE workspace_id=?", (workspace_id,))}
    platforms = []
    for key,name in provider.NAMES.items():
        note = None
        try:
            provider.origin()
            provider.credentials(key)
        except provider.ProviderError as exc:
            note = str(exc)
        row = rows.get(key)
        platforms.append({"platform":name, "credentials_configured":note is None, "connected":bool(row),
                          "account_name":row["label"] if row else None,
                          "status":"connected" if row else "credentials_required" if note else "not_connected",
                          "requirement_note":note})
    return {"platforms":platforms}


@router.post("/integrations/{platform}/connect")
def connect(platform: str, workspace_id: str, user: User):
    key = platform_key(platform)
    owner(user,workspace_id)
    ticket = secrets.token_urlsafe(32)
    try:
        provider.credentials(key)
        start = provider.redirect(key).removesuffix("callback") + "authorize?ticket=" + ticket
    except provider.ProviderError as exc:
        raise HTTPException(503, str(exc)) from None
    with db() as c:
        c.execute("DELETE FROM social_states WHERE expires<?", (time.time(),))
        c.execute("INSERT INTO social_states VALUES(?,?,?,?,?,NULL)", (digest(ticket),workspace_id,user,key,time.time()+600))
    return {"auth_url":start}


@router.get("/integrations/{platform}/authorize")
def authorize(platform: str, ticket: str):
    key = platform_key(platform)
    cookie, state = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    with db() as c:
        if not c.execute("""UPDATE social_states SET cookie=?,state=? WHERE state=? AND platform=? AND cookie IS NULL AND expires>?""",
                         (digest(cookie),digest(state),digest(ticket),key,time.time())).rowcount:
            raise HTTPException(400, "Expired authorization request.")
    result = RedirectResponse(provider.authorization_url(key,state), status_code=303,
                              headers={"Referrer-Policy":"no-referrer","Cache-Control":"no-store"})
    result.set_cookie("klypse_oauth_"+key, cookie, max_age=600, httponly=True, secure=provider.origin().startswith("https://"),
                      samesite="lax", path=f"/api/v1/integrations/{key}/callback")
    return result


@router.get("/integrations/{platform}/callback")
def callback(platform: str, request: Request, state: str, code: str = "", error: str = ""):
    key = platform_key(platform)
    cookie = request.cookies.get("klypse_oauth_" + key, "")
    with db() as c:
        flow = c.execute("""DELETE FROM social_states WHERE state=? AND platform=? AND cookie=? AND expires>? RETURNING *""",
                         (digest(state),key,digest(cookie),time.time())).fetchone()
    if not flow:
        raise HTTPException(400, "Expired or invalid authorization request.")
    owner(flow["user_id"],flow["workspace_id"])
    if error or not code:
        raise HTTPException(400, "Account authorization was declined.")
    try:
        tokens = provider.exchange(key,code=code)
    except (provider.ProviderError,KeyError,ValueError) as exc:
        raise HTTPException(502, str(exc) if isinstance(exc,provider.ProviderError) else "Platform authorization failed.") from None
    with db() as c:
        c.execute("BEGIN IMMEDIATE")
        owner(flow["user_id"],flow["workspace_id"])
        c.execute("INSERT OR REPLACE INTO social_accounts VALUES(?,?,?,?,?)",
                  (flow["workspace_id"],key,uid(),seal(json.dumps(tokens)),tokens.get("account_name",provider.NAMES[key])))
    return PlainTextResponse(f"{provider.NAMES[key]} connected. Return to your KLYPSE publishing calendar.",
                             headers={"Cache-Control":"no-store","Referrer-Policy":"no-referrer"})


@router.delete("/integrations/{platform}")
def disconnect(platform: str, workspace_id: str, user: User):
    key = platform_key(platform)
    owner(user,workspace_id)
    with db() as c:
        c.execute("DELETE FROM social_accounts WHERE workspace_id=? AND platform=?",(workspace_id,key))
        c.execute("DELETE FROM social_states WHERE workspace_id=? AND platform=?",(workspace_id,key))
    return {"disconnected":True}


@router.get("/integrations/tiktok/creator")
def tiktok_creator(workspace_id: str, user: User):
    require_access(user,workspace_id)
    try:
        info = provider.creator_info(valid_tokens(account(workspace_id,"tiktok")))
    except provider.ProviderError as exc:
        raise HTTPException(502,str(exc)) from None
    return {"name":info.get("creator_nickname","TikTok creator"), "audiences":info["privacy_level_options"]}


class Schedule(BaseModel):
    clip_id: Annotated[str,Field(min_length=1,max_length=128)]
    platform: Platform
    title: Title
    description: Annotated[str,Field(max_length=1000)] = ""
    scheduled_at: AwareDatetime
    audience: Annotated[str,Field(max_length=48)] = ""


class Edit(BaseModel):
    clip_id: str | None = None
    platform: Platform | None = None
    title: Title | None = None
    description: Annotated[str,Field(max_length=1000)] | None = None
    scheduled_at: AwareDatetime | None = None
    audience: Annotated[str,Field(max_length=48)] | None = None


def post_dict(r):
    return {"id":r["id"],"clipId":r["clip_id"],"title":r["title"],"platform":provider.NAMES[r["platform"]],
            "description":r["description"],"scheduledAt":r["scheduled_at"],"status":r["status"],
            "errorMessage":r["error"],"audience":r["audience"],"retryable":r["status"]=="failed" and not r["uncertain"]}


def event(c, post_id, status, reason=None):
    c.execute("INSERT INTO social_events VALUES(?,?,?,?)",(post_id,now(),status,reason))


def get_post(c, pid, user, write=True):
    row = c.execute("SELECT * FROM social_posts WHERE id=?", (pid,)).fetchone()
    if not row:
        raise HTTPException(404,"Post unavailable.")
    require_access(user,row["workspace_id"],write)
    return row


def schedule_fields(body, user, expected_wid=None):
    wid = get("clip",body.clip_id)["workspace_id"]
    require_access(user,wid,True)
    if expected_wid and wid != expected_wid:
        raise HTTPException(422,"Select a clip in this workspace.")
    key = platform_key(body.platform)
    binding = account(wid,key)["binding"]
    artifact = published_artifact(body.clip_id,wid).name
    if body.scheduled_at.timestamp() <= time.time():
        raise HTTPException(422,"Choose a future release time.")
    audience = body.audience
    if key == "youtube":
        audience = audience or "private"
        if audience not in {"private","public","unlisted"}:
            raise HTTPException(422,"Invalid YouTube visibility.")
    if key == "tiktok" and audience not in {"SELF_ONLY","PUBLIC_TO_EVERYONE","MUTUAL_FOLLOW_FRIENDS","FOLLOWER_OF_CREATOR"}:
        raise HTTPException(422,"Choose a TikTok audience.")
    return (wid,body.clip_id,key,body.title,body.description,audience,body.scheduled_at.astimezone(timezone.utc).isoformat(),
            body.scheduled_at.timestamp(),binding,artifact)


@router.post("/publishing/posts",status_code=201)
def schedule(body: Schedule,user: User):
    values = schedule_fields(body,user)
    pid = uid()
    with db() as c:
        c.execute("""INSERT INTO social_posts(workspace_id,clip_id,platform,title,description,audience,scheduled_at,due,binding,artifact,
                     id,created_at,status) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,'scheduled')""", (*values,pid,now()))
        event(c,pid,"scheduled")
        return post_dict(get_post(c,pid,user))


@router.patch("/publishing/posts/{pid}")
def edit(pid: str,body: Edit,user: User):
    with db() as c:
        c.execute("BEGIN IMMEDIATE")
        row = get_post(c,pid,user)
        if row["status"]!="scheduled":
            raise HTTPException(409,"Only scheduled posts can be edited.")
        values = {k:row[k] for k in ("clip_id","title","description","scheduled_at","audience")}
        values["platform"] = provider.NAMES[row["platform"]]
        values.update(body.model_dump(exclude_none=True))
        params = schedule_fields(Schedule(**values),user,row["workspace_id"])
        c.execute("""UPDATE social_posts SET workspace_id=?,clip_id=?,platform=?,title=?,description=?,audience=?,scheduled_at=?,
                     due=?,binding=?,artifact=? WHERE id=?""",(*params,pid))
        event(c,pid,"scheduled","Edited")
        return post_dict(get_post(c,pid,user))


@router.get("/publishing/posts")
def posts(workspace_id: str,user: User):
    require_access(user,workspace_id)
    with db() as c:
        rows = c.execute("SELECT * FROM social_posts WHERE workspace_id=? ORDER BY due",(workspace_id,)).fetchall()
        history = c.execute("""SELECT e.* FROM social_events e JOIN social_posts p ON e.post_id=p.id
                               WHERE p.workspace_id=? ORDER BY e.rowid DESC LIMIT 200""",(workspace_id,)).fetchall()
    return {"posts":[post_dict(r) for r in rows],"history":[dict(r) for r in history]}


@router.delete("/publishing/posts/{pid}")
def delete(pid: str,user: User):
    with db() as c:
        c.execute("BEGIN IMMEDIATE")
        if get_post(c,pid,user)["status"] not in {"scheduled","failed"}:
            raise HTTPException(409,"An in-progress or delivered post cannot be removed.")
        c.execute("DELETE FROM social_posts WHERE id=?",(pid,))
    return {"deleted":True}


@router.post("/publishing/posts/{pid}/publish",status_code=202)
def publish_now(pid: str,user: User):
    with db() as c:
        c.execute("BEGIN IMMEDIATE")
        row = get_post(c,pid,user)
        if row["status"] not in {"scheduled","failed"} or row["uncertain"]:
            raise HTTPException(409,"This delivery cannot be retried. Check its platform status.")
        c.execute("UPDATE social_posts SET status='scheduled',due=?,error=NULL WHERE id=?", (time.time(),pid))
        event(c,pid,"scheduled","Requested immediate delivery")
    return {"status":"scheduled"}


def post_totals(wid, since_iso):
    with db() as c:
        rows = c.execute("SELECT status,COUNT(*) FROM social_posts WHERE workspace_id=? AND created_at>=? GROUP BY status",(wid,since_iso))
        return {**dict.fromkeys(("scheduled","published","failed"),0),**dict(rows)}


def process_one():
    clock = time.time()
    with db() as c:
        c.execute("BEGIN IMMEDIATE")
        # A crash mid-upload can leave an external write with an unknown result.
        expired = c.execute("""SELECT id FROM social_posts WHERE status='publishing' AND claimed<?""",(clock-7200,)).fetchall()
        for r in expired:
            reason = "Worker stopped during delivery. Verify the outcome on the platform before scheduling again."
            c.execute("UPDATE social_posts SET status='failed',error=?,uncertain=1,claimed=NULL WHERE id=?", (reason,r["id"]))
            event(c,r["id"],"failed",reason)
        task = c.execute("""SELECT * FROM social_posts WHERE status IN ('scheduled','publishing')
                            AND claimed IS NULL AND due<=? ORDER BY due LIMIT 1""",(clock,)).fetchone()
        if not task:
            return bool(expired)
        c.execute("UPDATE social_posts SET status='publishing',claimed=? WHERE id=?",(clock,task["id"]))
        if task["status"]=="scheduled":
            event(c,task["id"],"publishing")
    pid,key,wid = task["id"],task["platform"],task["workspace_id"]
    remote, failure, uncertain = task["remote_id"],None,False
    try:
        connection = account(wid,key)
        if connection["binding"] != task["binding"]:
            raise provider.ProviderError("The connected account changed. Schedule a new post.")
        tokens = valid_tokens(connection)
        if remote:
            remote,stage = provider.poll(key,tokens,remote)
        else:
            path = published_artifact(task["clip_id"],wid)
            if path.name != task["artifact"]:
                raise provider.ProviderError("The selected export changed. Schedule the new render.")
            url = artifact_url(task["clip_id"],wid) if key=="instagram" else None
            uncertain = True
            remote,stage = provider.submit(key,tokens,task,path,url)
        status = "published" if stage=="done" else "publishing"
        uncertain = False
    except Exception as exc:
        failure = (str(exc) if isinstance(exc,provider.ProviderError) else str(exc.detail) if isinstance(exc,HTTPException)
                   else "Unexpected provider response. Check the connected account and published content.")
        status = "failed"
        if isinstance(exc,provider.ProcessingFailed):
            remote = None
        if isinstance(exc,provider.Rejected):
            uncertain = False
        if uncertain:
            failure += " Confirm platform delivery before scheduling again."
    with db() as c:
        updated = c.execute("""UPDATE social_posts SET status=?,remote_id=?,error=?,uncertain=?,claimed=NULL,due=?
                              WHERE id=? AND claimed=?""",(status,remote,failure,int(uncertain),time.time()+30,pid,clock)).rowcount
        if updated and status!="publishing":
            event(c,pid,status,failure)
    return True
