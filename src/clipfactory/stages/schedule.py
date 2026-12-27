"""schedule: qa_passed renders -> posts in each account's daily slots (IST), with spacing rules."""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from .. import db, learn
from ..context import Ctx
from ..util import iso, local_now, parse_iso, seeded, utcnow


ACTION = {"fight", "skill", "fail", "rage"}
STORY = {"story", "mission"}


def _feats(row) -> dict:
    try:
        return json.loads(row["features"] or "{}")
    except (ValueError, IndexError, KeyError):
        return {}


def _category(row) -> str:
    f = _feats(row)
    t = f.get("type") or "other"
    if f.get("series") or t in STORY:
        return "story"
    return "action" if t in ACTION else "funny"


def _series_ready(ctx: Ctx, row, slot) -> bool:
    """PART 2 never goes out before PART 1 (and comes the day after it, when possible)."""
    s = _feats(row).get("series") or {}
    if not s or int(s.get("part", 1)) <= 1:
        return True
    for r in ctx.db.execute("""SELECT p.scheduled_at, p.status, c.features FROM posts p JOIN renders r ON r.id=p.render_id
            JOIN clips c ON c.id=r.clip_id WHERE c.features LIKE ? AND p.status!='skipped'""", (f"%{s.get('id')}%",)):
        ps = _feats(r).get("series") or {}
        if ps.get("id") == s.get("id") and int(ps.get("part", 0)) == int(s["part"]) - 1:
            return parse_iso(r["scheduled_at"]) < slot
    return False


def _fits(ctx: Ctx, row, slot, acc: dict, per_source: dict, last_source_time: dict, max_src: int, gap_src,
          cross_gap) -> bool:
    nb = json.loads(row["variant"] or "{}").get("not_before")  # "⏭ Later" from Telegram / spoiler hold
    if nb and slot < parse_iso(nb):
        return False
    sid = row["source_id"]
    if per_source.get(sid, 0) >= max_src:
        return False
    if sid in last_source_time and abs(slot - last_source_time[sid]) < gap_src:
        return False
    others = ctx.db.execute("""SELECT p.scheduled_at FROM posts p JOIN renders r ON r.id=p.render_id
        WHERE r.clip_id=? AND p.account_id!=? AND p.platform=? AND p.status!='skipped'""",
                            (row["clip_id"], acc["id"], acc["platform"])).fetchall()
    return not any(abs(slot - parse_iso(o["scheduled_at"])) < cross_gap for o in others)


def _mark_trials(ctx: Ctx, acc: dict, day, planned: list[tuple[int, float]]) -> None:
    """Instagram Trial Reels: the weakest reel(s) of the day go to non-followers first; followers only see it if
    it performs. Protects the page while every format still gets tested."""
    from .. import settings
    if acc.get("platform") != "instagram" or not planned:
        return
    k = f"trials:{acc['id']}:{day.isoformat()}"
    done = int(db.kv_get(ctx.db, k, "0") or 0)
    room = settings.trials_per_day(ctx) - done
    for rid, _ in sorted(planned, key=lambda x: x[1])[:max(0, room)]:
        r = ctx.db.execute("SELECT variant FROM renders WHERE id=?", (rid,)).fetchone()
        v = json.loads(r["variant"] or "{}")
        v["trial"] = True
        ctx.db.execute("UPDATE renders SET variant=? WHERE id=?", (json.dumps(v), rid))
        done += 1
    db.kv_set(ctx.db, k, str(done))


