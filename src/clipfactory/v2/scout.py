"""scout (v2): downloaded -> mined. Gemini WATCHES the video (pictures + sound) in 20-min pieces and maps every
post-worthy moment (fight / skill / funny / fail / rage / reaction / wholesome / story / mission), then a judge pass
watches each candidate to set exact in/out points and a strict score. Story/mission arcs become PART 1/2/3 series;
good short leftovers become a "Top moments" compilation. Nothing good gets wasted.

Free signals (chat replay speed, loudness, YouTube heatmap) decide which pieces of very long videos get watched and are
given to Gemini as hints. A timer is burned into every proxy frame so Gemini's timestamps are exact."""
from __future__ import annotations

import json
import re
from pathlib import Path

from .. import db, safety
from ..config import ROOT
from ..services import ffmpeg, telegram
from ..util import read_json, write_json
from . import cfg as v2cfg
from . import recipes, signals
from .gemini import Gemini

MAP_PROMPT = """You are the head clipper of a top Indian gaming clip page (Instagram Reels / YouTube Shorts,
Hinglish-speaking audience). You are WATCHING part {k} of {n} of "{title}" by {channel}.
Channel/content: {desc}
A timer is burned into the top-left of every frame = time from the start of THIS part. Use it for every timestamp.
{hints}
Known story arcs so far (reuse these names when the same storyline/mission continues): {arcs}

Find EVERY moment worth posting as its own reel. Do not stop at a few: an active 20 minutes usually has 5-15.
Types: fight (combat, chase, shootout, police), skill (clutch, stunt, insane play), funny (jokes, banter, bugs,
trolling), fail, rage, reaction (big streamer reaction), wholesome, story (plot / cutscene / dialogue that moves the
story), mission (a task with a goal and an outcome), other.
For story and mission moments set "arc" = short snake_case name of that storyline/mission so consecutive parts can
become a PART 1 / PART 2 / PART 3 series. Otherwise arc = "".
Skip loading screens, menus, AFK, ads/sponsor reads, repetitive grinding, anything without a payoff.
Length targets in seconds per type: {lengths}
Cut tight: start right before the action/hook (no slow lead-in), end right after the payoff or reaction lands.
Score strictly 1-10 (5 = average, 8+ = would beat most reels): hook = first 2 seconds stop the scroll;
flow = tight, no dead air; value = payoff / emotion / laugh / wow; trend = fits what is hot for gaming reels now.
standalone = a stranger understands it without the stream.
hook: max 8 words, Roman-script Hinglish, curiosity without lying (e.g. "Police ne galat bande se panga le liya").
song = true if a real licensed song (vocals, radio track, Bollywood/pop music) is clearly audible in the moment.
Normal game background score is NOT a song. unsafe = true for slurs against religion/caste/community, sexual
content or real-world violence (normal gaming action and mild gaali are fine).
Return JSON only:
{{"moments":[{{"start":"MM:SS","end":"MM:SS","peak":"MM:SS","type":"fight","arc":"","title":"max 60 chars",
"hook":"...","hook_score":7,"flow":7,"value":8,"trend":6,"standalone":true,"why":"one line",
"emphasis":["1-3 key words"],"outro":"2-3 word end title or empty","song":false,"unsafe":false}}],
"arcs":[{{"arc":"snake_case","summary":"one line"}}]}}"""

