"""Render one v2 clip for one account: EDL cut -> framing -> voice-synced captions -> FX + SFX -> IG-safe mp4."""
from __future__ import annotations

import json
from pathlib import Path

from ..config import ROOT
from ..render import captions, covers
from ..render.layouts import choose_framing, facecam_box
from ..stages import render as rstage
from . import cfg as v2cfg
from .. import memes as memes_mod
from .. import music as music_mod
from .. import safety, settings, voicelines
from . import edl, engine, looks, recipes, sfx
from . import words as wmod
from .gemini import Gemini


def _ass_line(t0: float, t1: float, text: str, x: int, y: int, size: int, colour: str, layer: int = 5,
              anim: str = "") -> str:
    return (f"Dialogue: {layer},{captions._t(t0)},{captions._t(t1)},Headline,,0,0,0,,"
            f"{{\\an5\\pos({x},{y})\\fs{size}\\c{colour}\\bord6{anim}}}{captions._esc(text)}")


def context_card(ctx, clip, feats: dict) -> str:
    """Part 2+: 'Part 1 mein: <its hook>'. Otherwise Gemini's one-line context. Cleaned like all AI text."""
    s = feats.get("series") or {}
    text = ""
    if s.get("part", 1) > 1 and s.get("id"):
        for r in ctx.db.execute("SELECT hook_text, features FROM clips WHERE features LIKE ? AND id!=?",
                                (f"%{s['id']}%", clip["id"])):
            try:
                ps = (json.loads(r["features"] or "{}").get("series") or {})
            except ValueError:
                continue
            if ps.get("id") == s["id"] and ps.get("part") == s["part"] - 1 and r["hook_text"]:
                text = f"Part {s['part'] - 1} mein: {r['hook_text']}"
                break
    text = text or feats.get("context") or ""
    return safety.clean_ai_text(safety.mask(text))[:64]


def _circle(r: int) -> str:
    k = round(0.5523 * r)
    d = 2 * r
    return (f"m {r} 0 b {r + k} 0 {d} {r - k} {d} {r} b {d} {r + k} {r + k} {d} {r} {d} "
            f"b {r - k} {d} 0 {r + k} 0 {r} b 0 {r - k} {r - k} 0 {r} 0")


