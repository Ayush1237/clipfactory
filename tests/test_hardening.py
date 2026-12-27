"""v3 hardening: internet drops, Instagram rejections, self-heal, doctor, captions timing, bot commands."""
import json
import subprocess
from pathlib import Path

import requests

from clipfactory import db, media_check, netcheck
from clipfactory.render import captions
from clipfactory.stages import publish, selfheal
from conftest import add_source


def _post(ctx, path="/nonexistent.mp4", platform="instagram", account="ig_main", status="queued"):
    sid = add_source(ctx, vid=f"v{abs(hash(path)) % 10**6}")
    c = ctx.db.execute("INSERT INTO clips(source_id,start_s,end_s,features,status) VALUES(?,0,30,'{}','rendered')",
                       (sid,)).lastrowid
    r = ctx.db.execute("INSERT INTO renders(clip_id,account_id,status,path,caption,variant) VALUES(?,?,?,?,?,?)",
                       (c, account, "scheduled", path, "cap", "{}")).lastrowid
    p = ctx.db.execute("INSERT INTO posts(render_id,account_id,platform,scheduled_at,status) VALUES(?,?,?,?,?)",
                       (r, account, platform, "2000-01-01T00:00:00Z", status)).lastrowid
    ctx.db.commit()
    return p, r


def _row(ctx, table, i):
    return ctx.db.execute(f"SELECT * FROM {table} WHERE id=?", (i,)).fetchone()


def test_classify():
    assert publish.classify(requests.ConnectionError("Max retries exceeded")) == "network"
    assert publish.classify(RuntimeError("HTTPSConnectionPool(host='graph.facebook.com'): Read timed out")) == "network"
    assert publish.classify(RuntimeError("resumable upload failed (400): ProcessingFailedError")) == "processing"
    assert publish.classify(RuntimeError("POST x: {'message': 'Error validating access token', 'code': 190}")) == "auth"
    assert publish.classify(RuntimeError("{'message': 'An unexpected error has occurred. Please retry'}")) == "transient"
    assert publish.classify(RuntimeError("something odd")) == "other"


def test_network_error_never_fails_a_post(ctx, monkeypatch):
    ctx.dry_run = False
    monkeypatch.setattr(netcheck, "online", lambda *a, **k: True)
    p, r = _post(ctx)

    def boom(*a, **k):
        raise requests.ConnectionError("Failed to resolve 'graph.facebook.com'")
    monkeypatch.setattr(publish, "_post_ig", boom)
    for _ in range(6):  # many outages in a row
        publish.publish_one(ctx, _row(ctx, "posts", p))
    row = _row(ctx, "posts", p)
    assert row["status"] == "queued" and row["attempts"] == 0 and row["error"].startswith("network")
    assert db.kv_get(ctx.db, "offline_since")


def test_processing_error_reencodes_then_retries(ctx, monkeypatch):
    ctx.dry_run = False
    p, r = _post(ctx)
    calls = []
    monkeypatch.setattr(media_check, "ig_safe_transcode", lambda path: calls.append(path) or path)

    def bad(*a, **k):
        raise RuntimeError("resumable upload failed (400): {'type': 'ProcessingFailedError'}")
    monkeypatch.setattr(publish, "_post_ig", bad)
    publish.publish_one(ctx, _row(ctx, "posts", p))
    assert calls and _row(ctx, "posts", p)["status"] == "queued" and _row(ctx, "posts", p)["attempts"] == 0
    assert json.loads(_row(ctx, "renders", r)["variant"])["ig_safe"] == 1
    for _ in range(3):  # after the re-encode it counts attempts and finally fails
        publish.publish_one(ctx, _row(ctx, "posts", p))
    assert _row(ctx, "posts", p)["status"] == "failed"


def test_offline_publish_does_nothing(ctx, monkeypatch):
    ctx.dry_run = False
    monkeypatch.setattr(netcheck, "online", lambda *a, **k: False)
    p, _ = _post(ctx)
    called = []
    monkeypatch.setattr(publish, "publish_one", lambda c, post: called.append(1))
    assert publish.run(ctx) == 0 and not called
    sent = []
    monkeypatch.setattr("clipfactory.services.telegram.send", lambda t, *a, **k: sent.append(t))
    ctx.db.execute("UPDATE kv SET value='2000-01-01T00:00:00Z' WHERE key='offline_since'")
    netcheck.note(ctx, True)
    assert sent and "back" in sent[0] and not db.kv_get(ctx.db, "offline_since")


def test_selfheal_requeues_network_failed_posts(ctx, tmp_path, monkeypatch):
    f = tmp_path / "r.mp4"
    f.write_bytes(b"x")
    p, r = _post(ctx, path=str(f))
    ctx.db.execute("UPDATE posts SET status='failed', error='network: Max retries exceeded', "
                   "scheduled_at=strftime('%Y-%m-%dT%H:%M:%SZ','now') WHERE id=?", (p,))
    ctx.db.commit()
    assert selfheal.requeue_failed_posts(ctx) == 1
    assert _row(ctx, "posts", p) is None and _row(ctx, "renders", r)["status"] == "qa_passed"


