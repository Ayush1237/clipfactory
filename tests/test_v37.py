"""v3.7: Instagram songs, your BGM library, memes, polls, 5-6 minute YouTube videos, YouTube login from the phone."""
import json
import shutil
from pathlib import Path

import pytest

from clipfactory import bot, db, edits, longvideo, memes, music, ytconnect
from clipfactory.services import ffmpeg, telegram
from clipfactory.services.instagram import IG, IGError

from conftest import add_render, add_source

_N = [0]


@pytest.fixture
def tg(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "1:x")
    monkeypatch.setenv("TELEGRAM_OWNER_CHAT_ID", "42")
    sent = []

    def fake_post(url, data=None, files=None, timeout=None):
        class R:
            def json(self_inner):
                return {"ok": True, "result": {"message_id": 7}}
        sent.append((url.rsplit("/", 1)[-1], data or {}))
        return R()
    monkeypatch.setattr(telegram.requests, "post", fake_post)
    return sent


def _texts(sent):
    return " | ".join(str(d.get("text") or d.get("caption") or "") for _, d in sent)


def _video(out: Path, secs: float = 8, audio: bool = True) -> Path:
    args = ["-f", "lavfi", "-i", f"testsrc2=size=1280x720:rate=30:duration={secs}"]
    if audio:
        args += ["-f", "lavfi", "-i", f"sine=frequency=330:duration={secs}", "-c:a", "aac", "-shortest"]
    ffmpeg.run(args + ["-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", out])
    return out


def _tone(out: Path, secs: float = 2.5, f: int = 220) -> Path:
    out.parent.mkdir(parents=True, exist_ok=True)
    ffmpeg.run(["-f", "lavfi", "-i", f"sine=frequency={f}:duration={secs}", "-ac", "1", out])
    return out


def _reel(ctx, status="awaiting_approval", account="ig_main", variant=None):
    _N[0] += 1
    sid = add_source(ctx, vid=f"m{_N[0]}", channel="Techno Gamerz")
    rid = add_render(ctx, sid, account, status=status)
    ctx.db.execute("UPDATE renders SET caption='Kaun jeetega?', variant=? WHERE id=?",
                   (json.dumps(variant or {"hook_text": "Old", "type": "fight"}), rid))
    ctx.db.commit()
    return rid


def _variant(ctx, rid):
    return json.loads(ctx.db.execute("SELECT variant FROM renders WHERE id=?", (rid,)).fetchone()[0] or "{}")


# ------------------------------------------------------------------------------------------------ Instagram extras
def test_reel_with_song_and_poll_and_safe_fallback(ctx, tmp_path, monkeypatch):
    ig = IG(ctx, {"id": "ig_main", "platform": "instagram", "token": "t", "ig_user_id": "1"})
    seen = []

    def fake_req(method, path, **p):
        seen.append(dict(p))
        if "poll_attachment" in p:
            raise IGError("(#100) Invalid parameter poll_attachment")
        return {"id": "c1", "uri": "https://rupload/x"}
    monkeypatch.setattr(ig, "_req", fake_req)

    class R:
        status_code = 200

        def json(self):
            return {"success": True}
    monkeypatch.setattr("clipfactory.services.instagram.requests.post", lambda *a, **k: R())
    f = tmp_path / "r.mp4"
    f.write_bytes(b"x" * 100)
    cid = ig.create_reel_resumable(f, "Kaun jeetega?", audio={"audio_id": "55", "audio_volume": 30, "video_volume": 90},
                                   poll=["Jason", "Lucia"])
    assert cid == "c1" and ig.dropped == ["poll_attachment"]
    assert json.loads(seen[0]["audio_configuration"]) == {"audio_id": "55", "audio_volume": 30, "video_volume": 90}
    assert json.loads(seen[0]["poll_attachment"]) == {"option_a": "Jason", "option_b": "Lucia"}
    assert "poll_attachment" not in seen[1] and "audio_configuration" in seen[1]


