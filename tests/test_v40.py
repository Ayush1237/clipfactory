"""v4.0: info posts (slides + caption + music reel, posted by hand) and a long-video Cancel that really stops."""
import json
import shutil
from pathlib import Path

import pytest

from clipfactory import bot, db, longvideo
from clipfactory.services import ffmpeg, telegram

from test_v37 import FakeGem, _footage, _texts, _tone, _video, tg  # noqa: F401


# ------------------------------------------------------------------------------------------------ long video cancel
def _voiced_job(ctx, tmp_path, monkeypatch):
    monkeypatch.setattr("clipfactory.v2.gemini.Gemini", FakeGem)
    _footage(ctx)
    job = longvideo.new(ctx, "top 3 hidden cars")
    assert longvideo.plan(ctx, job) is None
    job = longvideo.load(ctx, job["id"])
    for k in range(len(job["sections"])):
        longvideo.add_voice(ctx, job, _tone(tmp_path / f"v{k}.ogg", 1.2))
    return longvideo.load(ctx, job["id"])


def test_cancel_stops_the_build_between_steps(ctx, tmp_path, monkeypatch):
    job = _voiced_job(ctx, tmp_path, monkeypatch)
    gen = tmp_path / "gen.mp4"
    _video(gen, 6)
    fetched = []

    def fetch(url, a, b, out):
        fetched.append(a)
        shutil.copy(gen, out)
        if len(fetched) == 1:                       # owner taps ❌ while the first moment downloads
            j = longvideo.load(ctx, job["id"])
            j["status"] = "cancelled"
            longvideo.save(ctx, j)
        return out
    with pytest.raises(longvideo.Cancelled):
        longvideo.assemble(ctx, job, fetch=fetch)
    assert len(fetched) == 1                        # stopped right after, nothing more downloaded
    assert longvideo.load(ctx, job["id"])["status"] == "cancelled"  # and the cancel was not overwritten
    with pytest.raises(longvideo.Cancelled):
        longvideo.review(ctx, longvideo.load(ctx, job["id"]))      # never uploads


def test_cancel_during_upload_takes_it_down(ctx, tmp_path, monkeypatch):
    job = _voiced_job(ctx, tmp_path, monkeypatch)
    job.update(out=str(_video(tmp_path / "final.mp4", 2)), status="ready", title="T")
    longvideo.save(ctx, job)
    calls = []

    class FakeYT:
        def __init__(self, c, a):
            pass

        def upload(self, path, title, desc, tags, privacy="public"):
            j = longvideo.load(ctx, job["id"])
            j["status"] = "cancelled"
            longvideo.save(ctx, j)
            calls.append("upload")
            return "vidX"

        def delete(self, vid):
            calls.append(("delete", vid))
    monkeypatch.setattr("clipfactory.services.youtube.YTChannel", FakeYT)
    monkeypatch.setattr(longvideo, "yt_account", lambda c: {"id": "yt_main", "platform": "youtube"})
    with pytest.raises(longvideo.Cancelled):
        longvideo.upload(ctx, job)
    assert calls == ["upload", ("delete", "vidX")]
    assert longvideo.load(ctx, job["id"])["status"] == "cancelled"


def test_stop_button_while_building(ctx, tg, tmp_path, monkeypatch):
    job = _voiced_job(ctx, tmp_path, monkeypatch)
    b = bot.Bot(lambda: ctx, lambda *a: None, kick=lambda g: None)
    monkeypatch.setattr(b, "bg", lambda fn, *a: fn(ctx, *a))
    job["status"] = "assembling"
    longvideo.save(ctx, job)
    assert b.callback(ctx, f"lx:{job['id']}", 3) == "Cancelled"
    assert "Stopping" in _texts(tg)
    assert b.callback(ctx, f"lx:{job['id']}", 3) == "Already cancelled"

    def boom(*a, **k):
        raise AssertionError("must not build a cancelled video")
    monkeypatch.setattr(longvideo, "assemble", boom)
    b._long_build(ctx, job["id"])                    # a build queued before the tap does nothing


