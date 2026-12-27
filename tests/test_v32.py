"""v3.2: account safety, captions/hashtags, colour looks, editing polish, growth guards, ops."""
import json
from datetime import timedelta
from pathlib import Path

import numpy as np

from clipfactory import db, metadata, safety
from clipfactory.render import captions
from clipfactory.services import ffmpeg
from clipfactory.services.instagram import _version
from clipfactory.stages import analytics, qa, schedule
from clipfactory.util import iso, local_now, utcnow
from clipfactory.v2 import engine, looks, scout
from clipfactory.v2 import render as v2render

from conftest import add_render, add_source


def _src(tmp: Path) -> Path:
    """10 s 1920x1080 test video with sound (fixtures are not shipped in update packs)."""
    out = tmp / "src16x9.mp4"
    if not out.exists():
        ffmpeg.run(["-f", "lavfi", "-i", "testsrc2=size=1920x1080:rate=30:duration=10", "-f", "lavfi",
                    "-i", "sine=frequency=440:duration=10", "-c:v", "libx264", "-preset", "ultrafast",
                    "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", out])
    return out


def test_profanity_mask_keeps_innocent_words():
    assert safety.mask("bhenchod kya kiya") == "b******* kya kiya"
    assert safety.mask("MC ye kya hai").startswith("M*")
    for ok in ("Gandhi nagar chase", "chutney", "shitty game", "Scunthorpe", "bachke rehna"):
        assert safety.mask(ok) == ok
    assert safety.is_strong("Fucking") and not safety.is_strong("insane")


def test_renderable_strips_emoji_and_devanagari():
    assert captions.renderable("Panga le liya 😱🔥") == "Panga le liya"
    assert captions.renderable("भाई wow") == "wow"
    assert captions._esc("{bad}\\ text") == "(bad) text"


def test_hashtags_capped_at_five_specific_first():
    prof = {"hashtags": {"core": ["#gta6", "#gtavi", "#gta6news"], "pool": ["#a", "#b", "#c", "#d"]}}
    tags = metadata.hashtags(prof, "ig_main", "1", specific=["Vice City", "#Lucia"])
    assert len(tags) == 5 and tags[:2] == ["#vicecity", "#lucia"] and tags[2:4] == ["#gta6", "#gtavi"]
    assert len(set(t.lower() for t in tags)) == 5


def test_metadata_uses_gemini_caption_series_and_collab(ctx):
    sid = add_source(ctx)
    ctx.db.execute("UPDATE sources SET channel_id='UCtech', channel_name='Techno Gamerz' WHERE id=?", (sid,))
    feats = {"v2": True, "type": "fight", "ig_caption": "Jason ne pura police station hila diya", "ig_tags": ["heist"],
             "series": {"part": 2, "of": 3, "arc": "bank"}}
    cid = ctx.db.execute("INSERT INTO clips(source_id,start_s,end_s,score,hook_text,title,features) "
                         "VALUES(?,0,30,8.5,'Police ne galat bande se panga le liya','Heist',?)",
                         (sid, json.dumps(feats))).lastrowid
    ctx.db.commit()
    clip = ctx.db.execute("SELECT * FROM clips WHERE id=?", (cid,)).fetchone()
    source = ctx.db.execute("SELECT * FROM sources WHERE id=?", (sid,)).fetchone()
    acc = {"id": "ig_main", "platform": "instagram", "cta": "Follow for daily GTA 6", "collaborators": ["@friendpage"]}
    prof = {"hashtags": {"core": ["#gta6"], "pool": ["#gaming", "#ps5", "#xbox", "#pc", "#india"]},
            "allowed_channels": [{"channel_id": "UCtech", "ig_collab": "technogamerz_ig"}]}
    m = metadata.build(ctx, clip, source, acc, prof, 1)
    cap = m["caption"]
    assert "Jason ne pura police station hila diya" in cap and "Part 2/3" in cap and "💥" in cap
    assert "Credit: Techno Gamerz" in cap and "?" in cap
    assert len(m["hashtags"].split()) == 5 and m["hashtags"].split()[0] == "#heist"
    assert m["collaborators"] == ["friendpage", "technogamerz_ig"]


