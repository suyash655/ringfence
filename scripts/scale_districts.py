"""How many districts can one small server look after? Plans the same morning for many districts at once.

  uv run python scripts/scale_districts.py [districts] [at_once]     # default 20 districts, 3 planners at a time
Every district gets its own officer, teams, kits, two cases and rings on real OpenStreetMap buildings (Munhava or Glen View,
SYNTHETIC cases). One database, one process, as in the live app. Then every plan is approved with its own code and
checked for leaks: no plan may use another district's team, ring or home. MOCK-LLM, so this times the solver and
database, not the language model. Writes docs/results/scale_districts.json.
"""

from __future__ import annotations

import json
import os
import random
import statistics
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
os.environ.update(RINGFENCE_MODE="demo", RINGFENCE_LLM="mock", TELEGRAM_BOT_TOKEN="")

from ringfence import agents, approvals, districts, geo, services  # noqa: E402
from ringfence.db import connect, ledger_verify, migrate, one, rows  # noqa: E402
from ringfence.seed import DEFAULT_BUILDINGS, seed  # noqa: E402

GLEN = ROOT / "data" / "cache" / "glen_view_osm_buildings.json"
MAPS = [
    {"file": DEFAULT_BUILDINGS, "lat": -19.8088, "lon": 34.8554, "cc": "MZ", "country": "Mozambique"},
    {"file": GLEN, "lat": -17.9094411, "lon": 30.9433615, "cc": "ZW", "country": "Zimbabwe"},
]


def make(conn, i: int, buildings: list) -> str:
    m = MAPS[i % 2]
    place = {"name": f"Test district {i + 1}, {m['country']}", "lat": m["lat"], "lon": m["lon"], "country_code": m["cc"],
             "country": m["country"], "context": m["country"]}  # fmt: skip
    did = districts.create_district(conn, place, buildings, actor_id="p_officer", demo_cases=False)["id"]
    conn.execute(
        "INSERT INTO people(id, district_id, name, role, phone_hash, channel) VALUES (?,?,?,?,?,?)",
        (f"{did}:officer", did, "District officer (SYNTHETIC)", "officer", None, "judge"),
    )
    near = rows(conn, "SELECT lat, lon FROM buildings WHERE district_id=? AND abs(lat-?)<0.003 AND abs(lon-?)<0.003 ORDER BY id",
                (did, m["lat"], m["lon"]))  # fmt: skip
    for b in random.Random(i).sample(near, 2):  # noqa: S311 (repeatable placement)
        c = services.create_case(conn, did, description="SCALE TEST (SYNTHETIC)", location_text=None, lat=b["lat"],
                                 lon=b["lon"], age_band=None, event_id=None)  # fmt: skip
        geo.build_ring(conn, c["id"])
    return did


def plan(args) -> dict:
    db, did = args
    c = connect(db)
    t = time.perf_counter()
    try:
        r = agents.run_planner(c, did, time_limit_s=20)
        return {
            "district": did,
            "status": r.get("plan_status") or r.get("action") or r.get("status"),
            "plan": r.get("plan_id"),
            "error": r.get("error"),
            "s": round(time.perf_counter() - t, 2),
        }
    finally:
        c.close()


def leaks(conn, did: str, plan_id: str) -> int:
    p = json.loads(one(conn, "SELECT plan_json FROM plans WHERE id=?", (plan_id,))["plan_json"])
    mine = {
        k: {r["id"] for r in rows(conn, q, (did,))}
        for k, q in {
            "team": "SELECT id FROM teams WHERE district_id=?",
            "ring": "SELECT id FROM rings WHERE district_id=?",
            "home": "SELECT t.id FROM targets t JOIN rings r ON r.id=t.ring_id WHERE r.district_id=?",
        }.items()
    }
    return sum((a["team_id"] not in mine["team"]) + (a["ring_id"] not in mine["ring"]) + len(set(a["targets"]) - mine["home"])
               for a in p["assignments"])  # fmt: skip


def main() -> int:
    n, at_once = (
        int(sys.argv[1]) if len(sys.argv) > 1 else 20,
        int(sys.argv[2]) if len(sys.argv) > 2 else 3,
    )
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        db = Path(tmp) / "scale.db"
        c = connect(db)
        migrate(c)
        seed(c)
        blds = [json.loads(Path(m["file"]).read_text(encoding="utf-8")) for m in MAPS]
        blds = [b if isinstance(b, list) else b.get("buildings", b) for b in blds]
        ids = [make(c, i, blds[i % 2]) for i in range(n)]
        t0, reads = time.perf_counter(), []
        with ThreadPoolExecutor(at_once) as ex:
            jobs = [ex.submit(plan, (db, d)) for d in ids]
            while not all(j.done() for j in jobs):  # what an officer looking at a screen would feel meanwhile
                t = time.perf_counter()
                services.dashboard(c, ids[len(reads) % n])
                reads.append(1000 * (time.perf_counter() - t))
                time.sleep(0.1)
        wall = time.perf_counter() - t0
        res = [j.result() for j in jobs]
        approved = wrong_officer_refused = 0
        for r in res:
            if r["status"] == "draft":
                digest = one(c, "SELECT digest FROM plans WHERE id=?", (r["plan"],))["digest"]
                other = ids[(ids.index(r["district"]) + 1) % n]
                try:  # the neighbour's officer has the right code, but it is not their district
                    approvals.approve(c, r["plan"], actor_id=f"{other}:officer", channel="judge", district_id=other, code=approvals.approval_code(digest))  # fmt: skip
                except approvals.ApprovalError:
                    wrong_officer_refused += 1
                approvals.approve(c, r["plan"], actor_id=f"{r['district']}:officer", channel="judge", district_id=r["district"], code=approvals.approval_code(digest))  # fmt: skip
                approved += 1
        s = sorted(r["s"] for r in res)
        out = {
            "date": time.strftime("%Y-%m-%d"),
            "districts": n,
            "planned_at_once": at_once,
            "buildings": one(c, "SELECT count(*) AS n FROM buildings")["n"],
            "plans_ready_and_checked": sum(r["status"] == "draft" for r in res),
            "approved_with_own_code": approved,
            "neighbour_officer_refused": wrong_officer_refused,
            "leaks_between_districts": sum(leaks(c, r["district"], r["plan"]) for r in res if r["plan"]),
            "ledger_intact": bool(ledger_verify(c)[0]),
            "all_plans_s": round(wall, 1),
            "median_plan_s": statistics.median(s),
            "slowest_plan_s": s[-1],
            "screen_read_ms_median": round(statistics.median(reads), 1) if reads else None,
            "screen_read_ms_p95": round(sorted(reads)[int(0.95 * (len(reads) - 1))], 1) if reads else None,
            "database_mb": round(db.stat().st_size / 1e6, 1),
            "computer": f"{os.cpu_count()} logical processors",
            "errors": [r for r in res if r["error"]],
            "note": "synthetic cases; rule-based reader (MOCK-LLM); one process and one SQLite file on a laptop",
        }
        c.close()
    print(json.dumps(out, indent=1))
    (ROOT / "docs/results/scale_districts.json").write_text(json.dumps(out, indent=1) + "\n", encoding="utf-8", newline="\n")  # fmt: skip
    return (
        0
        if approved == wrong_officer_refused == n
        and not out["leaks_between_districts"]
        and out["ledger_intact"]
        else 1
    )


if __name__ == "__main__":
    raise SystemExit(main())
