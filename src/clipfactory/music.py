"""Music for reels.

1. Instagram's own licensed songs (Audio API): Instagram attaches the song itself, it is never baked into the file,
   so no copyright problem. Only on Instagram, only songs Meta allows for apps (may differ from the app's list).
2. Your own background-music library by mood (data/music/<mood>/): baked into the video, under the voices. Used for
   YouTube, and on Instagram when no song is attached. Send mp3s to the bot to add tracks.
"""
from __future__ import annotations

import json
import random
import re
import shutil
from datetime import datetime
from pathlib import Path

from . import db, settings
from .config import ROOT

MOODS = ("hype", "funny", "suspense", "sad", "chill")
MOOD_LABEL = {"hype": "🔥 Hype", "funny": "😂 Funny", "suspense": "🕵️ Suspense", "sad": "💔 Sad", "chill": "😌 Chill"}
MOOD_OF = {"fight": "hype", "chase": "hype", "action": "hype", "stunt": "hype", "compilation": "hype", "race": "hype",
           "funny": "funny", "fail": "funny", "glitch": "funny", "story": "suspense", "mission": "suspense",
           "reveal": "suspense", "emotional": "sad", "sad": "sad"}
QUERIES = {"hype": ["bollywood party", "hindi rap", "punjabi"], "funny": ["funny", "comedy"],
           "suspense": ["suspense", "thriller"], "sad": ["arijit singh", "sad hindi"], "chill": ["lofi hindi", "chill"]}
QUICK = {"trending": None, "bollywood": "bollywood", "arijit": "arijit singh", "punjabi": "punjabi", "rap": "hindi rap"}
EXTS = (".mp3", ".m4a", ".wav", ".ogg", ".aac")


def folder(ctx, mood: str) -> Path:
    p = ctx.data / "music" / mood
    p.mkdir(parents=True, exist_ok=True)
    return p


def tracks(ctx, mood: str | None = None) -> list[Path]:
    moods = [mood] if mood in MOODS else list(MOODS)
    out = [f for m in moods for f in sorted(folder(ctx, m).iterdir()) if f.suffix.lower() in EXTS]
    if not out and mood is None:  # tracks from older versions (assets/music)
        out = sorted(p for p in (ROOT / "assets" / "music").glob("*") if p.suffix.lower() in EXTS)
    return out


def counts(ctx) -> dict[str, int]:
    return {m: len(tracks(ctx, m)) for m in MOODS}


def mood_for(kind: str, feats: dict | None = None) -> str:
    m = str((feats or {}).get("mood") or "").lower()
    return m if m in MOODS else MOOD_OF.get(str(kind or "").lower(), "chill")


def pick_bgm(ctx, mood: str, seed: int) -> Path | None:
    """A track of this mood (any mood if that folder is empty), the same one for the same reel."""
    pool = tracks(ctx, mood) or tracks(ctx)
    return random.Random(seed).choice(pool) if pool else None


def save_upload(ctx, src: Path, mood: str, name: str) -> Path:
    mood = mood if mood in MOODS else "chill"
    stem = re.sub(r"[^\w\- ]+", "", Path(name).stem).strip()[:60] or f"track_{int(datetime.now().timestamp())}"
    ext = Path(name).suffix.lower() if Path(name).suffix.lower() in EXTS else ".mp3"
    out = folder(ctx, mood) / f"{stem}{ext}"
    shutil.copy(src, out)
    return out


def remove(ctx, mood: str, name: str) -> bool:
    p = folder(ctx, mood) / Path(name).name
    if p.exists():
        p.unlink()
        return True
    return False


# ------------------------------------------------------------------------------------------- Instagram songs
def ig_songs(ctx, acc: dict, query: str | None) -> list[dict]:
    """Search Instagram's licensed music (cached for the day; trending when query is empty)."""
    if db.kv_get(ctx.db, "ig_audio_off") == "1":
        return []
    day = datetime.now().strftime("%Y%m%d")
    key = f"igsongs:{day}:{acc['id']}:{(query or '').lower()[:40]}"
    hit = db.kv_get(ctx.db, key)
    if hit:
        return json.loads(hit)
    from .services.instagram import IG
    try:
        res = IG(ctx, acc).search_audio(query or None)
    except Exception as e:
        ctx.log.info("Instagram song search failed (%s): %s", query, str(e)[:200])
        return []
    db.kv_set(ctx.db, key, json.dumps(res[:12]))
    return res[:12]


def volumes(kind: str) -> tuple[int, int]:
    """(song, game) volume 1-100: people talking -> song low; action -> song up."""
    return (25, 100) if mood_for(kind) in ("funny", "suspense", "sad") else (55, 80)


def song_config(song: dict, kind: str) -> dict:
    a, v = volumes(kind)
    return {"audio_id": song["audio_id"], "title": song.get("title", ""), "artist": song.get("artist", ""),
            "audio_volume": a, "video_volume": v}


def pick_ig_song(ctx, acc: dict, kind: str, feats: dict, seed: int) -> dict | None:
    """Automatic song for an Instagram reel (or None: then your BGM library is used)."""
    if acc.get("platform") != "instagram" or settings.music_mode(ctx) != "instagram":
        return None
    mood = mood_for(kind, feats)
    rnd = random.Random(seed)
    q = feats.get("song_query") or rnd.choice(QUERIES[mood] + [None])  # None = what's trending right now
    songs = [s for s in ig_songs(ctx, acc, q) if s.get("ms", 0) == 0 or s["ms"] >= 12000]
    if not songs and q is not None:
        songs = ig_songs(ctx, acc, None)
    if not songs:
        return None
    return song_config(songs[rnd.randrange(min(5, len(songs)))], kind)
