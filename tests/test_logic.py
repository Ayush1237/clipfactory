"""Fast unit tests (no network, no video rendering)."""
import json
import random
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import numpy as np

from clipfactory import db, learn, metadata
from clipfactory.render import captions
from clipfactory.stages import discover, housekeeping, mine, rights, schedule
from conftest import add_render, add_source


# ---- rights -------------------------------------------------------------
def test_rights_gate(ctx):
    prof = {"allowed_channels": [{"channel_id": "UCok", "rights_basis": "clipping_campaign", "proof": "x"},
                                 {"channel_id": "UCbad", "rights_basis": "trust me"}]}
    row = lambda ch, rb=None: {"channel_id": ch, "rights_basis": rb, "rights_note": None}  # noqa: E731
    assert rights.decide(row("UCok"), prof)[0] == "approved"
    assert rights.decide(row("UCbad"), prof)[0] == "rejected"
    assert rights.decide(row("UCrandom"), prof)[0] == "rejected"
    assert rights.decide(row("UCrandom", "permission"), prof)[0] == "approved"


# ---- discovery scoring --------------------------------------------------
def test_discovery_scoring_prefers_velocity_and_outliers():
    c = discover.score_candidates([
        {"video_id": "slow", "velocity": 100, "outlier": 1.0},
        {"video_id": "fast", "velocity": 5000, "outlier": 4.0},
        {"video_id": "mid", "velocity": 1000, "outlier": 8.0}])
    assert c[0]["video_id"] == "fast" and c[-1]["video_id"] == "slow"


# ---- moment candidates --------------------------------------------------
def test_candidates_find_peak_and_snap_to_sentences():
    combined = np.zeros(int(120 / mine.STEP))
    combined[int(60 / mine.STEP):int(64 / mine.STEP)] = 1.0
    segs = [{"start": float(s), "end": float(s + 5), "text": "x"} for s in range(0, 120, 5)]
    c = mine.candidates(combined, 120, segs, [22, 30], 59, 12)
    assert c and c[0]["start"] <= 60 <= c[0]["end"]
    assert c[0]["start"] % 5 == 0  # snapped to a sentence start


# ---- captions -----------------------------------------------------------
def test_caption_chunks_and_ass():
    words = [{"w": w, "s": i * 0.3, "e": i * 0.3 + 0.25} for i, w in enumerate("one two three four five. six".split())]
    ch = captions.chunk(words, max_words=3)
    assert [len(c) for c in ch][:2] == [3, 2]
    ass = captions.build_ass(words, 5, hook="Hook here", credit="Credit: X")
    assert ass.count("Dialogue: 0") == 6 and "Hook here" in ass


def test_hinglish_translit_and_lines():
    assert captions.translit("भाई") == "bhai"
    assert captions.translit("क्या") == "kya"
    w = captions.words_from_lines([{"s": 10, "e": 12, "text": "bhai yeh dekho"}], 10, 20)
    assert [x["w"] for x in w] == ["bhai", "yeh", "dekho"] and abs(w[-1]["e"] - 2.0) < 1e-6


def test_words_for_clip_transliterates_hindi():
    t = {"segments": [{"start": 0, "end": 2, "text": "भाई क्या", "words": [
        {"w": "भाई", "s": 0.1, "e": 0.5}, {"w": "क्या", "s": 0.6, "e": 1.0}]}]}
    w = captions.words_for_clip(t, 0, 5, {}, "hinglish", "hi")
    assert [x["w"] for x in w] == ["bhai", "kya"]
    w2 = captions.words_for_clip(t, 0, 5, {}, "source", "hi")
    assert w2[0]["w"] == "भाई"


