"""Small shared helpers."""
from __future__ import annotations

import hashlib
import json
import os
import random
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).replace(microsecond=0, tzinfo=None).isoformat() + "Z"


def parse_iso(s: str | None) -> datetime | None:
    if not s:
        return None
    s = s.strip().replace("Z", "+00:00")
    if len(s) == 8 and s.isdigit():  # yt-dlp upload_date YYYYMMDD
        return datetime(int(s[:4]), int(s[4:6]), int(s[6:]), tzinfo=timezone.utc)
    dt = datetime.fromisoformat(s)
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def local_now(cfg: dict) -> datetime:
    return datetime.now(ZoneInfo(cfg.get("timezone", "Asia/Kolkata")))


def read_json(p: Path, default=None):
    try:
        return json.loads(Path(p).read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def write_json(p: Path, obj) -> None:
    p = Path(p)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, p)


def seeded(*parts) -> random.Random:
    h = hashlib.md5("|".join(map(str, parts)).encode()).hexdigest()
    return random.Random(int(h[:12], 16))


def is_inside(base: Path, p: Path) -> bool:
    """True if p (not following a final symlink) is inside base."""
    try:
        base_r = Path(base).resolve()
        parent = Path(p).parent.resolve()
        return (parent / Path(p).name).is_relative_to(base_r) and not Path(p).is_symlink()
    except (OSError, ValueError):
        return False


def iso_duration_s(s: str) -> float:
    """YouTube ISO-8601 duration (PT1H2M3S) -> seconds."""
    import re
    m = re.fullmatch(r"P(?:(\d+)D)?T?(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", s or "")
    if not m:
        return 0.0
    d, h, mi, se = (int(x or 0) for x in m.groups())
    return d * 86400 + h * 3600 + mi * 60 + se


def secrets_dir(cfg: dict) -> Path:
    from .config import ROOT
    p = Path(os.environ.get("CF_SECRETS_DIR") or cfg.get("paths", {}).get("secrets") or ROOT / "secrets")
    p.mkdir(parents=True, exist_ok=True)
    return p
