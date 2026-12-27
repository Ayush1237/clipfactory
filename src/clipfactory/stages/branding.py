"""branding (weekly): YouTube banner from the week's best covers, channel description/keywords,
"more like this" line on top posts. Instagram bio/profile pic can't be changed via API -> suggestion in Telegram."""
from __future__ import annotations

from datetime import timedelta
from pathlib import Path

from .. import db
from ..context import Ctx
from ..render.covers import make_banner
from ..services import telegram
from ..services.youtube import YTChannel
from ..util import iso, local_now, utcnow


def top_posts(ctx: Ctx, account_id: str, days: int = 7, n: int = 5):
    return ctx.db.execute("""SELECT p.*, r.variant, r.description, MAX(m.views) AS v FROM posts p
        JOIN renders r ON r.id=p.render_id JOIN metrics m ON m.post_id=p.id
        WHERE p.account_id=? AND p.posted_at>=? GROUP BY p.id ORDER BY v DESC LIMIT ?""",
                          (account_id, iso(utcnow() - timedelta(days=days)), n)).fetchall()


def build_banner(ctx: Ctx, acc: dict) -> Path | None:
    prev = ctx.data / "previews"
    frames = []
    for p in top_posts(ctx, acc["id"], 14, 6):  # clean frames (no text) of this week's best posts
        r = ctx.db.execute("SELECT clip_id FROM renders WHERE id=?", (p["render_id"],)).fetchone()
        f = prev / f"frame_{r['clip_id']}_{acc['id']}.jpg"
        if f.exists():
            frames.append(f)
    if not frames:
        frames = sorted(prev.glob("frame_*.jpg"), key=lambda f: -f.stat().st_mtime)[:3]
    b = acc.get("branding", {})
    out = ctx.data / "previews" / f"banner_{acc['id']}.jpg"
    out.parent.mkdir(parents=True, exist_ok=True)
    return make_banner(frames, b.get("title", acc["id"]), b.get("tagline", "Daily clips"), out)


def apply_banner(ctx: Ctx, account_id: str) -> str:
    acc = next(a for a in ctx.cfg["accounts"] if a["id"] == account_id)
    p = ctx.data / "previews" / f"banner_{account_id}.jpg"
    if not p.exists():
        p = build_banner(ctx, acc)
    if ctx.dry_run:
        return "dry run: banner not uploaded"
    YTChannel(ctx, acc).set_banner(p)
    return "banner updated"


def run(ctx: Ctx) -> int:
    br = ctx.cfg.get("branding", {})
    n = 0
    for acc in ctx.cfg.get("accounts", []):
        try:
            if acc["platform"] == "youtube":
                banner = build_banner(ctx, acc)
                if banner:
                    if br.get("auto_banner"):
                        telegram.send(f"{acc['id']}: {apply_banner(ctx, acc['id'])}")
                    else:
                        telegram.send_photo(banner, f"New banner for {acc['id']}?",
                                            [[("✅ Apply", f"banner:{acc['id']}"), ("❌ Skip", "noop:0")]])
                b = acc.get("branding", {})
                if b.get("channel_description") and not ctx.dry_run:
                    yc = YTChannel(ctx, acc)
                    kw = " ".join(f'"{k}"' for p in acc.get("profiles", [])
                                  for k in ctx.cfg["profiles"].get(p, {}).get("keywords", [])[:5])
                    yc.update_channel_text(b["channel_description"], kw)
                    pl_line = b.get("more_line")
                    if pl_line:
                        for p in top_posts(ctx, acc["id"]):
                            if p["description"] and pl_line not in p["description"]:
                                yc.update_description(p["remote_id"], p["description"] + "\n\n" + pl_line)
                n += 1
            else:
                b = acc.get("branding", {})
                if b.get("bio_suggestion"):
                    telegram.send(f"💡 {acc['id']} bio idea (paste in Instagram → Edit profile):\n{b['bio_suggestion']}")
        except Exception as e:
            ctx.log.warning("branding %s failed: %s", acc["id"], str(e)[:300])
    db.kv_set(ctx.db, "branding_last", local_now(ctx.cfg).date().isoformat())
    return n
