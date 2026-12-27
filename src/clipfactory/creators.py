"""Creators register: whose content you clip, since when, and the proof of permission (a screenshot sent to the bot).
Plus the emergency brake: remove everything made from one creator (if permission is ever withdrawn)."""
from __future__ import annotations

import json
from pathlib import Path

from . import actions, db
from .util import iso, utcnow

KEY = "creators"


def listed(ctx) -> dict:
    try:
        return json.loads(db.kv_get(ctx.db, KEY) or "{}")
    except ValueError:
        return {}


def _save(ctx, d: dict) -> None:
    db.kv_set(ctx.db, KEY, json.dumps(d))


def add_proof(ctx, cid: str, name: str, image: Path) -> Path:
    d = ctx.data / "proofs"
    d.mkdir(parents=True, exist_ok=True)
    out = d / f"{cid}.jpg"
    out.write_bytes(Path(image).read_bytes())
    reg = listed(ctx)
    reg[cid] = {**reg.get(cid, {}), "name": name, "proof": str(out), "since": reg.get(cid, {}).get("since") or iso(utcnow())}
    _save(ctx, reg)
    return out


def status(ctx, cid: str) -> str:
    r = listed(ctx).get(cid)
    return f"proof saved {r['since'][:10]}" if r and r.get("proof") else "no proof yet"


def purge(ctx, cid: str) -> str:
    """Stop all videos from this channel, cancel planned posts, and delete posted reels where the API allows."""
    srcs = ctx.db.execute("SELECT id FROM sources WHERE channel_id=? OR (video_id LIKE '%\\_%' ESCAPE '\\' AND "
                          "rights_note LIKE '%longform part of%' AND channel_id=?)", (cid, cid)).fetchall()
    stopped = 0
    for s in srcs:
        actions.stop_source(ctx, s["id"])
        stopped += 1
    posted = ctx.db.execute("""SELECT p.id, p.account_id, p.platform, p.remote_id FROM posts p
        JOIN renders r ON r.id=p.render_id JOIN clips c ON c.id=r.clip_id JOIN sources s ON s.id=c.source_id
        WHERE s.channel_id=? AND p.status='posted' AND p.remote_id IS NOT NULL AND p.remote_id NOT LIKE 'dry-%'""",
                            (cid,)).fetchall()
    deleted, failed = 0, 0
    for p in posted:
        acc = next((a for a in ctx.cfg.get("accounts", []) if a["id"] == p["account_id"]), None)
        try:
            if p["platform"] == "instagram" and acc:
                from .services.instagram import IG
                IG(ctx, acc)._req("DELETE", p["remote_id"])
            elif p["platform"] == "youtube" and acc:
                from .services.youtube import YTChannel
                YTChannel(ctx, acc).delete(p["remote_id"])
            else:
                raise RuntimeError("unknown platform")
            ctx.db.execute("UPDATE posts SET status='deleted' WHERE id=?", (p["id"],))
            deleted += 1
        except Exception as e:
            ctx.log.info("purge: could not delete post %s: %s", p["id"], str(e)[:150])
            failed += 1
    ctx.db.commit()
    reg = listed(ctx)
    reg.pop(cid, None)
    _save(ctx, reg)
    msg = f"🧹 Stopped {stopped} video(s) and cancelled their planned posts. Deleted {deleted} posted reel(s)."
    if failed:
        msg += f" {failed} couldn't be deleted by the API: remove them in the app (Telegram /errors lists them)."
    return msg
