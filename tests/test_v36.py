"""v3.6: edit any reel from Telegram (buttons, typed or spoken words, cover picker, own cover photo) + Task Scheduler."""
import importlib.util
import json
import shutil
from pathlib import Path

import pytest

from clipfactory import actions, bot, db, edits, metadata
from clipfactory.services import ffmpeg, telegram

from conftest import add_render, add_source

FIX = Path(__file__).parent / "fixtures" / "sample_16x9.mp4"


@pytest.fixture
def sample(tmp_path):
    """The repo's sample video, or a generated one (the update package doesn't ship sample videos)."""
    if FIX.exists():
        return FIX
    out = tmp_path / "sample.mp4"
    ffmpeg.run(["-f", "lavfi", "-i", "testsrc2=size=1280x720:rate=30:duration=12", "-f", "lavfi", "-i",
                "sine=frequency=440:duration=12", "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-shortest", out])
    return out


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


_N = [0]


def _reel(ctx, status="awaiting_approval", account="ig_main"):
    _N[0] += 1
    sid = add_source(ctx, vid=f"vid{_N[0]}", channel="Techno Gamerz")
    rid = add_render(ctx, sid, account, status=status)
    ctx.db.execute("UPDATE renders SET caption='old caption', variant=? WHERE id=?",
                   (json.dumps({"hook_text": "Old hook", "music": "beat.mp3"}), rid))
    ctx.db.commit()
    return rid


def _status(ctx, rid):
    return ctx.db.execute("SELECT status FROM renders WHERE id=?", (rid,)).fetchone()[0]


def _variant(ctx, rid):
    return json.loads(ctx.db.execute("SELECT variant FROM renders WHERE id=?", (rid,)).fetchone()[0] or "{}")


def test_words_understood_without_gemini(ctx):
    rid = _reel(ctx)
    cases = {"music hatao": {"op": "music", "value": "off"},
             "2 sec pehle se shuru karo": {"op": "trim", "start": -2.0, "end": 0},
             "end ke 3 second kaat do": {"op": "trim", "start": 0, "end": -3.0},
             "captions bade karo": {"op": "captions", "value": "bigger"},
             "thumbnail badlo": {"op": "cover_pick"},
             "cover ke liye meri photo lagao": {"op": "cover_photo"},
             'heading "Lucia ne kya kiya"': {"op": "hook", "text": "Lucia ne kya kiya"}}
    for text, want in cases.items():
        ops = edits.parse(ctx, rid, text)["ops"]
        assert want in ops, (text, ops)


def test_gemini_ops_are_cleaned(ctx, monkeypatch):
    rid = _reel(ctx)

    class G:
        def __init__(self, c):
            pass

        def available(self, s=None):
            return True

        def text_json(self, prompt, service=None, temperature=0):
            assert "Owner says" in prompt
            return {"ops": [{"op": "hook", "text": "Follow @scam bhai visit bit.ly/x"}], "reply": "Heading badal raha hoon"}
    monkeypatch.setattr("clipfactory.v2.gemini.Gemini", G)
    res = edits.parse(ctx, rid, "hook funny karo")
    assert res["ai"] and "@" not in res["ops"][0]["text"] and "bit.ly" not in res["ops"][0]["text"]


def test_text_edits_apply_in_place(ctx):
    rid = _reel(ctx)
    msg = edits.apply(ctx, rid, [{"op": "caption", "text": "Ye scene dekho bhai"},
                                 {"op": "hashtags", "text": "gta6, #GTA6India technogamerz"}])
    r = ctx.db.execute("SELECT * FROM renders WHERE id=?", (rid,)).fetchone()
    assert "Updated" in msg and r["status"] == "awaiting_approval"           # no re-edit for text
    assert r["caption"].startswith("Ye scene dekho bhai") and "Credit: Techno Gamerz" in r["caption"]
    assert r["caption"].endswith("#gta6 #GTA6India #technogamerz")


def test_video_edits_reedit_and_stack(ctx):
    rid = _reel(ctx)
    msg = edits.apply(ctx, rid, [{"op": "trim", "start": -2, "end": 0}, {"op": "music", "value": "toggle"}])
    v = _variant(ctx, rid)
    assert "Re-editing" in msg and _status(ctx, rid) == "pending"
    assert v["edits"] == {"trim_start": -2.0, "trim_end": 0.0, "music": "off"}
    ctx.db.execute("UPDATE renders SET status='awaiting_approval' WHERE id=?", (rid,))
    ctx.db.commit()
    edits.apply(ctx, rid, [{"op": "trim", "start": -1, "end": 0}, {"op": "hook", "text": "Naya hook"}])
    v = _variant(ctx, rid)
    assert v["edits"]["trim_start"] == -3.0 and v["edits"]["music"] == "off" and v["hook_override"] == "Naya hook"


def test_unsupported_goes_to_wishlist_and_posted_instagram_is_locked(ctx):
    rid = _reel(ctx)
    msg = edits.apply(ctx, rid, [{"op": "unsupported", "what": "blur the number plate"}])
    assert "can't do that yet" in msg and edits.wishlist(ctx)[-1]["what"] == "blur the number plate"
    pid = _reel(ctx, status="posted")
    assert "can't be changed" in edits.apply(ctx, pid, [{"op": "hook", "text": "x y z"}])


