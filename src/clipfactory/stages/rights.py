"""rights: new -> approved | rejected. Only allowlisted creators (or manual adds with a rights flag) pass."""
from __future__ import annotations

from ..context import Ctx
from ..models import RIGHTS_BASIS


def decide(row, prof: dict | None, require: bool = True) -> tuple[str, str | None, str | None, str]:
    """Returns (status, rights_basis, note, reason)."""
    if row["rights_basis"] in RIGHTS_BASIS:
        return "approved", row["rights_basis"], row["rights_note"], "manual rights flag"
    if prof:
        for ch in prof.get("allowed_channels") or []:
            if ch.get("channel_id") and ch["channel_id"] == row["channel_id"]:
                rb = ch.get("rights_basis")
                if rb in RIGHTS_BASIS:
                    return "approved", rb, ch.get("proof"), f"allowlisted ({rb})"
                return "rejected", None, None, f"allowlisted channel has invalid rights_basis: {rb}"
    if not require:
        return "approved", "unverified", None, "rights check disabled in config"
    return "rejected", None, None, "creator not in allowed_channels"


def run(ctx: Ctx) -> int:
    require = ctx.cfg.get("safety", {}).get("require_rights_basis", True)
    n = 0
    for row in ctx.db.execute("SELECT * FROM sources WHERE status='new'").fetchall():
        status, rb, note, reason = decide(row, ctx.cfg["profiles"].get(row["profile"]), require)
        ctx.db.execute("UPDATE sources SET status=?, rights_basis=COALESCE(?,rights_basis), "
                       "rights_note=COALESCE(?,rights_note), error=?, updated_at=datetime('now') WHERE id=?",
                       (status, rb, note, None if status == "approved" else reason, row["id"]))
        ctx.log.info("rights %s: %s (%s)", row["video_id"], status, reason)
        n += 1
    ctx.db.commit()
    return n
