"""render: proposed clips -> one 9:16 render per target account (captions, hook, credit, voice, cover)."""
from __future__ import annotations

import json
import random
from pathlib import Path

from .. import hooks, learn
from ..config import ROOT
from ..context import Ctx
from ..render import captions, covers
from ..render.engine import RenderJob, render
from ..render.layouts import center_face_ratio, choose_framing, facecam_box
from ..services import ffmpeg, tts
from ..util import read_json, seeded

STYLES = {"word_pop": {"uppercase": True, "max_words": 3}, "word_pop_lower": {"uppercase": False, "max_words": 2}}

# Edit styles (config `edit_styles` overrides/extends these). "clean" = simple; "reaction_pro" = the reference look:
# letterboxed cam-on-top/game-below stack, captions on the seam that build word by word with colour-popped keywords,
# punch-in zooms + flash on reaction peaks, punchy grade, outro title card.
EDIT_STYLES = {
    "clean": {"captions": "highlight", "headline": True, "hook": False, "headline_y": 330},  # title stays all reel
    # Instagram safe zone (1080x1920): top ~200px = Reels/Friends tabs, right ~150px from y~1000 = like/comment/
    # share buttons, bottom ~420px = username + caption + audio row. Text stays out of those.
    "reaction_auto": {"layout": "auto_frame", "captions": "reveal", "caption_y": 1340, "caption_size": 74,
                      "max_words": 7, "glow": True, "punch_zooms": 2, "flash": True, "grade": True, "outro": True,
                      "hook": False, "headline": True, "headline_y": 500, "focus_headline_y": 300,
                      "focus_caption_y": 1300},
    "reaction_pro": {"layout": "stack_letterbox", "captions": "reveal", "caption_y": 1000, "caption_size": 74,
                     "max_words": 7, "glow": True, "punch_zooms": 2, "flash": True, "grade": True, "outro": True,
                     "hook": False, "headline": True, "headline_y": 210, "credit_y": 1735},
}


def edit_style(ctx: Ctx, acc: dict, prof: dict) -> tuple[str, dict]:
    from .. import settings
    name = (settings.edit_style(ctx, acc) or acc.get("edit_style") or prof.get("edit_style")
            or ctx.cfg.get("editing", {}).get("style", "clean"))
    st = {**EDIT_STYLES.get(name, {}), **(ctx.cfg.get("edit_styles", {}).get(name) or {})}
    return name, st


def reaction_peaks(media: Path, start: float, dur: float, n: int, min_gap: float = 4.0) -> list[float]:
    """Loudest moments inside the clip (relative seconds) for punch zooms."""
    if n <= 0:
        return []
    try:
        series = ffmpeg.loudness_series(media, step=0.5, start=start, dur=dur)
    except ffmpeg.FFmpegError:
        return []
    out: list[float] = []
    for t, _ in sorted(series, key=lambda x: -x[1]):
        rel = t - start
        if 1.0 < rel < dur - 2.5 and all(abs(rel - o) >= min_gap for o in out):
            out.append(round(rel, 2))
        if len(out) >= n:
            break
    return sorted(out)


def _hex_accent(ass_color: str) -> tuple[str, tuple[int, int, int]]:
    h = captions.inline_color(ass_color)[2:-1]  # BBGGRR
    b, g, r = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    return f"0x{r:02X}{g:02X}{b:02X}", (r, g, b)


def choose_variant(ctx: Ctx, clip, acc: dict, prof: dict, media: Path, forced_layout: str | None = None) -> dict:
    rng = seeded(clip["id"], acc["id"])
    want = forced_layout or prof.get("layout") or ctx.cfg.get("editing", {}).get("layout", "auto")
    facebox = None
    if want in ("auto", "facecam_split"):
        facebox = facecam_box(media, clip["start_s"] if not _is_live(clip) else 0,
                              clip["end_s"] if not _is_live(clip) else clip["end_s"] - clip["start_s"])
    if want == "auto":
        if facebox:
            layout = "facecam_split"
        elif center_face_ratio(media, *_window(clip)) >= 0.6:
            layout = "center_crop"
        else:
            layout = learn.pick(ctx, "layout", ["blur_fill", "blur_fill", "center_crop"], rng, explore=0.1)
    else:
        layout = want if want != "facecam_split" or facebox else "blur_fill"
    voice_on = bool(acc.get("voice")) and not _is_live(clip)
    return {"layout": layout, "facebox": facebox, "zoom": round(rng.uniform(1.0, 1.08), 3),
            "caption_style": learn.pick(ctx, "caption_style", list(STYLES), rng),
            "voice": voice_on, "seed": rng.randint(0, 1 << 30)}


def _is_live(clip) -> bool:
    return bool(json.loads(clip["features"] or "{}").get("live"))