def test_split_risky_handles_string_flags():
    ms = [{"song": "true"}, {"unsafe": True}, {"song": "false", "unsafe": "no"}, {}]
    ok, bad = scout.split_risky(ms, {})
    assert len(ok) == 2 and len(bad) == 2
    ok, bad = scout.split_risky(ms, {"skip_copyright_music": False, "skip_unsafe": False})
    assert len(bad) == 0
    assert scout._focus([0.4, "0.6"]) == [0.4, 0.6] and scout._focus([2, 0]) is None and scout._focus(None) is None


def test_looks_are_distinct_and_cube_is_valid(tmp_path):
    rgb = np.random.default_rng(1).random((500, 3))
    outs = {n: looks.apply(rgb, lk) for n, lk in looks.LOOKS.items()}
    for n, o in outs.items():
        assert o.min() >= 0 and o.max() <= 1, n
    assert np.abs(outs["bleach"] - outs["warm_pop"]).mean() > 0.03
    cube = looks.write_cube(tmp_path / "x.cube", looks.LOOKS["blockbuster"], size=9)
    lines = cube.read_text().splitlines()
    assert "LUT_3D_SIZE 9" in lines and len(lines) == 4 + 9 ** 3
    assert looks.choose("fight", {"dark": True}) == "neon_night"
    assert looks.choose("rage", {"dark": True}) == "bleach"
    assert looks.choose("story", {}, override="film_warm") == "film_warm"


def test_engine_graph_has_grade_polish_bleep_and_no_black_frames(tmp_path):
    src = _src(tmp_path)
    cube = looks.write_cube(tmp_path / "l.cube", looks.LOOKS["gamer_punch"], size=9)
    job = engine.Job(src=src, out=tmp_path / "o.mp4", lut=cube, finish={"bloom": 0.2, "grain": 4, "sharpen": 0.5,
                                                                          "vignette": "medium"},
                     whip_times=[2.0], chroma_times=[3.0], bleeps=[(1.0, 1.4)], sfx_seed=5)
    fc = engine.build_args(job)[engine.build_args(job).index("-filter_complex") + 1]
    assert "lut3d=" in fc and "dblur=" in fc and "blend=all_mode=screen" in fc and "noise=c0s=4" in fc
    assert "volume=0:enable='between(t,1.00,1.40)'" in fc and "sine=frequency=1000" in fc
    assert "fade=t=in:st=0" not in fc  # hard start on the action
    assert "acompressor" in fc


def test_engine_render_with_all_effects(tmp_path):
    src = _src(tmp_path)
    cube = looks.write_cube(tmp_path / "l.cube", looks.LOOKS["blockbuster"], size=9)
    out = engine.render(engine.Job(src=src, out=tmp_path / "o.mp4", lut=cube, preset="ultrafast",
                                   finish={"bloom": 0.2, "grain": 3}, whip_times=[2.0], bleeps=[(1.0, 1.3)]))
    info = ffmpeg.probe(out)
    v = ffmpeg.video_stream(info)
    assert (int(v["width"]), int(v["height"])) == (1080, 1920) and abs(float(info["format"]["duration"]) - 10) < 0.3


def test_focus_ring_only_where_position_is_known(tmp_path):
    class Cut:
        peak, dur, path = 3.0, 10.0, _src(tmp_path)
    ring = v2render._focus_ring([0.5, 0.5], Cut, {"layout": "full_middle"}, "fight", {})
    assert ring and "\\p1" in ring and "pos(540,960)" in ring
    assert v2render._focus_ring([0.5, 0.5], Cut, {"layout": "focus_pan"}, "fight", {}) is None
    assert v2render._focus_ring([0.5, 0.5], Cut, {"layout": "full_middle"}, "story", {}) is None


