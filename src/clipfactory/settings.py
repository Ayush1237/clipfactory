"""Settings you can change from Telegram (⚙️ Settings). Stored in the database, so they survive restarts and never
rewrite config.yaml. config.yaml stays the default for anything not changed from the phone."""
from __future__ import annotations

from . import db

STYLES = ["reaction_pro", "reaction_auto", "clean"]
AUTO_HOURS = [0, 3, 6, 12]


def _kv(ctx, key: str) -> str:
    return db.kv_get(ctx.db, key) or ""


def paused(ctx) -> bool:
    return _kv(ctx, "publishing_paused") == "1"


def approval_on(ctx) -> bool:
    v = _kv(ctx, "approval_mode")
    if v in ("on", "off"):
        return v == "on"
    return bool(ctx.cfg.get("approval", {}).get("enabled"))


def auto_approve_hours(ctx) -> float:
    v = _kv(ctx, "auto_approve_hours") or str(ctx.cfg.get("approval", {}).get("auto_after_hours", 0) or 0)
    try:
        return max(0.0, float(v))
    except ValueError:
        return 0.0


def warmup_on(ctx) -> bool:
    v = _kv(ctx, "warmup")
    if v in ("on", "off"):
        return v == "on"
    return bool(ctx.cfg.get("growth", {}).get("warmup", True))


def daily_target(ctx, acc: dict) -> int:
    v = _kv(ctx, f"daily_target:{acc['id']}")
    return int(v) if v.isdigit() else int(acc.get("daily_target", 10))


def bleep(ctx, default: str = "off") -> str:
    v = _kv(ctx, "bleep")
    return v if v in ("off", "strong") else default


def notify_each_post(ctx) -> bool:
    v = _kv(ctx, "notify_each_post")
    if v in ("on", "off"):
        return v == "on"
    return bool(ctx.cfg.get("notify_each_post"))


def edit_style(ctx, acc: dict) -> str | None:
    v = _kv(ctx, f"edit_style:{acc['id']}")
    return v or None


def default_rights(ctx) -> str:
    return _kv(ctx, "default_rights")


def default_profile(ctx) -> str:
    v = _kv(ctx, "default_profile")
    names = list(ctx.cfg.get("profiles", {}))
    if v in names:
        return v
    act = ctx.profile_names() if hasattr(ctx, "profile_names") else []
    return (act or names or ["gta6"])[0]


def dry_run_override(con) -> bool | None:
    v = db.kv_get(con, "dry_run_override") or ""
    return {"on": True, "off": False}.get(v)


def connected(ctx, acc: dict) -> bool:
    """Same rule as the doctor: Instagram needs a token, YouTube needs its login file."""
    from .util import read_json, secrets_dir
    if int(acc.get("daily_target", 0) or 0) <= 0:
        return False
    if acc.get("platform") == "instagram":
        sec = read_json(secrets_dir(ctx.cfg) / f"ig_{acc['id']}.json", {}) or {}
        return bool(sec.get("token") or acc.get("token"))
    if acc.get("platform") == "youtube":
        return (secrets_dir(ctx.cfg) / f"yt_{acc['id']}.json").exists()
    return True


def accounts(ctx) -> list[dict]:
    """Accounts to show in Telegram: connected ones (all of them if none is connected yet, e.g. test mode)."""
    accs = ctx.cfg.get("accounts", [])
    on = [a for a in accs if connected(ctx, a)]
    return on or accs[:1]


GAME_WORDS = ["GTA 6", "Jason", "Lucia", "Vice City", "Leonida", "Rockstar", "Techno Gamerz", "Ujjwal"]
ACCENTS = ["&H0000E5FF", "&H00FFE500", "&H0033FF66", "&H00008CFF"]   # yellow, cyan, green, orange (ASS BGR)


def game_words(ctx) -> list[str]:
    import json
    try:
        extra = json.loads(db.kv_get(ctx.db, "game_words") or "[]")
    except ValueError:
        extra = []
    return list(dict.fromkeys(GAME_WORDS + [str(w) for w in extra]))