def _window(clip) -> tuple[float, float]:
    if _is_live(clip):
        return 0.0, clip["end_s"] - clip["start_s"]
    return clip["start_s"], clip["end_s"]


def render_one(ctx: Ctx, rrow, clip, source, acc: dict, prof: dict, fast: bool = False,
               forced_layout: str | None = None, prior: dict | None = None) -> dict:
    prior = prior or {}
    feats = json.loads(clip["features"] or "{}")
    if feats.get("live"):
        media, start = Path(feats["media"]), 0.0
        transcript = feats.get("transcript") or {}  # times relative to the live clip media
    else:
        media, start = Path(source["local_dir"]) / "source.mp4", float(clip["start_s"])
        transcript = read_json(Path(source["local_dir"]) / "transcript.json", {}) or {}
    dur = float(clip["end_s"] - clip["start_s"])
    style_name, est = edit_style(ctx, acc, prof)
    if prior.get("style_override"):  # reviewer asked for another look
        style_name = prior["style_override"]
        est = {**EDIT_STYLES.get(style_name, {}), **(ctx.cfg.get("edit_styles", {}).get(style_name) or {})}
    want_layout = forced_layout or (est.get("layout") if est.get("layout") else None)
    variant = choose_variant(ctx, clip, acc, prof, media, want_layout)
    if variant["layout"] == "auto_frame":  # per clip: whole screen -> full view; one subject -> following crop
        fr = choose_framing(media, *_window(clip), wide_spread=float(est.get("wide_spread", 0.22)))
        variant["layout"] = "focus_pan" if fr["mode"] == "focus" else "full_middle"
        variant["pan"] = fr.get("keys", [])
        variant["framing"] = {"mode": fr["mode"], "reason": fr.get("reason")}
        if fr["mode"] == "focus":  # text positions for a full-height video
            est = {**est, "headline_y": est.get("focus_headline_y", 250), "caption_y": est.get("focus_caption_y", 1300)}
    if want_layout == "stack_letterbox" and not forced_layout:
        variant["layout"] = "stack_letterbox"
        variant["facebox"] = facecam_box(media, *(_window(clip)))
    variant["edit_style"] = style_name
    acc_ids = [a["id"] for a in ctx.accounts_for(source["profile"])]
    hook, pattern = hooks.for_account(feats, clip["hook_text"] or "", acc_ids.index(acc["id"]) if acc["id"] in acc_ids
                                      else 0, ctx)
    if prior.get("hook_override"):  # reviewer wrote a better hook
        hook, pattern = prior["hook_override"], "reviewer"
    variant["hook_text"], variant["hook_pattern"] = hook, pattern
    for k in ("review_retry", "prev_review"):
        if k in prior:
            variant[k] = prior[k]
    out_dir = ctx.data / "renders"
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = f"{clip['id']}_{acc['id']}"

    cap_cfg = ctx.cfg.get("captions", {})
    # caption_lang: hinglish | hindi | english | source (as spoken) | none
    caption_lang = acc.get("caption_lang") or prof.get("caption_lang", "hinglish")
    words = captions.words_for_clip(transcript, start, start + dur, feats, caption_lang, clip["lang"])
    style = STYLES[variant["caption_style"]]
    credit = f"Credit: {source['channel_name']}" if source["channel_name"] else None
    ass = out_dir / f"{stem}.ass"
    reveal = est.get("captions") == "reveal"
    emphasis = captions.pick_emphasis(words, feats.get("emphasis"), prof.get("moment_hints_keywords")) if reveal else None
    outro = (feats.get("outro_title") or None) if est.get("outro") else None
    ass.write_text(captions.build_ass(
        words, dur, hook=hook if est.get("hook", True) else None, credit=credit, cta=acc.get("cta"),
        headline=hook if est.get("headline") else None, headline_y=int(est.get("headline_y", 130)),
        font=cap_cfg.get("font", "Montserrat"), size=int(est.get("caption_size", cap_cfg.get("size", 80))),
        highlight=acc.get("highlight_color", "&H0000E5FF"), uppercase=style["uppercase"] or reveal,
        max_words=int(est.get("max_words", style["max_words"])), y=int(est.get("caption_y", cap_cfg.get("y", 1250))),
        mode="reveal" if reveal else "highlight", emphasis=emphasis, palette=est.get("palette"),
        glow=bool(est.get("glow")), outro=outro), encoding="utf-8")
    punches = reaction_peaks(media, start, dur, int(est.get("punch_zooms", 0))) if not fast else []

    voice_path, voice_dur = None, 0.0
    if variant["voice"] and hook:
        voice_path = tts.speak(hook, out_dir / f"{stem}_voice.mp3",
                               lang="hinglish" if caption_lang in ("hinglish", "hindi") else "en", log=ctx.log)
        if voice_path:
            voice_dur = ffmpeg.duration(voice_path)
        else:
            variant["voice"] = False
    music = None
    if ctx.cfg.get("music", {}).get("enabled"):
        tracks = sorted((ROOT / "assets" / "music").glob("*.mp3"))
        music = random.Random(variant["seed"]).choice(tracks) if tracks else None

    accent_hex, accent_rgb = _hex_accent(acc.get("highlight_color", "&H0000E5FF"))
    out = out_dir / f"{stem}.mp4"
    rcfg = ctx.cfg.get("render", {})
    render(RenderJob(src=media, start=start, dur=dur, out=out, layout=variant["layout"], zoom=variant["zoom"],
                     pan=variant.get("pan") or [],
                     facebox=variant["facebox"], ass=ass, fontsdir=ROOT / "assets" / "fonts", voice=voice_path,
                     voice_dur=voice_dur, music=music, accent=accent_hex,
                     preset="ultrafast" if fast else rcfg.get("preset", "veryfast"), crf=int(rcfg.get("crf", 20)),
                     punches=punches, flashes=punches[:1] if est.get("flash") else [],
                     grade=bool(est.get("grade")), outro_dim=(dur - 1.8) if outro else None))
    variant["punches"] = punches
    if ctx.cfg.get("branding", {}).get("covers", True):
        try:
            t = covers.best_frame_time(media, start, start + dur)
            cv, th = covers.make_covers(media, t, hook, out_dir, stem, accent=accent_rgb)
            variant.update({"cover": str(cv), "thumb": str(th), "cover_offset_ms": int((t - start) * 1000)})
        except Exception as e:
            ctx.log.warning("cover failed for %s: %s", stem, e)
    if voice_path:
        Path(voice_path).unlink(missing_ok=True)
    variant["caption_lang"] = caption_lang
    variant["n_caption_words"] = len(words)
    return {"path": str(out), "duration": ffmpeg.duration(out), "variant": variant}


