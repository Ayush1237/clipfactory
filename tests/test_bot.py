"""Telegram bot: command menu, link -> reels, approval cards lose their buttons, settings, queue, post now."""
import json

import pytest

from clipfactory import actions, bot, db
from clipfactory.services import telegram
from clipfactory.util import iso, utcnow

from conftest import add_render, add_source


@pytest.fixture
def tg(monkeypatch):
    """Fake Telegram: records every API call."""
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "t")
    monkeypatch.setenv("TELEGRAM_OWNER_CHAT_ID", "42")
    calls = []

    def call(method, files=None, http_timeout=60, **p):
        calls.append((method, p))
        return {"ok": True, "result": {"message_id": 100 + len(calls)}}
    monkeypatch.setattr(telegram, "call", call)
    return calls


@pytest.fixture
def b(ctx, monkeypatch):
    kicks = []
    bt = bot.Bot(lambda: ctx, lambda *a: None, kick=kicks.append)
    bt.kicks = kicks
    monkeypatch.setattr(bt, "bg", lambda fn, *a: fn(ctx, *a))  # run background work inline
    monkeypatch.setattr(actions, "probe", lambda url: {"title": "GTA 6 stream", "channel": "Techno Gamerz",
                                                       "duration": 7200, "live": False})
    return bt


def texts(calls):
    return [p.get("text") or p.get("caption") or "" for m, p in calls if m in ("sendMessage", "editMessageText",
                                                                                "editMessageCaption", "sendVideo")]


def markup(calls, method):
    return [json.loads(p["reply_markup"]) if isinstance(p.get("reply_markup"), str) else p.get("reply_markup")
            for m, p in calls if m == method]


def test_command_menu_is_valid_and_every_command_answers(ctx, tg, b):
    assert telegram.set_commands(bot.COMMANDS)
    cmds = tg[0][1]["commands"]
    assert len(cmds) == len(bot.COMMANDS) >= 15
    for c in cmds:
        assert c["command"].islower() and len(c["command"]) <= 32 and 3 <= len(c["description"]) <= 256
    assert any(m == "setChatMenuButton" for m, _ in tg)
    for c, _ in bot.COMMANDS:
        if c in ("health", "restart"):
            continue
        tg.clear()
        b.handle(ctx, f"/{c}")
        assert tg, c
        assert not any("Unknown command" in t for t in texts(tg)), c


def test_paste_link_asks_rights_once_then_queues(ctx, tg, b):
    b.handle(ctx, "bhai 5 reels bana do https://youtu.be/AbCdEfGhIjK?si=xyz")
    kb = markup(tg, "editMessageText")[-1]["inline_keyboard"]
    data = [row[0]["callback_data"] for row in kb]
    assert data[0] == "rt:permission:AbCdEfGhIjK"
    tg.clear()
    b.callback(ctx, data[0], mid=7)
    s = ctx.db.execute("SELECT * FROM sources WHERE video_id='AbCdEfGhIjK'").fetchone()
    assert s["status"] == "approved" and s["priority"] >= 10 and s["rights_basis"] == "permission"
    assert db.kv_get(ctx.db, "max_clips:AbCdEfGhIjK") == "5"
    assert "production" in b.kicks and any("Added: GTA 6 stream" in t for t in texts(tg))
    # second link: no question, queued straight away
    tg.clear()
    b.handle(ctx, "https://www.youtube.com/watch?v=ZZZZZZZZZZZ")
    assert ctx.db.execute("SELECT COUNT(*) FROM sources WHERE video_id='ZZZZZZZZZZZ'").fetchone()[0] == 1
    # same link again: "already have it" with a Find more button
    tg.clear()
    b.handle(ctx, "https://youtu.be/ZZZZZZZZZZZ")
    ctx.db.execute("UPDATE sources SET status='mined' WHERE video_id='ZZZZZZZZZZZ'")
    ctx.db.commit()
    tg.clear()
    b.handle(ctx, "https://youtu.be/ZZZZZZZZZZZ")
    assert any("Already have this one" in t for t in texts(tg))


