"""Editing recipes: each moment type gets its own look, sound and pacing (the "editing skills")."""
from __future__ import annotations

TYPES = ("fight", "skill", "funny", "fail", "rage", "reaction", "wholesome", "story", "mission", "other")

_BASE = {"grade": "clean", "sfx": [("swoosh", "start")], "slowmo": False, "teaser": False, "shake": False,
         "punch_zooms": 1, "dead_air": False, "flash_joins": True, "glitch_joins": False, "outro": True,
         "captions": "reveal", "headline": True, "max_words": None, "join_punch": False,
         "finish": {"bloom": 0.10, "grain": 0, "vignette": "light", "sharpen": 0.45, "whip": False, "chroma": False}}

# finishing per type = how a Premiere editor would polish it (glow, grain, vignette, sharpen, whip cuts, fringe)
_FIN = {
    "fight": {"bloom": 0.22, "grain": 4, "vignette": "medium", "sharpen": 0.55, "whip": True, "chroma": True},
    "skill": {"bloom": 0.25, "grain": 3, "vignette": "medium", "sharpen": 0.55, "whip": True, "chroma": True},
    "funny": {"bloom": 0.12, "grain": 0, "vignette": None, "sharpen": 0.40, "whip": False, "chroma": False},
    "fail": {"bloom": 0.10, "grain": 3, "vignette": "light", "sharpen": 0.45, "whip": False, "chroma": True},
    "rage": {"bloom": 0.0, "grain": 7, "vignette": "strong", "sharpen": 0.60, "whip": False, "chroma": True},
    "reaction": {"bloom": 0.10, "grain": 0, "vignette": "light", "sharpen": 0.40, "whip": False, "chroma": False},
    "story": {"bloom": 0.18, "grain": 6, "vignette": "medium", "sharpen": 0.30, "whip": True, "chroma": False},
    "mission": {"bloom": 0.18, "grain": 5, "vignette": "medium", "sharpen": 0.40, "whip": True, "chroma": True},
    "wholesome": {"bloom": 0.24, "grain": 3, "vignette": "light", "sharpen": 0.30, "whip": False, "chroma": False},
    "compilation": {"bloom": 0.18, "grain": 2, "vignette": "light", "sharpen": 0.50, "whip": True, "chroma": False},
}

RECIPES: dict[str, dict] = {
    # action: cold-open teaser of the peak, slow-mo on the hit, impacts + shake, punchy grade
    "fight": {**_BASE, "grade": "punch", "teaser": True, "slowmo": True, "shake": True, "punch_zooms": 2,
              "glitch_joins": True,
              "sfx": [("whoosh", "start"), ("impact", "punches"), ("riser", "pre_peak_riser"),
                      ("boom", "peak"), ("glitch", "teaser_end"), ("whoosh", "joins")]},
    "skill": {**_BASE, "grade": "punch", "teaser": True, "slowmo": True, "shake": False, "punch_zooms": 2,
              "sfx": [("whoosh", "start"), ("riser", "pre_peak_riser"), ("bass_drop", "peak"),
                      ("glitch", "teaser_end"), ("whoosh", "joins")]},
    # comedy: bright warm grade, pops on reactions, ding / scratch on the punchline
    "funny": {**_BASE, "grade": "warm", "teaser": True, "punch_zooms": 2, "dead_air": True,
              "sfx": [("pop", "start"), ("pop", "punches"), ("ding", "peak"), ("swoosh", "teaser_end")]},
    "fail": {**_BASE, "grade": "warm", "teaser": True, "slowmo": True, "punch_zooms": 1, "dead_air": True,
             "sfx": [("pop", "start"), ("scratch", "peak"), ("swoosh", "teaser_end")]},
    "rage": {**_BASE, "grade": "punch", "shake": True, "punch_zooms": 2, "dead_air": True,
             "sfx": [("swoosh", "start"), ("impact", "punches"), ("bass_drop", "peak")]},
    "reaction": {**_BASE, "grade": "clean", "punch_zooms": 2, "dead_air": True,
                 "sfx": [("pop", "start"), ("pop", "punches")]},
    # story: cinematic grade, dead air removed, soft music bed (if you added tracks), series PART label
    "story": {**_BASE, "grade": "cinema", "punch_zooms": 0, "dead_air": True, "outro": False,
              "sfx": [("whoosh", "start"), ("swoosh", "joins")]},
    "mission": {**_BASE, "grade": "cinema", "punch_zooms": 1, "dead_air": True, "outro": False, "shake": True,
                "sfx": [("whoosh", "start"), ("impact", "punches"), ("swoosh", "joins")]},
    "wholesome": {**_BASE, "grade": "warm", "punch_zooms": 0, "dead_air": True,
                  "sfx": [("swoosh", "start"), ("ding", "peak")]},
    "other": {**_BASE, "grade": "clean", "dead_air": True},
    # compilation: numbered countdown, flash + glitch + whoosh on every cut
    "compilation": {**_BASE, "grade": "punch", "punch_zooms": 0, "glitch_joins": True, "outro": False,
                    "sfx": [("whoosh", "start"), ("whoosh", "joins"), ("tick", "joins_exact")]},
}


for _k, _f in _FIN.items():
    RECIPES[_k] = {**RECIPES[_k], "finish": _f}
for _k in ("funny", "rage", "reaction", "fail"):   # jump cuts get a quick punch-in (hides the cut, adds energy)
    RECIPES[_k]["join_punch"] = True


def get(kind: str) -> dict:
    return dict(RECIPES.get(kind) or RECIPES["other"])


def normalize_type(t: str | None) -> str:
    t = (t or "other").strip().lower()
    alias = {"action": "fight", "combat": "fight", "chase": "fight", "shootout": "fight", "kill": "fight",
             "comedy": "funny", "joke": "funny", "lol": "funny", "epic_fail": "fail", "angry": "rage",
             "lore": "story", "plot": "story", "cutscene": "story", "quest": "mission", "heist": "mission",
             "clutch": "skill", "stunt": "skill", "emotional": "wholesome", "react": "reaction"}
    t = alias.get(t, t)
    return t if t in TYPES else "other"
