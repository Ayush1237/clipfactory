"""report: morning report to Telegram (+ saved to data/reports/daily-YYYY-MM-DD.md)."""
from __future__ import annotations

import json
import shutil
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from .. import db
from ..context import Ctx
from ..services import telegram
from ..util import iso, local_now


def build(ctx: Ctx) -> str:
    tz = ZoneInfo(ctx.cfg.get("timezone", "Asia/Kolkata"))
    today = local_now(ctx.cfg).date()
    y = today - timedelta(days=1)
    lo = iso(datetime(y.year, y.month, y.day, tzinfo=tz))
    hi = iso(datetime(today.year, today.month, today.day, tzinfo=tz))
    lines = [f"☀️ ClipFactory report: {y.isoformat()}" + (" (DRY RUN)" if ctx.dry_run else "")]
    for acc in ctx.cfg.get("accounts", []):
        n = ctx.db.execute("SELECT COUNT(*) FROM posts WHERE account_id=? AND status='posted' AND posted_at>=? "
                           "AND posted_at<?", (acc["id"], lo, hi)).fetchone()[0]
        f = ctx.db.execute("SELECT COUNT(*) FROM posts WHERE account_id=? AND status='failed' AND scheduled_at>=? "
                           "AND scheduled_at<?", (acc["id"], lo, hi)).fetchone()[0]
        lines.append(f"• {acc['id']}: {n}/{acc.get('daily_target', 10)} posted" + (f", {f} failed ❌" if f else ""))
    top = ctx.db.execute("""SELECT p.account_id, p.permalink, MAX(m.views) v FROM posts p JOIN metrics m ON m.post_id=p.id
        WHERE p.posted_at>=? GROUP BY p.id ORDER BY v DESC LIMIT 3""", (iso(datetime.now(tz) - timedelta(days=3)),)).fetchall()
    if top:
        lines.append("🏆 Top (last 3 days):")
        lines += [f"  {int(t['v'] or 0):,} views · {t['account_id']} · {t['permalink']}" for t in top]
    mined = ctx.db.execute("SELECT COUNT(*) FROM sources WHERE status='mined' AND updated_at>=datetime('now','-1 day')"
                           ).fetchone()[0]
    clips = ctx.db.execute("SELECT COUNT(*) FROM clips WHERE created_at>=datetime('now','-1 day')").fetchone()[0]
    lines.append(f"🎬 Sources mined: {mined} · clips found: {clips} · inventory: {db.kv_get(ctx.db, 'backlog_days', '0')} days")
    revs = [json.loads(v[0] or "{}").get("review") or {} for v in ctx.db.execute(
        "SELECT r.variant FROM renders r JOIN clips c ON c.id=r.clip_id WHERE c.created_at>=datetime('now','-1 day')")]
    scored = [float(x["score"]) for x in revs if x.get("score") is not None]
    rejected = ctx.db.execute("SELECT COUNT(*) FROM renders WHERE qa_notes LIKE 'review %' AND "
                              "created_at>=datetime('now','-1 day')").fetchone()[0]
    if scored:
        lines.append(f"🧐 Reviewer: avg {sum(scored) / len(scored):.1f}/10 on {len(scored)} clips · {rejected} dropped")
    used = {r["service"]: r["used"] for r in ctx.db.execute("SELECT service, used FROM budget WHERE day=?",
                                                              (today.isoformat(),))}
    lines.append(f"💳 Budget today: YouTube {int(used.get('youtube', 0))}/"
                 f"{ctx.cfg.get('budgets', {}).get('youtube_units', 9500)} · AI calls {int(used.get('llm', 0))}/"
                 f"{ctx.cfg.get('budgets', {}).get('llm_calls', 60)} + reviews {int(used.get('llm_review', 0))}/"
                 f"{ctx.cfg.get('review', {}).get('max_calls_per_day', 30)}")
    total, _, free = shutil.disk_usage(ctx.data)
    freed = db.kv_get(ctx.db, f"freed_gb:{y.isoformat()}", "0")
    lines.append(f"🧹 Freed {float(freed):.1f} GB yesterday · disk free {free / 1e9:.0f} GB")
    pending = ctx.db.execute("SELECT COUNT(*) FROM renders WHERE status='awaiting_approval'").fetchone()[0]
    errs = ctx.db.execute("SELECT stage, error FROM runs WHERE status='error' AND started_at>=? ORDER BY id DESC LIMIT 3",
                          (lo,)).fetchall()
    scout = db.kv_get(ctx.db, f"scouting_count:{y.isoformat()}")
    needs = []
    if pending:
        needs.append(f"{pending} clips awaiting your ✅")
    if scout:
        needs.append(f"{scout} new creators in the scouting report")
    for e in errs:
        needs.append(f"stage {e['stage']} error: {(e['error'] or '')[:120]}")
    for k in ("ig_token_warn", "yt_token_warn"):
        v = db.kv_get(ctx.db, k)
        if v:
            needs.append(v)
    if needs:
        lines.append("👉 Needs you:")
        lines += [f"  - {x}" for x in needs]
    else:
        lines.append("✅ Nothing needs you today.")
    return "\n".join(lines)


def health_line(ctx: Ctx) -> str:
    try:
        from .. import doctor
        rep = doctor.run(ctx, fix=False, online=False)
        bad = [c for c in rep if c["level"] == "fail"]
        warn = [c for c in rep if c["level"] == "warn"]
        if not bad and not warn:
            return "🩺 Health: all good"
        return ("🩺 Health: " + (f"{len(bad)} problem(s): " + "; ".join(c["name"] for c in bad[:3]) if bad else "ok")
                + (f" · {len(warn)} warning(s)" if warn else "") + " → /health")
    except Exception:
        return ""


def run(ctx: Ctx) -> int:
    text = build(ctx)
    hl = health_line(ctx)
    if hl:
        text += "\n" + hl
    p = ctx.data / "reports" / f"daily-{local_now(ctx.cfg).date().isoformat()}.md"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")
    telegram.send(text)
    return 1
