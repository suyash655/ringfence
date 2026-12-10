"""Run the infeasibility proof and the Ring/Cluster/Grid comparison on a COPY of the demo database.

Answers two review questions with a run instead of an argument:
  1. When the rules cannot be met, does the proof name a useful subset of rings, or all of them?
  2. With the same teams and kits, what do rings, clusters and grid cells reach?
Writes docs/results/shape_and_proof.json. Cases are SYNTHETIC; buildings are real OSM footprints.

    uv run python scripts/prove_demo.py [--db data/ringfence.db]
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sqlite3
import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from ringfence import planner, services, strategy  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=str(ROOT / "data" / "ringfence.db"))
    args = ap.parse_args()
    tmp = Path(tempfile.mkdtemp()) / "copy.db"
    shutil.copy(args.db, tmp)  # never touch the live demo database
    conn = sqlite3.connect(tmp)
    conn.row_factory = sqlite3.Row
    out = {"generated_at": datetime.now(UTC).isoformat(timespec="seconds"), "cpu_count": os.cpu_count(),
           "note": "SYNTHETIC cases on real OpenStreetMap buildings; state = the demo database at run time.", "districts": {}}  # fmt: skip
    for (d,) in conn.execute("SELECT id FROM districts ORDER BY id").fetchall():
        snap = services.snapshot(conn, d)
        if not snap["rings"]:
            continue
        proof = planner.prove(snap, time_limit_s=4.0)
        a = strategy.assess(conn, d, snap)
        cmp = strategy.compare(conn, d, time_limit_s=3.0)
        out["districts"][d] = {
            "open_rings": len(snap["rings"]),
            "teams": len(snap["teams"]),
            "kits": snap["kits"],
            "proof": {
                "status": proof.get("proof_status"),
                "conflict_rings": proof.get("conflict_rings"),
                "conflict_rules": proof.get("conflict_rules"),
                "best_floor_pct": proof.get("best_floor_pct"),
                "per_ring_best": proof.get("per_ring_best"),
            },  # fmt: skip
            "lights": {
                lt["key"]: {"red": lt["red"], "value": lt["value"], "threshold": lt["threshold"]}
                for lt in a["lights"]
            },
            "recommended": a["mode"],
            "supply": {
                k: a["supply"].get(k)
                for k in ("homes_teams_can_visit", "homes_with_full_package", "homes_without_kits")
            },
            "shapes": {
                k: (
                    None
                    if v is None
                    else {
                        x: v[x]
                        for x in (
                            "zones",
                            "households_in_zones",
                            "households_by_day2",
                            "households_planned",
                            "kits_used",
                            "solver_status",
                            "checker_ok",
                            "seconds",
                        )
                    }
                )
                for k, v in cmp["shapes"].items()
            },  # fmt: skip
        }
        print(
            d, out["districts"][d]["proof"]["conflict_rings"], "of", len(snap["rings"]), "rings;", a["mode"]
        )
    dst = ROOT / "docs" / "results" / "shape_and_proof.json"
    dst.write_text(json.dumps(out, indent=2), encoding="utf-8")
    print("wrote", dst)


if __name__ == "__main__":
    main()
