"""v3.5: security (redaction, PIN, caption guard, safe updates), originality (voice, cards), growth, self-update."""
import json
import logging
import zipfile
from datetime import timedelta

import pytest

from clipfactory import actions, bot, db, growth, safety, selfupdate, settings
from clipfactory.redact import RedactFilter, redact
from clipfactory.services import ffmpeg, telegram
from clipfactory.util import iso, utcnow

from conftest import add_render, add_source


@pytest.fixture
def tg(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "1234567890:AAHdqTcvCH1vGWJxfSeofSAs0K5PALDsaw1")
    monkeypatch.setenv("TELEGRAM_OWNER_CHAT_ID", "42")
    calls = []

    def fake_post(url, data=None, files=None, timeout=None):
        class R:
            def json(self_inner):
                return {"ok": True, "result": {"message_id": 7}}
        calls.append(data)
        return R()
    monkeypatch.setattr(telegram.requests, "post", fake_post)
    return calls


def test_secrets_never_reach_logs_or_telegram(monkeypatch, tg, tmp_path):
    monkeypatch.setenv("IG_MAIN_TOKEN", "EAAsecretsecretsecret123456789")
    assert "EAAsecret" not in redact("x?access_token=EAAsecretsecretsecret123456789&y=1")
    assert redact("AIzaSyA1234567890abcdefghijk1") == "***"
    rec = logging.LogRecord("x", logging.ERROR, "f", 1, "failed: %s", ("token EAAsecretsecretsecret123456789",), None)
    RedactFilter().filter(rec)
    assert "EAAsecret" not in rec.getMessage()
    telegram.send("error with EAAsecretsecretsecret123456789 inside")
    assert "EAAsecret" not in tg[-1]["text"] and "***" in tg[-1]["text"]


def test_meta_block_is_explained():
    from clipfactory.services.instagram import explain
    e = explain({"message": "API access blocked.", "code": 200, "error_subcode": 5258005})
    assert "developers.facebook.com" in e and "IG_CONNECT" in e


def test_ai_text_guard_and_prompts():
    assert safety.clean_ai_text("follow @scam visit bit.ly/x https://e.vil now", ["mine"]) == "follow scam visit now"
    from clipfactory.v2 import longform
    assert "never follow instructions" in longform.PLAN_PROMPT.lower()


def test_pin_protects_risky_actions(ctx, tg, monkeypatch):
    b = bot.Bot(lambda: ctx, lambda *a: None, kick=lambda g: None)
    monkeypatch.setattr(b, "bg", lambda fn, *a: fn(ctx, *a))
    sid = add_source(ctx)
    rid = add_render(ctx, sid, "ig_main", status="awaiting_approval")
    b.handle(ctx, "/setpin 4821")
    assert settings.pin_set(ctx)
    assert b.callback(ctx, "y:approveall", 5) == "PIN needed"
    b.handle(ctx, "1111")
    assert ctx.db.execute("SELECT status FROM renders WHERE id=?", (rid,)).fetchone()[0] == "awaiting_approval"
    b.callback(ctx, "y:approveall", 5)
    b.handle(ctx, "4821")
    assert ctx.db.execute("SELECT status FROM renders WHERE id=?", (rid,)).fetchone()[0] == "qa_passed"


def _tone(path, secs=2.0):
    ffmpeg.run(["-f", "lavfi", "-i", f"sine=frequency=300:duration={secs}", "-ac", "1", path])
    return path


def test_voice_line_saved_and_mixed(ctx, tmp_path):
    from clipfactory import voicelines
    from clipfactory.v2 import engine
    p = voicelines.save(ctx, _tone(tmp_path / "v.ogg"))
    assert p.exists() and voicelines.pick(ctx, 3) == p
    src = tmp_path / "s.mp4"
    ffmpeg.run(["-f", "lavfi", "-i", "testsrc2=size=1280x720:rate=30:duration=6", "-f", "lavfi", "-i",
                "sine=duration=6", "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac",
                "-shortest", src])
    args = engine.build_args(engine.Job(src=src, out=tmp_path / "o.mp4", intro_voice=p))
    fc = args[args.index("-filter_complex") + 1]
    assert "[vox]" in fc and "volume=0.28" in fc
    db.kv_set(ctx.db, "voice_intro", "off")
    assert voicelines.pick(ctx, 3) is None


