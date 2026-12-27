"""discover: allowlisted channels -> scored new sources; daily scouting report (suggestions only)."""
from __future__ import annotations

import math
import os
from datetime import timedelta
from statistics import median

from .. import db
from ..context import Ctx
from ..services.youtube import QuotaExceeded, YTPublic
from ..util import iso, iso_duration_s, local_now, parse_iso, utcnow


def _minmax(xs: list[float]) -> list[float]:
    lo, hi = min(xs), max(xs)
    return [0.5 if hi == lo else (x - lo) / (hi - lo) for x in xs]


def score_candidates(cands: list[dict]) -> list[dict]:
    if not cands:
        return []
    v = _minmax([c["velocity"] for c in cands])
    o = _minmax([math.log1p(c["outlier"]) for c in cands])
    for c, a, b in zip(cands, v, o):
        c["score"] = round(0.6 * a + 0.4 * b, 4)
    return sorted(cands, key=lambda c: c["score"], reverse=True)


def _today_count(ctx: Ctx, profile: str) -> int:
    day = local_now(ctx.cfg).date().isoformat()
    return ctx.db.execute("SELECT COUNT(*) FROM sources WHERE profile=? AND priority<10 AND platform='youtube' "
                          "AND date(created_at,'+330 minutes')=?", (profile, day)).fetchone()[0]


def run(ctx: Ctx) -> int:
    if not os.environ.get("YT_API_KEY"):
        if db.kv_get(ctx.db, "warn_no_yt_key") != local_now(ctx.cfg).date().isoformat():
            ctx.log.warning("YT_API_KEY not set: auto discovery off (manual /run <url> still works)")
            db.kv_set(ctx.db, "warn_no_yt_key", local_now(ctx.cfg).date().isoformat())
        return 0
    gcfg = ctx.cfg.get("discovery", {})
    yt = YTPublic(ctx)
    inserted = 0
    for pname in ctx.profile_names():
        prof = ctx.cfg["profiles"].get(pname)
        if not prof:
            continue
        d = prof.get("discovery", {})
        room = int(d.get("max_new_sources_per_day", 6)) - _today_count(ctx, pname)
        backlog = float(db.kv_get(ctx.db, "backlog_days", "0") or 0)
        if backlog > float(ctx.cfg.get("schedule", {}).get("inventory_target_days", 1.5)) * 2:
            ctx.log.info("discover %s: backlog %.1f days, skipping", pname, backlog)
            continue
        cands = []
        try:
            for ch in prof.get("allowed_channels") or []:
                cands += _channel_candidates(ctx, yt, ch, d, gcfg, pname)
            if room > 0:
                for c in score_candidates(cands)[:room]:
                    cur = ctx.db.execute(
                        "INSERT OR IGNORE INTO sources(platform,video_id,url,title,channel_id,channel_name,published_at,"
                        "duration_s,views,score,profile,status) VALUES('youtube',?,?,?,?,?,?,?,?,?,?,'new')",
                        (c["video_id"], f"https://www.youtube.com/watch?v={c['video_id']}", c["title"],
                         c["channel_id"], c["channel_name"], c["published_at"], c["duration_s"], c["views"],
                         c["score"], pname))
                    inserted += cur.rowcount
                ctx.db.commit()
            _scout(ctx, yt, prof, d)
        except QuotaExceeded as e:
            ctx.log.warning("discover: %s", e)
            break
    return inserted


def _channel_candidates(ctx, yt: YTPublic, ch: dict, d: dict, gcfg: dict, pname: str) -> list[dict]:
    try:
        ids = yt.playlist_recent(yt.uploads_playlist(ch["channel_id"]), 15)
        vids = yt.videos(ids)
    except QuotaExceeded:
        raise
    except Exception as e:
        ctx.log.warning("discover channel %s failed: %s", ch.get("name"), e)
        return []
    views_all = [int(v.get("statistics", {}).get("viewCount", 0)) for v in vids] or [1]
    med = max(median(views_all), 1)
    now = utcnow()
    max_age = timedelta(hours=float(d.get("published_within_hours", 72)))
    out = []
    for v in vids:
        sn, st, cd = v["snippet"], v.get("statistics", {}), v.get("contentDetails", {})
        if sn.get("liveBroadcastContent", "none") != "none":
            continue
        pub = parse_iso(sn["publishedAt"])
        dur = iso_duration_s(cd.get("duration", ""))
        views = int(st.get("viewCount", 0))
        if now - pub > max_age or views < int(d.get("min_views", 0)):
            continue
        if not (gcfg.get("min_source_s", 120) <= dur <= gcfg.get("max_source_s", 14400)):
            continue
        if ctx.db.execute("SELECT 1 FROM sources WHERE video_id=?", (v["id"],)).fetchone():
            continue
        hours = max((now - pub).total_seconds() / 3600, 1)
        out.append({"video_id": v["id"], "title": sn["title"], "channel_id": sn["channelId"],
                    "channel_name": sn["channelTitle"], "published_at": iso(pub), "duration_s": dur,
                    "views": views, "velocity": views / hours, "outlier": views / med})
    return out


def _scout(ctx: Ctx, yt: YTPublic, prof: dict, d: dict) -> None:
    today = local_now(ctx.cfg).date().isoformat()
    key = f"scouted:{prof['name']}"
    if db.kv_get(ctx.db, key) == today:
        return
    db.kv_set(ctx.db, key, today)
    n = int(ctx.cfg.get("discovery", {}).get("scout_queries_per_day", 2))
    allowed = {c["channel_id"] for c in prof.get("allowed_channels") or []}
    after = iso(utcnow() - timedelta(hours=72)).replace(".000", "")
    lines = []
    for q in (prof.get("keywords") or [])[:n]:
        for it in yt.search(q, after):
            sn = it["snippet"]
            if sn["channelId"] not in allowed:
                lines.append(f"- **{sn['channelTitle']}** (`{sn['channelId']}`): "
                             f"[{sn['title']}](https://youtu.be/{it['id']['videoId']})")
    if lines:
        p = ctx.data / "reports" / f"scouting-{prof['name']}-{today}.md"
        p.parent.mkdir(parents=True, exist_ok=True)
        uniq = list(dict.fromkeys(lines))
        p.write_text(f"# Scouting {prof['name']} {today}\nAdd creators you have rights for to "
                     f"config/profiles/{prof['name']}.yaml → allowed_channels\n\n" + "\n".join(uniq), encoding="utf-8")
        db.kv_set(ctx.db, f"scouting_count:{today}", str(len(uniq)))
