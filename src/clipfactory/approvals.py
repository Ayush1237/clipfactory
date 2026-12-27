"""Approval cards in Telegram: the reel video + caption + buttons. Every card remembers its message id, so when a
reel is approved / rejected / auto-approved, the card is updated and its buttons disappear (no stale buttons)."""
from __future__ import annotations

import json
from pathlib import Path

from .services import telegram

TYPE_EMOJI = {"fight": "💥", "skill": "🎯", "funny": "😂", "fail": "💀", "rage": "😤", "reaction": "😱",
              "wholesome": "🥹", "story": "🎬", "mission": "🎯", "compilation": "🔥"}


def card_buttons(rid: int) -> list[list[tuple[str, str]]]:
    return [[("✅ Post", f"ap:{rid}"), ("❌ Reject", f"rj:{rid}")],
            [("⚡ Post now", f"pn:{rid}"), ("✏️ Heading", f"hd:{rid}"), ("🎨 Colour", f"lk:{rid}")],
            [("🛠 Edit: cover, trim, music, words…", f"ed:{rid}")]]


def card_caption(ctx, r) -> str:
    clip = ctx.db.execute("SELECT * FROM clips WHERE id=?", (r["clip_id"],)).fetchone()
    feats = json.loads((clip["features"] if clip else None) or "{}")
    v = json.loads(r["variant"] or "{}")
    kind = "compilation" if feats.get("format") == "compilation" else (feats.get("type") or "")
    head = [f"#{r['id']} · {r['account_id']}"]
    if kind:
        head.append(f"{TYPE_EMOJI.get(kind, '🎞')} {kind}")
    if clip and clip["score"]:
        head.append(f"score {float(clip['score']):.1f}")
    if v.get("look"):
        head.append(f"🎨 {v['look']}")
    if r["duration_s"]:
        head.append(f"{float(r['duration_s']):.0f}s")
    return " · ".join(head) + "\n\n" + (r["caption"] or "")[:700]


BOT_UPLOAD_LIMIT = 48 * 1024 * 1024  # Telegram bots can't upload videos over 50 MB


def phone_copy(path: Path) -> Path:
    """Reels over Telegram's 50 MB bot limit get a lighter preview copy (same edit, 720p) so the card still arrives."""
    path = Path(path)
    if path.stat().st_size <= BOT_UPLOAD_LIMIT:
        return path
    out = path.with_name(path.stem + "_tg.mp4")
    if not out.exists() or out.stat().st_mtime < path.stat().st_mtime:
        from .services import ffmpeg
        ffmpeg.run(["-i", path, "-vf", "scale=720:-2", "-c:v", "libx264", "-preset", "veryfast", "-crf", "28",
                    "-maxrate", "3M", "-bufsize", "6M", "-c:a", "aac", "-b:a", "96k", "-movflags", "+faststart", out])
    return out


def send_card(ctx, r, variant: dict | None = None) -> bool:
    """Send the approval card; store message id in the render's variant. True if delivered."""
    variant = variant if variant is not None else json.loads(r["variant"] or "{}")
    if not r["path"] or not Path(r["path"]).exists():
        return False
    try:
        video = phone_copy(Path(r["path"]))
    except Exception:
        video = Path(r["path"])
    res = telegram.send_video(video, caption=card_caption(ctx, r), buttons=card_buttons(r["id"]))
    mid = telegram.msg_id(res)
    if not mid:
        return False
    variant.update({"approval_sent": True, "approval_msg": mid})
    variant.pop("ask_again", None)
    ed = variant.get("edits") or {}
    if (ed.get("cover_image") or ed.get("cover_t") is not None) and variant.get("cover") and Path(variant["cover"]).exists():
        try:  # owner changed the cover: show how it sits on the profile grid
            from .edits import grid_preview
            telegram.send_photo(grid_preview(ctx, Path(variant["cover"]), r["id"]),
                                f"🖼 #{r['id']} on your profile grid (Instagram shows covers as 3:4 tiles)")
        except Exception:
            pass
    ctx.db.execute("UPDATE renders SET variant=? WHERE id=?", (json.dumps(variant), r["id"]))
    ctx.db.commit()
    return True


def close_card(ctx, rid: int, note: str) -> None:
    """Show the outcome on the card and remove its buttons."""
    r = ctx.db.execute("SELECT * FROM renders WHERE id=?", (rid,)).fetchone()
    if not r:
        return
    v = json.loads(r["variant"] or "{}")
    mid = v.get("approval_msg")
    if not mid:
        return
    res = telegram.edit_caption(mid, f"{note}\n\n{card_caption(ctx, r)}"[:1000], None)
    if not (isinstance(res, dict) and res.get("ok")):
        telegram.remove_buttons(mid)
    v["approval_msg_closed"] = note
    ctx.db.execute("UPDATE renders SET variant=? WHERE id=?", (json.dumps(v), rid))
    ctx.db.commit()