def weekly_accent(ctx, default: str) -> str:
    """A different highlight colour every week, so the feed never looks mass-produced."""
    if (db.kv_get(ctx.db, "rotate_style") or "on") != "on":
        return default
    from datetime import date
    return ACCENTS[date.today().isocalendar()[1] % len(ACCENTS)]


def spoiler_policy(ctx) -> str:
    v = db.kv_get(ctx.db, "spoiler") or "hold"
    return v if v in ("hold", "label", "off") else "hold"


def trials_per_day(ctx) -> int:
    v = db.kv_get(ctx.db, "trials_per_day") or "1"
    return int(v) if v.isdigit() else 1


def handle(ctx, acc: dict) -> str:
    return str(acc.get("handle") or db.kv_get(ctx.db, f"ig_username:{acc['id']}") or "").lstrip("@")


RISKY = {"approveall", "dryrun", "restart", "fix", "purge", "update"}


def _pin_hash(pin: str) -> str:
    import hashlib
    return hashlib.sha256(("clipfactory-pin:" + pin.strip()).encode()).hexdigest()


def pin_set(ctx) -> bool:
    return bool(db.kv_get(ctx.db, "pin_hash"))


def pin_ok(ctx, pin: str) -> bool:
    return bool(pin) and db.kv_get(ctx.db, "pin_hash") == _pin_hash(pin)


def set_pin(ctx, pin: str | None) -> None:
    db.kv_set(ctx.db, "pin_hash", _pin_hash(pin) if pin else "")


def cycle(values: list, current):
    try:
        return values[(values.index(current) + 1) % len(values)]
    except ValueError:
        return values[0]


# ------------------------------------------------------------------------------------------- v3.7 music / memes / polls
MUSIC_MODES = ("instagram", "bgm", "off")


def music_mode(ctx) -> str:
    """instagram = a licensed song from Instagram's own library on IG reels (BGM from your library on YouTube);
    bgm = only your own background-music library; off = game sound only."""
    m = db.kv_get(ctx.db, "music_mode") or "instagram"
    return m if m in MUSIC_MODES else "instagram"


def memes_on(ctx) -> bool:
    return (db.kv_get(ctx.db, "memes") or "on") == "on"


def poll_mode(ctx) -> str:
    """auto = poll when the reel has a good either/or question, otherwise a comment prompt; prompt = only comment
    prompts; off = neither."""
    m = db.kv_get(ctx.db, "poll_mode") or "auto"
    return m if m in ("auto", "prompt", "off") else "auto"


def auto_long_on(ctx) -> bool:
    """After a long stream (1 h+) is done: make a 'best moments' YouTube video by itself."""
    return (db.kv_get(ctx.db, "auto_long") or "on") == "on"


def auto_long_voice(ctx) -> str:
    """ai = fully automatic (free AI voice); me = the bot asks you to record each part."""
    v = db.kv_get(ctx.db, "auto_long_voice") or "ai"
    return v if v in ("ai", "me") else "ai"


# ------------------------------------------------------------------------------------------- v4.0 info posts
def info_daily_on(ctx) -> bool:
    """One ready-to-post info carousel (slides + caption + reel) in Telegram every day. You post it yourself."""
    return (db.kv_get(ctx.db, "info_daily") or "on") == "on"


def info_hour(ctx) -> int:
    """Local hour after which the daily info post is made (so it's ready for the evening, when saves are highest)."""
    v = db.kv_get(ctx.db, "info_hour") or "17"
    return int(v) if v.isdigit() and 0 <= int(v) <= 23 else 17


def stream_mode(ctx) -> str:
    """max = Gemini watches as much of a long stream as it can (most reels, uses more of the daily limit);
    fast = only the hottest parts (chat explosions, most replayed, Gemini's top picks): fewer reels, ~2 h of limit."""
    v = db.kv_get(ctx.db, "stream_mode") or "max"
    return v if v in ("max", "fast") else "max"
