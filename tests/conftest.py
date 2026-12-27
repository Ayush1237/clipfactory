import pytest

from clipfactory.cli import make_ctx


@pytest.fixture(autouse=True)
def _private_secrets(tmp_path, monkeypatch):
    """Tests never touch the real secrets folder (tests also run inside your installed copy during updates)."""
    monkeypatch.setenv("CF_SECRETS_DIR", str(tmp_path / "secrets"))


@pytest.fixture
def ctx(tmp_path, monkeypatch):
    monkeypatch.setenv("CF_DATA_DIR", str(tmp_path))
    for k in ("YT_API_KEY", "GEMINI_API_KEY", "TELEGRAM_BOT_TOKEN", "R2_ACCOUNT_ID"):
        monkeypatch.setenv(k, "")
    c = make_ctx(dry_run=True)
    from clipfactory import db as _db
    _db.kv_set(c.db, "info_daily", "off")  # the daily info post only runs in the tests that turn it on
    yield c
    c.db.close()


def add_source(ctx, vid="v1", channel="Chan", profile="gta6", status="mined", priority=0, score=0.5):
    ctx.db.execute("INSERT INTO sources(video_id,url,title,channel_id,channel_name,profile,status,priority,score,"
                   "rights_basis,published_at) VALUES(?,?,?,?,?,?,?,?,?,'own',?)",
                   (vid, f"https://youtu.be/{vid}", "t", "UC1", channel, profile, status, priority, score,
                    "2099-01-01T00:00:00Z"))
    ctx.db.commit()
    return ctx.db.execute("SELECT id FROM sources WHERE video_id=?", (vid,)).fetchone()[0]


def add_render(ctx, source_id, account, score=1.0, status="qa_passed"):
    cur = ctx.db.execute("INSERT INTO clips(source_id,start_s,end_s,score,status,features) VALUES(?,0,30,?,'rendered','{}')",
                         (source_id, score))
    cid = cur.lastrowid
    cur = ctx.db.execute("INSERT INTO renders(clip_id,account_id,status,path,caption) VALUES(?,?,?,?,?)",
                         (cid, account, status, "/nonexistent.mp4", f"cap {cid} {account}"))
    ctx.db.commit()
    return cur.lastrowid
