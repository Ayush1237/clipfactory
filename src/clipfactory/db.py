"""SQLite storage. Schema is a frozen contract: extend via MIGRATIONS, never rename."""
from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

SCHEMA = """
CREATE TABLE IF NOT EXISTS sources(
  id INTEGER PRIMARY KEY,
  platform TEXT NOT NULL DEFAULT 'youtube',
  video_id TEXT NOT NULL UNIQUE,
  url TEXT NOT NULL,
  title TEXT, channel_id TEXT, channel_name TEXT,
  published_at TEXT, duration_s REAL, views INTEGER,
  score REAL DEFAULT 0,
  profile TEXT NOT NULL,
  rights_basis TEXT, rights_note TEXT,
  priority INTEGER DEFAULT 0,
  status TEXT NOT NULL DEFAULT 'new',
  error TEXT, local_dir TEXT,
  created_at TEXT DEFAULT (datetime('now')),
  updated_at TEXT DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS clips(
  id INTEGER PRIMARY KEY,
  source_id INTEGER NOT NULL REFERENCES sources(id),
  start_s REAL NOT NULL, end_s REAL NOT NULL,
  score REAL DEFAULT 0,
  hook_text TEXT, title TEXT, reason TEXT, lang TEXT,
  features TEXT,
  status TEXT NOT NULL DEFAULT 'proposed', error TEXT,
  created_at TEXT DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS renders(
  id INTEGER PRIMARY KEY,
  clip_id INTEGER NOT NULL REFERENCES clips(id),
  account_id TEXT NOT NULL,
  path TEXT, duration_s REAL,
  variant TEXT,
  title TEXT, caption TEXT, description TEXT, hashtags TEXT,
  status TEXT NOT NULL DEFAULT 'pending', qa_notes TEXT, error TEXT,
  created_at TEXT DEFAULT (datetime('now')),
  UNIQUE(clip_id, account_id)
);
CREATE TABLE IF NOT EXISTS posts(
  id INTEGER PRIMARY KEY,
  render_id INTEGER NOT NULL UNIQUE REFERENCES renders(id),
  account_id TEXT NOT NULL,
  platform TEXT NOT NULL,
  scheduled_at TEXT NOT NULL,
  posted_at TEXT, remote_id TEXT, permalink TEXT,
  status TEXT NOT NULL DEFAULT 'queued',
  attempts INTEGER DEFAULT 0, next_try_at TEXT, error TEXT
);
CREATE TABLE IF NOT EXISTS metrics(
  post_id INTEGER NOT NULL REFERENCES posts(id),
  fetched_at TEXT NOT NULL, age_h REAL,
  views INTEGER, likes INTEGER, comments INTEGER, shares INTEGER, saves INTEGER,
  avg_view_pct REAL, watch_time_s REAL, subs_gained INTEGER,
  raw TEXT,
  PRIMARY KEY(post_id, fetched_at)
);
CREATE TABLE IF NOT EXISTS runs(
  id INTEGER PRIMARY KEY, stage TEXT, started_at TEXT, finished_at TEXT,
  status TEXT, processed INTEGER, error TEXT
);
CREATE TABLE IF NOT EXISTS budget(
  day TEXT NOT NULL, service TEXT NOT NULL, used REAL DEFAULT 0,
  PRIMARY KEY(day, service)
);
CREATE TABLE IF NOT EXISTS kv(key TEXT PRIMARY KEY, value TEXT);
CREATE INDEX IF NOT EXISTS ix_sources_status ON sources(status);
CREATE INDEX IF NOT EXISTS ix_clips_status ON clips(status);
CREATE INDEX IF NOT EXISTS ix_renders_status ON renders(status);
CREATE INDEX IF NOT EXISTS ix_posts_due ON posts(status, scheduled_at);
"""

# Append-only list of SQL migrations (P01 wires versioning via kv('schema_version')).
MIGRATIONS: list[str] = []

# Services whose daily quota resets on a different clock.
_BUDGET_TZ = {"youtube": "America/Los_Angeles"}


def connect(data_dir: Path) -> sqlite3.Connection:
    data_dir.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(data_dir / "clipfactory.db", timeout=30)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA busy_timeout=30000")
    con.execute("PRAGMA foreign_keys=ON")
    return con


def init(con: sqlite3.Connection) -> None:
    con.executescript(SCHEMA)
    con.commit()


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0, tzinfo=None).isoformat() + "Z"


def _budget_day(service: str, tz: str = "Asia/Kolkata") -> str:
    if service.startswith("gemini"):  # Gemini's free limits reset at midnight Pacific (~1:30 pm IST): same day here
        tz = "America/Los_Angeles"
    return datetime.now(ZoneInfo(_BUDGET_TZ.get(service, tz))).date().isoformat()


def spend(con: sqlite3.Connection, service: str, amount: float, cap: float | None) -> bool:
    """Reserve `amount` of today's budget for `service`. False if it would exceed `cap`."""
    day = _budget_day(service)
    row = con.execute("SELECT used FROM budget WHERE day=? AND service=?", (day, service)).fetchone()
    used = row[0] if row else 0
    if cap is not None and used + amount > cap:
        return False
    con.execute(
        "INSERT INTO budget(day,service,used) VALUES(?,?,?) "
        "ON CONFLICT(day,service) DO UPDATE SET used=used+excluded.used",
        (day, service, amount),
    )
    con.commit()
    return True


def kv_get(con: sqlite3.Connection, key: str, default: str | None = None) -> str | None:
    row = con.execute("SELECT value FROM kv WHERE key=?", (key,)).fetchone()
    return row[0] if row else default


def kv_set(con: sqlite3.Connection, key: str, value: str) -> None:
    con.execute("INSERT INTO kv(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, value))
    con.commit()