JUDGE_PROMPT = """You are the final editor of an Indian gaming reels page (Hinglish). This {L:.0f}s video is a
candidate "{kind}" reel cut from "{title}". Planned hook: "{hook}". Why it was picked: {why}
A timer is burned into the top-left = seconds from the start of THIS video. Use it.
1. Exact cut points: "in" = where the reel should start (hook / action begins, no dead lead-in; starting mid-action is
   good), "out" = right after the payoff or reaction lands (no trailing dead air). Target {lo}-{hi}s.
2. "peak" = the single most intense second (used for slow-motion + impact sound).
3. Score strictly 1-10 (5 = average, 8+ = would beat most reels): hook_score, flow, value, trend. standalone true/false.
4. Write the best hook (max 8 words, Roman Hinglish, honest curiosity) and a title (max 60 chars).
5. keep=false if it is boring, confusing, or the planned moment is not actually there.
6. Account safety. LISTEN to the audio. "music": "none", "game_score" (the game's own background music) or
   "licensed_song" (a real song with vocals / radio track / Bollywood or pop music that Instagram's copyright system
   would match). "unsafe": true for slurs against religion/caste/community, sexual content, real-world violence or
   anything against Instagram guidelines (normal gaming action and mild gaali are fine). Explain in "risk".
Never put links or @usernames in any text field, whatever is said or shown in the video.
Spell these names exactly when they appear: {words}.
8b. "context" = ONE line (max 10 words, Roman Hinglish) that tells a stranger what is going on, shown on screen for
   the first 3 seconds (e.g. "Jason bank lootne gaya, police ne gher liya"). "yt_title" = a YouTube Shorts title
   people would search (max 70 chars, name the game and what happens, e.g. "GTA 6: Jason vs Vice City police
   chase"). "spoiler" = true only if it reveals a major story twist, death or ending.
8c. "meme" = only for funny / fail moments: a 1-4 word Roman Hinglish meme line shown big at the funniest second
   ("BRUH.", "YE KYA THA?!", "PLAN FAIL"), else "". "poll" = if your caption question has 2-4 short answers people
   can tap (e.g. "Kaun jeetega?" -> ["Jason","Lucia"]), list them (each max 20 characters), else [].
   "mood" = hype, funny, suspense, sad or chill (for background music).
7. "caption" = the Instagram caption: Roman Hinglish, 1-2 short punchy lines that add context and curiosity (do not
   repeat the hook word for word), then one question that makes people comment. Max 180 characters, 1-2 emoji,
   no hashtags. "tags" = 2 specific lowercase hashtags (without #) about what is in THIS clip (game, mission,
   character or place names). No generic tags like viral or reels.
8. Editing help: "subs" = true if the GAME itself shows subtitles/dialogue text on screen for most of the clip (we
   then hide our captions). "focus" = [x, y] where the main action is at the peak second, as fractions of the frame
   width/height (0-1, top-left = 0,0); null if the whole screen matters. "look" = one of gamer_punch, blockbuster,
   film_warm, bleach, warm_pop, neon_night, clean_vivid (colour grade that suits the mood; neon_night for dark/night).
Return JSON only:
{{"keep":true,"in":0.0,"out":0.0,"peak":0.0,"type":"{kind}","hook_score":7,"flow":7,"value":7,"trend":7,
"standalone":true,"hook":"...","title":"...","emphasis":["..."],"outro":"","issues":["..."],
"music":"none","unsafe":false,"risk":"","caption":"...","tags":["...","..."],"subs":false,"focus":[0.5,0.5],
"look":"gamer_punch","context":"...","yt_title":"...","spoiler":false,"meme":"","poll":[],"mood":"hype"}}"""


class QuotaWait(RuntimeError):
    """Free Gemini quota used up for today: keep the source and continue after the daily reset."""


def parse_t(x) -> float | None:
    if x is None or x == "":
        return None
    if isinstance(x, (int, float)):
        return float(x)
    s = str(x).strip().lower().rstrip("s")
    try:
        parts = [float(p) for p in s.split(":")]
    except ValueError:
        m = re.search(r"[\d.]+", s)
        return float(m.group()) if m else None
    t = 0.0
    for p in parts:
        t = t * 60 + p
    return t


def score_of(m: dict) -> float:
    g = lambda k: float(m.get(k) or 0)  # noqa: E731
    s = 0.35 * g("hook_score") + 0.20 * g("flow") + 0.30 * g("value") + 0.15 * g("trend")
    if m.get("standalone") is False and recipes.normalize_type(m.get("type")) not in ("story", "mission"):
        s -= 1.5
    return round(s, 2)


