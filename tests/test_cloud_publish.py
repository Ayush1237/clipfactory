"""Cloud posting: upload ahead + cron-job.org timer, reconcile, pause cancels timers."""
import json
from datetime import timedelta

from clipfactory import db, netcheck
from clipfactory.stages import prestage
from clipfactory.util import iso, utcnow
from conftest import add_source


class FakeIG:
    containers = {}
    published = []

    def __init__(self, ctx, acc):
        self.host, self.ver, self.user_id, self.token = "https://graph.facebook.com", "v21.0", "IGID", "TOKEN"

    def create_reel_resumable(self, path, caption, thumb_offset_ms=None, collaborators=None, trial=False, **extra):
        cid = f"C{len(self.containers) + 1}"
        self.containers[cid] = {"status_code": "FINISHED", "caption": caption}
        return cid

    def wait(self, cid, timeout_s=600):
        pass

    def _req(self, method, path, **kw):
        return self.containers[path]

    def recent_media(self, n):
        return [{"id": f"M_{c}", "permalink": f"https://ig/{c}", "caption": v["caption"]}
                for c, v in self.containers.items() if v["status_code"] == "PUBLISHED"]

    def publish(self, cid):
        self.containers[cid]["status_code"] = "PUBLISHED"
        self.published.append(cid)
        return f"M_{cid}"

    def permalink(self, mid):
        return f"https://ig/{mid}"


class FakeCron:
    jobs = {}

    def __init__(self, key):
        pass

    def create_once(self, when, tz, url, body, title, **k):
        jid = len(self.jobs) + 1
        self.jobs[jid] = {"when": when, "url": url, "body": body}
        return jid

    def delete(self, jid):
        self.jobs.pop(jid, None)


def _setup(ctx, monkeypatch, tmp_path, minutes_ahead=60):
    monkeypatch.setenv("CRONJOB_API_KEY", "k")
    monkeypatch.setattr(prestage, "IG", FakeIG)
    monkeypatch.setattr(prestage, "CronJobs", FakeCron)
    monkeypatch.setattr(prestage.media_check, "ig_problems", lambda p: [])
    monkeypatch.setattr(netcheck, "online", lambda *a, **k: True)
    FakeIG.containers, FakeIG.published, FakeCron.jobs = {}, [], {}
    ctx.dry_run = False
    f = tmp_path / "r.mp4"
    f.write_bytes(b"x")
    sid = add_source(ctx, vid="cloud1")
    c = ctx.db.execute("INSERT INTO clips(source_id,start_s,end_s,features,status) VALUES(?,0,30,'{}','rendered')",
                       (sid,)).lastrowid
    r = ctx.db.execute("INSERT INTO renders(clip_id,account_id,status,path,caption,variant) VALUES(?,?,?,?,?,?)",
                       (c, "ig_main", "scheduled", str(f), "cap one", "{}")).lastrowid
    p = ctx.db.execute("INSERT INTO posts(render_id,account_id,platform,scheduled_at) VALUES(?,?,?,?)",
                       (r, "ig_main", "instagram", iso(utcnow() + timedelta(minutes=minutes_ahead)))).lastrowid
    ctx.db.commit()
    return p, r


def _post(ctx, p):
    return ctx.db.execute("SELECT * FROM posts WHERE id=?", (p,)).fetchone()


def test_stage_then_cloud_publishes_then_reconcile(ctx, monkeypatch, tmp_path):
    p, r = _setup(ctx, monkeypatch, tmp_path)
    assert prestage.run(ctx) == 1
    assert _post(ctx, p)["status"] == "staged"
    job = FakeCron.jobs[1]
    assert job["url"].endswith("/IGID/media_publish") and "creation_id=C1" in job["body"]
    FakeIG.containers["C1"]["status_code"] = "PUBLISHED"          # the timer fired while the laptop was off
    ctx.db.execute("UPDATE posts SET scheduled_at=? WHERE id=?", (iso(utcnow() - timedelta(minutes=30)), p))
    ctx.db.commit()
    prestage.run(ctx)
    row = _post(ctx, p)
    assert row["status"] == "posted" and row["permalink"] == "https://ig/C1" and not FakeCron.jobs
    assert FakeIG.published == []                                   # laptop did not publish twice


def test_timer_missed_laptop_publishes(ctx, monkeypatch, tmp_path):
    p, _ = _setup(ctx, monkeypatch, tmp_path)
    prestage.run(ctx)
    ctx.db.execute("UPDATE posts SET scheduled_at=? WHERE id=?", (iso(utcnow() - timedelta(minutes=30)), p))
    ctx.db.commit()
    prestage.run(ctx)
    assert _post(ctx, p)["status"] == "posted" and FakeIG.published == ["C1"]


def test_expired_container_goes_back_to_queue(ctx, monkeypatch, tmp_path):
    p, _ = _setup(ctx, monkeypatch, tmp_path)
    prestage.run(ctx)
    FakeIG.containers["C1"]["status_code"] = "EXPIRED"
    ctx.db.execute("UPDATE posts SET scheduled_at=? WHERE id=?", (iso(utcnow() - timedelta(minutes=30)), p))
    ctx.db.commit()
    prestage.run(ctx)
    row = _post(ctx, p)
    assert row["status"] == "queued" and "EXPIRED" in row["error"]


def test_pause_cancels_timers(ctx, monkeypatch, tmp_path):
    from clipfactory.bot import Bot
    p, _ = _setup(ctx, monkeypatch, tmp_path)
    prestage.run(ctx)
    sent = []
    monkeypatch.setattr("clipfactory.services.telegram.send", lambda t, *a, **k: sent.append(t))
    Bot(lambda: ctx, lambda *a: None).handle(ctx, "/pause")
    assert _post(ctx, p)["status"] == "queued" and not FakeCron.jobs and "cancelled" in sent[-1]
    assert prestage.run(ctx) == 0                                   # paused: nothing staged


def test_not_staged_too_early_or_without_key(ctx, monkeypatch, tmp_path):
    p, _ = _setup(ctx, monkeypatch, tmp_path, minutes_ahead=60 * 30)  # 30 h ahead: container would expire
    assert prestage.run(ctx) == 0 and _post(ctx, p)["status"] == "queued"
    monkeypatch.delenv("CRONJOB_API_KEY")
    assert not prestage.enabled(ctx)
    assert json.loads(db.kv_get(ctx.db, f"prestage:{p}") or "{}") == {}