def effective_target(ctx: Ctx, acc: dict, day: date) -> int:
    """daily_target, limited by the new-page warm-up ramp (going 0 -> 10 reels/day overnight looks like spam to
    Instagram) and by the reach watchdog (analytics sets reach_throttle:<acc> when reach collapses)."""
    from .. import settings
    target = settings.daily_target(ctx, acc)
    g = ctx.cfg.get("growth", {})
    if settings.warmup_on(ctx) and acc.get("platform") == "instagram":
        ramp = [int(x) for x in (g.get("ramp") or [4, 6, 8])]
        first = ctx.db.execute("SELECT MIN(posted_at) FROM posts WHERE account_id=? AND status='posted' "
                               "AND remote_id NOT LIKE 'dry-%'", (acc["id"],)).fetchone()[0]
        start = parse_iso(first).date() if first else day
        week = max(0, (day - start).days // 7)
        if week < len(ramp):
            target = min(target, ramp[week])
    th = db.kv_get(ctx.db, f"reach_throttle:{acc['id']}")
    if th:
        try:
            until, cap = th.split("|")
            if day.isoformat() <= until:
                target = min(target, int(cap))
        except ValueError:
            pass
    return max(1, target)


def slot_times(cfg: dict, acc: dict, day: date, n: int | None = None) -> list[datetime]:
    """Daily slots (IST) with jitter. With n < number of slots, they are spread over the day (not the first n)."""
    tz = ZoneInfo(cfg.get("timezone", "Asia/Kolkata"))
    jit = float(cfg.get("schedule", {}).get("jitter_min", 7))
    out = []
    slots = list(acc.get("slots", []))
    n = int(acc.get("daily_target", 10)) if n is None else n
    if 0 < n < len(slots):
        slots = [slots[round(i * (len(slots) - 1) / max(1, n - 1))] for i in range(n)] if n > 1 else [slots[len(slots) // 2]]
    if cfg.get("schedule", {}).get("explore", True) and day.weekday() in (1, 4) and len(slots) >= 3:
        # twice a week one slot tries an hour the page doesn't use yet (the learner then knows if it's better)
        used = {int(str(x).split(":")[0]) for x in slots}
        free_h = [h for h in range(10, 24) if h not in used]
        if free_h:
            slots = list(slots)
            slots[len(slots) // 2] = f"{free_h[day.toordinal() % len(free_h)]:02d}:{int(str(slots[len(slots) // 2]).split(':')[1]):02d}"
    for s in slots[:n]:
        hh, mm = map(int, s.split(":"))
        base = datetime(day.year, day.month, day.day, hh, mm, tzinfo=tz)
        out.append(base + timedelta(minutes=seeded(day, acc["id"], s).uniform(-jit, jit)))
    return sorted(out)


def _day_bounds(cfg: dict, day: date) -> tuple[str, str]:
    tz = ZoneInfo(cfg.get("timezone", "Asia/Kolkata"))
    a = datetime(day.year, day.month, day.day, tzinfo=tz)
    return iso(a), iso(a + timedelta(days=1))


def inventory(ctx: Ctx, account_id: str):
    return ctx.db.execute("""
        SELECT r.id, r.clip_id, r.variant, c.source_id, c.score, c.features, s.priority, s.published_at, s.created_at
        FROM renders r JOIN clips c ON c.id=r.clip_id JOIN sources s ON s.id=c.source_id
        WHERE r.account_id=? AND r.status='qa_passed'""", (account_id,)).fetchall()


def review_score(row) -> float:
    try:
        rv = json.loads(row["variant"] or "{}").get("review") or {}
    except (json.JSONDecodeError, TypeError):
        rv = {}
    return float(rv.get("score") or 6.0)  # unreviewed = neutral


def _sort_key(row, now):
    pub = parse_iso(row["published_at"]) or parse_iso(row["created_at"].replace(" ", "T"))
    fresh = 1 if pub and (now - pub) < timedelta(hours=48) else 0
    return (-(row["priority"] or 0), -fresh, -review_score(row), -(row["score"] or 0))


def plan_account(ctx: Ctx, acc: dict, day: date, now_local: datetime) -> int:
    sc = ctx.cfg.get("schedule", {})
    lo, hi = _day_bounds(ctx.cfg, day)
    existing = ctx.db.execute("""
        SELECT p.scheduled_at, c.source_id, c.id AS clip_id, c.features FROM posts p JOIN renders r ON r.id=p.render_id
        JOIN clips c ON c.id=r.clip_id WHERE p.account_id=? AND p.status!='skipped'
        AND p.scheduled_at>=? AND p.scheduled_at<?""", (acc["id"], lo, hi)).fetchall()
    taken = [parse_iso(e["scheduled_at"]) for e in existing]
    target = effective_target(ctx, acc, day)
    free = [s for s in slot_times(ctx.cfg, acc, day, target)
            if s > now_local + timedelta(minutes=2) and all(abs(s - t) > timedelta(minutes=20) for t in taken)]
    free = free[: max(0, target - len(existing))]
    if not free:
        return 0
    # best clips go to the hours that perform best for this account (learned), earliest first on ties
    learned = learn.load(ctx)
    free.sort(key=lambda s: (-learn.weight(ctx, "post_hour", f"{s.astimezone(ZoneInfo('UTC')).hour:02d}", learned), s))
    per_source: dict[int, int] = {}
    last_source_time: dict[int, datetime] = {}
    for e in existing:
        per_source[e["source_id"]] = per_source.get(e["source_id"], 0) + 1
        t = parse_iso(e["scheduled_at"])
        last_source_time[e["source_id"]] = max(last_source_time.get(e["source_id"], t), t)
    max_src = int(sc.get("max_per_source_per_day", 3))
    gap_src = timedelta(hours=float(sc.get("min_hours_between_same_source", 3)))
    cross_gap = timedelta(hours=float(sc.get("min_hours_same_clip_other_account", 6)))
    now = utcnow()
    need_review = ctx.cfg.get("review", {}).get("enabled", True)
    inv = sorted([r for r in inventory(ctx, acc["id"]) if not need_review or '"review":' in (r["variant"] or "")],
                 key=lambda r: _sort_key(r, now))
    used: set[int] = set()
    n = 0
    # content mix: action / funny / story share of the day (followers know what to expect from the page)
    mix = sc.get("mix") or {"action": 0.4, "funny": 0.3, "story": 0.3}
    day_counts = {k: 0 for k in mix}
    for e in existing:
        day_counts[_category(e)] = day_counts.get(_category(e), 0) + 1
    cap = {k: max(1, round(v * (len(free) + len(existing)) + 0.49)) for k, v in mix.items()}
    planned_ids: list[tuple[int, float]] = []
    for slot in free:
        pick = None
        for strict in (True, False):
            for row in inv:
                if row["id"] in used or (strict and day_counts.get(_category(row), 0) >= cap.get(_category(row), 99)):
                    continue
                if not _series_ready(ctx, row, slot):
                    continue
                if _fits(ctx, row, slot, acc, per_source, last_source_time, max_src, gap_src, cross_gap):
                    pick = row
                    break
            if pick:
                break
        if not pick:
            continue
        row = pick
        sid = row["source_id"]
        ctx.db.execute("INSERT INTO posts(render_id,account_id,platform,scheduled_at) VALUES(?,?,?,?) "
                       "ON CONFLICT(render_id) DO UPDATE SET scheduled_at=excluded.scheduled_at, status='queued', "
                       "next_try_at=NULL, error=NULL WHERE posts.status IN ('skipped','failed')",
                       (row["id"], acc["id"], acc["platform"], iso(slot)))
        ctx.db.execute("UPDATE renders SET status='scheduled' WHERE id=?", (row["id"],))
        used.add(row["id"])
        per_source[sid] = per_source.get(sid, 0) + 1
        last_source_time[sid] = slot
        day_counts[_category(row)] = day_counts.get(_category(row), 0) + 1
        planned_ids.append((row["id"], float(row["score"] or 0)))
        n += 1
    _mark_trials(ctx, acc, day, planned_ids)
    ctx.db.commit()
    short = len(free) - n
    db.kv_set(ctx.db, f"shortage:{acc['id']}:{day.isoformat()}", str(short))
    if short:
        ctx.log.info("schedule %s %s: %d slots unfilled (inventory low)", acc["id"], day, short)
    return n


def _notify_manual(ctx: Ctx, after_id: int) -> None:
    """Videos you sent from Telegram: one message when their reels get time slots."""
    from ..services import telegram
    rows = ctx.db.execute("""SELECT s.id sid, s.title, s.video_id, COUNT(*) n, MIN(p.scheduled_at) first
        FROM posts p JOIN renders r ON r.id=p.render_id JOIN clips c ON c.id=r.clip_id JOIN sources s ON s.id=c.source_id
        WHERE p.id>? AND s.priority>=10 GROUP BY s.id""", (after_id,)).fetchall()
    tz = ZoneInfo(ctx.cfg.get("timezone", "Asia/Kolkata"))
    for r in rows:
        t = parse_iso(r["first"]).astimezone(tz)
        telegram.send(f"📅 {r['n']} reel(s) from {(r['title'] or r['video_id'])[:60]} are scheduled. "
                      f"First one: {t:%d %b %H:%M}.", [[("📅 Queue", "v:queue"), ("⚡ Post one now", "do:postnow")]])


def run(ctx: Ctx) -> int:
    now_local = local_now(ctx.cfg)
    from . import prestage
    ahead = prestage.enabled(ctx) or now_local.hour >= 22  # cloud posting: plan tomorrow too, so it can be staged
    days = [now_local.date()] + ([now_local.date() + timedelta(days=1)] if ahead else [])
    n = 0
    total_target = 0
    before = ctx.db.execute("SELECT COALESCE(MAX(id),0) FROM posts").fetchone()[0]
    for acc in ctx.cfg.get("accounts", []):
        total_target += int(acc.get("daily_target", 10))
        for d in days:
            n += plan_account(ctx, acc, d, now_local)
    if n:
        _notify_manual(ctx, before)
    inv = ctx.db.execute("SELECT COUNT(*) FROM renders WHERE status='qa_passed'").fetchone()[0]
    db.kv_set(ctx.db, "backlog_days", f"{inv / max(total_target, 1):.2f}")
    if inv / max(total_target, 1) < 1.0:
        try:
            from .channels import refill
            refill(ctx)
        except Exception as e:
            ctx.log.info("auto-refill skipped: %s", str(e)[:150])
    return n
