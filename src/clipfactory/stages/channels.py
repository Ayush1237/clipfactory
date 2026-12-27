"""channels: auto-watch YouTube channels you add from Telegram (/watch <link>), no YouTube API key needed.

Every production tick (~30 min) the channel's /streams and /videos pages are read (yt-dlp, a few KB) and new
videos / stream replays are queued for reels. Live streams on these channels are picked up by the live stage
(it checks every few minutes). The list is kept in the database, so config.yaml never changes.
"""
from __future__ import annotations

import json
import time

from .. import db
from ..context import Ctx
from ..services import telegram

KEY = "watch_channels"


def listed(ctx: Ctx) -> list[dict]:
    try:
        return json.loads(db.kv_get(ctx.db, KEY) or "[]")
    except json.JSONDecodeError:
        return []


def _save(ctx: Ctx, items: list[dict]) -> None:
    db.kv_set(ctx.db, KEY, json.dumps(items))


def _flat(url: str, n: int = 6) -> dict:
    import yt_dlp
    opts = {"quiet": True, "no_warnings": True, "extract_flat": True, "skip_download": True, "playlistend": n,
            "socket_timeout": 20}
    with yt_dlp.YoutubeDL(opts) as y:
        return y.extract_info(url, download=False) or {}


def resolve(link: str) -> dict:
    """Channel id + name from a channel link (@handle, /channel/UC..) or from any of its video links."""
    from ..actions import parse_link
    v = parse_link(link)
    if v:
        import yt_dlp
        with yt_dlp.YoutubeDL({"quiet": True, "no_warnings": True, "skip_download": True}) as y:
            i = y.extract_info(v["url"], download=False) or {}
        return {"id": i.get("channel_id") or "", "name": i.get("channel") or i.get("uploader") or ""}
    url = link.strip().split("?")[0].rstrip("/")
    if not url.startswith("http"):
        url = "https://www.youtube.com/" + (url if url.startswith("@") else "@" + url)
    i = _flat(url + "/videos", 1)
    return {"id": i.get("channel_id") or i.get("uploader_id") or "", "name": i.get("channel") or i.get("uploader") or
            i.get("title") or ""}


def recent(cid: str, n: int = 6) -> list[dict]:
    out = []
    for tab in ("streams", "videos"):
        try:
            for e in (_flat(f"https://www.youtube.com/channel/{cid}/{tab}", n).get("entries") or []):
                if e and len(str(e.get("id", ""))) == 11:
                    out.append({"id": e["id"], "title": e.get("title") or "", "live": e.get("live_status") == "is_live",
                                "upcoming": e.get("live_status") == "is_upcoming", "tab": tab})
        except Exception:
            continue
    return out


def add(ctx: Ctx, link: str, rights: str, profile: str) -> tuple[dict | None, list[dict]]:
    ch = resolve(link)
    if not ch["id"]:
        return None, []
    items = [c for c in listed(ctx) if c["id"] != ch["id"]]
    vids = recent(ch["id"])
    items.append({**ch, "rights": rights, "profile": profile, "since": time.time(),
                  "seen": [v["id"] for v in vids]})  # start fresh: only videos published from now on
    _save(ctx, items)
    return ch, vids


def remove(ctx: Ctx, cid: str) -> str:
    items = listed(ctx)
    keep = [c for c in items if c["id"] != cid]
    _save(ctx, keep)
    gone = next((c["name"] for c in items if c["id"] == cid), cid)
    return f"Stopped watching {gone}" if len(keep) < len(items) else "Not in the list"


def run(ctx: Ctx) -> int:
    from ..actions import add_video, parse_link
    items = listed(ctx)
    if not items:
        return 0
    n = 0
    every = float(ctx.cfg.get("channels", {}).get("check_every_min", 30)) * 60
    for c in items:
        if time.time() - float(c.get("checked", 0)) < every:
            continue
        c["checked"] = time.time()
        for v in recent(c["id"]):
            if v["id"] in c["seen"] or v["upcoming"]:
                continue
            if v["live"]:
                continue  # the live stage records running streams of watched channels
            c["seen"] = (c["seen"] + [v["id"]])[-200:]
            if ctx.db.execute("SELECT 1 FROM sources WHERE video_id=?", (v["id"],)).fetchone():
                continue
            kind, _msg = add_video(ctx, parse_link(f"https://youtu.be/{v['id']}"), c.get("rights") or "permission",
                                   c.get("profile"), {"title": v["title"], "channel": c["name"]})
            if kind == "queued":
                n += 1
                telegram.send(f"🆕 New on {c['name']}: {v['title'][:70]}\nQueued for reels automatically.",
                              [[("🎬 My videos", "v:videos")]])
    _save(ctx, items)
    return n


def refill(ctx: Ctx) -> int:
    """Shelf almost empty and nothing in the works: take the next unprocessed video from a watched channel
    (older uploads included). At most once a day, only channels you watch (= you have permission)."""
    from ..actions import add_video, parse_link
    from ..util import local_now
    if (db.kv_get(ctx.db, "auto_refill") or "on") != "on":
        return 0
    day = local_now(ctx.cfg).date().isoformat()
    if db.kv_get(ctx.db, "refill_day") == day:
        return 0
    busy = ctx.db.execute("SELECT COUNT(*) FROM sources WHERE status IN ('approved','scanning','downloaded',"
                          "'transcribed')").fetchone()[0]
    if busy:
        return 0
    for c in listed(ctx):
        for v in recent(c["id"], 15):
            if v["live"] or v["upcoming"] or ctx.db.execute("SELECT 1 FROM sources WHERE video_id=?",
                                                            (v["id"],)).fetchone():
                continue
            kind, _ = add_video(ctx, parse_link(f"https://youtu.be/{v['id']}"), c.get("rights") or "permission",
                                c.get("profile"), {"title": v["title"], "channel": c["name"]})
            if kind == "queued":
                db.kv_set(ctx.db, "refill_day", day)
                telegram.send(f"🔄 Shelf was running low, so I picked: {v['title'][:70]} ({c['name']}).",
                              [[("🎬 My videos", "v:videos")]])
                return 1
    return 0