def test_automatic_long_video_can_be_stopped(ctx, tmp_path, tg, monkeypatch):
    from clipfactory.stages import autolong
    from test_v37 import _stream_with_pieces
    _stream_with_pieces(ctx, tmp_path, n=6, status="rendered")
    monkeypatch.setattr(longvideo, "yt_account", lambda c: {"id": "yt_main", "platform": "youtube"})
    monkeypatch.setattr("clipfactory.v2.gemini.Gemini", FakeGem)

    def voice_then_stop(c, j, only=None):
        j2 = longvideo.load(c, j["id"])
        j2["status"] = "cancelled"
        longvideo.save(c, j2)
        longvideo.check(c, j2)
    monkeypatch.setattr(longvideo, "ai_voice", voice_then_stop)
    assert autolong.run(ctx) == 0
    assert "Stop this video" in json.dumps([d for _, d in tg]) and "Nothing was uploaded" in _texts(tg)


# ------------------------------------------------------------------------------------------------ info posts
from clipfactory import infopost  # noqa: E402
from clipfactory.stages import autoinfo  # noqa: E402

DEX = "https://www.dexerto.com/gta/gta-6-military-base-tank-123/"
IGN = "https://www.ign.com/wikis/gta-6/Fort_Zancudo"
FAKE = "https://gta6-leaks-free.example/tank"
WIKI_HTML = ("<div><p>Fort Hollister is a military base north of Grassrivers in Grand Theft Auto VI.</p>"
             "<p>The Rhino Tank can be found inside the hangar at Fort Hollister.</p>" + "".join(f"<p>filler text {k}</p>" for k in range(40)) +
             "</div>")
DEX_HTML = ("<html><nav>Home News Guides</nav><article><h1>GTA 6 military base</h1>"
            "<p>The base, Fort Hollister, sits north of Grassrivers.</p><p>Inside the hangar you can steal the "
            "Rhino Tank, but you get a 5-star wanted level.</p><p>Also the Golden Jet is parked here.</p>" +
            "".join(f"<p>More words about the map, part {k}.</p>" for k in range(40)) + "</article><footer>cookies</footer></html>")


def _fake_web(monkeypatch, calls=None):
    def fake_get(url, params=None):
        (calls if calls is not None else []).append(url)
        params = params or {}
        if url.endswith("api.php"):
            if "fandom" not in url:
                return ""
            if params.get("action") == "query":
                return json.dumps({"query": {"search": [{"title": "Fort Hollister"}]}})
            return json.dumps({"parse": {"title": "Fort Hollister", "text": WIKI_HTML}})
        if "duckduckgo" in url:
            enc = lambda u: "//duckduckgo.com/l/?uddg=" + __import__("urllib.parse").parse.quote(u, safe="") + "&amp;rut=x"  # noqa: E731
            return "".join(f'<a rel="nofollow" class="result__a" href="{enc(u)}">x</a>' for u in (FAKE, DEX, DEX, IGN))
        if url == DEX:
            return DEX_HTML
        return ""
    monkeypatch.setattr(infopost, "_get", fake_get)


class InfoGem:
    def __init__(self, c):
        pass

    def available(self, s=None):
        return True

    def youtube_seconds_left(self, daily_hours=7.5):
        return 99999

    def text_json(self, prompt, service=None, temperature=0):
        if "web search query" in prompt:
            return {"query": "GTA 6 military base tank location", "kind": "location"}
        if "You edit a Hinglish carousel" in prompt:
            return {"title": "TANK KAHAN HAI", "items": [{"n": 1, "name": "Rhino Tank"}, {"n": 0}], "cannot": ""}
        assert "[S1] GTA Wiki" in prompt and "[S2]" in prompt and "cookies" not in prompt
        return {"title": "GTA 6: TANK & MILITARY BASE", "subtitle": "Location ke saath", "kind": "location",
                "items": [{"name": "Fort Hollister", "where": "Grassrivers ke north mein", "how": "Raat mein jao",
                           "src": ["S1", "S2"]},
                          {"name": "Rhino Tank", "where": "Hangar ke andar", "how": "5 star wanted milega @spam",
                           "src": ["S1", "S2"]},
                          {"name": "Golden Jet", "where": "Base pe parked", "how": "Sirf ek site bolti hai",
                           "src": ["S2"]},
                          {"name": "Laser Cannon", "where": "made up", "how": "not in any page", "src": ["S1"]}],
                "caption": "🪖 Tank chahiye? 👇", "question": "Pehle kya udaoge?", "hashtags": ["#GTA6", "tank"],
                "song_query": "hindi rap", "yt_text": "Tank ki location 👇"}

    def youtube_json(self, url, a, b, prompt, **k):
        assert "WATCHING" in prompt
        return {"title": "3 SECRET CARS", "kind": "vehicle", "caption": "Cars 🚗", "question": "Kaunsi loge?",
                "items": [{"kind": "vehicle", "name": "Pegassi Zorrusso", "where": "Vice Beach parking",
                           "how": "Raat 10 baje aati hai", "t_show": "00:00:02", "t_map": "00:00:04"},
                          {"kind": "vehicle", "name": "Bravado Feroci", "where": "The Exchange", "how": "Chinatown",
                           "t_show": "00:00:05", "t_map": ""}],
                "hashtags": ["gta6"], "song_query": "", "yt_text": "Cars"}