def test_ig_extras_respect_settings(ctx):
    from clipfactory.stages.publish import ig_extras
    v = {"ig_audio": {"audio_id": "9"}, "poll": ["A", "B"]}
    assert ig_extras(ctx, v) == {"audio": {"audio_id": "9"}, "poll": ["A", "B"]}
    assert ig_extras(ctx, {}) == {"comment_prompt": True}
    db.kv_set(ctx.db, "poll_mode", "off")
    db.kv_set(ctx.db, "ig_audio_off", "1")
    assert ig_extras(ctx, v) == {}


# ------------------------------------------------------------------------------------------------ music + memes
def test_bgm_library_by_mood(ctx, tmp_path):
    src = _tone(tmp_path / "a.mp3", 1)
    p = music.save_upload(ctx, src, "hype", "Big Drop!!.mp3")
    assert p.name == "Big Drop.mp3" and music.counts(ctx)["hype"] == 1
    assert music.pick_bgm(ctx, "hype", 1) == p and music.pick_bgm(ctx, "sad", 1) == p   # empty mood -> any
    assert music.mood_for("fight") == "hype" and music.mood_for("story", {"mood": "sad"}) == "sad"


def test_instagram_song_pick(ctx, monkeypatch):
    calls = []

    def fake_search(self, query=None, audio_type="music"):
        calls.append(query)
        return [{"audio_id": "77", "title": "Song", "artist": "Artist", "ms": 30000}]
    monkeypatch.setattr(IG, "search_audio", fake_search)
    acc = {"id": "ig_main", "platform": "instagram", "token": "t", "ig_user_id": "1"}
    s = music.pick_ig_song(ctx, acc, "funny", {}, 3)
    assert s["audio_id"] == "77" and (s["audio_volume"], s["video_volume"]) == (25, 100)
    music.pick_ig_song(ctx, acc, "funny", {}, 3)
    assert len(calls) == 1                                            # cached for the day
    assert music.pick_ig_song(ctx, {"id": "yt", "platform": "youtube"}, "funny", {}, 3) is None
    db.kv_set(ctx.db, "music_mode", "bgm")
    assert music.pick_ig_song(ctx, acc, "funny", {}, 3) is None


def test_meme_plan(ctx):
    assert memes.plan(ctx, "funny", {"meme": "bruh"}, {}, 20, 8.0, 1) == {"t": 8.0, "text": "BRUH"}
    assert memes.plan(ctx, "story", {}, {}, 20, 8.0, 1) is None
    assert memes.plan(ctx, "story", {}, {"meme": "on", "meme_text": "Plan fail"}, 20, None, 1)["text"] == "PLAN FAIL"
    assert memes.plan(ctx, "funny", {}, {"meme": "off"}, 20, 8.0, 1) is None
    db.kv_set(ctx.db, "memes", "off")
    assert memes.plan(ctx, "funny", {}, {}, 20, 8.0, 1) is None


def test_render_with_meme_bgm_and_song(ctx, tmp_path, monkeypatch):
    from clipfactory.v2 import render as v2render
    src_dir = tmp_path / "src"
    src_dir.mkdir()
    _video(src_dir / "source.mp4", 12)
    music.save_upload(ctx, _tone(tmp_path / "b.mp3", 20, 150), "funny", "beat.mp3")
    sid = add_source(ctx, vid="rr1")
    ctx.db.execute("UPDATE sources SET local_dir=? WHERE id=?", (str(src_dir), sid))
    cid = ctx.db.execute("INSERT INTO clips(source_id,start_s,end_s,hook_text,features) VALUES(?,?,?,?,?)",
                         (sid, 1.0, 10.0, "Hook", json.dumps({"v2": True, "type": "funny", "meme": "bruh",
                                                              "poll": ["Haan", "Nahi"]}))).lastrowid
    ctx.db.commit()
    clip = ctx.db.execute("SELECT * FROM clips WHERE id=?", (cid,)).fetchone()
    source = ctx.db.execute("SELECT * FROM sources WHERE id=?", (sid,)).fetchone()
    monkeypatch.setattr(music, "pick_ig_song", lambda *a, **k: None)
    yt = v2render.render_one(ctx, None, clip, source, {"id": "yt_main", "platform": "youtube"}, {},
                             prior={"edits": {"music": "on", "captions_off": True}})["variant"]
    assert yt["meme"] == "BRUH" and yt["music"] == "beat.mp3" and yt["poll"] == ["Haan", "Nahi"]
    monkeypatch.setattr(music, "pick_ig_song", lambda *a, **k: {"audio_id": "5", "audio_volume": 25, "video_volume": 100})
    ig = v2render.render_one(ctx, None, clip, source, {"id": "ig_main", "platform": "instagram"}, {},
                             prior={"edits": {"music": "on", "meme": "off", "captions_off": True}})["variant"]
    assert ig["ig_audio"]["audio_id"] == "5" and ig["music"] is None and ig["meme"] is None   # no double music


