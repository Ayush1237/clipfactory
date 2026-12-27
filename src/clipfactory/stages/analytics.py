"""analytics: pull YouTube + Instagram metrics for recent posts, then update data/learned.json.
Sunday: one LLM call writes a weekly insight report."""
from __future__ import annotations

import json
from collections import defaultdict
from datetime import timedelta

from .. import learn
from ..context import Ctx
from ..services import telegram
from ..services.instagram import IG
from ..services.llm import LLM
from ..services.youtube import QuotaExceeded, YTChannel
from ..util import iso, local_now, parse_iso, utcnow, write_json

IG_METRICS = ["views", "reach", "likes", "comments", "shares", "saved", "total_interactions"]


def _store(ctx: Ctx, post, age_h: float, m: dict) -> None:
    def g(*keys):
        for k in keys:
            if m.get(k) is not None:
                try:
                    return float(m[k])
                except (TypeError, ValueError):
                    pass
        return None
    ctx.db.execute(
        "INSERT OR REPLACE INTO metrics(post_id,fetched_at,age_h,views,likes,comments,shares,saves,avg_view_pct,"
        "watch_time_s,subs_gained,raw) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
        (post["id"], iso(utcnow()), round(age_h, 1), g("views", "viewCount", "plays"), g("likes", "likeCount"),
         g("comments", "commentCount"), g("shares"), g("saved"), g("averageViewPercentage"),
         g("averageViewDuration"), g("subscribersGained"), json.dumps(m)[:4000]))


def collect(ctx: Ctx) -> int:
    since = iso(utcnow() - timedelta(days=14))
    posts = ctx.db.execute("SELECT * FROM posts WHERE status='posted' AND posted_at>=? AND remote_id NOT LIKE 'dry-%'",
                           (since,)).fetchall()
    by_acc = defaultdict(list)
    for p in posts:
        by_acc[p["account_id"]].append(p)
    n = 0
    now = utcnow()
    for acc in ctx.cfg.get("accounts", []):
        plist = by_acc.get(acc["id"], [])
        if not plist:
            continue
        try:
            if acc["platform"] == "youtube":
                yc = YTChannel(ctx, acc)
                stats = yc.stats([p["remote_id"] for p in plist])
                try:
                    ana = yc.analytics([p["remote_id"] for p in plist], (now - timedelta(days=15)).date(), now.date())
                except Exception as e:
                    ctx.log.info("YT analytics unavailable: %s", str(e)[:200])
                    ana = {}
                for p in plist:
                    m = {**stats.get(p["remote_id"], {}), **ana.get(p["remote_id"], {})}
                    if m:
                        _store(ctx, p, (now - parse_iso(p["posted_at"])).total_seconds() / 3600, m)
                        n += 1
            else:
                ig = IG(ctx, acc)
                for p in plist:
                    m = ig.insights(p["remote_id"], IG_METRICS)
                    if m:
                        _store(ctx, p, (now - parse_iso(p["posted_at"])).total_seconds() / 3600, m)
                        n += 1
        except QuotaExceeded:
            ctx.log.warning("analytics: YouTube quota reached")
        except Exception as e:
            ctx.log.warning("analytics %s failed: %s", acc["id"], str(e)[:300])
    ctx.db.commit()
    return n