def test_page_text_and_search_parsing(monkeypatch):
    t = infopost.page_text(DEX_HTML)
    assert "Fort Hollister" in t and "cookies" not in t and "Home News" not in t
    _fake_web(monkeypatch)
    assert infopost.web_search("gta 6 tank") == [DEX, IGN]            # untrusted site dropped, one page per site
    bing = 'https://www.bing.com/ck/a?!&&p=1&u=a1' + __import__("base64").urlsafe_b64encode(DEX.encode()).decode().rstrip("=")
    assert infopost._bing_target(bing) == DEX
    assert infopost.trusted("uk.ign.com") and not infopost.trusted("ign.com.fake.net")
    assert infopost.code_tokens("UP, RIGHT, R1, Triangle, X") == ["↑", "→", "R1", "TRIANGLE", "CROSS"]
    assert infopost.code_tokens("LB RB X Y", xbox=True) == ["LB", "RB", "X", "Y"]
    assert infopost.kind_of("cheat codes") == "cheat" and infopost.kind_of("Lucia intro") == "character"
    assert infopost.kind_of("military base location and how to get a tank") == "location"
    assert infopost.start_offset("https://youtu.be/abc?t=1h2m3s") == 3723


def test_info_post_from_guides_two_sources_rule(ctx, tmp_path, monkeypatch):
    _fake_web(monkeypatch)
    monkeypatch.setattr("clipfactory.v2.gemini.Gemini", InfoGem)
    ctx.cfg["accounts"] = [{"id": "ig_main", "platform": "instagram", "handle": "example_page"}]
    job = infopost.new(ctx, "military base kahan hai aur tank kaise milega")
    assert infopost.make(ctx, job) is None
    job = infopost.load(ctx, job["id"])
    names = {i["name"]: i for i in job["items"]}
    assert "Laser Cannon" not in names                                  # its source never mentions it
    assert names["Fort Hollister"]["used"] and names["Rhino Tank"]["used"]
    assert not names["Golden Jet"]["used"]                              # one site only: not used by default
    assert "@spam" not in names["Rhino Tank"]["how"]
    assert [s["name"] for s in job["sources"]][:2] == ["GTA Wiki", "Dexerto"]
    job = infopost.finish(ctx, job)
    assert len(job["slides"]) == 4 and job["status"] == "ready"         # cover + 2 + end
    from PIL import Image
    assert Image.open(job["slides"][1]).size == (1080, 1350)
    info = ffmpeg.probe(job["reel"])
    v = ffmpeg.video_stream(info)
    assert (v["width"], v["height"]) == (1080, 1920) and ffmpeg.has_audio(info)
    cap = infopost.caption(job)
    assert "Fort Hollister" in cap and "Golden Jet" not in cap and "#gta6" in cap and "Info: GTA Wiki, Dexerto" in cap
    assert infopost.relax(ctx, job) == 3                                  # ➕ 1-source things, owner checks them