def test_edit_ops_song_poll_meme(ctx):
    rid = _reel(ctx, variant={"hook_text": "x", "type": "fight", "music": "beat.mp3"})
    msg = edits.apply(ctx, rid, [{"op": "ig_audio", "audio": {"audio_id": "1", "title": "T"}}])
    v = _variant(ctx, rid)
    assert "Re-editing" in msg and v["edits"]["music"] == "off" and v["edits"]["ig_audio"]["audio_id"] == "1"
    rid2 = _reel(ctx)
    edits.apply(ctx, rid2, [{"op": "poll", "options": "Jason / Lucia / Dono"}])
    assert _variant(ctx, rid2)["poll"] == ["Jason", "Lucia", "Dono"]
    edits.apply(ctx, rid2, [{"op": "ig_audio", "audio": {"audio_id": "2", "title": "S"}}])
    assert _variant(ctx, rid2)["ig_audio"]["audio_id"] == "2"            # no baked music: no re-edit needed
    assert {"op": "song", "query": "bollywood"} in edits.parse(ctx, rid2, "bollywood gaana lagao")["ops"]
    assert {"op": "meme", "value": "on"} in edits.parse(ctx, rid2, "yaha meme daalo")["ops"]


class NoClose:
    def __init__(self, d):
        self._db = d

    def close(self):
        pass

    def __getattr__(self, k):
        return getattr(self._db, k)


def test_bot_music_upload_and_song_picker(ctx, tg, monkeypatch, tmp_path):
    ctx.db = NoClose(ctx.db)
    b = bot.Bot(lambda: ctx, lambda *a: None, kick=lambda g: None)
    monkeypatch.setattr(b, "bg", lambda fn, *a: fn(ctx, *a))

    def fake_dl(fid, out):
        return _tone(out, 1)
    monkeypatch.setattr(telegram, "download", fake_dl)
    b.dispatch({"update_id": 1, "message": {"chat": {"id": 42}, "audio": {"file_id": "a1", "file_name": "hype.mp3"}}},
               "42")
    assert "Which mood" in _texts(tg)
    assert b.callback(ctx, "mz:hype", 3) == "Added" and music.counts(ctx)["hype"] == 1
    rid = _reel(ctx)
    ctx.cfg["accounts"] = [{"id": "ig_main", "platform": "instagram"}]
    monkeypatch.setattr(music, "ig_songs", lambda c, a, q: [{"audio_id": "8", "title": "Kesariya", "artist": "Arijit",
                                                              "ms": 40000}])
    b.callback(ctx, f"sg:{rid}", 3)
    b.callback(ctx, f"sq:{rid}:arijit", 3)
    assert "Kesariya" in _texts(tg)
    b.callback(ctx, f"sp:{rid}:0", 3)
    assert _variant(ctx, rid)["ig_audio"]["audio_id"] == "8"
    text, buttons = bot.view_music(ctx)
    assert "Instagram songs" in text and all(len(d.encode()) <= 64 for row in buttons for _, d in row)
    _, eb = bot.view_edit(ctx, rid)
    assert any(d == f"sg:{rid}" for row in eb for _, d in row)


# ------------------------------------------------------------------------------------------------ long videos
class FakeGem:
    def __init__(self, c):
        pass

    def available(self, s=None):
        return True

    def text_json(self, prompt, service=None, temperature=0):
        assert "Topic:" in prompt and "[0]" in prompt
        return {"ok": True, "items": [{"i": 2, "title": "Garage car", "say": "Ye gaadi chhupi hui hai garage mein"},
                                      {"i": 1, "title": "Beach car", "say": "Beach ke paas ek aur"},
                                      {"i": 0, "title": "Roof car", "say": "Aur number one roof pe @spam bit.ly/x"}],
                "intro": "Aaj dekhenge GTA 6 ki teen chhupi gaadiyan", "outro": "Subscribe karo",
                "title": "GTA 6: 3 hidden cars", "description": "Hidden cars", "tags": ["gta6", "cars"],
                "thumbs": ["HIDDEN CARS", "SECRET", "FREE CAR"]}