def weekly_insight(ctx: Ctx, learned: dict) -> None:
    rows = ctx.db.execute("""
        SELECT p.account_id, r.title, r.variant, c.features, c.end_s-c.start_s AS len, s.channel_name,
               MAX(m.views) AS views
        FROM posts p JOIN renders r ON r.id=p.render_id JOIN clips c ON c.id=r.clip_id JOIN sources s ON s.id=c.source_id
        JOIN metrics m ON m.post_id=p.id WHERE p.posted_at>=? GROUP BY p.id ORDER BY views DESC""",
                           (iso(utcnow() - timedelta(days=7)),)).fetchall()
    if len(rows) < 10:
        return
    def pick(rs):
        out = []
        for r in rs:
            v, f = json.loads(r["variant"] or "{}"), json.loads(r["features"] or "{}")
            rv = v.get("review") or {}
            out.append({"acc": r["account_id"], "hook": v.get("hook_text") or r["title"], "views": r["views"],
                        "len": round(r["len"]), "style": v.get("edit_style"), "layout": v.get("layout"),
                        "pattern": v.get("hook_pattern") or f.get("hook_style"), "creator": r["channel_name"],
                        "review_score": rv.get("score")})
        return out
    prompt = (
        "You are the content strategist for these Instagram/YouTube clip pages (Indian audience, Hinglish).\n"
        f"Top posts this week: {json.dumps(pick(rows[:10]), ensure_ascii=False)}\n"
        f"Bottom posts: {json.dumps(pick(rows[-10:]), ensure_ascii=False)}\n"
        f"Learned averages (log-performance vs account median, >0 = better): {json.dumps(learned.get('means', {}))}\n"
        "Also check: did the reviewer's score predict real views? Which hook patterns/styles/creators/lengths/hours win?\n"
        'Return JSON: {"report":"5 concrete recommendations, plain text, numbered",'
        '"hook_advice":"2-3 sentences of hook-writing guidance for next week, based on what won",'
        '"reviewer_calibration":"one sentence: was the reviewer too strict/lenient?",'
        '"try_next":["3 specific experiment ideas"]}')
    out = LLM(ctx).json(prompt, temperature=0.5)
    if not isinstance(out, dict) or not out.get("report"):
        return
    wk = local_now(ctx.cfg).strftime("%G-W%V")
    write_json(ctx.data / "strategy.json", {**out, "week": wk})  # hook engine reads hook_advice from here
    text = f"{out['report']}\n\nHooks next week: {out.get('hook_advice', '')}\n" \
           f"Reviewer: {out.get('reviewer_calibration', '')}\nExperiments: " + "; ".join(out.get("try_next") or [])
    p = ctx.data / "reports" / f"weekly-{wk}.md"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(f"# Weekly strategy {wk}\n\n{text}\n", encoding="utf-8")
    telegram.send(f"📊 Weekly strategy {wk}\n\n{text[:3500]}")


def reach_watchdog(ctx: Ctx) -> list[str]:
    """Hidden penalty detector: if the last 3 days' reels get under 30% of the views the page normally gets,
    halve posting for 3 days (less 'spammy') and tell the user. Typical causes: copyrighted audio, repost
    detection, too many posts, or a guideline strike."""
    from statistics import median
    from .. import db
    alerts = []
    now = utcnow()
    for acc in ctx.cfg.get("accounts", []):
        if acc.get("platform") != "instagram":
            continue
        rows = ctx.db.execute("""SELECT p.posted_at, MAX(m.views) AS v FROM posts p JOIN metrics m ON m.post_id=p.id
            WHERE p.account_id=? AND p.status='posted' AND p.posted_at>=? AND m.age_h>=20 GROUP BY p.id""",
                              (acc["id"], iso(now - timedelta(days=14)))).fetchall()
        recent = [r["v"] or 0 for r in rows if parse_iso(r["posted_at"]) >= now - timedelta(days=3)]
        base = [r["v"] or 0 for r in rows if parse_iso(r["posted_at"]) < now - timedelta(days=3)]
        if len(recent) < 5 or len(base) < 8 or median(base) < 200:
            continue
        ratio = median(recent) / max(1.0, median(base))
        key = f"reach_throttle:{acc['id']}"
        if ratio < 0.30 and not db.kv_get(ctx.db, key):
            until = (local_now(ctx.cfg).date() + timedelta(days=3)).isoformat()
            cap = max(2, int(acc.get("daily_target", 10)) // 2)
            db.kv_set(ctx.db, key, f"{until}|{cap}")
            msg = (f"📉 {acc['id']}: last 3 days got {ratio:.0%} of the usual views (median {median(recent):.0f} vs "
                   f"{median(base):.0f}). Posting is halved to {cap}/day until {until}. Check Instagram > Settings > "
                   "Account Status for warnings (copyright music, reposted content).")
            telegram.send(msg)
            alerts.append(msg)
        elif ratio >= 0.6 and db.kv_get(ctx.db, key):
            db.kv_set(ctx.db, key, "")
    return alerts


def run(ctx: Ctx) -> int:
    n = collect(ctx)
    try:
        reach_watchdog(ctx)
    except Exception:
        ctx.log.exception("reach watchdog failed")
    from .. import growth
    for fn in (growth.track_profile, growth.comment_digest, growth.weekly):
        try:
            fn(ctx)
        except Exception:
            ctx.log.exception("growth %s failed", fn.__name__)
    learned = learn.learn(ctx)
    if local_now(ctx.cfg).weekday() == 6:
        weekly_insight(ctx, learned)
    return n