def test_info_post_from_a_video_uses_real_frames(ctx, tmp_path, monkeypatch):
    monkeypatch.setattr("clipfactory.v2.gemini.Gemini", InfoGem)
    monkeypatch.setattr("clipfactory.actions.probe", lambda u: {"title": "Secret cars", "channel": "Techno Gamerz",
                                                                 "duration": 600})
    gen = _video(tmp_path / "g.mp4", 4)
    cuts = []

    def fetch(url, a, b, out, fmt=None):
        cuts.append((a, b))
        shutil.copy(gen, out)
        return out
    job = infopost.new(ctx, "")
    assert infopost.make_from_video(ctx, job, "https://youtu.be/abcdefghijk", "abcdefghijk", "", fetch=fetch) is None
    job = infopost.load(ctx, job["id"])
    it = job["items"][0]
    assert Path(it["shot"]).exists() and Path(it["map"]).exists() and job["items"][1].get("map") is None
    assert len(cuts) == 3 and all(i["ok"] and i["used"] for i in job["items"])
    assert "Footage: Techno Gamerz" in infopost.caption(job) or "Techno Gamerz" in infopost.caption(job)
    assert not list(infopost.folder(ctx, job["id"]).glob("*.mp4"))      # the small cuts are cleaned up


def test_info_bot_flow(ctx, tg, tmp_path, monkeypatch):
    _fake_web(monkeypatch)
    monkeypatch.setattr("clipfactory.v2.gemini.Gemini", InfoGem)
    b = bot.Bot(lambda: ctx, lambda *a: None, kick=lambda g: None)
    monkeypatch.setattr(b, "bg", lambda fn, *a: fn(ctx, *a))
    b.handle(ctx, "/info military base and tank")
    methods = [m for m, _ in tg]
    assert "sendMediaGroup" in methods and "sendVideo" in methods
    album = next(d for m, d in tg if m == "sendMediaGroup")
    assert len(json.loads(album["media"])) == 4
    copy = [d for m, d in tg if m == "sendMessage" and "entities" in d]
    assert copy and json.loads(copy[0]["entities"])[0]["type"] == "pre"
    assert "How to post" in _texts(tg) and "Skipped (only 1 site" in _texts(tg)
    jid = infopost.recent(ctx, 1)[0]["id"]
    rows = infopost.buttons(infopost.load(ctx, jid))
    assert all(len(d.encode()) <= 64 for row in rows for _, d in row)
    assert b.callback(ctx, f"ip:{jid}:edit", 3) == "Type the change"
    tg.clear()
    b.handle(ctx, "rhino pehle, title badlo")                            # answers the ✏️ question
    job = infopost.load(ctx, jid)
    assert job["title"] == "TANK KAHAN HAI" and [i["name"] for i in infopost.used_items(job)] == \
        ["Rhino Tank", "Fort Hollister"]
    assert "sendMediaGroup" in [m for m, _ in tg]
    assert b.callback(ctx, f"ip:{jid}:loose", 3).startswith("➕")
    assert len(infopost.used_items(infopost.load(ctx, jid))) == 3
    assert b.callback(ctx, f"ip:{jid}:done", 3) == "✅ Marked as posted"
    text, btns = bot.view_info(ctx)
    assert "Info posts" in text and all(len(d.encode()) <= 64 for row in btns for _, d in row)


def test_info_change_rules_without_gemini(ctx, monkeypatch):
    class Off(InfoGem):
        def available(self, s=None):
            return False
    monkeypatch.setattr("clipfactory.v2.gemini.Gemini", Off)
    job = infopost.new(ctx, "x")
    job["items"] = [{"name": n, "used": True, "ok": True} for n in ("A", "B", "C")]
    infopost.save(ctx, job)
    assert infopost.apply_change(ctx, job, "2 number hatao") == "✅ Done"
    assert [i["name"] for i in infopost.used_items(infopost.load(ctx, job["id"]))] == ["A", "C"]
    assert infopost.apply_change(ctx, infopost.load(ctx, job["id"]), "kuch bhi").startswith("🤔")


def test_info_link_words_route_to_info_not_reels(ctx, tg, monkeypatch):
    b = bot.Bot(lambda: ctx, lambda *a: None, kick=lambda g: None)
    got = []
    monkeypatch.setattr(b, "info_start", lambda c, topic, link=None, urls=(), raw="": got.append((topic, link)))
    monkeypatch.setattr(b, "add_link", lambda *a, **k: got.append("reels"))
    b.handle(ctx, "info post https://youtu.be/abcdefghijk")
    b.handle(ctx, "carousel post banao cheat codes")
    b.handle(ctx, "/info Lucia intro")
    assert got[0][1]["video_id"] == "abcdefghijk" and got[1][0] == "cheat codes" and got[2][0] == "Lucia intro"


