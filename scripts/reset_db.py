"""Reset the demo database: delete it, run migrations, load the seed.

Usage:  uv run python scripts/reset_db.py [--keep]   (--keep = migrate + seed without deleting)
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from ringfence.config import load_settings  # noqa: E402
from ringfence.db import connect, migrate  # noqa: E402
from ringfence.seed import seed  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--keep", action="store_true")
    a = ap.parse_args()
    db = load_settings().db_path
    if not a.keep:
        for suffix in ("", "-wal", "-shm"):
            Path(str(db) + suffix).unlink(missing_ok=True)
    conn = connect(db)
    applied = migrate(conn)
    counts = seed(conn)
    print(f"db: {db}")
    print(f"migrations applied: {applied or 'none (already current)'}")
    print("seed (DEMO data; buildings are real OSM):", counts)


if __name__ == "__main__":
    main()
