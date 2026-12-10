"""Reset demo (DEMO mode only): put the shared demo back to its first-start state while it runs.

Why this exists: the public demo is one shared database. After a judge has run the scenario or typed
reports, the next judge should be able to start clean without anyone stopping the server.

How: the same code that builds the first-start state (seed.seed_if_empty: DEMO people, teams, stock,
real OSM buildings, plus the 2 staged cases) builds a fresh database in a temporary file, and SQLite's
backup API copies it over the live database in place. A file swap is not possible while other
connections are open, and a table-by-table wipe is not possible either: the approval ledger is
append-only (triggers) and points at plans. Before that, a verified backup of the old database is
taken with scripts/backup_db.py when the backup folder is writable.

The reset is recorded in the new database's audit trail (guardrail_events, rule 'demo_reset': who,
when, the old ledger's row count and last hash, the backup file) and in the server log. The approval
ledger itself only accepts approval/dispatch rows, so it starts again from its genesis row.
Limited to one reset per minute, refused while the scripted scenario is running.
"""

from __future__ import annotations

import importlib.util
import tempfile
import threading
import time
from pathlib import Path

from fastapi import APIRouter, Depends

from ringfence.config import REPO_ROOT, load_settings
from ringfence.db import connect, get_setting, ledger_verify, migrate, one, set_setting
from ringfence.seed import DISTRICT_ID, seed_if_empty
from ringfence.web import api_error, current_user, get_db, log

router = APIRouter(prefix="/api/demo")
MIN_INTERVAL_S = 60
_lock = threading.Lock()
_last = {"t": 0.0}  # in-process too, so two resets in the same second cannot both pass


def _backup_old(db_path: Path) -> str:
    """Reuse scripts/backup_db.py (integrity + ledger check). Best effort: a read-only image or a
    missing scripts folder means no backup, and the audit record says so."""
    script = REPO_ROOT / "scripts" / "backup_db.py"
    if not script.exists() or not db_path.exists():
        return "no backup (backup script or database file not found)"
    try:
        spec = importlib.util.spec_from_file_location("ringfence_backup_db", script)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod.backup(db_path, db_path.parent / "backups", keep=5)["file"]
    except Exception as e:  # noqa: BLE001 (recorded, not hidden)
        return f"no backup ({type(e).__name__}: {str(e)[:120]})"


def _fresh_copy_into(live) -> dict:
    """Build the first-start DEMO state in a temp file, then copy it over the live database."""

    with tempfile.TemporaryDirectory(prefix="rf-reset-") as tmp:
        fresh = connect(Path(tmp) / "fresh.db")
        try:
            migrate(fresh)
            made = seed_if_empty(fresh)
            fresh.backup(live)
        finally:
            fresh.close()
    return made or {}


@router.post("/reset")
def reset_demo(db=Depends(get_db), user=Depends(current_user)):
    settings = load_settings()
    if settings.mode != "demo":
        raise api_error(403, "demo_only", "reset is only available when RINGFENCE_MODE=demo")
    from ringfence import scenario

    if scenario.STATE.get("running"):
        raise api_error(409, "scenario_running", "stop the running scenario first")
    if not _lock.acquire(blocking=False):
        raise api_error(409, "reset_running", "a reset is already running")
    try:
        last_db = get_setting(db, "demo_reset_epoch", "0") or "0"
        since = time.time() - max(_last["t"], float(last_db))
        if since < MIN_INTERVAL_S:
            raise api_error(
                429,
                "rate_limited",
                f"the demo was reset {int(since)} s ago; wait {MIN_INTERVAL_S - int(since)} s",
            )
        ok, n_rows, _ = ledger_verify(db)
        last = one(db, "SELECT hash FROM ledger ORDER BY seq DESC LIMIT 1")
        old = {"ledger_rows": n_rows, "ledger_ok": ok, "ledger_last_hash": last["hash"] if last else None}
        backup = _backup_old(settings.db_path)
        made = _fresh_copy_into(db)
        _last["t"] = time.time()
        set_setting(db, "demo_reset_epoch", str(int(_last["t"])))
        detail = (f"demo reset by {user['id']}: old ledger {n_rows} rows (chain {'intact' if ok else 'BROKEN'},"
                  f" last hash {(old['ledger_last_hash'] or '-')[:16]}), backup: {backup}")  # fmt: skip
        db.execute(
            "INSERT INTO guardrail_events(district_id, rule, action, detail) VALUES (?,?,?,?)",
            (DISTRICT_ID, "demo_reset", "flagged", detail[:500]),
        )
        log.warning("demo reset", extra={"extra_fields": {"by": user["id"], **old, "backup": backup}})
        return {
            "ok": True,
            "staged": made.get("staged", []),
            "previous": old,
            "backup": backup,
            "next_allowed_in_s": MIN_INTERVAL_S,
        }
    finally:
        _lock.release()