def test_daily_info_post(ctx, tg, monkeypatch):
    from datetime import datetime
    _fake_web(monkeypatch)
    monkeypatch.setattr("clipfactory.v2.gemini.Gemini", InfoGem)
    assert autoinfo.run(ctx, datetime(2026, 11, 23, 19)) == 0           # turned off in tests (conftest)
    db.kv_set(ctx.db, "info_daily", "on")
    assert autoinfo.run(ctx, datetime(2026, 11, 23, 9)) == 0            # too early
    db.kv_set(ctx.db, "autoinfo_next", "1")                              # the military-base idea
    assert autoinfo.run(ctx, datetime(2026, 11, 23, 18)) == 1
    assert autoinfo.run(ctx, datetime(2026, 11, 23, 21)) == 0           # once a day
    album = next(d for m, d in tg if m == "sendMediaGroup")
    assert "Aaj ka info post" in json.loads(album["media"])[0]["caption"]
    assert "Fort Hollister" in infopost.seen_names(ctx)                  # tomorrow picks other things


# ------------------------------------------------------------------------------------------------ Gemini limit savers
from clipfactory.v2 import gemini as gmod, longform, scout  # noqa: E402


class BatchGem:
    def __init__(self):
        self.multi, self.single, self.last_error = [], [], ""

    def available(self, s=None):
        return True

    def videos_json(self, videos, labels, prompt, service, temperature=0.3, fps=None):
        self.multi.append((len(videos), labels))
        assert "Clip 1:" in prompt and f"You get {len(videos)} candidate reels" in prompt
        out = [{"clip": n, "keep": True, "in": 1.0, "out": 6.0, "peak": 3.0, "hook_score": 8, "flow": 8, "value": 8,
                "trend": 7, "hook": f"hook {n}", "music": "none"} for n in range(1, len(videos) + 1)]
        return {"clips": [o for o in out if o["clip"] != 3]}        # the model forgets clip 3

    def video_json(self, video, prompt, service, temperature=0.3, fps=None):
        self.single.append(video.name)
        return {"keep": True, "in": 0.5, "out": 5.0, "peak": 2.0, "hook_score": 7, "hook": "alone"}


def test_judging_four_clips_per_request(ctx, tmp_path):
    src = _video(tmp_path / "s.mp4", 12)
    row = {"title": "GTA 6 stream"}
    jobs = [{"row": row, "src": src, "dur": 12.0, "m": {"start": 2.0 + k, "end": 8.0 + k, "type": "funny"},
             "work": tmp_path, "idx": k} for k in range(5)]
    gem = BatchGem()
    res = scout.judge_many(ctx, gem, jobs)
    assert [n for n, _ in gem.multi] == [4] and gem.multi[0][1] == ["Clip 1:", "Clip 2:", "Clip 3:", "Clip 4:"]
    assert gem.single == ["judge_2.mp4", "judge_4.mp4"]              # the forgotten one + the 5th (batch of 1)
    assert res[0]["hook"] == "hook 1" and res[1]["hook"] == "hook 2" and res[2]["hook"] == "alone"
    assert all(r and r["judged"] for r in res) and not list(tmp_path.glob("judge_*.mp4"))


def test_windows_pack_close_parts_and_fast_mode(ctx):
    parts = [{"start": 1000, "end": 1200, "why": "a", "type": "fight", "priority": 7},
             {"start": 1320, "end": 1500, "why": "b", "type": "funny", "priority": 8},     # 2 min later
             {"start": 9000, "end": 9200, "why": "c", "type": "funny", "priority": 6}]
    assert len(longform.windows(parts, 18000, 1200, 24)) == 3                 # old behaviour: 3 requests
    packed = longform.windows(parts, 18000, 1200, 24, pack=180)
    assert len(packed) == 2 and packed[0]["start"] == 1000 and packed[0]["end"] == 1500
    ws = [{"start": k * 1200.0, "end": (k + 1) * 1200.0, "priority": 10 - k} for k in range(15)]   # 5 h of parts
    assert longform.fast_cut(ctx, ws, 18000, {"fast_share": 0.4, "fast_max_hours": 2}) == ws   # max reels (default)
    db.kv_set(ctx.db, "stream_mode", "fast")
    fast = longform.fast_cut(ctx, ws, 18000, {"fast_share": 0.4, "fast_max_hours": 2})
    assert sum(w["end"] - w["start"] for w in fast) <= 2 * 3600 and fast[0]["priority"] == 10