def _focus_ring(focus, cut, variant: dict, kind: str, F: dict) -> str | None:
    """The classic gaming-edit red circle: pops around the action Gemini pointed at, right on the peak.
    Only where we know exactly where the source frame sits on screen (full_middle)."""
    if not focus or cut.peak is None or not F.get("focus_ring", True) or variant.get("layout") != "full_middle":
        return None
    if kind not in ("fight", "skill", "fail", "funny", "rage", "mission"):
        return None
    from ..services import ffmpeg
    vs = ffmpeg.video_stream(ffmpeg.probe(cut.path)) or {}
    sw, sh = int(vs.get("width") or 1920), int(vs.get("height") or 1080)
    fh = int(1080 * sh / sw) // 2 * 2
    top = max(0, (1920 - fh) // 2)
    x, y = 1080 * float(focus[0]), top + fh * float(focus[1])
    if not (60 < x < 1020 and top + 40 < y < top + fh - 40):
        return None
    t0 = max(0.0, cut.peak - 0.15)
    return (f"Dialogue: 6,{captions._t(t0)},{captions._t(min(cut.dur, t0 + 1.3))},Headline,,0,0,0,,"
            f"{{\\an5\\pos({x:.0f},{y:.0f})\\p1\\bord9\\shad0\\1a&HFF&\\3c&H2020FF&"
            f"\\fscx170\\fscy170\\t(0,160,\\fscx100\\fscy100)\\fad(60,250)}}{_circle(85)}{{\\p0}}")


def pick_layout(ctx, acc: dict, prof: dict, media: Path, dur: float, forced: str | None) -> tuple[dict, dict]:
    style_name, est = rstage.edit_style(ctx, acc, prof)
    want = forced or est.get("layout") or "auto_frame"
    v = {"layout": want, "facebox": None, "pan": [], "edit_style": style_name}
    if want == "auto_frame":
        if est.get("layout") != "auto_frame":  # fell back from a cam-stack style: use full-screen text positions
            auto = rstage.EDIT_STYLES.get("reaction_auto", {})
            est = {k: v_ for k, v_ in est.items() if k != "credit_y"}
            est.update({k: auto[k] for k in ("headline_y", "caption_y", "focus_headline_y", "focus_caption_y")
                        if k in auto})
        fr = choose_framing(media, 0.0, dur, wide_spread=float(est.get("wide_spread", 0.22)))
        v["layout"] = "focus_pan" if fr["mode"] == "focus" else "full_middle"
        v["pan"] = fr.get("keys", [])
        v["framing"] = {"mode": fr["mode"], "reason": fr.get("reason")}
        if fr["mode"] == "focus":
            est = {**est, "headline_y": est.get("focus_headline_y", 250), "caption_y": est.get("focus_caption_y", 1300)}
    elif want in ("stack_letterbox", "facecam_split", "auto"):
        v["facebox"] = facecam_box(media, 0.0, dur)
        if not v["facebox"]:
            # no webcam in this video (e.g. faceless streamer): a cam-on-top stack would just show the same
            # gameplay twice. Use the whole-screen / follow-the-action framing instead.
            return pick_layout(ctx, acc, prof, media, dur, "auto_frame")
        if want != "stack_letterbox":
            v["layout"] = "facecam_split"
    if v["layout"] == "focus_pan":
        from ..services import ffmpeg
        vs = ffmpeg.video_stream(ffmpeg.probe(media)) or {}
        if int(vs.get("height") or 1080) < 1000:  # 720p crop would be upscaled ~2.7x = blurry
            v["layout"], v["pan"] = "full_middle", []
            v["framing"] = {"mode": "wide", "reason": "low resolution source"}
            est = {**est, "headline_y": rstage.EDIT_STYLES.get("reaction_auto", {}).get("headline_y", 500),
                   "caption_y": rstage.EDIT_STYLES.get("reaction_auto", {}).get("caption_y", 1340)}
    return v, est


def trim_ranges(ranges: list[tuple], ts: float, te: float) -> list[tuple]:
    """Owner trim: ts<0 starts earlier, ts>0 later; te<0 ends earlier, te>0 later. Every piece stays >= 1 s."""
    out = [list(r) for r in ranges]
    s0 = max(0.0, float(out[0][0]) + ts)
    if float(out[0][1]) - s0 >= 1.0:
        out[0][0] = s0
    e1 = float(out[-1][1]) + te
    if e1 - float(out[-1][0]) >= 1.0:
        out[-1][1] = e1
    return [tuple(r) for r in out]


def render_one(ctx, rrow, clip, source, acc: dict, prof: dict, fast: bool = False,
               forced_layout: str | None = None, prior: dict | None = None) -> dict:
    prior = prior or {}
    V = v2cfg(ctx)
    F = V["fx"]
    feats = json.loads(clip["features"] or "{}")
    kind = "compilation" if feats.get("format") == "compilation" else recipes.normalize_type(feats.get("type"))
    rec = recipes.get(kind)
    if prior.get("style_override") or prior.get("degrade"):  # reviewer asked for calmer / self-heal retry
        rec = {**rec, "grade": "clean", "teaser": False, "shake": False, "glitch_joins": False, "slowmo": False}
    src = Path(feats.get("source_path") or Path(source["local_dir"]) / "source.mp4")
    ranges = [tuple(r) for r in (feats.get("ranges") or [[clip["start_s"], clip["end_s"]]])]
    peak = feats.get("peak")
    ed = prior.get("edits") or {}
    if ed.get("trim_start") or ed.get("trim_end"):
        ranges = trim_ranges(ranges, float(ed.get("trim_start") or 0), float(ed.get("trim_end") or 0))
        if peak is not None and not (ranges[0][0] <= float(peak) <= ranges[-1][1]):
            peak = None
    out_dir = ctx.data / "renders"
    tmp = out_dir / "tmp"
    tmp.mkdir(parents=True, exist_ok=True)
    stem = f"{clip['id']}_{acc['id']}"
    cut = edl.build(src, ranges, peak, rec, F, tmp / f"{stem}_cut.mp4")
    try:
        return _finish(ctx, clip, source, acc, prof, feats, kind, rec, cut, out_dir, tmp, stem, fast,
                       forced_layout, prior, V)
    finally:
        if not V.get("keep_cuts"):
            cut.path.unlink(missing_ok=True)


def _finish(ctx, clip, source, acc, prof, feats, kind, rec, cut, out_dir, tmp, stem, fast, forced_layout, prior, V):
    F, C = V["fx"], V["captions"]
    ed = prior.get("edits") or {}
    dur = cut.dur
    variant, est = pick_layout(ctx, acc, prof, cut.path, dur, forced_layout)

    # reaction punches (loudest moments) outside the teaser / slow-mo; the peak always gets one
    busy = [(0.0, (cut.teaser_end or 0) + 0.6)] + list(cut.slowmo)
    punches = [] if fast else [p for p in rstage.reaction_peaks(cut.path, 0.0, dur, int(rec["punch_zooms"]) + 2)
                               if not any(a <= p <= b for a, b in busy)][: int(rec["punch_zooms"])]
    if cut.peak is not None and rec["punch_zooms"] and all(abs(cut.peak - p) > 1.0 for p in punches):
        punches = sorted(punches + [cut.peak])
    joins = [t for t, _ in cut.joins]
    if rec.get("join_punch") and not fast:  # editor trick: punch in on every jump cut so it reads as intentional
        punches = sorted(set(punches + [t for t in joins[:4] if all(abs(t - p) > 0.8 for p in punches)]))
    shake_t = sorted(set(punches + ([cut.peak] if cut.peak is not None else []))) if rec["shake"] and F.get("shake") else []
    flash_t = sorted(set(([cut.teaser_end] if cut.teaser_end else []) + (joins if rec["flash_joins"] else [])))
    glitch_t = sorted(set(([cut.teaser_end] if cut.teaser_end else []) + (joins if rec["glitch_joins"] else [])))

    # captions: transcribe the cut itself -> word times == final video
    gem = Gemini(ctx)
    caption_lang = acc.get("caption_lang") or prof.get("caption_lang", "hinglish")
    words = []
    if ed.get("captions_off"):
        caption_lang = "none"
    if caption_lang != "none":
        lang = prof.get("language_hint") or (clip["lang"] if clip["lang"] in ("hi", "en") else None)
        C = {**C, "initial_prompt": ((C.get("initial_prompt") or "") + ", " + ", ".join(settings.game_words(ctx))).strip(", ")}
        words = wmod.transcribe(cut.path, tmp, lang, C, ctx.cfg.get("transcription", {}).get("model"), ctx.log)
        if caption_lang in ("hinglish", "english"):
            words = wmod.romanize(words, wmod.gemini_romanizer(gem) if C.get("llm_romanize") and gem.available()
                                  else None)
    words = wmod.tidy(words, dur, float(C.get("lead_s", 0.05)), float(C.get("max_word_s", 0.9)),
                      skip=[(0.0, cut.teaser_end)] if cut.teaser_end else None)
    bleeps = [(max(0.0, w["s"] - 0.03), w["e"] + 0.03) for w in words if safety.is_strong(w["w"])] \
        if settings.bleep(ctx, F.get("bleep", "off")) == "strong" else []
    S = V.get("safety", {})
    if S.get("mask_profanity", True):
        words = [{**w, "w": safety.mask(w["w"])} for w in words]
    game_subs = bool(feats.get("game_subs")) and kind in ("story", "mission")
    if game_subs:  # the game already shows dialogue text: double subtitles look amateur
        words = []

    hook = safety.mask(prior.get("hook_override") or feats.get("hook") or clip["hook_text"] or "")
    cap_cfg = ctx.cfg.get("captions", {})
    hy, cy = int(est.get("headline_y", 500)), int(est.get("caption_y", 1420))
    emphasis = captions.pick_emphasis(words, feats.get("emphasis"), prof.get("moment_hints_keywords"))
    outro = safety.mask(feats.get("outro_title") or "") or None if rec["outro"] else None
    credit = f"Credit: {source['channel_name']}" if source["channel_name"] else None
    brand = settings.handle(ctx, acc)
    if brand and credit:
        credit = f"@{brand} · {credit}"
    ass_txt = captions.build_ass(
        words, dur, hook=None, credit=credit, cta=None, headline=hook or None, headline_y=hy,
        credit_y=est.get("credit_y") if variant["layout"] == "stack_letterbox" else None,
        font=cap_cfg.get("font", "Montserrat"), size=int(int(est.get("caption_size", 74)) * float(ed.get("cap_scale") or 1)),
        highlight=settings.weekly_accent(ctx, acc.get("highlight_color", "&H0000E5FF")), uppercase=True,
        max_words=int(C.get("max_words", 4)),
        y=cy, mode="reveal", emphasis=emphasis, palette=est.get("palette"), glow=bool(est.get("glow", True)),
        outro=outro)
    yellow, green = captions.inline_color("&H0000E5FF"), captions.inline_color("&H0033FF66")
    extra = []
    if feats.get("series"):
        s = feats["series"]
        if hy < 400:  # headline sits in the top bar: put the badge in the top-left corner of the picture
            extra.append(_ass_line(0, dur - (1.8 if outro else 0), f"PART {s['part']}", 165, hy + 140, 46,
                                   yellow, anim=r"\fad(150,0)"))
        else:
            extra.append(_ass_line(0, dur - (1.8 if outro else 0), f"PART {s['part']}", 540, hy - 120, 58,
                                   yellow, anim=r"\fad(150,0)"))
        if s.get("part", 1) < s.get("of", 1) and dur > 8:
            extra.append(_ass_line(dur - 2.2, dur, f"PART {s['part'] + 1} NEXT", 540, cy + 170, 54, green,
                                   anim=r"\fad(200,0)\fscx80\fscy80\t(0,250,\fscx100\fscy100)"))
    card = context_card(ctx, clip, feats)
    if "context" in ed:  # owner wrote their own line ("" = no line)
        card = ed["context"] or ""
    if card and not fast:  # the "original layer": tells a stranger what's going on (or recaps the last part)
        t0 = (cut.teaser_end or 0.0) + 0.25
        y_card = hy + 105 if hy >= 400 else cy - 115
        extra.append(_ass_line(t0, min(dur, t0 + 3.2), card, 540, y_card, 40, captions.inline_color("&H00FFFFFF"),
                               anim=r"\fad(180,220)"))
        variant_card = card
    else:
        variant_card = ""
    if cut.teaser_end:
        extra.append(_ass_line(0.05, cut.teaser_end, "WAIT FOR IT...", 540, cy, 80, yellow,
                               anim=r"\fscx90\fscy90\t(0,300,\fscx105\fscy105)"))
    if kind == "compilation" and len(cut.range_starts) > 1:
        n = len(cut.range_starts)
        for i, t in enumerate(cut.range_starts):
            extra.append(_ass_line(t, min(dur, t + 1.4), f"#{n - i}", 540, cy - 150, 120, yellow,
                                   anim=r"\fscx140\fscy140\t(0,180,\fscx100\fscy100)"))
    ring = _focus_ring(feats.get("focus"), cut, variant, kind, F)
    if ring:
        extra.append(ring)
    meme = None if fast else memes_mod.plan(ctx, kind, feats, ed, dur, cut.peak, int(clip["id"]))
    if meme:  # one meme moment: big line + punch + shake + flash (+ boom below)
        extra.append(memes_mod.ass_line(meme, captions._t, captions._esc))
        punches = sorted(set(punches + [meme["t"]]))
        shake_t = sorted(set(shake_t + [meme["t"]]))
        flash_t = sorted(set(flash_t + [meme["t"]]))
    ass = out_dir / f"{stem}.ass"
    ass.write_text(ass_txt.rstrip("\n") + "\n" + "\n".join(extra) + "\n", encoding="utf-8")

    # sound design
    sfx_files = sfx.ensure(ROOT / "assets" / "sfx") if F.get("sfx") else {}
    ev = {"peak": cut.peak, "punches": [p for p in punches if cut.peak is None or abs(p - cut.peak) > 0.5], "joins": joins, "teaser_end": cut.teaser_end,
          "outro": (dur - 1.8) if outro else None}
    events = sfx.plan(rec["sfx"], ev, dur) if sfx_files else []
    if meme and "boom" in sfx_files:
        events = [e for e in events if abs(e[1] - meme["t"]) > 0.25] + [("boom", meme["t"])]
    # music: a song from Instagram's own library (Instagram adds it, not baked) or your BGM library by mood
    music = None
    want = ed.get("music")
    mode = settings.music_mode(ctx)
    ig_audio = ed.get("ig_audio") if isinstance(ed.get("ig_audio"), dict) else None
    if ig_audio is None and ed.get("ig_audio") != "none" and want != "off" and not fast:
        try:
            ig_audio = music_mod.pick_ig_song(ctx, acc, kind, feats, int(clip["id"]) + int(ed.get("music_seed") or 0))
        except Exception as e:
            ctx.log.info("Instagram song pick failed: %s", e)
    if not ig_audio and want != "off" and (want in ("on", "change") or (mode != "off" and (
            kind in (F.get("music_types") or []) or (kind == "compilation" and F.get("music_compilations", True))))):
        music = music_mod.pick_bgm(ctx, music_mod.mood_for(kind, feats),
                                   int(clip["id"]) + 1000 * int(ed.get("music_seed") or 0))

    accent_hex, accent_rgb = rstage._hex_accent(settings.weekly_accent(ctx, acc.get("highlight_color", "&H0000E5FF")))
    rcfg = ctx.cfg.get("render", {})
    L = V.get("looks", {})
    lut = look = None
    if L.get("enabled", True) and F.get("grades", True):
        try:
            lut, look, _corr = looks.lut_for_clip(cut.path, kind, tmp / f"{stem}.cube", custom=L.get("custom"),
                                                 override=prior.get("look") or feats.get("look") or None,
                                                 strength=0.6 if prior.get("degrade") or prior.get("style_override")
                                                 else float(L.get("strength", 1.0)))
        except Exception as e:  # grading must never block a render
            ctx.log.warning("v2 look failed for %s: %s", stem, e)
    fin = dict(rec.get("finish") or {})
    if fast or prior.get("degrade"):
        fin = {**fin, "bloom": 0, "grain": 0}
    out = out_dir / f"{stem}.mp4"
    # designed cover (title + best frame + PART badge). It is also shown for a split second at the very end of the
    # reel and Instagram's cover points there, so the grid/Reels tab shows the designed cover, not a random frame.
    cover = thumb = None
    end_secs = float(F.get("end_card_secs", 0.6))
    if ctx.cfg.get("branding", {}).get("covers", True) or ed.get("cover_image") or ed.get("cover_t") is not None:
        try:
            if ed.get("cover_image") and Path(ed["cover_image"]).exists():  # owner's own picture, as given
                cover, thumb = covers.from_image(Path(ed["cover_image"]), out_dir, stem)
            else:
                t = covers.best_frame_time(cut.path, (cut.teaser_end or 0.0), dur) if ed.get("cover_t") is None \
                    else min(max(0.0, float(ed["cover_t"])), max(0.0, dur - 0.1))
                part = (feats.get("series") or {}).get("part")
                cover, thumb = covers.make_covers(cut.path, t, hook, out_dir, stem, accent=accent_rgb, part=part)
        except Exception as e:
            ctx.log.warning("v2 cover failed for %s: %s", stem, e)
    engine.render(engine.Job(
        src=cut.path, out=out, layout=variant["layout"], facebox=variant.get("facebox"), pan=variant.get("pan") or [],
        punches=punches, ass=ass, fontsdir=ROOT / "assets" / "fonts",
        grade=rec["grade"] if F.get("grades", True) else "clean", shake_times=shake_t, flash_times=flash_t,
        glitch_times=glitch_t, slowmo=cut.slowmo, outro_dim=(dur - 1.8) if outro else None,
        sfx=[(sfx_files[n], t) for n, t in events], sfx_db=float(F.get("sfx_volume_db", -5)),
        music=music, music_volume=float(F.get("music_volume", 0.10)), accent=accent_hex,
        end_card=cover if (cover and F.get("end_card", True)) else None, end_card_secs=end_secs,
        lut=lut, finish=fin, whip_times=joins if fin.get("whip") else [],
        chroma_times=([cut.peak] if cut.peak is not None else []) + punches[:2] if fin.get("chroma") else [],
        voice_clarity=bool(F.get("voice_clarity", True)), bleeps=bleeps,
        intro_voice=voicelines.pick(ctx, int(clip["id"])) if not fast and ed.get("voice_intro") is not False else None,
        sfx_seed=int(clip["id"]) * 7 + len(acc["id"]) if F.get("sfx_variety", True) else 0,
        preset="ultrafast" if fast else rcfg.get("preset", "veryfast"), crf=int(rcfg.get("crf", 20))))
    variant.update({"v2": True, "type": kind, "hook_text": hook, "hook_pattern": "v2_" + kind,
                    "edit_style": f"v2_{kind}", "grade": rec["grade"], "punches": punches,
                    "sfx": [n for n, _ in events], "music": music.name if music else None,
                    "joins": cut.joins, "teaser": bool(cut.teaser_end), "slowmo": cut.slowmo,
                    "caption_lang": caption_lang, "n_caption_words": len(words), "look": look,
                    "game_subs": game_subs, "bleeps": len(bleeps), "focus_ring": bool(ring),
                    "context_card": variant_card, "intro_voice": bool(voicelines.pick(ctx, int(clip["id"]))) and not fast
                    and ed.get("voice_intro") is not False,
                    "series": feats.get("series"), "scores": feats.get("scores"),
                    "meme": meme["text"] if meme else None, "ig_audio": ig_audio,
                    "poll": (ed["poll"] if isinstance(ed.get("poll"), list) else [] if ed.get("poll") == "none"
                             else [str(o)[:25] for o in (feats.get("poll") or [])][:4])})
    for k in ("review_retry", "prev_review"):
        if k in prior:
            variant[k] = prior[k]
    if cover:
        on_card = F.get("end_card", True)
        variant.update({"cover": str(cover), "thumb": str(thumb), "end_card": bool(on_card),
                        "cover_offset_ms": int((dur + end_secs / 2) * 1000) if on_card else 0})
    from ..services import ffmpeg
    return {"path": str(out), "duration": ffmpeg.duration(out), "variant": variant}
