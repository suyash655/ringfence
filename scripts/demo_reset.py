"""Put the database into the known demo starting state. STOP THE SERVER FIRST.

  uv run python scripts/demo_reset.py            clean district: real buildings, DEMO teams/people, no cases
  uv run python scripts/demo_reset.py --stage    + 2 DEMO cases with overlapping rings (R1, R2), so the
                                                 live demo starts at "a third case arrives" (docs/DEMO.md)
Before deleting anything it takes a verified backup of the current database (scripts/backup_db.py).
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT / "scripts"))

from backup_db import backup  # noqa: E402

from ringfence.config import load_settings  # noqa: E402
from ringfence.db import connect, migrate  # noqa: E402
from ringfence.seed import seed, stage_demo  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--stage", action="store_true", help="add 2 DEMO cases with rings")
    a = ap.parse_args()
    db = load_settings().db_path
    if db.exists():
        saved = backup(db, ROOT / "backups", keep=14)
        print(f"backup of previous database: {saved['file']}")
    try:
        for suffix in ("", "-wal", "-shm"):
            Path(str(db) + suffix).unlink(missing_ok=True)
    except PermissionError:
        print("The database is in use. Stop the server first, then run this again.", file=sys.stderr)
        return 1
    conn = connect(db)
    migrate(conn)
    counts = seed(conn)
    print("seed (DEMO people/teams/stock; buildings are real OSM):", counts)
    if a.stage:
        for st in stage_demo(conn):
            ring = st["ring"]
            print(
                f"staged {st['case']} -> ring {ring['label']}: {ring['buildings']} buildings, ~{ring['households']} households (estimate)"
            )
    conn.close()
    print(f"ready: {db}  -> start the server and open /console.html")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