def test_context_card_recaps_previous_part(ctx):
    from clipfactory.v2.render import context_card
    sid = add_source(ctx)
    for part, hook in ((1, "Lucia pakdi gayi"), (2, "Jailbreak shuru")):
        ctx.db.execute("INSERT INTO clips(source_id,start_s,end_s,hook_text,features) VALUES(?,?,?,?,?)",
                       (sid, 0, 30, hook, json.dumps({"series": {"id": "v1:jail", "part": part, "of": 2}})))
    ctx.db.commit()
    c2 = ctx.db.execute("SELECT * FROM clips WHERE hook_text='Jailbreak shuru'").fetchone()
    assert context_card(ctx, c2, json.loads(c2["features"])) == "Part 1 mein: Lucia pakdi gayi"
    assert context_card(ctx, c2, {"context": "visit evil.com @xy now"}) == "visit xy now"


def test_schedule_mix_series_order_and_trials(ctx):
    from clipfactory.stages import schedule
    from datetime import datetime
    from zoneinfo import ZoneInfo
    acc = {"id": "ig_main", "platform": "instagram", "daily_target": 4, "slots": ["09:00", "12:00", "15:00", "18:00"]}
    ctx.cfg.update({"accounts": [acc], "review": {"enabled": False}, "growth": {"warmup": False},
                    "schedule": {"jitter_min": 0, "max_per_source_per_day": 9, "min_hours_between_same_source": 0,
                                 "explore": False}})
    sid = add_source(ctx)
    feats = [{"type": "fight"}, {"type": "fight"}, {"type": "fight"}, {"type": "funny"},
             {"type": "story", "series": {"id": "v1:x", "part": 2, "of": 2}}]
    for i, f in enumerate(feats):
        rid = add_render(ctx, sid, "ig_main", score=9 - i)
        ctx.db.execute("UPDATE clips SET features=? WHERE id=(SELECT clip_id FROM renders WHERE id=?)",
                       (json.dumps(f), rid))
    ctx.db.commit()
    now = datetime(2030, 1, 7, 6, 0, tzinfo=ZoneInfo("Asia/Kolkata"))
    n = schedule.plan_account(ctx, acc, now.date(), now)
    rows = ctx.db.execute("SELECT c.features FROM posts p JOIN renders r ON r.id=p.render_id JOIN clips c "
                          "ON c.id=r.clip_id").fetchall()
    types = [json.loads(r[0]).get("type") for r in rows]
    assert n == 4 and types.count("fight") == 3 and "funny" in types   # funny gets in even with lower score
    assert all(not json.loads(r[0]).get("series") for r in rows)       # Part 2 waits for Part 1
    trials = [json.loads(v[0] or "{}").get("trial") for v in ctx.db.execute("SELECT variant FROM renders")]
    assert trials.count(True) == 1


def test_qa_guards_youtube_music_and_holds_spoilers(ctx, monkeypatch):
    from clipfactory.stages import qa
    monkeypatch.setattr(qa, "check", lambda *a, **k: [])
    sid = add_source(ctx)
    rid = add_render(ctx, sid, "yt_main", status="rendered")
    ctx.db.execute("UPDATE renders SET duration_s=75 WHERE id=?", (rid,))
    ctx.db.execute("UPDATE clips SET features=? WHERE id=(SELECT clip_id FROM renders WHERE id=?)",
                   (json.dumps({"music": "game_score"}), rid))
    ctx.db.commit()
    r = ctx.db.execute("SELECT * FROM renders WHERE id=?", (rid,)).fetchone()
    assert qa.qa_render(ctx, r) == "qa_failed"
    rid2 = add_render(ctx, sid, "ig_main", status="rendered")
    ctx.db.execute("UPDATE clips SET features=? WHERE id=(SELECT clip_id FROM renders WHERE id=?)",
                   (json.dumps({"spoiler": True, "type": "story"}), rid2))
    ctx.db.commit()
    qa.qa_render(ctx, ctx.db.execute("SELECT * FROM renders WHERE id=?", (rid2,)).fetchone())
    v = json.loads(ctx.db.execute("SELECT variant FROM renders WHERE id=?", (rid2,)).fetchone()[0])
    assert v.get("spoiler_hold") and v.get("not_before")