def test_graph_api_version_floor():
    assert _version("v21.0") == "v26.0" and _version(None) == "v26.0" and _version("v25.0") == "v25.0"


def test_warmup_ramp_and_spread_slots(ctx):
    acc = {"id": "ig_main", "platform": "instagram", "daily_target": 10,
           "slots": [f"{h:02d}:00" for h in range(9, 19)]}
    today = local_now(ctx.cfg).date()
    assert schedule.effective_target(ctx, acc, today) == 4
    sid = add_source(ctx)
    rid = add_render(ctx, sid, "ig_main", status="posted")
    ctx.db.execute("INSERT INTO posts(render_id,account_id,platform,scheduled_at,status,posted_at,remote_id) "
                   "VALUES(?,?,?,?,?,?,?)", (rid, "ig_main", "instagram", iso(utcnow()), "posted",
                                              iso(utcnow() - timedelta(days=15)), "r1"))
    ctx.db.commit()
    assert schedule.effective_target(ctx, acc, today) == 8
    db.kv_set(ctx.db, "warmup", "off")
    assert schedule.effective_target(ctx, acc, today) == 10
    db.kv_set(ctx.db, "reach_throttle:ig_main", f"{(today + timedelta(days=1)).isoformat()}|5")
    assert schedule.effective_target(ctx, acc, today) == 5
    hours = [s.hour for s in schedule.slot_times(ctx.cfg, acc, today, 4)]
    assert len(hours) == 4 and hours[0] in (8, 9) and hours[-1] in (17, 18)


def test_auto_approve_after_hours(ctx, monkeypatch):
    monkeypatch.setattr("clipfactory.services.telegram.send", lambda *a, **k: None)
    sid = add_source(ctx)
    hi = add_render(ctx, sid, "ig_main", score=8.6, status="awaiting_approval")
    lo = add_render(ctx, sid, "ig_main", score=6.0, status="awaiting_approval")
    old = json.dumps({"approval_asked_at": iso(utcnow() - timedelta(hours=7))})
    ctx.db.execute("UPDATE renders SET variant=?", (old,))
    ctx.db.commit()
    assert qa.auto_approve(ctx) == 0  # off by default
    db.kv_set(ctx.db, "auto_approve_hours", "6")
    assert qa.auto_approve(ctx) == 1
    st = {r["id"]: r["status"] for r in ctx.db.execute("SELECT id,status FROM renders")}
    assert st[hi] == "qa_passed" and st[lo] == "awaiting_approval"


def test_reach_watchdog_throttles_on_collapse(ctx, monkeypatch):
    sent = []
    monkeypatch.setattr("clipfactory.services.telegram.send", lambda m, *a, **k: sent.append(m))
    ctx.cfg["accounts"] = [{"id": "ig_main", "platform": "instagram", "daily_target": 10}]
    sid = add_source(ctx)
    for i in range(14):
        days = 1 if i < 6 else 6 + i % 5
        views = 150 if i < 6 else 2000
        rid = add_render(ctx, sid, "ig_main", status="posted")
        pid = ctx.db.execute("INSERT INTO posts(render_id,account_id,platform,scheduled_at,status,posted_at,remote_id)"
                             " VALUES(?,?,?,?,?,?,?)", (rid, "ig_main", "instagram", iso(utcnow()), "posted",
                                                        iso(utcnow() - timedelta(days=days)), f"r{i}")).lastrowid
        ctx.db.execute("INSERT INTO metrics(post_id,fetched_at,age_h,views) VALUES(?,?,?,?)",
                       (pid, iso(utcnow()), 30, views))
    ctx.db.commit()
    assert analytics.reach_watchdog(ctx) and sent
    assert db.kv_get(ctx.db, "reach_throttle:ig_main").endswith("|5")