def test_live_link_goes_to_live_recorder(ctx, tg, b, monkeypatch):
    db.kv_set(ctx.db, "default_rights", "permission")
    monkeypatch.setattr(actions, "probe", lambda url: {"title": "LIVE GTA", "live": True})
    b.handle(ctx, "https://www.youtube.com/live/LiveLiveLiv")
    assert "live" in b.kicks and json.loads(db.kv_get(ctx.db, "live_requests"))[0]["rights"] == "permission"


def test_approval_card_buttons_disappear_after_decision(ctx, tg, b):
    sid = add_source(ctx)
    rid = add_render(ctx, sid, "ig_main", status="awaiting_approval")
    ctx.db.execute("UPDATE renders SET variant=? WHERE id=?", (json.dumps({"approval_msg": 555}), rid))
    ctx.db.commit()
    assert b.callback(ctx, f"ap:{rid}") == "Approved ✅"
    r = ctx.db.execute("SELECT * FROM renders WHERE id=?", (rid,)).fetchone()
    assert r["status"] == "qa_passed" and json.loads(r["variant"])["review"]["by"] == "owner"
    edits = [p for m, p in tg if m == "editMessageCaption"]
    assert edits and edits[-1]["message_id"] == 555 and edits[-1]["caption"].startswith("✅ Approved")
    assert markup(tg, "editMessageCaption")[-1] == {"inline_keyboard": []}
    # tapping again on an old card: no double action, buttons removed
    tg.clear()
    assert b.callback(ctx, f"approve:{rid}").startswith("Already")
    rid2 = add_render(ctx, sid, "ig_main", status="awaiting_approval")
    ctx.db.execute("UPDATE renders SET variant=? WHERE id=?", (json.dumps({"approval_msg": 556}), rid2))
    ctx.db.commit()
    assert b.callback(ctx, f"rj:{rid2}") == "Rejected ❌"
    assert ctx.db.execute("SELECT status FROM renders WHERE id=?", (rid2,)).fetchone()[0] == "rejected"


def test_heading_change_rerenders_and_asks_again(ctx, tg, b):
    sid = add_source(ctx)
    rid = add_render(ctx, sid, "ig_main", status="awaiting_approval")
    b.callback(ctx, f"hd:{rid}")
    b.handle(ctx, "Police ne galat bande se panga le liya")
    r = ctx.db.execute("SELECT * FROM renders WHERE id=?", (rid,)).fetchone()
    v = json.loads(r["variant"])
    assert r["status"] == "pending" and v["hook_override"].startswith("Police ne") and v["ask_again"]
    assert ctx.db.execute("SELECT status FROM clips WHERE id=?", (r["clip_id"],)).fetchone()[0] == "proposed"
    assert "production" in b.kicks
    # colour button cycles the look
    ctx.db.execute("UPDATE renders SET status='awaiting_approval' WHERE id=?", (rid,))
    ctx.db.commit()
    b.callback(ctx, f"lk:{rid}")
    assert json.loads(ctx.db.execute("SELECT variant FROM renders WHERE id=?", (rid,)).fetchone()[0])["look"]


def test_post_now_paths(ctx, tg, b):
    sid = add_source(ctx)
    rid = add_render(ctx, sid, "ig_main", status="awaiting_approval")
    kick, msg = actions.post_now(ctx, rid)
    assert kick and "Posting" in msg
    p = ctx.db.execute("SELECT * FROM posts WHERE render_id=?", (rid,)).fetchone()
    assert p["status"] == "queued"
    db.kv_set(ctx.db, "publishing_paused", "1")
    tg.clear()
    b.handle(ctx, "/postnow")
    assert "paused" in texts(tg)[-1] and markup(tg, "sendMessage")[-1]["inline_keyboard"][0][0]["callback_data"] == "do:resume"