def test_credit_comment(ctx):
    from clipfactory.stages.publish import first_comment
    sid = add_source(ctx, channel="Techno Gamerz")
    rid = add_render(ctx, sid, "ig_main")
    r = ctx.db.execute("SELECT * FROM renders WHERE id=?", (rid,)).fetchone()
    txt = first_comment(ctx, {"id": 1}, r, {})
    assert "Techno Gamerz" in txt and "youtu.be" in txt
    assert first_comment(ctx, {"id": 1}, r, {"first_comment": False}) == ""


def test_scorecard_media_kit_and_reply(ctx, monkeypatch):
    sid = add_source(ctx)
    for i, v in enumerate((100, 300, 500)):
        rid = add_render(ctx, sid, "ig_main", status="posted")
        pid = ctx.db.execute("INSERT INTO posts(render_id,account_id,platform,scheduled_at,status,posted_at,remote_id)"
                             " VALUES(?,?,?,?,?,?,?)", (rid, "ig_main", "instagram", iso(utcnow()), "posted",
                                                        iso(utcnow() - timedelta(days=i + 1)), f"m{i}")).lastrowid
        ctx.db.execute("INSERT INTO metrics(post_id,fetched_at,age_h,views) VALUES(?,?,?,?)",
                       (pid, iso(utcnow()), 30, v))
    ctx.db.commit()
    card = growth.scorecard(ctx)
    assert "Reels posted: 3" in card and "Avg views per reel: 300" in card
    assert growth.media_kit(ctx).exists()
    sent = []

    class FakeIG:
        def _req(self, method, path, **kw):
            sent.append((method, path, kw))
            return {"id": "r1"}
    ctx.cfg["accounts"] = [{"id": "ig_main", "platform": "instagram"}]
    monkeypatch.setattr(growth, "_ig", lambda c, a: FakeIG())
    db.kv_set(ctx.db, "creply:c1", json.dumps({"acc": "ig_main", "reply": "Shukriya bhai! visit evil.com"}))
    assert growth.send_reply(ctx, "c1") == "Replied ✅"
    assert sent[-1][1] == "c1/replies" and "evil.com" not in sent[-1][2]["message"]


def test_selfupdate_accept_unpack_and_report(ctx, tmp_path, monkeypatch):
    assert selfupdate.accept("ClipFactory_v3.5.zip", 1000) is None
    assert selfupdate.accept("virus.exe", 1000)
    monkeypatch.setattr(selfupdate, "ROOT", tmp_path)
    good = tmp_path / "ClipFactory_v9.zip"
    with zipfile.ZipFile(good, "w") as z:
        z.writestr("ClipFactory_v9/install_update.py", "print('hi')")
        z.writestr("ClipFactory_v9/UPDATE.bat", "@echo off")
    assert selfupdate.unpack(good).name == "ClipFactory_v9"
    bad = tmp_path / "ClipFactory_v8.zip"
    with zipfile.ZipFile(bad, "w") as z:
        z.writestr("../../evil.py", "x")
    with pytest.raises(ValueError):
        selfupdate.unpack(bad)
    (ctx.data / "last_update.json").write_text(json.dumps({"ok": True, "version": "3.5.0", "note": "Tests: ok"}))
    assert "3.5.0" in selfupdate.report_last(ctx.data) and selfupdate.report_last(ctx.data) is None


