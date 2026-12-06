"""Container / production start: migrate, seed the DEMO district if empty, then serve.

  python scripts/start.py        (PORT env, default 8000; binds 0.0.0.0 inside a container)
Seeding uses INSERT OR IGNORE, so restarting never duplicates or overwrites data.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

import uvicorn  # noqa: E402

from ringfence.config import load_settings, public_deploy_problems  # noqa: E402
from ringfence.db import connect, migrate  # noqa: E402
from ringfence.seed import seed, seed_if_empty  # noqa: E402


def main() -> None:
    bad = public_deploy_problems()
    if bad:  # check before touching the database; names only, never values
        sys.exit(
            f"Refusing to start: RINGFENCE_PUBLIC_DEPLOY=1 but these are unset, demo defaults or too short: {', '.join(bad)}"
        )
    settings = load_settings()
    conn = connect(settings.db_path)
    migrate(conn)
    if settings.mode == "demo":
        seed_if_empty(conn)  # first start: the same DEMO state as the README tour (rings R1 and R2)
    seed(conn)  # idempotent top-up of the DEMO district (INSERT OR IGNORE)
    conn.close()
    uvicorn.run(
        "ringfence.app:app",
        app_dir=str(ROOT / "backend"),
        host=os.getenv("RINGFENCE_HOST", "0.0.0.0"),  # noqa: S104 (container networking)
        port=int(os.getenv("PORT", os.getenv("RINGFENCE_PORT", "8000"))),
        proxy_headers=True,
        workers=1,  # SQLite + in-process metrics: one worker by design (see docs/DEPLOY.md)
    )


if __name__ == "__main__":
    main()