def _footage(ctx, n=3):
    sid = add_source(ctx, vid="lv1", channel="Techno Gamerz")
    for i in range(n):
        ctx.db.execute("INSERT INTO clips(source_id,start_s,end_s,hook_text,features) VALUES(?,?,?,?,?)",
                       (sid, 10 * i, 10 * i + 8, f"car {i}", json.dumps({"type": "funny", "context": f"car {i}"})))
    ctx.db.commit()


def test_long_video_plan_voice_assemble_publish(ctx, tmp_path, monkeypatch):
    monkeypatch.setattr("clipfactory.v2.gemini.Gemini", FakeGem)
    _footage(ctx)
    job = longvideo.new(ctx, "top 3 hidden cars")
    assert longvideo.plan(ctx, job) is None
    job = longvideo.load(ctx, job["id"])
    assert [s["key"] for s in job["sections"]] == ["intro", "#3", "#2", "#1", "outro"]
    assert "@spam" not in job["sections"][3]["text"] and "bit.ly" not in job["sections"][3]["text"]
    for k in range(len(job["sections"])):                                 # owner records every part
        done = longvideo.add_voice(ctx, job, _tone(tmp_path / f"v{k}.ogg", 2.0 + k * 0.3))
    assert done
    gen = tmp_path / "gen.mp4"
    _video(gen, 9)
    fetched = []

    def fetch(url, a, b, out):
        fetched.append((url, a, b))
        shutil.copy(gen, out)
        return out
    out = longvideo.assemble(ctx, longvideo.load(ctx, job["id"]), fetch=fetch)
    job = longvideo.load(ctx, job["id"])
    info = ffmpeg.probe(out)
    v = ffmpeg.video_stream(info)
    assert len(fetched) == 3 and (v["width"], v["height"]) == (1920, 1080) and ffmpeg.has_audio(info)
    assert job["duration"] > 25 and job["status"] == "ready" and len(job["thumb_files"]) == 3
    assert job["chapters"][0].startswith("0:00 Intro") and "Techno Gamerz" in job["full_description"]
    assert longvideo.preview(ctx, job).stat().st_size < 48 * 1024 * 1024
    calls = []

    class FakeYT:
        def __init__(self, c, a):
            pass

        def upload(self, path, title, desc, tags, privacy="public"):
            calls.append(("upload", privacy, title))
            return "vid123"

        def set_thumbnail(self, vid, img):
            calls.append(("thumb", Path(img).name))

        def set_privacy(self, vid, p):
            calls.append(("privacy", p))
    monkeypatch.setattr("clipfactory.services.youtube.YTChannel", FakeYT)
    monkeypatch.setattr(longvideo, "yt_account", lambda c: {"id": "yt_main", "platform": "youtube"})
    ctx.cfg["accounts"] = [{"id": "yt_main", "platform": "youtube"}]
    assert longvideo.upload(ctx, job) == "vid123"
    job = longvideo.load(ctx, job["id"])
    job["thumb_pick"] = 1
    assert "youtu.be/vid123" in longvideo.publish(ctx, job)
    assert calls == [("upload", "unlisted", "GTA 6: 3 hidden cars"), ("thumb", "thumb_2.jpg"), ("privacy", "public")]


