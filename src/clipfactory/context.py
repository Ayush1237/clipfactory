"""Ctx is passed to every stage. Frozen contract: add fields only."""
from __future__ import annotations

import logging
import sqlite3
from dataclasses import dataclass
from pathlib import Path


@dataclass
class Ctx:
    cfg: dict
    db: sqlite3.Connection
    log: logging.Logger
    dry_run: bool
    data: Path
    only_profile: str | None = None

    def profile_names(self) -> list[str]:
        if self.only_profile:
            return [self.only_profile]
        row = self.db.execute("SELECT value FROM kv WHERE key='active_profiles'").fetchone()
        if row and row[0]:
            return [p for p in row[0].split(",") if p]
        return list(self.cfg.get("active_profiles", []))

    def profile(self, name: str) -> dict:
        return self.cfg["profiles"][name]

    def accounts_for(self, profile: str) -> list[dict]:
        return [a for a in self.cfg.get("accounts", []) if profile in a.get("profiles", [])]