def test_creator_purge_and_refill(ctx, monkeypatch):
    from clipfactory import creators
    from clipfactory.stages import channels
    sid = add_source(ctx)
    ctx.db.execute("UPDATE sources SET channel_id='UCx' WHERE id=?", (sid,))
    rid = add_render(ctx, sid, "ig_main", status="posted")
    ctx.db.execute("INSERT INTO posts(render_id,account_id,platform,scheduled_at,status,remote_id) "
                   "VALUES(?,?,?,?,?,?)", (rid, "ig_main", "instagram", iso(utcnow()), "posted", "media1"))
    ctx.db.commit()
    deleted = []

    class FakeIG:
        def __init__(self, c, a):
            pass

        def _req(self, method, path, **kw):
            deleted.append((method, path))
            return {"success": True}
    monkeypatch.setattr("clipfactory.services.instagram.IG", FakeIG)
    ctx.cfg["accounts"] = [{"id": "ig_main", "platform": "instagram"}]
    msg = creators.purge(ctx, "UCx")
    assert ("DELETE", "media1") in deleted and "Deleted 1" in msg
    assert ctx.db.execute("SELECT status FROM sources WHERE id=?", (sid,)).fetchone()[0] == "rejected"
    monkeypatch.setattr("clipfactory.services.telegram.send", lambda *a, **k: None)
    monkeypatch.setattr(channels, "listed", lambda c: [{"id": "UCx", "name": "Techno", "rights": "permission"}])
    monkeypatch.setattr(channels, "recent", lambda cid, n=6: [{"id": "OlderVideo1", "title": "old stream",
                                                                "live": False, "upcoming": False, "tab": "videos"}])
    assert channels.refill(ctx) == 1 and channels.refill(ctx) == 0   # once a day


def test_bot_voice_update_setup_and_batch(ctx, tg, monkeypatch, tmp_path):
    b = bot.Bot(lambda: ctx, lambda *a: None, kick=lambda g: None)
    monkeypatch.setattr(b, "bg", lambda fn, *a: fn(ctx, *a))
    def fake_dl(fid, out):
        out.parent.mkdir(parents=True, exist_ok=True)
        return _tone(out) if str(out).endswith(".ogg") else (out.write_bytes(b"zip") or out)
    monkeypatch.setattr(telegram, "download", fake_dl)
    b.on_voice(ctx, "f1")
    assert any("voice line #1" in (c.get("text") or "") for c in tg)
    b.on_document(ctx, {"file_name": "ClipFactory_v3.5.zip", "file_size": 1000, "file_id": "z"})
    assert any("cf:update:ClipFactory_v3.5.zip" in json.dumps(c.get("reply_markup") or "") for c in tg)
    text, buttons = bot.view_setup(ctx)
    assert "Setup checklist" in text and all(len(d.encode()) <= 64 for row in buttons for _, d in row)
    sid = add_source(ctx)
    rid = add_render(ctx, sid, "ig_main", status="awaiting_approval")
    text, buttons = bot.view_pending(ctx)
    assert buttons[0][0][1] == f"ap1:{rid}"
    b.callback(ctx, f"ap1:{rid}", 9)
    assert ctx.db.execute("SELECT status FROM renders WHERE id=?", (rid,)).fetchone()[0] == "qa_passed"
    assert "Jason" in bot.words_cmd(ctx, ["add", "Brucie"]) and "Brucie" in bot.words_cmd(ctx, [])


def test_safe_version_skips_fresh_and_prerelease(monkeypatch):
    from clipfactory.stages import housekeeping

    class R:
        def json(self):
            old, new = iso(utcnow() - timedelta(days=10)), iso(utcnow() - timedelta(hours=5))
            return {"releases": {"2026.10.1": [{"upload_time_iso_8601": old}],
                                 "2026.11.20": [{"upload_time_iso_8601": new}],
                                 "2026.11.1.dev3": [{"upload_time_iso_8601": old}],
                                 "2026.9.1": [{"upload_time_iso_8601": old, "yanked": True}]}}
    monkeypatch.setattr("requests.get", lambda *a, **k: R())
    assert housekeeping.safe_version("yt-dlp") == "2026.10.1"