def test_long_video_bot_flow(ctx, tg, monkeypatch, tmp_path):
    monkeypatch.setattr("clipfactory.v2.gemini.Gemini", FakeGem)
    _footage(ctx)
    b = bot.Bot(lambda: ctx, lambda *a: None, kick=lambda g: None)
    monkeypatch.setattr(b, "bg", lambda fn, *a: fn(ctx, *a))
    built = []
    monkeypatch.setattr(b, "_long_build", lambda c, jid: built.append(jid))
    monkeypatch.setattr(telegram, "download", lambda fid, out: _tone(out, 1))
    b.handle(ctx, "/long top 3 hidden cars")
    assert "How should I voice it" in _texts(tg)
    jid = longvideo.recent(ctx, 1)[0]["id"]
    assert b.callback(ctx, f"lv:{jid}:me", 3) == "🎙 Record part 1"
    assert "Part 1/5" in _texts(tg)
    for _ in range(4):
        b.on_voice(ctx, "v")
    assert not built and "Part 5/5" in _texts(tg)
    from clipfactory import voicelines
    assert not voicelines.listed(ctx)                                       # narration isn't a voice line
    monkeypatch.setattr(longvideo, "ai_voice", lambda c, j, only=None: longvideo.add_voice(c, j, _tone(tmp_path / "x.ogg", 1)))
    b.callback(ctx, f"la:{jid}", 3)
    assert built == [jid]
    text, buttons = bot.view_long(ctx)
    assert "Recent" in text and all(len(d.encode()) <= 64 for row in buttons for _, d in row)


# ------------------------------------------------------------------------------------------------ YouTube login from the phone
def test_youtube_device_login(ctx, monkeypatch):
    assert ytconnect.save_client(ctx, b'{"installed":{"client_id":"cid","client_secret":"sec"}}') is None
    assert ytconnect.save_client(ctx, b"not json")
    answers = iter([{"error": "authorization_pending"},
                    {"access_token": "at", "refresh_token": "rt", "scope": " ".join(ytconnect.SCOPES)}])

    class R:
        def __init__(self, d):
            self.d, self.text = d, ""

        def json(self):
            return self.d
    posted = []

    def fake_post(url, data=None, timeout=None):
        posted.append((url, data))
        if url == ytconnect.DEVICE_URL:
            assert data["scope"] == "https://www.googleapis.com/auth/youtube"
            return R({"device_code": "dc", "user_code": "ABCD-EFGH", "verification_url": "https://www.google.com/device",
                      "interval": 1, "expires_in": 60})
        return R(next(answers))
    monkeypatch.setattr(ytconnect.requests, "post", fake_post)
    st = ytconnect.start(ctx)
    assert st["user_code"] == "ABCD-EFGH"
    monkeypatch.setattr("clipfactory.services.youtube.YTChannel.__init__", lambda self, c, a: (_ for _ in ()).throw(
        RuntimeError("offline")))
    msg = ytconnect.poll(ctx, st, {"id": "yt_main"}, sleep=lambda s: None)
    assert "YouTube login saved" in msg
    from clipfactory.services.youtube import oauth_creds, secrets_dir
    saved = json.loads((secrets_dir(ctx.cfg) / "yt_yt_main.json").read_text())
    assert saved["refresh_token"] == "rt" and "yt-analytics.readonly" not in " ".join(saved["scopes"])
    monkeypatch.setattr("google.oauth2.credentials.Credentials.refresh", lambda self, req: None)
    creds = oauth_creds(ctx, "yt_main")                                       # loads with the granted scopes
    assert "yt-analytics.readonly" not in " ".join(creds.scopes)


def test_client_json_with_a_number_name_and_dead_posts(ctx, tg, monkeypatch):
    ctx.db = NoClose(ctx.db)
    b = bot.Bot(lambda: ctx, lambda *a: None, kick=lambda g: None)

    def fake_dl(fid, out):
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(b'{"installed":{"client_id":"cid","client_secret":"sec"}}')
        return out
    monkeypatch.setattr(telegram, "download", fake_dl)
    b.dispatch({"update_id": 1, "message": {"chat": {"id": 42}, "document": {
        "file_id": "f", "file_name": "52509", "mime_type": "application/octet-stream", "file_size": 370}}}, "42")
    assert ytconnect.client_path(ctx).exists() and "Google client saved" in _texts(tg)
    from clipfactory.stages import selfheal
    rid = _reel(ctx, status="failed")
    ctx.db.execute("INSERT INTO posts(render_id,account_id,platform,scheduled_at,status) VALUES(?,?,?,?,?)",
                   (rid, "ig_main", "instagram", "2026-11-21T10:00:00Z", "failed"))
    ctx.db.commit()
    assert "1 old failed post(s) cleared" in bot.retry_all(ctx)
    assert ctx.db.execute("SELECT COUNT(*) FROM posts WHERE status='failed'").fetchone()[0] == 0
    assert selfheal.clear_dead_posts(ctx) == 0


