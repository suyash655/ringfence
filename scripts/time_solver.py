"""Time the planner at different CP-SAT worker counts. Everything here is MEASURED; nothing estimated.

  uv run python scripts/time_solver.py                 -> table + docs/results/solver_timing.json
  uv run python scripts/time_solver.py --runs 1        -> quicker
  uv run python scripts/time_solver.py --url https://HOST   -> time a running server's POST /api/plans
                                                              (password from RINGFENCE_DEMO_PASSWORD)

Local mode times what the app does when the officer asks for a plan (services.snapshot +
services.solve, the same call POST /api/plans makes) on the demo scenario: real Munhava OSM
buildings, the seeded DEMO teams, the 2 staged DEMO cases (R1, R2) and a third DEMO case north-east
of R2, as in docs/DEMO.md. It uses a throwaway database in a temp folder, never data/ringfence.db.
Workers are set per run with RINGFENCE_SOLVER_WORKERS (read by ringfence.config.solver_workers).

--url mode logs in and POSTs /api/plans over HTTP. NOTE: each call saves a new draft plan on that
server (the previous draft becomes 'superseded'). It never changes the server's worker setting: it
reads solver_workers/cpu_count from /health. Laptop numbers are not cloud numbers.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import statistics
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
os.environ.setdefault("RINGFENCE_LLM", "mock")
os.environ.setdefault("RINGFENCE_MODE", "demo")

OUT = ROOT / "docs" / "results" / "solver_timing.json"
# Third DEMO case: a house north-east of R2 (the demo's "Place pin" step); nearest real building is used.
THIRD_CASE = ("DEMO timing: third case, NE of R2", "Munhava, north-east of the market", -19.8082, 34.8597)
TIME_LIMIT_S = 20.0  # POST /api/plans default (PlanRequest.time_limit_s)


def _status(solved: dict) -> str:
    cp = solved["plans"]["cpsat"]
    if not solved["feasible"]:
        return f"infeasible ({cp['solver_status']})"
    if cp.get("method") == "greedy_fallback":
        return "greedy_fallback"
    return cp["solver_status"]


def build_db(path: Path):
    from ringfence import geo, services
    from ringfence.db import connect, migrate
    from ringfence.seed import DISTRICT_ID, seed, stage_demo

    c = connect(path)
    migrate(c)
    seed(c)
    stage_demo(c)
    desc, place, lat, lon = THIRD_CASE
    b = c.execute(
        "SELECT lat, lon FROM buildings WHERE district_id=? ORDER BY (lat-?)*(lat-?) + (lon-?)*(lon-?) LIMIT 1",
        (DISTRICT_ID, lat, lat, lon, lon),
    ).fetchone()
    case = services.create_case(c, DISTRICT_ID, description=desc, location_text=place,
                                lat=b[0], lon=b[1], age_band=None, event_id=None)  # fmt: skip
    geo.build_ring(c, case["id"])
    return c, DISTRICT_ID


def local(runs: int, worker_list: list[int], scenarios: dict) -> dict:
    from ringfence import checker, services
    from ringfence.config import solver_workers

    results = []
    with tempfile.TemporaryDirectory() as tmp:
        conn, district = build_db(Path(tmp) / "timing.db")
        for scen_name, rules in scenarios.items():
            if rules == "LOWER_FLOOR_REPAIR":
                # the solver's own "lower the target" repair (what the planner agent picks in the demo);
                # found with one untimed solve of the default rules
                first = services.solve(services.snapshot(conn, district), time_limit_s=TIME_LIMIT_S)
                opt = next((o for o in first.get("repair_options", []) if o["id"] == "lower_floor"), None)
                if opt is None:
                    print(f"scenario {scen_name}: skipped (no lower_floor repair offered)")
                    continue
                rules = dict(opt["change"])
            snap = services.snapshot(conn, district, rules)
            print(f"scenario {scen_name}: rings={len(snap['rings'])} teams={len(snap['teams'])} "
                  f"targets={len(snap['targets'])} rules={snap['rules']}")  # fmt: skip
            for w in worker_list:
                os.environ["RINGFENCE_SOLVER_WORKERS"] = str(w)
                assert solver_workers() == w
                for i in range(runs):
                    t0 = time.perf_counter()
                    snap = services.snapshot(conn, district, rules)
                    solved = services.solve(snap, time_limit_s=TIME_LIMIT_S)
                    wall = time.perf_counter() - t0
                    ok = (
                        checker.check_plan(snap, solved["plans"]["cpsat"])["ok"]
                        if solved["feasible"]
                        else None
                    )
                    r = {"scenario": scen_name, "workers": w, "run": i + 1, "wall_s": round(wall, 2),
                         "status": _status(solved), "checker_ok": ok,
                         "repair_options": len(solved.get("repair_options", [])) if not solved["feasible"] else None}  # fmt: skip
                    print(
                        f"  workers={w} run={i + 1} wall={r['wall_s']:>6} s  status={r['status']:<22} checker_ok={ok}"
                    )
                    results.append(r)
            meta = {"rings": len(snap["rings"]), "teams": len(snap["teams"]), "targets": len(snap["targets"])}
            scenarios[scen_name] = {"rules": snap["rules"], **meta}
        conn.close()
    os.environ.pop("RINGFENCE_SOLVER_WORKERS", None)
    summary = []
    for scen_name in scenarios:
        for w in worker_list:
            xs = [r for r in results if r["scenario"] == scen_name and r["workers"] == w]
            if not xs:
                continue
            walls = [r["wall_s"] for r in xs]
            summary.append({"scenario": scen_name, "workers": w, "runs": len(xs),
                            "wall_s_median": round(statistics.median(walls), 2), "wall_s_min": min(walls),
                            "wall_s_max": max(walls), "statuses": sorted({r["status"] for r in xs}),
                            "checker_ok": sorted({str(r["checker_ok"]) for r in xs})})  # fmt: skip
    return {"scenarios": scenarios, "summary": summary, "runs": results}


def remote(url: str, runs: int) -> dict:
    import httpx2 as httpx  # the project's HTTP client package

    pw = os.getenv("RINGFENCE_DEMO_PASSWORD", "")
    if not pw:
        raise SystemExit("set RINGFENCE_DEMO_PASSWORD in the environment (never on the command line)")
    base = url.rstrip("/")
    out = []
    with httpx.Client(base_url=base, timeout=120) as c:
        health = c.get("/health").json()
        r = c.post("/api/login", json={"password": pw})
        if r.status_code != 200:
            raise SystemExit(f"login failed: HTTP {r.status_code}")
        for i in range(runs):
            t0 = time.perf_counter()
            r = c.post("/api/plans", json={})
            wall = time.perf_counter() - t0
            body = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
            chk = (body.get("checks") or {}).get("checker") or {}
            row = {"run": i + 1, "http": r.status_code, "wall_s": round(wall, 2),
                   "plan_status": body.get("status"), "solver_status": body.get("solver_status"),
                   "method": (body.get("plan") or {}).get("method"), "checker_ok": chk.get("ok")}  # fmt: skip
            print(row)
            out.append(row)
    return {"url_host": base.split("//")[-1].split("/")[0], "server_solver_workers": health.get("solver_workers"),
            "server_cpu_count": health.get("cpu_count"), "runs": out}  # fmt: skip


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", type=int, default=3)
    ap.add_argument("--url", help="time a running server's POST /api/plans instead (does not write the JSON)")
    a = ap.parse_args()
    if a.url:
        print(json.dumps(remote(a.url, a.runs), indent=2))
        return 0
    from ringfence.config import solver_workers

    os.environ.pop("RINGFENCE_SOLVER_WORKERS", None)
    default_w = solver_workers()
    worker_list = sorted({1, 2, default_w})
    scenarios = {
        "demo_default_rules": None,  # the district's SOP as seeded (day-2 floor 30%): what the officer gets first
        "demo_after_lower_floor_repair": "LOWER_FLOOR_REPAIR",  # the solver's own lower-target repair applied
    }
    res = local(a.runs, worker_list, scenarios)
    doc = {
        "what": "Wall time of services.snapshot + services.solve (what POST /api/plans runs before simulate/save) "
        f"on the demo scenario, time limit {TIME_LIMIT_S} s, at several CP-SAT worker counts.",
        "machine": {
            "cpu_count": os.cpu_count(),
            "platform": platform.platform(),
            "python": platform.python_version(),
        },
        "default_workers": default_w,
        "note": "MEASURED on this machine (a laptop), throwaway database, MOCK-LLM (no model call in this path). "
        "Real OSM buildings, DEMO teams and DEMO cases. Not a cloud benchmark: a 0.1-CPU host will be slower; "
        "measure it with --url. 'infeasible' means the solver proved the rules cannot all be met and returned "
        "repair options; wall time then includes that proof.",
        **res,
    }
    OUT.write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")
    print(f"\nwrote {OUT}")
    for s in res["summary"]:
        print(f"{s['scenario']:<24} workers={s['workers']}  median={s['wall_s_median']:>6} s  "
              f"min={s['wall_s_min']} max={s['wall_s_max']}  status={s['statuses']} checker_ok={s['checker_ok']}")  # fmt: skip
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
