"""Defaults for the `v2:` block in config/config.yaml (anything you set there overrides these)."""
from __future__ import annotations

import copy

DEFAULTS: dict = {
    "enabled": True,
    "scout": {
        "chunk_minutes": 20,            # Gemini watches the video in pieces this long
        "max_chunks_per_source": 9,     # longer sources: only the hottest chunks (by chat/loudness/heatmap)
        "min_moment_score": 6.0,        # content-map score needed to become a candidate
        "judge": True,                  # 2nd pass: Gemini watches each cut candidate, fixes in/out + final score
        "judge_max_per_source": 24,
        "judge_batch": 4,               # clips judged per Gemini request (1 request instead of 4: saves the daily limit)
        "min_final_score": 7.0,         # judge score needed to become a clip
        "max_clips_per_source": 25,
        "chat_replay": True,            # past-stream chat speed = crowd-marked highlights (free)
        "chat_budget_minutes": 12,      # stop reading chat after this long (huge streams)
        "series": True,                 # story / mission arcs -> PART 1 / PART 2 / PART 3
        "compilations": True,           # leftover short good bits -> "Top moments" reel
        "proxy_height": 360,
    },
    "lengths": {                        # (min, max) seconds per moment type
        "fight": [12, 35], "skill": [10, 35], "funny": [8, 30], "fail": [8, 25], "rage": [8, 30],
        "reaction": [8, 30], "wholesome": [15, 45], "story": [30, 80], "mission": [25, 80], "other": [12, 45],
    },
    "captions": {
        "clip_model": "large-v3-turbo", # per-clip transcription (exact word timing). Fallbacks: medium, small
        "fallback_models": ["medium", "small"],
        "max_words": 4,                 # words on screen at once (short = feels in sync)
        "llm_romanize": True,           # Gemini fixes Hinglish spelling word-by-word (timing kept 1:1)
        "lead_s": 0.05,                 # show each word this much before it is spoken (feels on-beat)
        "max_word_s": 0.9,              # a word never lingers longer than this
        "align": "off",                 # "whisperx" = forced alignment (optional heavy install)
        "initial_prompt": "Bhai, chalo, mission, police, GTA, kya baat hai, arre yaar, ek number, game, kill, bro",
    },
    "fx": {
        "sfx": True, "sfx_volume_db": -5.0,
        "shake": True, "slowmo": True, "teaser": True, "dead_air": True, "grades": True,
        "music_types": ["story", "mission", "wholesome"],   # needs royalty-free .mp3 in assets/music/
        "music_volume": 0.10,
        "end_card": True, "end_card_secs": 0.6,   # designed cover at the very end = Instagram cover
        "voice_clarity": True,     # EQ + compressor so the streamer's voice cuts through game sound
        "bleep": "off",            # "strong" = beep over strong gaali in the AUDIO (captions are always masked)
        "focus_ring": True,        # red circle around the action Gemini points at (full-screen layout only)
        "sfx_variety": True,       # slightly different SFX pitch per reel
    },
    "looks": {                     # Lumetri-style colour grade baked into a per-clip LUT (see v2/looks.py)
        "enabled": True,
        "strength": 1.0,           # 0.5 = half-strength look
        "custom": {},              # e.g. {"blockbuster": "assets/luts/my_teal_orange.cube"} to use your own .cube
    },
    "safety": {
        "skip_copyright_music": True,   # Gemini hears a recognisable song (game radio etc.) -> skip the clip
        "skip_unsafe": True,            # slurs / hate / sexual / gore -> skip
        "mask_profanity": True,         # gaali in burned captions -> b***
    },
    # FREE Gemini API tier (no card): per project, per model, reset at midnight Pacific (~1:30 pm IST).
    # gemini-3.8-flash / 3.6-flash: 20 requests/day each, 5/min, 250k tokens/min. Flash-Lite: 500/day.
    # So: the scout (watching 20-min pieces) uses the two Flash models (40 pieces = ~13 h of video/day);
    # the judge + Hinglish spelling use Flash-Lite. Used-up models are skipped until the daily reset.
    "free_tier": True,
    "models": {
        "gemini_map": ["gemini-3.8-flash", "gemini-3.6-flash"],
        "gemini_judge": ["gemini-3.5-flash-lite", "gemini-3.1-flash-lite"],
        "gemini_text": ["gemini-3.1-flash-lite", "gemini-3.5-flash-lite"],
        # long videos: plan from text+thumbnails, then watch the best parts on YouTube itself
        "gemini_longmap": ["gemini-3.8-flash", "gemini-3.6-flash", "gemini-3.5-flash-lite"],
        "gemini_watch": ["gemini-3.8-flash", "gemini-3.6-flash", "gemini-3.5-flash-lite", "gemini-3.1-flash-lite"],
        # live streams: one call per recorded piece, so the high-quota Lite models
        "gemini_live": ["gemini-3.5-flash-lite", "gemini-3.1-flash-lite"],
    },
    "min_gap_s": {"flash": 13, "lite": 5},   # spacing between calls to the same model (free tier = 5/min)
    # ClipFactory's own daily request caps per job (so one job can't eat the whole free limit). Judging is batched
    # (4 clips per request), so 200 judge requests = up to 800 clips.
    "budgets": {"gemini_map": 38, "gemini_judge": 200, "gemini_text": 400, "gemini_longmap": 8,
                "gemini_watch": 150, "gemini_live": 300},
    "long_video": {"min_hours": 4, "windows": 10, "window_minutes": 20, "min_gap_minutes": 25},
    "longform": {                       # v3.4: videos >= min_hours are WATCHED on YouTube, only final clips download
        "enabled": True, "min_hours": 1.5,
        "youtube_hours_per_day": 7.5,   # Gemini free tier: 8 h of YouTube video per day
        "window_minutes": 20, "max_windows": 24, "minutes_per_tick": 25,   # 20-min parts = half the requests
        "pack_gap_s": 180,              # good parts less than 3 min apart are watched in one request
        "partial_reels": True,          # reels from the parts already watched start right away (no waiting)
        "fast_share": 0.4, "fast_max_hours": 2,   # ⚡ Fast mode (Settings): hottest 40% of a stream, max 2 h
        "full_watch_hours": 3,          # up to 3 h: Gemini watches everything (no planning, nothing wasted)
        "chat_budget_s": 900, "max_comments": 300, "storyboard_sheets": 40,
        "pad_s": 3.0,
    },
    "live_ai": {                        # v3.4: Gemini watches the live recording piece by piece
        "enabled": True, "quality": "720p",   # hd | 720p | saver
        "piece_minutes": 15, "min_score": 6.5, "max_posts_per_hour_per_account": 2,
    },
    "max_len": 92,                      # QA length limit for v2 reels (story parts run longer)
}


def merge(base: dict, over: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in (over or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = merge(out[k], v)
        else:
            out[k] = v
    return out