# ------------------------------------------------------------------------------------------------ v3.8 channel setup
def test_channel_kit_assets(ctx):
    from PIL import Image
    from clipfactory import channelkit
    kit = channelkit.ideas(ctx, "")                                  # no Gemini: solid fallback
    assert len(kit["names"]) == 5 and "Business: " in kit["about"] and len(kit["about"]) <= 1000
    kit = channelkit.make_assets(ctx, {**kit, "name": "Vice City Vibes"})
    assert [Image.open(p).size for p in kit["avatars"]] == [(800, 800)] * 3
    assert [Image.open(p).size for p in kit["banners"]] == [(2560, 1440)] * 2
    assert channelkit.initials("Vice City Vibes") == "VC"


def test_channel_setup_flow(ctx, tg, monkeypatch):
    from clipfactory import channelkit
    ctx.db = NoClose(ctx.db)
    b = bot.Bot(lambda: ctx, lambda *a: None, kick=lambda g: None)
    monkeypatch.setattr(b, "bg", lambda fn, *a: fn(ctx, *a))
    b.handle(ctx, "/channel")
    assert "Pick a channel name" in _texts(tg)
    b.callback(ctx, "cn:1", 3)
    kit = channelkit.load(ctx)
    assert kit["name"] == channelkit.FALLBACK["names"][1] and len(kit["avatars"]) == 3
    b.callback(ctx, "ca:2", 3)
    b.callback(ctx, "cb:1", 3)
    monkeypatch.setattr(channelkit, "yt_account", lambda c: {"id": "yt_main", "platform": "youtube"})
    state = {"channel": None}
    monkeypatch.setattr(channelkit, "channel_info", lambda c, a: state["channel"])
    b.callback(ctx, "cc:go", 3)
    assert "m.youtube.com/create_channel" in _texts(tg) and "Channel created" in json.dumps(tg[-1][1])
    calls = []

    class FakeYT:
        def __init__(self, c, a):
            pass

        def update_channel_basics(self, d, k, country=None, language=None):
            calls.append(("about", country, language, "Business:" in d))

        def set_banner(self, p):
            calls.append(("banner", Path(p).name))

        def set_watermark(self, p):
            calls.append(("watermark", Path(p).name))

        def ensure_playlist(self, t):
            if t == "Best Moments":
                raise RuntimeError("quota")
            calls.append(("playlist", t))
    monkeypatch.setattr("clipfactory.services.youtube.YTChannel", FakeYT)
    state["channel"] = {"snippet": {"title": "Leonida Hub"}}
    b.callback(ctx, "cc:go", 3)
    assert ("about", "IN", "hi", True) in calls and ("banner", "banner_2.jpg") in calls
    assert ("watermark", "watermark.png") in calls and "⚠️ Playlist: Best Moments" in _texts(tg)
    assert "Instagram → Edit profile" in _texts(tg)


# ------------------------------------------------------------------------------------------------ v3.9 automatic long video
def _stream_with_pieces(ctx, tmp_path, n=6, status="rendered"):
    pid = ctx.db.execute("INSERT INTO sources(video_id,url,title,channel_name,profile,status,rights_basis,duration_s) "
                         "VALUES('izXcd-bU72k','https://youtu.be/izXcd-bU72k','EXPLORING VICE CITY','IShowSpeed',"
                         "'gta6','mined','permission',18000)").lastrowid
    for k in range(n):
        d = tmp_path / f"piece{k}"
        d.mkdir()
        sid = ctx.db.execute("INSERT INTO sources(video_id,url,title,channel_name,profile,status,rights_basis,"
                             "rights_note,local_dir,duration_s) VALUES(?,?,?,?,?,?,?,?,?,?)",
                             (f"izXcd-bU72k_{k}", "https://youtu.be/izXcd-bU72k", "EXPLORING VICE CITY", "IShowSpeed",
                              "gta6", "mined", "permission", f"longform part of izXcd-bU72k @ {1000 * (k + 1)}s",
                              str(d), 40)).lastrowid
        ctx.db.execute("INSERT INTO clips(source_id,start_s,end_s,hook_text,status,features) VALUES(?,?,?,?,?,?)",
                       (sid, 3, 25, f"moment {k}", status, json.dumps({"type": "funny"})))
    ctx.db.execute("INSERT INTO sources(video_id,url,title,profile,status,rights_basis) VALUES('zzzzzzzzzzz_1',"
                   "'https://youtu.be/zzzzzzzzzzz','other','gta6','mined','own')")
    ctx.db.commit()
    return pid


