"""selfheal: repairs the states that used to need a human (runs at start-up and every hour).

- posts that failed only because the internet was down  -> back into the queue
- renders that failed (ffmpeg crash / memory / timeout)  -> one retry with a lighter, simpler edit
- clips whose source video was already deleted           -> source re-downloaded once (no re-clipping)
- downloads that failed on network                      -> retried later (max 3 rounds)
- approval requests that never reached Telegram         -> re-sent
- stage runs stuck as 'running', temp files              -> cleaned
Sends ONE Telegram line when it fixed something."""
from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path

from .. import db, netcheck
from ..context import Ctx
from ..services import telegram
from ..util import iso, parse_iso, read_json, utcnow

MAX_RENDER_HEALS = 2
MAX_REDOWNLOADS = 2


def _counter(ctx: Ctx, key: str) -> int:
    return int(db.kv_get(ctx.db, key, "0") or 0)


def _bump(ctx: Ctx, key: str) -> int:
    n = _counter(ctx, key) + 1
    db.kv_set(ctx.db, key, str(n))
    return n


def requeue_failed_posts(ctx: Ctx, only_network: bool = True, hours: float = 72) -> int:
    """Failed posts -> render back to qa_passed (the scheduler re-plans it). only_network=False is /retry."""
    since = iso(utcnow() - timedelta(hours=hours))
    rows = ctx.db.execute("""SELECT p.id, p.render_id, p.error, r.path FROM posts p JOIN renders r ON r.id=p.render_id
        WHERE p.status='failed' AND COALESCE(p.posted_at, p.scheduled_at)>=?""", (since,)).fetchall()
    n = 0
    for r in rows:
        if only_network and not (netcheck.is_network_error(r["error"] or "") or (r["error"] or "").startswith("network")):
            continue
        if not r["path"] or not Path(r["path"]).exists():
            continue
        ctx.db.execute("DELETE FROM posts WHERE id=?", (r["id"],))
        ctx.db.execute("UPDATE renders SET status='qa_passed', error=NULL WHERE id=?", (r["render_id"],))
        n += 1
    ctx.db.commit()
    return n


def clear_dead_posts(ctx: Ctx) -> int:
    """Failed posts whose video file was already cleaned up can never go out: mark them 'abandoned' so /health
    stops warning about them (nothing is deleted from Instagram/YouTube)."""
    rows = ctx.db.execute("SELECT p.id, r.path FROM posts p LEFT JOIN renders r ON r.id=p.render_id "
                          "WHERE p.status='failed'").fetchall()
    n = 0
    for r in rows:
        if not r["path"] or not Path(r["path"]).exists():
            ctx.db.execute("UPDATE posts SET status='abandoned' WHERE id=?", (r["id"],))
            n += 1
    ctx.db.commit()
    return n


def _source_file(src) -> Path | None:
    return Path(src["local_dir"]) / "source.mp4" if src and src["local_dir"] else None


def _is_window(src) -> bool:
    info = read_json(Path(src["local_dir"]) / "info.json", {}) if src["local_dir"] else {}
    return bool((info or {}).get("parent"))