def test_gemini_meter_and_settings(ctx, tg):
    day = gmod._pt_day()
    db.kv_set(ctx.db, f"ytwatch:{day}", str(7.5 * 3600))
    caps = {s: c for s, (_, c) in gmod.usage(ctx)["services"].items()}   # your config.yaml may change the caps
    assert db.spend(ctx.db, "gemini_watch", caps["gemini_watch"], caps["gemini_watch"])
    db.spend(ctx.db, "gemini_judge", 12, None)
    db.kv_set(ctx.db, "gemini_exhausted:gemini-3.8-flash", day)
    m = gmod.meter(ctx)
    w = caps["gemini_watch"]
    assert "7.5 / 7.5 h" in m and f"watching parts {w}/{w}" in m and f"judging clips 12/{caps['gemini_judge']}" in m
    assert "cap reached for: watching parts" in m and "gemini-3.8-flash" in m and "still free" in m
    assert f"cap of {w} watch requests" in gmod.why_stopped(ctx)
    assert db._budget_day("gemini_watch") == day                          # caps reset with Google's (1:30 pm IST)
    assert " h " in gmod.reset_in() and "min" in gmod.reset_in()
    b = bot.Bot(lambda: ctx, lambda *a: None, kick=lambda g: None)
    b.handle(ctx, "/gemini")
    assert "Gemini today" in _texts(tg)
    assert "Gemini today" in bot.status_text(ctx)
    assert b.callback(ctx, "st:smode", 3).startswith("⚡ Fast")
    text, btns = bot.view_settings(ctx)
    assert any("Fast (hottest parts only)" in t for row in btns for t, _ in row)


# ------------------------------------------------------------------------------------------------ v4.1.1: never stuck
class _Resp:
    def __init__(self, text, finish="SAFETY"):
        self.text = text
        self.prompt_feedback = None
        self.candidates = [type("C", (), {"finish_reason": type("F", (), {"name": finish})()})()]


def _real_gem(ctx, monkeypatch, answers):
    monkeypatch.setenv("GEMINI_API_KEY", "test-key-not-real")
    monkeypatch.setattr(gmod, "_LAST_CALL", {})
    g = gmod.Gemini(ctx)
    g.free = False                                                        # no waiting between calls in tests
    calls = []

    class Models:
        def generate_content(self, model, contents, config):
            calls.append(model)
            a = answers[model]
            if isinstance(a, Exception):
                raise a
            return a
    monkeypatch.setattr(g, "_client", lambda: type("Cl", (), {"models": Models()})())
    return g, calls


def test_empty_answer_tries_next_model_and_youtube_limit_is_not_a_model_limit(ctx, monkeypatch):
    route = gmod.v2cfg(ctx)["models"]["gemini_watch"]
    answers = {m: _Resp("", "SAFETY") for m in route}
    answers[route[-1]] = _Resp('{"moments": []}')
    g, calls = _real_gem(ctx, monkeypatch, answers)
    assert g.text_json("x", service="gemini_watch") == {"moments": []} and calls == route
    assert not any(g.exhausted(m) for m in route)                        # a bad answer is not "used up"
    answers = {m: Exception("429 RESOURCE_EXHAUSTED: YouTube video quota exceeded for today") for m in route}
    g, calls = _real_gem(ctx, monkeypatch, answers)
    assert g.text_json("x", service="gemini_watch") is None and len(calls) == 1
    assert g.last_error == "youtube watching limit reached for today" and not g.exhausted(route[0])
    assert g.youtube_seconds_left(7.5) <= 0                               # next parts go the download way
    db.spend(ctx.db, "gemini_text", 10_000, None)
    g, _ = _real_gem(ctx, monkeypatch, answers)
    assert g.text_json("x") is None and gmod.is_quota(g.last_error)        # ClipFactory's own cap = a real pause