# ---- scheduling ---------------------------------------------------------
def test_schedule_fills_slots_with_spacing(ctx):
    acc = {"id": "acc", "platform": "instagram", "daily_target": 6,
           "slots": ["09:00", "10:00", "11:00", "12:00", "13:00", "14:00"]}
    ctx.cfg["accounts"] = [acc]
    ctx.cfg["review"] = {"enabled": False}
    ctx.cfg["growth"] = {"warmup": False}  # this test is about spacing, not the new-page ramp
    ctx.cfg["schedule"] = {"jitter_min": 0, "max_per_source_per_day": 2, "min_hours_between_same_source": 3}
    s1, s2, s3 = (add_source(ctx, f"v{i}") for i in range(3))
    for s in (s1, s1, s1, s2, s2, s3, s3):
        add_render(ctx, s, "acc")
    tz = ZoneInfo("Asia/Kolkata")
    now = datetime(2030, 1, 1, 6, 0, tzinfo=tz)
    n = schedule.plan_account(ctx, acc, now.date(), now)
    assert n == 6  # 3 sources x cap 2, interleaved so the same source is >=3h apart
    rows = ctx.db.execute("SELECT p.scheduled_at, c.source_id FROM posts p JOIN renders r ON r.id=p.render_id "
                          "JOIN clips c ON c.id=r.clip_id ORDER BY p.scheduled_at").fetchall()
    times: dict = {}
    for r in rows:
        times.setdefault(r["source_id"], []).append(datetime.fromisoformat(r["scheduled_at"].replace("Z", "+00:00")))
    assert max(len(v) for v in times.values()) <= 2
    assert all(abs(v[1] - v[0]) >= timedelta(hours=3) for v in times.values() if len(v) == 2)
    # re-running is idempotent
    assert schedule.plan_account(ctx, acc, now.date(), now) == 0


# ---- budget -------------------------------------------------------------
def test_budget_cap(ctx):
    assert db.spend(ctx.db, "llm", 1, 2) and db.spend(ctx.db, "llm", 1, 2)
    assert not db.spend(ctx.db, "llm", 1, 2)


# ---- learning -----------------------------------------------------------
def test_learning_rewards_better_hook_style(ctx):
    sid = add_source(ctx, "vv")
    for i in range(40):
        style = "question" if i % 2 else "reveal"
        cur = ctx.db.execute("INSERT INTO clips(source_id,start_s,end_s,features) VALUES(?,0,30,?)",
                             (sid, json.dumps({"hook_style": style})))
        rid = ctx.db.execute("INSERT INTO renders(clip_id,account_id,status,variant) VALUES(?,?,?,?)",
                             (cur.lastrowid, "a", "posted", json.dumps({"layout": "blur_fill"}))).lastrowid
        pid = ctx.db.execute("INSERT INTO posts(render_id,account_id,platform,scheduled_at,posted_at,status) "
                             "VALUES(?,?,?,?,?,'posted')", (rid, "a", "instagram", "x", "2030-01-01T10:00:00Z")).lastrowid
        ctx.db.execute("INSERT INTO metrics(post_id,fetched_at,age_h,views) VALUES(?,?,48,?)",
                       (pid, f"t{i}", 20000 if style == "question" else 10000))
    ctx.db.commit()
    out = learn.learn(ctx, random.Random(1))
    assert out["arms"]["hook_style"]["question"] > out["arms"]["hook_style"]["reveal"]
    assert learn.weight(ctx, "hook_style", "question") > 1.0


# ---- metadata -----------------------------------------------------------
def test_metadata_unique_and_limits(ctx):
    sid = add_source(ctx, "m1")
    rid = add_render(ctx, sid, "ig_main")
    clip = ctx.db.execute("SELECT * FROM clips LIMIT 1").fetchone()
    ctx.db.execute("UPDATE clips SET hook_text='Yeh dekho', title='Big reveal' WHERE id=?", (clip["id"],))
    clip = ctx.db.execute("SELECT * FROM clips LIMIT 1").fetchone()
    src = ctx.db.execute("SELECT * FROM sources WHERE id=?", (sid,)).fetchone()
    prof = ctx.cfg["profiles"]["gta6"]
    ig = metadata.build(ctx, clip, src, {"id": "ig_main", "platform": "instagram"}, prof, rid)
    yt = metadata.build(ctx, clip, src, {"id": "yt", "platform": "youtube"}, prof, rid)
    assert "Credit" in ig["caption"] and len(ig["caption"]) <= 2200
    assert yt["title"].endswith("#Shorts") and len(yt["title"]) <= 100


# ---- storage safety -----------------------------------------------------
def test_housekeeping_never_leaves_data_dir(ctx, tmp_path_factory):
    outside = tmp_path_factory.mktemp("outside") / "keep.mp4"
    outside.write_bytes(b"x" * 10)
    c = housekeeping.Cleaner(ctx)
    c.rm(outside)
    assert outside.exists()
    inside = ctx.data / "renders" / "x.mp4"
    inside.parent.mkdir(parents=True, exist_ok=True)
    inside.write_bytes(b"x" * 10)
    c.rm(inside)
    assert not inside.exists() and c.freed == 10


