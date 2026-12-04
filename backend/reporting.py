"""Workspace activity and user-scoped notifications drawn from durable job records."""
from datetime import datetime, timedelta, timezone
from typing import Literal

from fastapi import APIRouter, Depends, Query

from . import core, identity, projects, social

router = APIRouter()


def init():
    core.init_schema("""
      CREATE TABLE IF NOT EXISTS notices(
        id INTEGER PRIMARY KEY, workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
        kind TEXT NOT NULL, title TEXT NOT NULL, body TEXT NOT NULL, link TEXT NOT NULL, created_at TEXT NOT NULL);
      CREATE INDEX IF NOT EXISTS notices_by_space ON notices(workspace_id,id);
      CREATE TRIGGER IF NOT EXISTS report_render AFTER UPDATE OF data ON documents
        WHEN NEW.kind='export' AND json_extract(NEW.data,'$.status') IN ('completed','failed')
        AND json_extract(NEW.data,'$.status') != json_extract(OLD.data,'$.status')
        BEGIN INSERT INTO notices(workspace_id,kind,title,body,link,created_at) VALUES
          (NEW.workspace_id,'export','Render ' || json_extract(NEW.data,'$.status'),
           json_extract(NEW.data,'$.clip_title'),'/editor/?id=' || json_extract(NEW.data,'$.clip_id'),NEW.updated_at); END;
      CREATE TRIGGER IF NOT EXISTS report_analysis AFTER UPDATE OF status ON analysis_jobs
        WHEN NEW.status IN ('completed','failed') AND NEW.status!=OLD.status
        BEGIN INSERT INTO notices(workspace_id,kind,title,body,link,created_at) VALUES
          (NEW.workspace_id,'analysis','Analysis ' || NEW.status,'Project analysis finished.',
           '/projects/view/?id=' || NEW.project_id,strftime('%Y-%m-%dT%H:%M:%f+00:00','now')); END;
      CREATE TRIGGER IF NOT EXISTS report_publish AFTER INSERT ON social_events
        WHEN NEW.status IN ('published','failed')
        BEGIN INSERT INTO notices(workspace_id,kind,title,body,link,created_at)
          SELECT workspace_id,'publishing','Post ' || NEW.status,title,'/publishing/',NEW.stamp
          FROM social_posts WHERE id=NEW.post_id; END;
    """)
    for action in ("INSERT", "DELETE", "UPDATE"):
        row = "OLD" if action == "DELETE" else "NEW"
        core.init_schema(f"""CREATE TRIGGER IF NOT EXISTS social_rev_{action} AFTER {action} ON social_posts
          WHEN EXISTS(SELECT 1 FROM workspaces WHERE id={row}.workspace_id)
          BEGIN INSERT INTO revisions VALUES({row}.workspace_id,1)
          ON CONFLICT(workspace_id) DO UPDATE SET revision=revision+1; END;""")


@router.get("/analytics/overview")
def overview(workspace_id: str, period: Literal["7d","30d","90d"]=Query("7d", alias="range"), user: str=Depends(identity.current_user)):
    identity.require_access(user, workspace_id)
    today = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    days = int(period[:-1])
    start = today - timedelta(days=days-1)
    with core.db() as c:
        scope = (workspace_id, start.isoformat())
        rows = c.execute("""SELECT kind,json_extract(data,'$.status') status,COUNT(*) n FROM documents
          WHERE workspace_id=? AND created_at>=? AND kind IN ('project','export','clip') GROUP BY kind,status""",scope)
        counts = {(r["kind"],r["status"]): r["n"] for r in rows}
        def total(kind):
            return sum(n for (k,_),n in counts.items() if k==kind)
        # The period limits activity totals. Current queue and draft counts include older work.
        pipeline_counts = {(r["kind"], r["status"]): r["n"] for r in c.execute(
            """SELECT kind, json_extract(data,'$.status') status, COUNT(*) n FROM documents
               WHERE workspace_id=? AND kind IN ('project','export') GROUP BY kind,status""",
            (workspace_id,))}
        stats = c.execute("""SELECT COUNT(DISTINCT project_id),AVG(1000*(completed_at-started_at))
          FROM analysis_jobs WHERE workspace_id=? AND status='completed' AND completed_at>=?""",
          (workspace_id,start.timestamp())).fetchone()
        usage = c.execute("SELECT COUNT(*) FROM ai_usage WHERE workspace_id=? AND created_at>=?",
                          (workspace_id,start.timestamp())).fetchone()[0]
        breakdown = projects.usage(c,workspace_id)
        uploaded = c.execute("SELECT COUNT(*) FROM documents WHERE workspace_id=? AND kind='media'",(workspace_id,)).fetchone()[0]
        daily = {(r[0],r[1]):r[2] for r in c.execute("""SELECT substr(created_at,1,10),kind,COUNT(*) FROM documents
          WHERE workspace_id=? AND created_at>=? AND kind IN ('project','clip') GROUP BY 1,2""",scope)}
    series=[]
    for day in (start + timedelta(days=i) for i in range(days)):
        label=day.date().isoformat()
        series.append(dict(label=label, videos=daily.get((label,"project"),0), clips=daily.get((label,"clip"),0)))
    return dict(totals=dict(total_projects=total("project"),videos_processed=stats[0],total_clips=total("clip"),
                            total_exports=total("export"),successful_exports=counts.get(("export","completed"),0),
                            failed_exports=counts.get(("export","failed"),0)),
                pipeline=dict(draft_sources=pipeline_counts.get(("project","draft"),0),analyzing=pipeline_counts.get(("project","analyzing"),0),
                              export_queued=sum(pipeline_counts.get(("export",s),0) for s in ("queued","processing")),
                              ai_requests=usage,avg_processing_ms=round(stats[1] or 0)),
                storage=dict(used_bytes=sum(breakdown.values()),uploaded_count=uploaded),
                publishing=social.post_totals(workspace_id,start.isoformat()),series=series)


def unread_count(conn, user):
    return conn.execute(
        """SELECT COUNT(*) FROM notices n
           JOIN memberships m ON m.workspace_id=n.workspace_id AND m.user_id=?
           LEFT JOIN notification_reads r ON r.user_id=m.user_id
           WHERE n.created_at>COALESCE(r.read_at,'')""", (user,)).fetchone()[0]


@router.get("/notifications")
def notices(user: str=Depends(identity.current_user)):
    with core.db() as c:
        rows = c.execute("""SELECT n.*,n.created_at<=COALESCE(r.read_at,'') AS read FROM notices n
          JOIN memberships m ON n.workspace_id=m.workspace_id AND m.user_id=?
          LEFT JOIN notification_reads r ON r.user_id=m.user_id ORDER BY n.id DESC LIMIT 100""",(user,))
        items = [{**dict(row),"id":str(row["id"]),"read":bool(row["read"])} for row in rows]
        return {"notifications":items,"unread_count":unread_count(c,user)}


@router.post("/notifications/read")
def mark_read(user: str=Depends(identity.current_user)):
    with core.db() as c:
        c.execute("BEGIN IMMEDIATE")
        count = unread_count(c,user)
        c.execute("INSERT INTO notification_reads VALUES(?,?) ON CONFLICT(user_id) DO UPDATE SET read_at=excluded.read_at",(user,core.now()))
    return {"marked_read":count}