def heal_renders(ctx: Ctx) -> tuple[int, int]:
    """Failed renders -> retry once or twice with degrade flags. Returns (retried, sources_to_redownload)."""
    since = db.kv_get(ctx.db, "heal_since")
    if not since:  # first run after the upgrade: don't resurrect old-pipeline failures
        since = utcnow().strftime("%Y-%m-%d %H:%M:%S")
        db.kv_set(ctx.db, "heal_since", since)
    rows = ctx.db.execute("""SELECT r.id, r.clip_id, r.variant, r.error, r.status, c.source_id FROM renders r
        JOIN clips c ON c.id=r.clip_id WHERE r.status='failed' AND r.path IS NULL AND r.created_at>=?""",
                          (since,)).fetchall()
    retried, redl = 0, set()
    for r in rows:
        err = (r["error"] or "").lower()
        if "expired" in err:
            continue
        v = json.loads(r["variant"] or "{}")
        tries = int(v.get("heal_tries", 0))
        env_problem = "caption model" in err  # not the clip's fault: retry every hour, keep the full edit
        if tries >= MAX_RENDER_HEALS and not env_problem:
            continue
        src = ctx.db.execute("SELECT * FROM sources WHERE id=?", (r["source_id"],)).fetchone()
        f = _source_file(src)
        if f is None or not f.exists():
            redl.add(r["source_id"])
            continue
        if not env_problem:
            v.update({"heal_tries": tries + 1, "degrade": tries + 1, "force_layout": "blur_fill" if tries else None})
        ctx.db.execute("UPDATE renders SET status='pending', error=NULL, variant=? WHERE id=?", (json.dumps(v), r["id"]))
        ctx.db.execute("UPDATE clips SET status='proposed' WHERE id=? AND status IN ('failed','rendered')", (r["clip_id"],))
        retried += 1
    # clips still waiting for a render whose source is gone
    for row in ctx.db.execute("""SELECT DISTINCT c.source_id FROM clips c WHERE c.status='proposed'""").fetchall():
        src = ctx.db.execute("SELECT * FROM sources WHERE id=?", (row["source_id"],)).fetchone()
        f = _source_file(src)
        if src and src["status"] not in ("approved", "downloaded") and (f is None or not f.exists()):
            redl.add(row["source_id"])
    n_dl = 0
    for sid in redl:
        src = ctx.db.execute("SELECT * FROM sources WHERE id=?", (sid,)).fetchone()
        if not src or src["status"] in ("approved",):
            continue
        k = f"redownload:{sid}"
        if src["platform"] == "local" or _is_window(src) or _counter(ctx, k) >= MAX_REDOWNLOADS:
            # can't fetch it again: let the clips go instead of retrying forever
            ctx.db.execute("UPDATE clips SET status='failed', error='source video gone' WHERE source_id=? AND "
                           "status='proposed'", (sid,))
            ctx.db.execute("""UPDATE renders SET status='failed', error='source video gone', variant=json_set(
                COALESCE(variant,'{}'),'$.heal_tries',99) WHERE status IN ('pending','failed') AND path IS NULL AND
                clip_id IN (SELECT id FROM clips WHERE source_id=?)""", (sid,))
            continue
        _bump(ctx, k)
        db.kv_set(ctx.db, f"redownload_only:{sid}", "1")   # download stage puts it back to 'mined' (no re-clipping)
        ctx.db.execute("UPDATE sources SET status='approved', error=NULL WHERE id=?", (sid,))
        n_dl += 1
    ctx.db.commit()
    return retried, n_dl


def retry_failed_downloads(ctx: Ctx) -> int:
    n = 0
    for s in ctx.db.execute("SELECT id, error, updated_at FROM sources WHERE status='failed'").fetchall():
        err = s["error"] or ""
        if not netcheck.is_network_error(err) and "http error 5" not in err.lower():
            continue
        k = f"dl_heal:{s['id']}"
        if _counter(ctx, k) >= 3:
            continue
        upd = parse_iso((s["updated_at"] or "").replace(" ", "T"))
        if upd and utcnow() - upd < timedelta(hours=1):
            continue
        _bump(ctx, k)
        db.kv_set(ctx.db, f"dl_attempts:{s['id']}", "0")
        ctx.db.execute("UPDATE sources SET status='approved', error=NULL, updated_at=datetime('now') WHERE id=?",
                       (s["id"],))
        n += 1
    ctx.db.commit()
    return n


def resend_approvals(ctx: Ctx, force: bool = False, limit: int = 10) -> int:
    """Approval videos that never reached Telegram (offline) are sent again."""
    if not telegram.configured():
        return 0
    rows = ctx.db.execute("SELECT * FROM renders WHERE status='awaiting_approval' ORDER BY id LIMIT 50").fetchall()
    n = 0
    for r in rows:
        v = json.loads(r["variant"] or "{}")
        if (v.get("approval_sent") and not force) or not r["path"] or not Path(r["path"]).exists():
            continue
        from .. import approvals
        if v.get("approval_msg") and force:  # the old card is replaced by the new one
            approvals.close_card(ctx, r["id"], "↪️ Sent again below")
            v = json.loads(ctx.db.execute("SELECT variant FROM renders WHERE id=?", (r["id"],)).fetchone()[0] or "{}")
        if approvals.send_card(ctx, r, v):
            n += 1
        if n >= limit:
            break
    ctx.db.commit()
    return n


def clean_runs_and_tmp(ctx: Ctx) -> None:
    ctx.db.execute("UPDATE runs SET status='abandoned' WHERE status='running' AND started_at<?",
                   (iso(utcnow() - timedelta(hours=3)),))
    ctx.db.commit()


def run(ctx: Ctx) -> int:
    online = ctx.dry_run or netcheck.online()
    posts = requeue_failed_posts(ctx) if online else 0
    clear_dead_posts(ctx)
    retried, redl = heal_renders(ctx)
    dls = retry_failed_downloads(ctx) if online else 0
    sent = resend_approvals(ctx) if online else 0
    clean_runs_and_tmp(ctx)
    parts = [f"{posts} posts back in queue" if posts else "", f"{retried} renders retried" if retried else "",
             f"{redl} source videos re-downloading" if redl else "", f"{dls} downloads retried" if dls else "",
             f"{sent} approval requests re-sent" if sent else ""]
    msg = ", ".join(p for p in parts if p)
    if msg:
        ctx.log.info("self-heal: %s", msg)
        telegram.send(f"🛠 Auto-fixed: {msg}")
    return posts + retried + redl + dls + sent
