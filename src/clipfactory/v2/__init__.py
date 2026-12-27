"""ClipFactory v2: Gemini-watched content map, product lines (fight / funny / story series / compilations),
voice-synced captions and an editing FX pack (SFX, grades, shake, slow-mo, teaser, transitions).

Installed by one line at the end of pipeline.py:  from .v2 import hooks as _v2; _v2.install(STAGES, PRODUCTION)
Everything here is free/local except Gemini calls (your existing key)."""


def cfg(ctx) -> dict:
    """The `v2:` config block merged over defaults."""
    from .defaults import DEFAULTS, merge
    return merge(DEFAULTS, ctx.cfg.get("v2") or {})


def enabled(ctx) -> bool:
    return bool(cfg(ctx).get("enabled", True))
