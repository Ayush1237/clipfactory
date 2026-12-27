"""Config loader: config/config.yaml (+ profiles/*.yaml) with ${ENV} expansion."""
from __future__ import annotations

import os
import re
from pathlib import Path

import yaml
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[2]
_ENV = re.compile(r"\$\{([A-Z0-9_]+)\}")


def _expand(v):
    if isinstance(v, str):
        return _ENV.sub(lambda m: os.environ.get(m.group(1), ""), v)
    if isinstance(v, dict):
        return {k: _expand(x) for k, x in v.items()}
    if isinstance(v, list):
        return [_expand(x) for x in v]
    return v


def _truthy(v) -> bool:
    return str(v).strip().lower() in {"1", "true", "yes", "on"}


def load_config(path: str | os.PathLike | None = None) -> dict:
    load_dotenv(ROOT / ".env")
    p = Path(path or os.environ.get("CF_CONFIG", ROOT / "config" / "config.yaml"))
    if not p.exists():
        p = ROOT / "config" / "config.example.yaml"
    cfg = _expand(yaml.safe_load(p.read_text(encoding="utf-8")) or {})

    profiles: dict[str, dict] = {}
    for f in sorted((ROOT / "config" / "profiles").glob("*.yaml")):
        prof = _expand(yaml.safe_load(f.read_text(encoding="utf-8")) or {})
        if prof.get("name"):
            profiles[prof["name"]] = prof
    cfg["profiles"] = profiles

    cfg.setdefault("paths", {})
    data = Path(os.environ.get("CF_DATA_DIR") or cfg["paths"].get("data", "data"))
    if not data.is_absolute():
        data = ROOT / data
    cfg["paths"]["data"] = str(data)
    raw = cfg.get("dry_run", "true")
    cfg["dry_run"] = True if raw in ("", None) else _truthy(raw)
    cfg.setdefault("timezone", "Asia/Kolkata")
    cfg.setdefault("active_profiles", [])
    cfg.setdefault("accounts", [])
    return cfg