def test_settings_toggle_and_callback_data_fits(ctx, tg, b):
    text, buttons = bot.view_settings(ctx)
    assert all(len(d.encode()) <= 64 for row in buttons for _, d in row)
    b.callback(ctx, "st:approval")
    assert db.kv_get(ctx.db, "approval_mode") == "on"
    b.callback(ctx, "st:t+:ig_main")
    assert db.kv_get(ctx.db, "daily_target:ig_main") == "11"
    b.callback(ctx, "st:sty:ig_main")
    assert db.kv_get(ctx.db, "edit_style:ig_main") in ("reaction_auto", "clean", "reaction_pro")
    b.callback(ctx, "st:auto")
    assert db.kv_get(ctx.db, "auto_approve_hours") == "3"
    # settings are really used
    from clipfactory import settings
    assert settings.approval_on(ctx) and settings.daily_target(ctx, {"id": "ig_main", "daily_target": 10}) == 11


def test_views_with_data_and_queue_actions(ctx, tg, b):
    sid = add_source(ctx, priority=10)
    rid = add_render(ctx, sid, "ig_main", status="scheduled")
    pid = ctx.db.execute("INSERT INTO posts(render_id,account_id,platform,scheduled_at) VALUES(?,?,?,?)",
                         (rid, "ig_main", "instagram", iso(utcnow()))).lastrowid
    ctx.db.commit()
    for view in (bot.view_home, bot.view_status, bot.view_queue, bot.view_pending, bot.view_videos):
        text, buttons = view(ctx)
        assert text and all(len(d.encode()) <= 64 for row in buttons for _, d in row)
    assert f"#{rid}" in bot.view_queue(ctx)[0]
    b.callback(ctx, f"sk:{pid}", mid=9)
    assert ctx.db.execute("SELECT COUNT(*) FROM posts WHERE id=?", (pid,)).fetchone()[0] == 0
    r = ctx.db.execute("SELECT status, variant FROM renders WHERE id=?", (rid,)).fetchone()
    assert r[0] == "qa_passed" and json.loads(r[1])["not_before"]
    # "post now" on that reel works again (no duplicate-row crash)
    kick, _ = actions.post_now(ctx, rid)
    assert kick and ctx.db.execute("SELECT COUNT(*) FROM posts WHERE render_id=?", (rid,)).fetchone()[0] == 1
    # stop a video asks first, then cancels its plans
    pid2 = ctx.db.execute("SELECT id FROM posts WHERE render_id=?", (rid,)).fetchone()[0]
    b.callback(ctx, f"cf:stop:{sid}", mid=9)
    assert "Stop this video" in texts(tg)[-1]
    b.callback(ctx, f"y:stop:{sid}", mid=9)
    assert ctx.db.execute("SELECT COUNT(*) FROM posts WHERE id=?", (pid2,)).fetchone()[0] == 0
    assert ctx.db.execute("SELECT status FROM renders WHERE id=?", (rid,)).fetchone()[0] == "rejected"
    assert ctx.db.execute("SELECT status FROM sources WHERE id=?", (sid,)).fetchone()[0] == "rejected"


def test_plain_words_and_buttons(ctx, tg, b):
    b.handle(ctx, "📊 Status")
    assert texts(tg)[-1].startswith("📊 Status")
    tg.clear()
    b.handle(ctx, "bhai kya chal raha hai")
    assert texts(tg)[-1].startswith("📊 Status")
    tg.clear()
    b.handle(ctx, "qwerty zxcv")
    assert "didn't get that" in texts(tg)[-1]
    assert markup(tg, "sendMessage")[-1]["keyboard"][0][0]["text"] == "📥 Add video"


