"""Shared-deployment guard and the database backup script."""

import importlib.util
import sqlite3
from pathlib import Path

from ringfence.config import public_deploy_problems

ROOT = Path(__file__).resolve().parents[2]


def test_public_deploy_refuses_demo_secrets(monkeypatch):
    monkeypatch.delenv("RINGFENCE_PUBLIC_DEPLOY", raising=False)
    assert public_deploy_problems() == []  # local demo: defaults allowed
    monkeypatch.setenv("RINGFENCE_PUBLIC_DEPLOY", "1")
    monkeypatch.setenv("RINGFENCE_APPROVAL_SECRET", "demo-approval-secret")
    monkeypatch.setenv("RINGFENCE_SESSION_SECRET", "short")
    monkeypatch.delenv("RINGFENCE_DEMO_PASSWORD", raising=False)
    monkeypatch.setenv("RINGFENCE_HASH_SALT", "a-long-random-salt-value")
    assert set(public_deploy_problems()) == {
        "RINGFENCE_APPROVAL_SECRET",
        "RINGFENCE_SESSION_SECRET",
        "RINGFENCE_DEMO_PASSWORD",
    }


def test_backup_is_consistent_and_verified(conn, dbpath, tmp_path):
    spec = importlib.util.spec_from_file_location("backup_db", ROOT / "scripts" / "backup_db.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    out = mod.backup(Path(dbpath), tmp_path, keep=2)
    assert out["integrity"] == "ok" and out["ledger_ok"] is True
    c = sqlite3.connect(out["file"])
    assert c.execute("SELECT count(*) FROM buildings").fetchone()[0] > 0
    c.close()
    for _ in range(3):
        mod.backup(Path(dbpath), tmp_path, keep=2)
    assert len(list(tmp_path.glob("ringfence-*.db"))) == 2  # rotation keeps the newest 2