def test_selfheal_render_retry_and_redownload(ctx, tmp_path):
    d = tmp_path / "src"
    d.mkdir()
    (d / "source.mp4").write_bytes(b"x")
    sid = add_source(ctx, vid="heal1")
    ctx.db.execute("UPDATE sources SET local_dir=?, platform='youtube' WHERE id=?", (str(d), sid))
    c = ctx.db.execute("INSERT INTO clips(source_id,start_s,end_s,features,status) VALUES(?,0,30,'{}','failed')",
                       (sid,)).lastrowid
    r = ctx.db.execute("INSERT INTO renders(clip_id,account_id,status,error) VALUES(?,?,?,?)",
                       (c, "ig_main", "failed", "ffmpeg failed (-9)")).lastrowid
    ctx.db.commit()
    retried, redl = selfheal.heal_renders(ctx)
    v = json.loads(_row(ctx, "renders", r)["variant"])
    assert retried == 1 and v["degrade"] == 1 and _row(ctx, "renders", r)["status"] == "pending"
    assert _row(ctx, "clips", c)["status"] == "proposed"
    (d / "source.mp4").unlink()                                   # source deleted meanwhile
    ctx.db.execute("UPDATE renders SET status='failed' WHERE id=?", (r,))
    ctx.db.commit()
    retried, redl = selfheal.heal_renders(ctx)
    assert redl == 1 and _row(ctx, "sources", sid)["status"] == "approved"
    assert db.kv_get(ctx.db, f"redownload_only:{sid}") == "1"


def test_download_redownload_only_keeps_clips(ctx, tmp_path, monkeypatch):
    from clipfactory.stages import download
    sid = add_source(ctx, vid="redl", status="approved")
    db.kv_set(ctx.db, f"redownload_only:{sid}", "1")

    def fake(c, url, out):
        (out / "source.mp4").write_bytes(b"x")
        return {"title": "t", "duration": 60}
    monkeypatch.setattr(download, "_ytdlp", fake)
    download.run(ctx)
    assert _row(ctx, "sources", sid)["status"] == "mined"           # no re-clipping
    assert not db.kv_get(ctx.db, f"redownload_only:{sid}")


def _mk(path: Path, args: list) -> Path:
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", *args, str(path)], check=True)
    return path


def test_ig_preflight_and_transcode(tmp_path):
    bad = _mk(tmp_path / "bad.mp4", ["-f", "lavfi", "-i", "testsrc2=size=640x480:rate=25:duration=4",
                                      "-c:v", "mpeg4", "-an"])
    probs = media_check.ig_problems(bad)
    assert any("codec" in p for p in probs) and any("size" in p for p in probs) and "no audio" in probs
    media_check.ig_safe_transcode(bad)
    assert media_check.ig_problems(bad) == []


def test_captions_keep_real_word_times():
    tr = {"segments": [{"start": 0, "end": 3, "words": [{"w": "भाई", "s": 0.2, "e": 0.5},
                                                          {"w": "mission", "s": 2.0, "e": 2.6}]}]}
    feats = {"hinglish_lines": [{"s": 0, "e": 3, "text": "bhai ye mission mast hai yaar"}]}
    w = captions.words_for_clip(tr, 0, 3, feats, "hinglish", "hi")
    assert [round(x["s"], 1) for x in w] == [0.2, 2.0]                # spoken times, not spread evenly
    assert w[1]["w"] == "mission" and w[0]["w"] != "भाई"


def test_doctor_offline(ctx):
    from clipfactory import doctor
    rep = doctor.run(ctx, fix=False, online=False)
    names = {c["name"] for c in rep}
    assert "disk" in names and "database" in names
    assert any(c["name"] == "dry run" for c in rep)                   # dry run is flagged loudly
    assert "health" in doctor.render(rep)


def test_bot_retry_and_approveall(ctx, tmp_path, monkeypatch):
    from clipfactory.bot import Bot
    sent = []
    monkeypatch.setattr("clipfactory.services.telegram.send", lambda t, *a, **k: sent.append(t))
    f = tmp_path / "r.mp4"
    f.write_bytes(b"x")
    p, r = _post(ctx, path=str(f))
    ctx.db.execute("UPDATE posts SET status='failed', error='other: boom', "
                   "scheduled_at=strftime('%Y-%m-%dT%H:%M:%SZ','now') WHERE id=?", (p,))
    _, r2 = _post(ctx, path=str(tmp_path / "x2.mp4"))
    ctx.db.execute("UPDATE renders SET status='awaiting_approval' WHERE id=?", (r2,))
    ctx.db.commit()
    b = Bot(lambda: ctx, lambda *a: None)
    b.handle(ctx, "/retry")
    assert "1 failed posts back" in sent[-1] and _row(ctx, "renders", r)["status"] == "qa_passed"
    b.handle(ctx, "/approveall")
    assert _row(ctx, "renders", r2)["status"] == "qa_passed"
    b.handle(ctx, "/errors")
    assert sent[-1]


def test_gemini_routes_old_llm_calls_to_free_lite(ctx, monkeypatch):
    from clipfactory.services.llm import LLM
    from clipfactory.v2 import gemini
    monkeypatch.setenv("GEMINI_API_KEY", "fake")
    seen = []
    monkeypatch.setattr(gemini.Gemini, "_generate", lambda self, contents, service, t, low_res: seen.append(
        (service, self.chain(service)[0])) or {"ok": True})
    assert LLM(ctx).json("hi") == {"ok": True}
    assert seen[0][0] == "gemini_text" and "lite" in seen[0][1]