def test_trim_ranges_are_safe():
    from clipfactory.v2.render import trim_ranges
    assert trim_ranges([(10, 30)], -2, -3) == [(8, 27)]
    assert trim_ranges([(1, 30)], -5, 0) == [(0, 30)]
    assert trim_ranges([(10, 11.5)], 2, 0) == [(10, 11.5)]          # would leave < 1 s: ignored
    assert trim_ranges([(10, 20), (40, 50)], 1, 2) == [(11, 20), (40, 52)]


def test_metadata_owner_text_wins(ctx):
    sid = add_source(ctx, channel="Techno Gamerz")
    clip = ctx.db.execute("INSERT INTO clips(source_id,start_s,end_s,hook_text,features) VALUES(?,0,20,'h','{}')",
                          (sid,)).lastrowid
    c = ctx.db.execute("SELECT * FROM clips WHERE id=?", (clip,)).fetchone()
    s = ctx.db.execute("SELECT * FROM sources WHERE id=?", (sid,)).fetchone()
    yt = metadata.build(ctx, c, s, {"id": "yt_main", "platform": "youtube"}, {}, 1,
                        edits={"yt_title": "Plane robbery ka asli tareeka", "caption": "Full guide neeche"})
    assert yt["title"] == "Plane robbery ka asli tareeka #Shorts" and "Full guide neeche" in yt["description"]
    ig = metadata.build(ctx, c, s, {"id": "ig_main", "platform": "instagram"}, {}, 1,
                        edits={"caption": "Mera caption #gta6", "hashtags": ["#a"]})
    assert ig["caption"].startswith("Mera caption #gta6") and not ig["caption"].endswith("#a")


def test_render_honours_edits(ctx, tmp_path, monkeypatch, sample):
    """A real v2 render: trimmed, no music, no captions, owner's cover picture, no voice intro."""
    from PIL import Image
    from clipfactory.v2 import render as v2render
    src_dir = tmp_path / "src"
    src_dir.mkdir()
    shutil.copy(sample, src_dir / "source.mp4")
    sid = add_source(ctx)
    ctx.db.execute("UPDATE sources SET local_dir=? WHERE id=?", (str(src_dir), sid))
    dur = ffmpeg.duration(src_dir / "source.mp4")
    cid = ctx.db.execute("INSERT INTO clips(source_id,start_s,end_s,hook_text,features) VALUES(?,?,?,?,?)",
                         (sid, 1.0, min(dur, 9.0), "Test hook", json.dumps({"v2": True, "type": "funny"}))).lastrowid
    ctx.db.commit()
    photo = tmp_path / "me.jpg"
    Image.new("RGB", (800, 600), (200, 30, 30)).save(photo)
    monkeypatch.setattr("clipfactory.voicelines.pick", lambda c, seed: Path("never-used.wav"))
    clip = ctx.db.execute("SELECT * FROM clips WHERE id=?", (cid,)).fetchone()
    source = ctx.db.execute("SELECT * FROM sources WHERE id=?", (sid,)).fetchone()
    acc = {"id": "ig_main", "platform": "instagram"}
    prior = {"edits": {"trim_start": 1.0, "trim_end": -1.0, "music": "off", "captions_off": True,
                       "voice_intro": False, "cover_image": str(photo), "context": ""}}
    res = v2render.render_one(ctx, None, clip, source, acc, {}, fast=False, prior=prior)
    v = res["variant"]
    assert Path(res["path"]).exists() and v["music"] is None and v["n_caption_words"] == 0
    assert v["intro_voice"] is False and v["context_card"] == ""
    body = res["duration"] - (0.6 if v.get("end_card") else 0)
    assert body == pytest.approx((min(dur, 9.0) - 1.0) - 2.0, abs=0.8)           # 1 s off each end
    cover = Image.open(v["cover"])
    assert cover.size == (1080, 1920) and cover.getpixel((540, 960))[0] > 150      # the red picture


def test_cover_tools(ctx, tmp_path, sample):
    from PIL import Image
    rid = _reel(ctx)
    out = tmp_path / "r.mp4"
    shutil.copy(sample, out)
    ctx.db.execute("UPDATE renders SET path=? WHERE id=?", (str(out), rid))
    ctx.db.commit()
    sheet, times = edits.frame_sheet(ctx, rid)
    assert sheet.exists() and len(times) == 4 and times == sorted(times)
    cov = tmp_path / "c.jpg"
    Image.new("RGB", (1080, 1920), (0, 120, 0)).save(cov)
    assert Image.open(edits.grid_preview(ctx, cov, rid)).size == (908, 400)