def test_bad_answers_never_freeze_a_long_video(ctx, monkeypatch):
    from test_longform import FakeGem, _fake_section
    from conftest import add_source
    sent = []
    monkeypatch.setattr("clipfactory.services.telegram.send", lambda m, *a, **k: sent.append(m))

    class Bad(FakeGem):
        bad = {0}

        def youtube_json(self, url, a, b, prompt, service="gemini_watch"):
            self.calls.append((a, b))
            if int(a // 1200) in self.bad or (a, b) == (0, 0):
                self.last_error = "gemini-3.5-flash-lite: empty or broken answer (finish: SAFETY)"
                return None
            return super().youtube_json(url, a, b, prompt, service)
    gem = Bad(ctx)
    monkeypatch.setattr(longform, "Gemini", lambda c: gem)
    monkeypatch.setattr(longform, "_section", lambda *a, **k: (_ for _ in ()).throw(AssertionError("no download")))
    monkeypatch.setattr(longform, "judge_many", lambda c, g, jobs: [{**j["m"], "final_score": 8.4, "judged": True,
                                                                     "caption": "x", "tags": ["gta6"]} for j in jobs])
    sid = add_source(ctx, vid="StuckVideo1", status="approved")
    info = {"duration": 3 * 3600, "title": "GTA 6 stream", "channel": "Techno Gamerz"}  # full watch: 9 parts
    row = ctx.db.execute("SELECT * FROM sources WHERE id=?", (sid,)).fetchone()
    longform.process(ctx, row, info)
    st = json.loads((ctx.data / "sources" / "StuckVideo1" / "longform.json").read_text())
    assert 0 not in st["done"] and len(st["done"]) >= 3                  # part 0 failed, the rest moved on
    assert st["fails"]["0"] == 1 and "empty or broken" in st["last_error"]
    assert not any("paused at" in m for m in sent)                       # it is NOT called "limit used up"
    assert "Last try" in bot.status_text(ctx)
    for _ in range(3):
        row = ctx.db.execute("SELECT * FROM sources WHERE id=?", (sid,)).fetchone()
        longform.process(ctx, row, info)
    st = json.loads((ctx.data / "sources" / "StuckVideo1" / "longform.json").read_text())
    assert st["skipped"] == 1 and len(st["done"]) == len(st["windows"])  # part 0 skipped after 2 tries
    assert ctx.db.execute("SELECT status FROM sources WHERE id=?", (sid,)).fetchone()[0] == "mined"


def test_reels_now_button(ctx, tg, monkeypatch):
    from test_longform import FakeGem, _fake_section
    from conftest import add_source
    gem = FakeGem(ctx)
    gem.quota_after = 2
    monkeypatch.setattr(longform, "Gemini", lambda c: gem)
    monkeypatch.setattr(longform, "_section", _fake_section)
    monkeypatch.setattr(longform, "judge_many", lambda c, g, jobs: [None for _ in jobs])     # judge busy: map score
    sid = add_source(ctx, vid="NowVideo001", status="scanning")
    row = ctx.db.execute("SELECT * FROM sources WHERE id=?", (sid,)).fetchone()
    stp = ctx.data / "sources" / "NowVideo001" / "longform.json"
    stp.parent.mkdir(parents=True, exist_ok=True)
    ms = [{"start": 600.0 * k + 60, "end": 600.0 * k + 95, "peak": 600.0 * k + 80, "type": "fight", "map_score": 8.5,
           "hook": "h"} for k in range(6)]
    stp.write_text(json.dumps({"windows": [{"start": 0, "end": 600}] * 16, "done": [0], "moments": ms}))
    lock = longform._lock(ctx, "NowVideo001")
    lock.acquire()
    n, msg = longform.reels_now(ctx, sid)
    assert n == 0 and "working on that video right now" in msg              # daemon busy: no double work
    lock.release()
    text, btns = bot.view_status(ctx)
    assert any(d == f"lfnow:{sid}" for row_ in btns for _, d in row_)
    n, msg = longform.reels_now(ctx, sid)
    assert n == 6 and "6 reel(s)" in msg                                   # all of them, not just a fair share
    st = json.loads(stp.read_text())
    assert st["n_clips"] == 6 and longform.reels_now(ctx, sid)[0] == 0      # never twice