def test_housekeeping_deletes_posted_renders(ctx):
    sid = add_source(ctx, "h1")
    rid = add_render(ctx, sid, "ig_main", status="posted")
    f = ctx.data / "renders" / "p.mp4"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_bytes(b"x" * 100)
    ctx.db.execute("UPDATE renders SET path=? WHERE id=?", (str(f), rid))
    posted = (datetime.utcnow() - timedelta(hours=1)).isoformat() + "Z"
    ctx.db.execute("INSERT INTO posts(render_id,account_id,platform,scheduled_at,posted_at,status) VALUES(?,?,?,?,?,?)",
                   (rid, "ig_main", "instagram", posted, posted, "posted"))
    ctx.db.commit()
    housekeeping.clean(ctx)
    assert not f.exists()


def test_reveal_captions_build_and_colour_keywords():
    words = [{"w": w, "s": i * 0.4, "e": i * 0.4 + 0.3} for i, w in enumerate("bro my name really in the game".split())]
    emph = captions.pick_emphasis(words, ["game"], [])
    ass = captions.build_ass(words, 8, mode="reveal", emphasis=emph, glow=True, max_words=7, outro="Legacy")
    caps = [ln.split(",,")[-1] for ln in ass.splitlines() if ln.startswith("Dialogue: 1")]
    assert len(caps) == 7 and "BRO" in caps[-1] and r"\N" in caps[-1] and "GAME" in caps[-1]
    assert "LEGACY" in ass and "Dialogue: 0" in ass  # outro + glow layer


# ---- hook engine / reviewer --------------------------------------------
def test_hook_ranking_and_ab_assignment():
    from clipfactory import hooks
    cands = [{"text": "Don't steal this car", "pattern": "warning", "curiosity": 9, "clarity": 9, "honesty": 9},
             {"text": "You won't believe what happens next in this video", "pattern": "x", "curiosity": 9,
              "clarity": 5, "honesty": 4},
             {"text": "Nobody noticed this detail", "pattern": "secret", "curiosity": 8, "clarity": 8, "honesty": 8}]
    r = hooks.ranked(cands)
    assert [c["pattern"] for c in r] == ["warning", "secret"]  # misleading hook dropped
    assert hooks.for_account({"hook_candidates": cands}, "fallback", 0)[0] == "Don't steal this car"
    assert hooks.for_account({"hook_candidates": cands}, "fallback", 1)[0] == "Nobody noticed this detail"
    assert hooks.for_account({}, "fallback", 0)[0] == "fallback"


def test_prompt_section_contains_patterns_and_swipe(ctx):
    from clipfactory import hooks
    txt = hooks.prompt_section(ctx)
    assert "warning" in txt and "Don't steal this car" in txt


def test_headline_persistent_and_coloured():
    a = captions.build_ass([], 8, headline="Speed saw his name in GTA 6", outro="Legacy")
    line = [ln for ln in a.splitlines() if "Headline,," in ln][0]
    assert "0:00:00.00,0:00:06.20" in line and r"\N" in line and "GTA 6" in line


def test_review_apply_keep_retry_reject(ctx):
    from clipfactory.stages import review
    sid = add_source(ctx, "rv")
    rid = add_render(ctx, sid, "ig_main")
    cid = ctx.db.execute("SELECT clip_id FROM renders WHERE id=?", (rid,)).fetchone()[0]
    rows = lambda: ctx.db.execute("SELECT * FROM renders WHERE clip_id=?", (cid,)).fetchall()  # noqa: E731
    assert review.apply(ctx, cid, rows(), {"score": 8}, 6) == "keep"
    assert '"review"' in rows()[0]["variant"]
    ctx.db.execute("UPDATE renders SET variant='{}' WHERE id=?", (rid,))
    assert review.apply(ctx, cid, rows(), {"score": 4, "fix": "better_hook", "better_hook": "Wait for it"}, 6) == "retry"
    v = json.loads(rows()[0]["variant"])
    assert rows()[0]["status"] == "pending" and v["hook_override"] == "Wait for it"
    assert review.apply(ctx, cid, rows(), {"score": 3, "fix": "better_hook", "issues": ["boring"]}, 6) == "reject"
    assert rows()[0]["status"] == "qa_failed"
