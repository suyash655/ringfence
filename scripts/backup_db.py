"""Online backup of the RingFence database, safe while the server is running.

  uv run python scripts/backup_db.py [--dest backups] [--keep 14]

Uses SQLite's backup API (a consistent snapshot even in WAL mode, unlike copying the file).
Then it checks the copy: PRAGMA integrity_check, and the approval ledger's hash chain.
A backup that fails either check is deleted and the script exits 1, so a broken backup is
never mistaken for a good one. Only the newest --keep backups are kept.

Restore (server stopped):  copy the chosen backups/ringfence-<time>.db over RINGFENCE_DB_PATH,
delete any -wal/-shm files next to it, start the server. Migrations run on startup.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from ringfence.config import load_settings  # noqa: E402
from ringfence.db import ledger_verify  # noqa: E402


def backup(src: Path, dest_dir: Path, keep: int = 14) -> dict:
    if not src.exists():
        raise FileNotFoundError(f"database not found: {src}")
    dest_dir.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    dest = dest_dir / f"ringfence-{stamp}.db"
    n = 1
    while dest.exists():  # two backups in the same second
        dest = dest_dir / f"ringfence-{stamp}-{n}.db"
        n += 1
    s = sqlite3.connect(str(src))
    d = sqlite3.connect(str(dest))
    try:
        s.backup(d)
    finally:
        s.close()
    d.row_factory = sqlite3.Row
    integrity = d.execute("PRAGMA integrity_check").fetchone()[0]
    ok, rows_, _ = ledger_verify(d)
    d.close()
    result = {
        "file": str(dest),
        "bytes": dest.stat().st_size,
        "integrity": integrity,
        "ledger_ok": ok,
        "ledger_rows": rows_,
    }
    if integrity != "ok" or not ok:
        dest.unlink(missing_ok=True)
        raise RuntimeError(f"backup failed verification and was deleted: {result}")
    old = sorted(dest_dir.glob("ringfence-*.db"), key=lambda p: p.stat().st_mtime_ns)
    for p in old[:-keep] if keep > 0 else []:
        p.unlink()
    return result


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dest", default=str(ROOT / "backups"))
    ap.add_argument("--keep", type=int, default=14)
    a = ap.parse_args()
    try:
        print(json.dumps(backup(load_settings().db_path, Path(a.dest), a.keep), indent=2))
    except Exception as e:  # report and fail loudly; never pretend a backup exists
        print(f"BACKUP FAILED: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