def process_clip(ctx: Ctx, clip, fast: bool = False) -> int:
    source = ctx.db.execute("SELECT * FROM sources WHERE id=?", (clip["source_id"],)).fetchone()
    prof = ctx.cfg["profiles"].get(source["profile"], {})
    accounts = ctx.accounts_for(source["profile"])
    done = 0
    for acc in accounts:
        ctx.db.execute("INSERT OR IGNORE INTO renders(clip_id, account_id) VALUES(?,?)", (clip["id"], acc["id"]))
        r = ctx.db.execute("SELECT * FROM renders WHERE clip_id=? AND account_id=?", (clip["id"], acc["id"])).fetchone()
        if r["status"] != "pending":
            continue
        prior = json.loads(r["variant"] or "{}")
        forced = prior.get("force_layout")
        try:  # self-heal retries ("degrade") use the light, fast edit
            res = render_one(ctx, r, clip, source, acc, prof, fast=fast or bool(prior.get("degrade")),
                             forced_layout=forced, prior=prior)
            if forced:
                res["variant"]["retry"] = 1
            for k in ("heal_tries", "degrade", "ask_again", "hook_override", "owner_edit", "edits"):  # survive re-renders
                if k in prior:
                    res["variant"][k] = prior[k]
            ctx.db.execute("UPDATE renders SET status='rendered', path=?, duration_s=?, variant=?, error=NULL WHERE id=?",
                           (res["path"], res["duration"], json.dumps(res["variant"]), r["id"]))
            done += 1
        except Exception as e:
            ctx.log.exception("render clip %s for %s failed", clip["id"], acc["id"])
            ctx.db.execute("UPDATE renders SET status='failed', error=? WHERE id=?", (str(e)[-800:], r["id"]))
        ctx.db.commit()
    pending = ctx.db.execute("SELECT COUNT(*) FROM renders WHERE clip_id=? AND status='pending'", (clip["id"],)).fetchone()[0]
    if not pending:
        ok = ctx.db.execute("SELECT COUNT(*) FROM renders WHERE clip_id=? AND status!='failed'", (clip["id"],)).fetchone()[0]
        ctx.db.execute("UPDATE clips SET status=? WHERE id=?", ("rendered" if ok else "failed", clip["id"]))
        ctx.db.commit()
    return done


def run(ctx: Ctx) -> int:
    limit = int(ctx.cfg.get("render", {}).get("max_clips_per_run", 6))
    from .live import _RECORDERS
    if _RECORDERS:  # a live stream is being recorded + clipped: it gets the CPU first
        limit = min(limit, 1)
    clips = ctx.db.execute(
        "SELECT c.* FROM clips c JOIN sources s ON s.id=c.source_id WHERE c.status='proposed' "
        "ORDER BY s.priority DESC, c.score DESC LIMIT ?", (limit,)).fetchall()
    return sum(process_clip(ctx, c) for c in clips)
