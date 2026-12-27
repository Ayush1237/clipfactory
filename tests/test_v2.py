"""v2 logic tests (no network, no AI)."""
import json

from clipfactory.v2 import edl, recipes, scout, sfx, words
from clipfactory.v2.defaults import DEFAULTS
from clipfactory.v2.hooks import _reorder_series
from conftest import add_source


def test_parse_t():
    assert scout.parse_t("01:30") == 90
    assert scout.parse_t("00:01:30.500") == 90.5
    assert scout.parse_t(12) == 12.0
    assert scout.parse_t("45s") == 45
    assert scout.parse_t("") is None


def test_clamp_long_moment_centres_on_peak():
    s, e = scout.clamp(100, 200, 180, "fight", DEFAULTS["lengths"], 0, 1000)
    assert e - s == 35 and s <= 180 <= e
    s, e = scout.clamp(10, 13, None, "funny", DEFAULTS["lengths"], 0, 1000)
    assert e - s == 8


def _m(start, end, t, score, arc="", peak=None):
    return {"start": start, "end": end, "type": t, "arc": arc, "map_score": score, "final_score": score,
            "peak": peak, "hook": "h", "title": "t"}


def test_build_clips_series_and_compilation():
    S = {**DEFAULTS["scout"]}
    ms = [_m(0, 60, "story", 7.5, "bank_heist"), _m(300, 360, "story", 6.5, "bank_heist"),
          _m(600, 660, "mission", 7.2, "bank_heist"), _m(900, 930, "fight", 8.1),
          _m(1000, 1012, "funny", 6.0, peak=1005), _m(1100, 1110, "fail", 5.6, peak=1104),
          _m(1200, 1215, "funny", 6.2, peak=1208), _m(1300, 1340, "funny", 4.0)]
    clips = scout.build_clips(ms, S, DEFAULTS["lengths"], "vid")
    series = sorted((c["series"]["part"], c["start"]) for c in clips if c.get("series"))
    assert series == [(1, 0), (2, 300), (3, 600)]          # 6.5 part kept because it belongs to the arc
    comp = [c for c in clips if c.get("format") == "compilation"]
    assert len(comp) == 1 and len(comp[0]["ranges"]) == 3
    assert all(b - a <= 8.0 for a, b in comp[0]["ranges"])
    assert not any(c["start"] == 1300 for c in clips)       # 4/10 dropped


def test_edl_plan_teaser_slowmo_deadair():
    r = recipes.get("fail")
    pieces = edl.plan([(100.0, 130.0)], 120.0, r, {}, silence_fn=lambda a, b: [(3.0, 5.0)])
    tags = [p.tag for p in pieces]
    assert tags[0] == "teaser" and "slowmo" in tags
    assert not any(p.a < 4.0 < p.b for p in pieces if p.tag == "main")   # silence cut out
    comp = edl.plan([(0, 6), (20, 26)], None, recipes.get("compilation"), {}, silence_fn=None)
    assert [p.src_i for p in comp] == [0, 1]


def test_sfx_plan_no_collisions():
    ev = {"peak": 10.0, "punches": [4.0, 10.1], "joins": [1.5], "teaser_end": 1.5}
    pl = sfx.plan(recipes.get("fight")["sfx"], ev, 30.0)
    ts = [t for _, t in pl]
    assert ts == sorted(ts)
    assert all(b - a >= 0.25 for a, b in zip(ts, ts[1:]))
    assert all(n in sfx.NAMES for n, _ in pl)


def test_sfx_synth_all():
    for n in sfx.NAMES:
        x = sfx.synth(n)
        assert x.ndim == 2 and x.shape[1] == 2 and len(x) > 100


def test_words_tidy_and_romanize():
    ws = [{"w": "भाई", "s": 0.5, "e": 3.0}, {"w": "mission", "s": 0.9, "e": 1.4}, {"w": "क्या", "s": 2.0, "e": 2.3}]
    r = words.romanize(ws, lambda toks: ["bhai", "mission", "kya"])
    assert [w["w"] for w in r] == ["bhai", "mission", "kya"]
    bad = words.romanize(ws, lambda toks: ["only one"])              # wrong length -> local transliteration
    assert bad[1]["w"] == "mission" and bad[0]["w"] != "भाई"
    t = words.tidy(r, 10.0, lead=0.05, max_word=0.9)
    assert t[0]["e"] <= t[1]["s"] + 1e-9                               # no overlap
    assert all(w["e"] - w["s"] <= 0.9 + 1e-9 for w in t)               # never lingers
    assert words.tidy(r, 10.0, skip=[(0.0, 1.5)])[0]["w"] == "kya"


def test_series_reorder(ctx):
    sid = add_source(ctx)
    pids = []
    for part, when in ((2, "2099-01-01T10:00:00Z"), (1, "2099-01-01T15:00:00Z")):
        c = ctx.db.execute("INSERT INTO clips(source_id,start_s,end_s,features) VALUES(?,0,30,'{}')", (sid,)).lastrowid
        v = json.dumps({"series": {"id": "v:arc", "arc": "arc", "part": part, "of": 2}})
        r = ctx.db.execute("INSERT INTO renders(clip_id,account_id,status,variant) VALUES(?,?,?,?)",
                           (c, "ig_main", "scheduled", v)).lastrowid
        pids.append(ctx.db.execute("INSERT INTO posts(render_id,account_id,platform,scheduled_at) VALUES(?,?,?,?)",
                                   (r, "ig_main", "instagram", when)).lastrowid)
    ctx.db.commit()
    _reorder_series(ctx)
    t = {pid: ctx.db.execute("SELECT scheduled_at FROM posts WHERE id=?", (pid,)).fetchone()[0] for pid in pids}
    assert t[pids[1]] < t[pids[0]]                                    # PART 1 now goes first


def test_pipeline_has_scout():
    from clipfactory import pipeline
    assert pipeline.PRODUCTION.index("scout") < pipeline.PRODUCTION.index("transcribe")


def test_gemini_free_tier_routing(ctx, monkeypatch):
    from clipfactory.v2 import gemini
    monkeypatch.setenv("GEMINI_API_KEY", "fake")
    g = gemini.Gemini(ctx)
    g.gaps = {"flash": 0, "lite": 0}
    calls = []

    class Resp:
        text = '{"ok": true}'

    class Models:
        def generate_content(self, model, contents, config):
            calls.append(model)
            if model == "gemini-3.8-flash":
                raise RuntimeError("429 RESOURCE_EXHAUSTED quotaId GenerateRequestsPerDayPerProjectPerModel-FreeTier")
            return Resp()

    class Client:
        models = Models()
    monkeypatch.setattr(g, "_client", lambda: Client())
    assert g.chain("gemini_map") == ["gemini-3.8-flash", "gemini-3.6-flash"]
    assert g.text_json("x", service="gemini_map") == {"ok": True}
    assert calls == ["gemini-3.8-flash", "gemini-3.6-flash"]
    assert g.exhausted("gemini-3.8-flash")                       # remembered until the daily reset
    calls.clear()
    g.text_json("x", service="gemini_map")
    assert calls == ["gemini-3.6-flash"]                          # used-up model skipped
    assert g.chain("gemini_judge")[0].endswith("flash-lite")     # judge never spends the 20/day Flash quota