def test_qa_sends_card_for_owner_edit_even_with_approval_off(ctx, tg, monkeypatch, tmp_path):
    from clipfactory import approvals
    sid = add_source(ctx)
    rid = add_render(ctx, sid, "ig_main", status="awaiting_approval")
    vid = tmp_path / "r.mp4"
    vid.write_bytes(b"x")
    ctx.db.execute("UPDATE renders SET path=?, variant=? WHERE id=?", (str(vid), json.dumps({"ask_again": True}), rid))
    ctx.db.commit()
    r = ctx.db.execute("SELECT * FROM renders WHERE id=?", (rid,)).fetchone()
    assert approvals.send_card(ctx, r)
    v = json.loads(ctx.db.execute("SELECT variant FROM renders WHERE id=?", (rid,)).fetchone()[0])
    assert v["approval_msg"] and "ask_again" not in v
    sent = [p for m, p in tg if m == "sendVideo"][-1]
    rows = json.loads(sent["reply_markup"])["inline_keyboard"] if isinstance(sent["reply_markup"], str) \
        else sent["reply_markup"]["inline_keyboard"]
    assert [b["callback_data"] for b in rows[0]] == [f"ap:{rid}", f"rj:{rid}"]


def test_long_messages_are_split():
    parts = telegram._chunks("line\n" * 2000)
    assert len(parts) >= 3 and all(len(p) <= 4000 for p in parts)


def test_link_parser():
    assert actions.parse_link("https://youtu.be/AbCdEfGhIjK")["video_id"] == "AbCdEfGhIjK"
    assert actions.parse_link("https://m.youtube.com/watch?feature=share&v=AbCdEfGhIjK")["video_id"] == "AbCdEfGhIjK"
    assert actions.parse_link("https://www.youtube.com/shorts/AbCdEfGhIjK")["video_id"] == "AbCdEfGhIjK"
    li = actions.parse_link("3 clips https://www.youtube.com/live/AbCdEfGhIjK?si=1")
    assert li["live_hint"] and li["count"] == 3
    assert actions.parse_link("hello") is None


def test_big_reels_get_a_phone_preview(tmp_path, monkeypatch):
    from clipfactory import approvals
    from clipfactory.services import ffmpeg
    src = tmp_path / "big.mp4"
    ffmpeg.run(["-f", "lavfi", "-i", "testsrc2=size=1080x1920:rate=30:duration=2", "-f", "lavfi", "-i",
                "sine=duration=2", "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac",
                "-shortest", src])
    assert approvals.phone_copy(src) == src  # small: sent as is
    monkeypatch.setattr(approvals, "BOT_UPLOAD_LIMIT", 1000)
    out = approvals.phone_copy(src)
    assert out.name == "big_tg.mp4" and out.exists()
    assert int(ffmpeg.video_stream(ffmpeg.probe(out))["width"]) == 720


def test_quiet_hours_flag(monkeypatch):
    monkeypatch.setenv("TELEGRAM_QUIET_HOURS", "off")
    assert telegram._quiet_now() is False


def test_doctor_knows_when_it_is_the_daemon(ctx):
    import os
    from clipfactory.doctor import daemon_running
    (ctx.data / "daemon.pid").write_text(str(os.getpid()), encoding="utf-8")
    assert daemon_running(ctx.data) is True


def test_find_searches_and_make_button_queues(ctx, tg, b, monkeypatch):
    got = []
    monkeypatch.setattr(actions, "search", lambda q, n=6: got.append(q) or [
        {"video_id": "AbCdEfGhIjK", "title": "GTA 6 LIVE day 2", "channel": "Techno Gamerz", "duration": 0,
         "views": 125000, "live": True}])
    b.handle(ctx, "techno gamerz ka gta 6 live video dhundo")
    assert got[-1] == "techno gamerz ka gta 6 live video"
    kb = [m for m in markup(tg, "editMessageText") if m and m.get("inline_keyboard")][-1]["inline_keyboard"]
    assert kb[0][0]["callback_data"] == "mk:AbCdEfGhIjK" and kb[0][1]["url"].startswith("https://youtu.be/")
    b.handle(ctx, "/find techno gamerz")
    assert got[-1] == "techno gamerz"
    db.kv_set(ctx.db, "default_rights", "permission")
    b.callback(ctx, "mk:AbCdEfGhIjK")
    assert ctx.db.execute("SELECT COUNT(*) FROM sources WHERE video_id='AbCdEfGhIjK'").fetchone()[0] == 1
