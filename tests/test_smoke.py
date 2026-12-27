from clipfactory import db
from clipfactory.cli import make_ctx
from clipfactory.pipeline import PRODUCTION, run_stages


def test_pipeline_runs_on_empty_db(tmp_path, monkeypatch):
    monkeypatch.setenv("CF_DATA_DIR", str(tmp_path))
    ctx = make_ctx(dry_run=True)
    res = run_stages(ctx, PRODUCTION + ["publish"])
    assert all(status in ("ok", "not_built") for status, _ in res.values()), res
    assert (tmp_path / "heartbeat").exists()


def test_budget_cap(tmp_path, monkeypatch):
    monkeypatch.setenv("CF_DATA_DIR", str(tmp_path))
    ctx = make_ctx(dry_run=True)
    assert db.spend(ctx.db, "llm", 1, cap=2)
    assert db.spend(ctx.db, "llm", 1, cap=2)
    assert not db.spend(ctx.db, "llm", 1, cap=2)


def test_profiles_loaded(tmp_path, monkeypatch):
    monkeypatch.setenv("CF_DATA_DIR", str(tmp_path))
    ctx = make_ctx(dry_run=True)
    assert "gta6" in ctx.cfg["profiles"]
    assert ctx.accounts_for("gta6")