def test_bot_edit_menu_buttons_words_photo(ctx, tg, monkeypatch, tmp_path):
    b = bot.Bot(lambda: ctx, lambda *a: None, kick=lambda g: None)
    monkeypatch.setattr(b, "bg", lambda fn, *a: fn(ctx, *a))
    rid = _reel(ctx)
    text, buttons = bot.view_edit(ctx, rid)
    assert "Edit reel" in text and all(len(d.encode()) <= 64 for row in buttons for _, d in row)
    assert b.callback(ctx, f"ed:{rid}", 5) == "🛠 Edit menu"
    # button edits wait in a draft until 🎬
    b.callback(ctx, f"ev:{rid}:ts:-2", 5)
    b.callback(ctx, f"ev:{rid}:cs:up", 5)
    assert _status(ctx, rid) == "awaiting_approval" and len(edits.draft(ctx, rid)) == 2
    assert b.callback(ctx, f"ea:{rid}", 5) == "🎬 Re-editing"
    v = _variant(ctx, rid)
    assert _status(ctx, rid) == "pending" and v["edits"]["trim_start"] == -2.0 and v["edits"]["cap_scale"] == 1.15
    # typed words while the edit menu is open
    ctx.db.execute("UPDATE renders SET status='awaiting_approval' WHERE id=?", (rid,))
    ctx.db.commit()
    b.callback(ctx, f"ed:{rid}", 5)
    b.handle(ctx, "music hatao")
    assert _variant(ctx, rid)["edits"]["music"] == "off" and _status(ctx, rid) == "pending"
    # own cover photo
    ctx.db.execute("UPDATE renders SET status='awaiting_approval' WHERE id=?", (rid,))
    ctx.db.commit()
    from PIL import Image

    def fake_dl(fid, out):
        out.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", (300, 300), (9, 9, 9)).save(out)
        return out
    monkeypatch.setattr(telegram, "download", fake_dl)
    b.callback(ctx, f"cp:{rid}", 5)
    b.on_photo(ctx, "photo1")
    assert _variant(ctx, rid)["edits"]["cover_image"].endswith(f"{rid}.jpg")
    # picking a frame / a hook idea
    ctx.db.execute("UPDATE renders SET status='awaiting_approval' WHERE id=?", (rid,))
    db.kv_set(ctx.db, f"coverpick:{rid}", json.dumps([1.0, 2.5, 4.0, 5.5]))
    db.kv_set(ctx.db, f"hookideas:{rid}", json.dumps(["Ek", "Do teen", "Char"]))
    ctx.db.commit()
    b.callback(ctx, f"ck:{rid}:1", 5)
    assert _variant(ctx, rid)["edits"]["cover_t"] == 2.5 and "cover_image" not in _variant(ctx, rid)["edits"]
    ctx.db.execute("UPDATE renders SET status='awaiting_approval' WHERE id=?", (rid,))
    ctx.db.commit()
    b.callback(ctx, f"hk:{rid}:1", 5)
    assert _variant(ctx, rid)["hook_override"] == "Do teen"


def test_voice_note_in_edit_menu_is_an_instruction(ctx, tg, monkeypatch):
    b = bot.Bot(lambda: ctx, lambda *a: None, kick=lambda g: None)
    monkeypatch.setattr(b, "bg", lambda fn, *a: fn(ctx, *a))
    rid = _reel(ctx)

    def fake_dl(fid, out):
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(b"ogg")
        return out
    monkeypatch.setattr(telegram, "download", fake_dl)
    monkeypatch.setattr(edits, "transcribe_voice", lambda c, p: "gaana band karo")
    b.callback(ctx, f"ed:{rid}", 5)
    b.on_voice(ctx, "v1")
    assert _variant(ctx, rid)["edits"]["music"] == "off"
    assert '"gaana band karo"' in _texts(tg)
    from clipfactory import voicelines
    assert not voicelines.listed(ctx)                                       # not saved as a voice line


def test_card_and_queue_have_edit_button(ctx):
    from clipfactory import approvals
    assert any(d == "ed:5" for row in approvals.card_buttons(5) for _, d in row)


def test_installer_uses_task_scheduler(tmp_path, monkeypatch):
    rel = Path(__file__).resolve().parents[2] / "release" / "install_update.py"
    if not rel.exists():
        pytest.skip("release folder not here")
    spec = importlib.util.spec_from_file_location("iu", rel)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    startup = tmp_path / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"
    startup.mkdir(parents=True)
    (startup / "ClipFactory.cmd").write_text("old")
    monkeypatch.setenv("APPDATA", str(tmp_path))
    monkeypatch.delenv("CLIPFACTORY_NO_AUTOSTART", raising=False)
    scripts = []

    class R:
        returncode, stdout = 0, "OK YES"
    monkeypatch.setattr(m, "WIN", True)
    monkeypatch.setattr(m, "_ps", lambda s, timeout=60: scripts.append(s) or R())
    assert "Task Scheduler" in m.autostart(tmp_path)
    assert not (startup / "ClipFactory.cmd").exists()
    assert "IgnoreNew" in scripts[0] and "AllowStartIfOnBatteries" in scripts[0] and "run_night.bat" in scripts[0]
    (tmp_path / "run_night.bat").write_text("x")
    (tmp_path / "data").mkdir()
    m.start_daemon(tmp_path)
    assert "Start-ScheduledTask" in scripts[-1]