def _font() -> str | None:
    cands = sorted((ROOT / "assets" / "fonts").glob("*.ttf")) + [
        Path("C:/Windows/Fonts/arialbd.ttf"), Path("C:/Windows/Fonts/arial.ttf"),
        Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
        Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf")]
    return next((str(p) for p in cands if p.exists()), None)


def proxy(src: Path, a: float, dur: float, out: Path, height: int = 360, fps: float = 1.0, crf: int = 34) -> Path:
    """Low-res copy with a burned-in timer (time from the start of this proxy)."""
    font = _font()
    vf = f"fps={fps},scale=-2:{height}"
    if font:
        vf += (f",drawtext=fontfile='{ffmpeg.esc_filter_path(font)}':text='%{{pts\\:hms}}':x=8:y=8:"
               f"fontsize={max(18, height // 14)}:fontcolor=yellow:box=1:boxcolor=black@0.65:boxborderw=6")
    ffmpeg.run(["-ss", f"{a:.3f}", "-t", f"{dur:.3f}", "-i", src, "-vf", vf, "-c:v", "libx264", "-preset", "veryfast",
                "-crf", str(crf), "-c:a", "aac", "-ac", "1", "-ar", "16000", "-b:a", "32k", "-movflags", "+faststart",
                out], timeout=1800)
    return out


def chunks_for(duration: float, minutes: float) -> list[tuple[float, float]]:
    L = minutes * 60
    n = max(1, round(duration / L))
    step = duration / n
    return [(round(i * step, 2), round(min(duration, (i + 1) * step), 2)) for i in range(n)]


def clamp(start: float, end: float, peak: float | None, kind: str, lengths: dict, lo_bound: float,
          hi_bound: float) -> tuple[float, float]:
    lo, hi = lengths.get(kind) or lengths["other"]
    start, end = max(lo_bound, start), min(hi_bound, end)
    if end - start > hi:
        c = peak if peak is not None and start <= peak <= end else (start + end) / 2
        start = max(start, c - 0.45 * hi)
        end = start + hi
    if end - start < lo:
        end = min(hi_bound, start + lo)
        start = max(lo_bound, end - lo)
    return round(start, 2), round(end, 2)


def _overlap(a: dict, b: dict) -> float:
    inter = max(0.0, min(a["end"], b["end"]) - max(a["start"], b["start"]))
    return inter / max(0.1, min(a["end"] - a["start"], b["end"] - b["start"]))


def map_source(ctx, gem: Gemini, row, src: Path, dur: float, info: dict, work: Path) -> tuple[list[dict], list]:
    V = v2cfg(ctx)
    S = V["scout"]
    prof = ctx.cfg["profiles"].get(row["profile"], {})
    # free signals
    chat = None
    if S.get("chat_replay") and row["platform"] == "youtube":
        url = row["url"]
        off = float(info.get("offset") or 0)
        if info.get("parent"):
            url = f"https://www.youtube.com/watch?v={info['parent']}"
        chat = signals.chat_series(url, dur, float(S.get("chat_budget_minutes", 12)) * 60, start=off, log=ctx.log)
    curve = signals.hype_curve(dur, signals.loudness(src), info.get("heatmap"), chat)
    chunks = chunks_for(dur, float(S.get("chunk_minutes", 20)))
    maxc = int(S.get("max_chunks_per_source", 9))
    if len(chunks) > maxc:
        sc = signals.chunk_scores(curve, chunks)
        keep = sorted(sorted(range(len(chunks)), key=lambda i: -sc[i])[:maxc])
        chunks = [chunks[i] for i in keep]
    lengths = V["lengths"]
    arcs: dict[str, str] = {}
    moments: list[dict] = []
    cache_p = work / "map_cache.json"
    cache = read_json(cache_p, {}) or {}
    for k, (a, b) in enumerate(chunks, 1):
        key = f"{a:.0f}-{b:.0f}"
        if key in cache:
            res = cache[key]
        else:
            if not gem.available("gemini_map"):
                raise QuotaWait(gem.last_error or "free Gemini quota used up for today")
            res = _map_chunk(gem, row, prof, src, a, b, k, len(chunks), curve, arcs, lengths, work, S)
            if isinstance(res, dict):
                cache[key] = res
                write_json(cache_p, cache)
            elif not gem.available("gemini_map"):
                raise QuotaWait(gem.last_error or "free Gemini quota used up for today")
        if not isinstance(res, dict):
            ctx.log.warning("v2 scout: no map for part %d of %s (%s)", k, row["video_id"], gem.last_error)
            continue
        for ar in res.get("arcs") or []:
            if isinstance(ar, dict) and ar.get("arc"):
                arcs.setdefault(str(ar["arc"]), str(ar.get("summary") or "")[:80])
        for m in res.get("moments") or []:
            if not isinstance(m, dict):
                continue
            s, e, p = parse_t(m.get("start")), parse_t(m.get("end")), parse_t(m.get("peak"))
            if s is None or e is None or e <= s:
                continue
            kind = recipes.normalize_type(m.get("type"))
            p_abs = a + p if p is not None else None
            s_abs, e_abs = clamp(a + s, a + e, p_abs, kind, lengths, 0.0, dur)
            moments.append({**m, "type": kind, "start": s_abs, "end": e_abs,
                            "peak": p_abs if p_abs is not None and s_abs <= p_abs <= e_abs else None,
                            "map_score": score_of(m), "arc": str(m.get("arc") or "")})
    return moments, list(arcs.items())


def _map_chunk(gem, row, prof, src, a, b, k, n, curve, arcs, lengths, work, S):
    px = proxy(src, a, b - a, work / f"map_{k}.mp4", int(S.get("proxy_height", 360)))
    hint_t = signals.peaks(curve, a, b)
    hints = ("Crowd/audio signals spiked at (part time): " + ", ".join(
        f"{int((t - a) // 60):02d}:{int((t - a) % 60):02d}" for t in hint_t)
        + " - check these first, but judge by what you see and hear.") if hint_t else ""
    known = ", ".join(f"{name} ({summary})" for name, summary in arcs.items()) or "none yet"
    try:
        return gem.video_json(px, MAP_PROMPT.format(
            k=k, n=n, title=row["title"] or "", channel=row["channel_name"] or "",
            desc=prof.get("description", ""), hints=hints, arcs=known, lengths=json.dumps(lengths)),
            service="gemini_map")
    finally:
        px.unlink(missing_ok=True)


def _judge_prep(ctx, row, src: Path, dur: float, m: dict, work: Path, idx: int):
    """The small 480p copy Gemini judges + the facts about this candidate."""
    lengths = v2cfg(ctx)["lengths"]
    lo, hi = lengths.get(m["type"]) or lengths["other"]
    a = max(0.0, m["start"] - 2.5)
    b = min(dur, m["end"] + 2.5)
    px = proxy(src, a, b - a, work / f"judge_{idx}.mp4", height=480, fps=4, crf=30)
    facts = dict(L=b - a, kind=m["type"], title=row["title"] or "", hook=m.get("hook") or "", why=m.get("why") or "",
                 lo=lo, hi=hi)
    return px, a, facts


def _judge_apply(m: dict, res, a: float, dur: float, lengths: dict) -> dict | None:
    if not isinstance(res, dict):
        return None
    i, o, p = parse_t(res.get("in")), parse_t(res.get("out")), parse_t(res.get("peak"))
    if i is None or o is None or o <= i:
        return None
    kind = recipes.normalize_type(res.get("type") or m["type"])
    p_abs = a + p if p is not None else m.get("peak")
    s, e = clamp(a + i, a + o, p_abs, kind, lengths, 0.0, dur)
    risk = {}
    if str(res.get("music") or "").lower() == "licensed_song":
        risk["song"] = True
    elif res.get("music"):
        risk["song"] = False  # the judge listened more closely than the map pass
    if "unsafe" in res:
        risk["unsafe"] = _truthy(res.get("unsafe"))
    return {**m, **risk, **{k: v for k, v in res.items() if k in (
                "hook", "title", "emphasis", "outro", "issues", "keep", "hook_score", "flow", "value", "trend",
                "standalone", "caption", "tags", "risk", "music", "subs", "focus", "look", "context", "yt_title",
                "spoiler", "meme", "poll", "mood")},
            "type": kind, "start": s, "end": e, "peak": p_abs if p_abs is not None and s <= p_abs <= e else None,
            "final_score": score_of(res), "judged": True}


def judge(ctx, gem: Gemini, row, src: Path, dur: float, m: dict, work: Path, idx: int) -> dict | None:
    from .. import settings
    px, a, f = _judge_prep(ctx, row, src, dur, m, work, idx)
    res = gem.video_json(px, JUDGE_PROMPT.format(words=", ".join(settings.game_words(ctx)), **f),
                         service="gemini_judge", fps=4)
    px.unlink(missing_ok=True)
    return _judge_apply(m, res, a, dur, v2cfg(ctx)["lengths"])


_RULES = JUDGE_PROMPT[JUDGE_PROMPT.index("1. Exact cut points"):JUDGE_PROMPT.index("Return JSON only:")]
JUDGE_MANY_PROMPT = ("You are the final editor of an Indian gaming reels page (Hinglish). You get {n} candidate reels "
                     "as separate videos, in order: each video comes right after its label \"Clip k\". Judge EACH "
                     "clip on its own with the rules below. A timer is burned into the top-left of every video = "
                     "seconds from the start of THAT video; all times you give are for that clip's own video.\n"
                     "{clips}\n" + _RULES.replace("Target {lo}-{hi}s.", "Target = that clip's target length.") +
                     "Return JSON only, one entry per clip, in order:\n"
                     '{{"clips":[{{"clip":1,"keep":true,"in":0.0,"out":0.0,"peak":0.0,"type":"...","hook_score":7,'
                     '"flow":7,"value":7,"trend":7,"standalone":true,"hook":"...","title":"...","emphasis":["..."],'
                     '"outro":"","issues":["..."],"music":"none","unsafe":false,"risk":"","caption":"...",'
                     '"tags":["...","..."],"subs":false,"focus":[0.5,0.5],"look":"gamer_punch","context":"...",'
                     '"yt_title":"...","spoiler":false,"meme":"","poll":[],"mood":"hype"}}]}}')


def judge_many(ctx, gem: Gemini, jobs: list[dict]) -> list[dict | None]:
    """Judge several candidates in ONE Gemini request (ctx.v2 scout.judge_batch per request, default 4): the same
    work for a quarter of the daily requests. jobs: {row, src, dur, m, work, idx}. Results in the same order.
    Anything the batch misses is judged alone, so nothing is skipped."""
    from .. import settings
    lengths = v2cfg(ctx)["lengths"]
    size = max(1, int(v2cfg(ctx)["scout"].get("judge_batch", 4)))
    out: list[dict | None] = [None] * len(jobs)
    for start in range(0, len(jobs), size):
        batch = list(range(start, min(len(jobs), start + size)))
        if len(batch) == 1:
            j = jobs[batch[0]]
            out[batch[0]] = judge(ctx, gem, j["row"], j["src"], j["dur"], j["m"], j["work"], j["idx"])
            continue
        prepped = []
        for k in batch:
            j = jobs[k]
            try:
                prepped.append((k, *_judge_prep(ctx, j["row"], j["src"], j["dur"], j["m"], j["work"], j["idx"])))
            except Exception as e:
                ctx.log.info("judge proxy failed: %s", str(e)[:150])
        if not prepped:
            continue
        clips = "\n".join(f"Clip {n}: {f['L']:.0f}s candidate \"{f['kind']}\" reel cut from \"{f['title']}\". "
                          f"Planned hook: \"{f['hook']}\". Why it was picked: {f['why']}. Target {f['lo']}-{f['hi']}s."
                          for n, (_, _, _, f) in enumerate(prepped, 1))
        prompt = JUDGE_MANY_PROMPT.format(n=len(prepped), clips=clips, words=", ".join(settings.game_words(ctx)))
        res = gem.videos_json([px for _, px, _, _ in prepped], [f"Clip {n}:" for n in range(1, len(prepped) + 1)],
                              prompt, service="gemini_judge", fps=4)
        entries = res.get("clips") if isinstance(res, dict) else None
        got: dict[int, dict] = {}
        if isinstance(entries, list):
            for pos, e in enumerate(entries):
                if isinstance(e, dict):
                    try:
                        n = int(e.get("clip") or pos + 1)
                    except (TypeError, ValueError):
                        n = pos + 1
                    got.setdefault(n, e)
        quota = "used up" in (gem.last_error or "") and not isinstance(res, dict)
        for n, (k, px, a, f) in enumerate(prepped, 1):
            j = jobs[k]
            r = _judge_apply(j["m"], got.get(n), a, j["dur"], lengths)
            if r is None and not quota:  # missing from the batch answer: judge it alone
                r = judge(ctx, gem, j["row"], j["src"], j["dur"], j["m"], j["work"], j["idx"])
            out[k] = r
            px.unlink(missing_ok=True)
    return out


def _truthy(v) -> bool:
    return v is True or str(v).strip().lower() in ("true", "yes", "1")


def _focus(v):
    try:
        x, y = float(v[0]), float(v[1])
    except (TypeError, ValueError, IndexError, KeyError):
        return None
    return [round(x, 3), round(y, 3)] if 0 <= x <= 1 and 0 <= y <= 1 else None


def split_risky(moments: list[dict], safety: dict) -> tuple[list[dict], list[dict]]:
    """Copyrighted songs get reels muted/removed and count as strikes; unsafe content gets them limited.
    Drop those moments entirely (also from compilations)."""
    ok, bad = [], []
    for m in moments:
        if (safety.get("skip_copyright_music", True) and _truthy(m.get("song"))) or \
                (safety.get("skip_unsafe", True) and _truthy(m.get("unsafe"))):
            bad.append(m)
        else:
            ok.append(m)
    return ok, bad


def build_clips(moments: list[dict], S: dict, lengths: dict, vid: str) -> list[dict]:
    """Choose final clips, series and compilations from judged/mapped moments."""
    thr = float(S.get("min_final_score", 7.0))
    ranked = sorted(moments, key=lambda m: -m.get("final_score", m["map_score"]))
    keep: list[dict] = []
    left: list[dict] = []
    for m in ranked:
        sc = m.get("final_score", m["map_score"])
        if m.get("keep") is False:
            continue
        if any(_overlap(m, k) > 0.5 for k in keep):
            continue
        is_arc = S.get("series") and m["type"] in ("story", "mission") and m.get("arc")
        if sc >= thr or (is_arc and sc >= thr - 1.0):
            keep.append(m)
        elif sc >= thr - 2.0 and m["type"] not in ("story", "mission", "wholesome"):
            left.append(m)
    keep = keep[: int(S.get("max_clips_per_source", 25))]
    # series: same arc, >= 2 parts, in story order
    if S.get("series"):
        arcs: dict[str, list[dict]] = {}
        for m in keep:
            if m["type"] in ("story", "mission") and m.get("arc"):
                arcs.setdefault(m["arc"], []).append(m)
        for arc, parts in arcs.items():
            if len(parts) < 2:
                continue
            parts.sort(key=lambda m: m["start"])
            for n, m in enumerate(parts, 1):
                m["series"] = {"id": f"{vid}:{arc}", "arc": arc, "part": n, "of": len(parts)}
    # compilation of good short leftovers (best last = countdown to #1)
    comps = []
    if S.get("compilations"):
        pool = [m for m in left if all(_overlap(m, k) <= 0.3 for k in keep)]
        pool.sort(key=lambda m: -m.get("final_score", m["map_score"]))
        for g in range(2):
            grp = pool[g * 5:(g + 1) * 5]
            if len(grp) < 3:
                break
            ranges = []
            for m in sorted(grp, key=lambda m: m.get("final_score", m["map_score"])):
                p = m.get("peak") or (m["start"] + m["end"]) / 2
                s = max(m["start"], p - 4.5)
                ranges.append([round(s, 2), round(min(m["end"], s + 8.0), 2)])
            comps.append({"format": "compilation", "type": "other", "ranges": ranges,
                          "start": min(r[0] for r in ranges), "end": max(r[1] for r in ranges),
                          "hook": f"Top {len(ranges)} moments jo miss nahi karne",
                          "title": f"Top {len(ranges)} moments", "final_score": thr, "why": "compilation",
                          "emphasis": [], "outro": ""})
    return keep + comps


def _insert(ctx, row, m: dict, lang: str, extra: dict | None = None) -> int:
    title = (m.get("title") or row["title"] or "")[:80]
    if m.get("series"):
        title = f"{title} | Part {m['series']['part']}"[:90]
    feats = {"v2": True, "type": m["type"], "format": m.get("format", "single"),
             "ranges": m.get("ranges") or [[m["start"], m["end"]]], "peak": m.get("peak"),
             "hook": (m.get("hook") or "").strip(), "emphasis": m.get("emphasis") or [],
             "outro_title": m.get("outro") or "", "series": m.get("series"), "arc": m.get("arc"),
             "scores": {k: m.get(k) for k in ("hook_score", "flow", "value", "trend", "map_score", "final_score")},
             "standalone": m.get("standalone"), "judged": bool(m.get("judged")), "issues": m.get("issues") or [],
             "ig_caption": (m.get("caption") or "").strip()[:400], "ig_tags": [str(t) for t in (m.get("tags") or [])][:3],
             "music": m.get("music") or "", "game_subs": _truthy(m.get("subs")),
             "focus": _focus(m.get("focus")), "look": str(m.get("look") or "")[:20],
             "context": str(m.get("context") or "")[:80], "yt_title": str(m.get("yt_title") or "")[:90],
             "spoiler": _truthy(m.get("spoiler")),
             "meme": safety.clean_ai_text(str(m.get("meme") or ""))[:28],
             "poll": [safety.clean_ai_text(str(o))[:25] for o in (m.get("poll") or []) if str(o).strip()][:4]
             if isinstance(m.get("poll"), list) and len(m.get("poll") or []) >= 2 else [],
             "mood": str(m.get("mood") or "")[:10].lower(),
             "hook_pattern": "v2_" + m["type"], "hook_style": m["type"], **(extra or {})}
    cur = ctx.db.execute("INSERT INTO clips(source_id,start_s,end_s,score,hook_text,title,reason,lang,features) "
                         "VALUES(?,?,?,?,?,?,?,?,?)",
                         (row["id"], m["start"], m["end"], m.get("final_score", m.get("map_score", 0)), feats["hook"],
                          title, (m.get("why") or "")[:300], lang, json.dumps(feats, ensure_ascii=False)))
    return cur.lastrowid


def scout_source(ctx, gem: Gemini, row) -> int:
    V = v2cfg(ctx)
    S = V["scout"]
    lim = db.kv_get(ctx.db, f"max_clips:{row['video_id']}") or ""
    if lim.isdigit() and int(lim) > 0:  # "make 5 reels from <link>" (Telegram)
        S = {**S, "max_clips_per_source": int(lim)}
    d = Path(row["local_dir"])
    src = d / "source.mp4"
    info = read_json(d / "info.json", {}) or {}
    dur = float(row["duration_s"] or ffmpeg.duration(src))
    work = d / "v2_work"
    work.mkdir(parents=True, exist_ok=True)
    moments, arcs = map_source(ctx, gem, row, src, dur, info, work)
    if not moments and gem.last_error:
        raise RuntimeError(f"Gemini could not map the video: {gem.last_error}")
    cands = sorted([m for m in moments if m["map_score"] >= float(S.get("min_moment_score", 6.0))],
                   key=lambda m: -m["map_score"])
    dedup: list[dict] = []
    for m in cands:
        if all(_overlap(m, k) <= 0.5 for k in dedup):
            dedup.append(m)
    final = []
    jmax = int(S.get("judge_max_per_source", 24)) if S.get("judge") else 0
    jcache_p = work / "judge_cache.json"
    jcache = read_json(jcache_p, {}) or {}
    keys = [f"{m['start']:.1f}-{m['end']:.1f}" for m in dedup]
    todo = [i for i, k in enumerate(keys) if i < jmax and k not in jcache]
    size = max(1, int(S.get("judge_batch", 4)))
    for c in range(0, len(todo), size):  # several clips per Gemini request
        if not gem.available("gemini_judge"):
            break
        part = todo[c:c + size]
        res = judge_many(ctx, gem, [{"row": row, "src": src, "dur": dur, "m": dedup[i], "work": work, "idx": i}
                                    for i in part])
        for i, j in zip(part, res):
            if j:
                jcache[keys[i]] = j
        write_json(jcache_p, jcache)
    for i, m in enumerate(dedup):
        final.append(jcache.get(keys[i]) or m)
    # never re-post a moment this source already gave us (rescans, old pipeline clips)
    old = [{"start": r["start_s"], "end": r["end_s"]} for r in ctx.db.execute(
        "SELECT start_s, end_s FROM clips WHERE source_id=? AND status!='failed'", (row["id"],)).fetchall()]
    final = [m for m in final if all(_overlap(m, o) <= 0.5 for o in old)]
    final, risky = split_risky(final, V.get("safety", {}))
    clips = build_clips(final, S, V["lengths"], row["video_id"])
    prof = ctx.cfg["profiles"].get(row["profile"], {})
    lang = prof.get("language_hint") or "hi"
    for m in clips:
        _insert(ctx, row, m, lang)
    ctx.db.execute("UPDATE sources SET status='mined', error=NULL, updated_at=datetime('now') WHERE id=?", (row["id"],))
    ctx.db.commit()
    for f in ("map_cache.json", "judge_cache.json"):
        (work / f).unlink(missing_ok=True)
    try:
        work.rmdir()
    except OSError:
        pass
    kinds: dict[str, int] = {}
    for m in clips:
        k = "compilation" if m.get("format") == "compilation" else m["type"]
        kinds[k] = kinds.get(k, 0) + 1
    series = {m["series"]["arc"]: m["series"]["of"] for m in clips if m.get("series")}
    msg = (f"🎬 Scouted: {row['title'] or row['video_id']}\n{len(moments)} moments seen, {len(clips)} reels coming: "
           + ", ".join(f"{v} {k}" for k, v in sorted(kinds.items(), key=lambda x: -x[1]))
           + ("".join(f"\n📺 Series '{a}': {n} parts" for a, n in series.items())))
    if risky:
        n_song = sum(1 for m in risky if m.get("song"))
        msg += (f"\n🛡 Skipped {len(risky)} risky moment(s)"
                + (f" ({n_song} with copyrighted songs)" if n_song else "") + " to protect the account.")
    ctx.log.info(msg.replace("\n", " | "))
    telegram.send(msg)
    return len(clips)


def run(ctx) -> int:
    from . import enabled
    if not enabled(ctx):
        return 0
    gem = Gemini(ctx)
    if not gem.available():
        return 0  # no key: old transcribe+mine path handles it
    if not gem.available("gemini_map"):
        return 0  # free quota used up today: sources wait for the reset (~1:30 pm IST)
    row = ctx.db.execute("SELECT * FROM sources WHERE status='downloaded' ORDER BY priority DESC, score DESC "
                         "LIMIT 1").fetchone()
    if not row:
        return 0
    try:
        return scout_source(ctx, gem, row)
    except QuotaWait as e:
        ctx.log.info("v2 scout %s paused: %s", row["video_id"], e)
        day = f"v2_quota_note:{row['id']}"
        if not db.kv_get(ctx.db, day):
            db.kv_set(ctx.db, day, "1")
            telegram.send(f"⏸ Free Gemini limit reached for today. '{row['title'] or row['video_id']}' continues "
                          f"automatically after the reset (~1:30 pm IST). Progress is saved.")
        return 0
    except Exception as e:
        k = f"v2_scout_attempts:{row['id']}"
        a = int(db.kv_get(ctx.db, k, "0")) + 1
        db.kv_set(ctx.db, k, str(a))
        ctx.log.exception("v2 scout %s failed (attempt %d)", row["video_id"], a)
        if a >= 2:
            ctx.db.execute("UPDATE sources SET status='failed', error=? WHERE id=?", (f"v2 scout: {e}"[:500], row["id"]))
            ctx.db.commit()
        return 0
