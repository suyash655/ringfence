"""Replay a real outbreak through the app's own code and write down what happened, day by day.

  uv run python scripts/replay_outbreaks.py              # every file in data/incidents
  uv run python scripts/replay_outbreaks.py harare-2018  # one
Writes docs/results/replay_<id>.json. Dates and counts are REAL and sourced in the incident file. Homes, message wording,
the officer's choices and the teams' replies are SIMULATED. Rule-based reader (MOCK-LLM), fresh temporary database.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
os.environ.update(
    RINGFENCE_MODE="demo", RINGFENCE_LLM="mock", RINGFENCE_SCENARIO_PAUSE="0", TELEGRAM_BOT_TOKEN=""
)

from ringfence import scenario  # noqa: E402
from ringfence.db import connect, migrate, rows  # noqa: E402
from ringfence.seed import seed  # noqa: E402


def replay(incident_id: str, tmp: Path) -> dict:
    os.environ["RINGFENCE_DB_PATH"] = str(tmp / f"{incident_id}.db")
    c = connect(tmp / f"{incident_id}.db")
    migrate(c)
    seed(c)
    inc = scenario.load_incident(incident_id)
    did = scenario.use_map(c, inc, "p_officer")
    user = {"id": "p_officer", "name": "officer", "role": "officer", "district_id": did}
    scenario.STATE.update(running=True, stop=False, day=0, log=[], error=None, script="replay", incident=inc)
    t = time.time()
    scenario.run(user, inc)
    q = lambda s, *a: c.execute(s, a).fetchone()[0]  # noqa: E731
    days = {}
    for r in rows(c, "SELECT day_index, status FROM plans WHERE district_id=? ORDER BY rowid", (did,)):
        days.setdefault(r["day_index"], []).append(r["status"])
    approved = rows(
        c,
        "SELECT DISTINCT p.day_index AS d FROM ledger l JOIN plans p ON p.id=l.plan_id"
        " WHERE l.kind='approved' AND l.district_id=? ORDER BY d",
        (did,),
    )
    out = {
        "incident": incident_id,
        "date": time.strftime("%Y-%m-%d"),
        "error": scenario.STATE["error"],
        "days": len(inc["replay"]["days"]),
        "days_with_a_published_count": sum(d["real_new_cases"] is not None for d in inc["replay"]["days"]),
        "cases_replayed": sum(d["replayed"] for d in inc["replay"]["days"]),
        "cases_created": q("SELECT count(*) FROM cases WHERE district_id=?", did),
        "rings_built": q("SELECT count(*) FROM rings WHERE district_id=?", did),
        "messages_blocked": q("SELECT count(*) FROM events WHERE status='blocked'"),
        "plans_approved": q("SELECT count(*) FROM ledger WHERE kind='approved' AND district_id=?", did),
        "days_with_an_approved_plan": [r["d"] + 1 for r in approved],
        "plan_statuses_by_day": days,
        "simulated": "homes, message wording, officer's choices, team replies; rule-based reader (MOCK-LLM)",
        "wall_s": round(time.time() - t),
    }
    c.close()
    return out


def main() -> int:
    ids = sys.argv[1:] or [i["id"] for i in scenario.list_incidents()]
    bad = 0
    for i in ids:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            r = replay(i, Path(tmp))
        dst = ROOT / "docs" / "results" / f"replay_{i}.json"
        dst.write_text(json.dumps(r, indent=1) + "\n", encoding="utf-8")
        print(json.dumps(r), "\nwrote", dst.relative_to(ROOT), flush=True)
        bad += (
            r["error"] is not None
            or r["cases_created"] != r["cases_replayed"]
            or r["rings_built"] != r["cases_replayed"]
        )
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