def test_stream_pieces_use_real_youtube_times(ctx, tmp_path):
    _stream_with_pieces(ctx, tmp_path, n=3)
    c = longvideo.candidates(ctx, video_id="izXcd-bU72k")
    assert len(c) == 3 and sorted((x["a"], x["b"]) for x in c) == [(1003, 1025), (2003, 2025), (3003, 3025)]
    assert all(x["off"] in (1000, 2000, 3000) for x in c)


def test_automatic_long_video_after_a_stream(ctx, tmp_path, tg, monkeypatch):
    from clipfactory.stages import autolong
    from clipfactory import settings as st_
    pid = _stream_with_pieces(ctx, tmp_path, n=6, status="proposed")
    monkeypatch.setattr(longvideo, "yt_account", lambda c: {"id": "yt_main", "platform": "youtube"})
    assert autolong.due(ctx) == []                                   # reels still being edited: wait
    ctx.db.execute("UPDATE clips SET status='rendered'")
    ctx.db.commit()
    assert [r["id"] for r in autolong.due(ctx)] == [pid]

    class G(FakeGem):
        def text_json(self, prompt, service=None, temperature=0):
            assert "moment 0" in prompt and "from: other" not in prompt  # only this stream's moments
            return FakeGem.text_json(self, prompt)
    monkeypatch.setattr("clipfactory.v2.gemini.Gemini", G)
    steps = []
    monkeypatch.setattr(longvideo, "ai_voice", lambda c, j, only=None: steps.append("voice") or True)
    monkeypatch.setattr(longvideo, "assemble", lambda c, j, fetch=None: steps.append("build"))

    def fake_review(c, j):
        steps.append("review")
        j.update(status="review", yt_id="v9", yt_account="yt_main", review_at="2026-01-01T00:00:00Z")
        longvideo.save(c, j)
    monkeypatch.setattr(longvideo, "review", fake_review)
    assert autolong.run(ctx) == 1 and steps == ["voice", "build", "review"]
    assert autolong.run(ctx) == 0                                    # once per stream (and per day)
    job = longvideo.recent(ctx, 1)[0]
    assert job["auto"] and job["topic"].startswith("EXPLORING VICE CITY")
    published = []
    monkeypatch.setattr(longvideo, "publish", lambda c, j: published.append(j["id"]) or "🚀 Published")
    assert autolong.publish_due(ctx) == 0                             # auto-approve off: waits for the tap
    db.kv_set(ctx.db, "auto_approve_hours", "6")
    assert autolong.publish_due(ctx) == 1 and published == [job["id"]]
    db.kv_set(ctx.db, "auto_long", "off")
    assert not st_.auto_long_on(ctx)


def test_long_video_reuses_pieces_on_the_laptop(ctx, tmp_path, monkeypatch):
    monkeypatch.setattr("clipfactory.v2.gemini.Gemini", FakeGem)
    _stream_with_pieces(ctx, tmp_path, n=3)
    for k in range(3):
        _video(tmp_path / f"piece{k}" / "source.mp4", 30)
    job = longvideo.new(ctx, "best moments")
    assert longvideo.plan(ctx, job, video_id="izXcd-bU72k") is None
    job = longvideo.load(ctx, job["id"])
    assert all(it["local"] for it in job["items"])
    for k in range(len(job["sections"])):
        longvideo.add_voice(ctx, job, _tone(tmp_path / f"n{k}.ogg", 1.5))

    def no_download(*a):
        raise AssertionError("should use the piece already on the laptop")
    out = longvideo.assemble(ctx, longvideo.load(ctx, job["id"]), fetch=no_download)
    assert out.exists() and longvideo.load(ctx, job["id"])["status"] == "ready"
