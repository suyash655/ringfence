"""Surge / load run. Everything here is MEASURED on this machine; nothing is estimated.

  uv run python scripts/surge.py            -> table + docs/results/surge.json

Part 1  Solver scaling: real Munhava OSM buildings, synthetic cases placed on real buildings
        (fixed random seed), 1..12 open rings. Times the full two-stage CP-SAT solve plus the
        three baselines and the independent checker.
Part 2  API load: starts its own server on a throwaway database (never the demo DB), then
        fires concurrent reads like many open consoles, and a burst of case reports from one
        clinic phone to show the rate limiter holding.
LLM = MOCK-LLM. Synthetic cases and teams. Laptop numbers, not a cloud benchmark.
"""

from __future__ import annotations

import json
import math
import os
import platform
import random
import socket
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
os.environ.setdefault("RINGFENCE_LLM", "mock")
os.environ.setdefault("RINGFENCE_MODE", "demo")

import httpx2 as httpx  # noqa: E402  (the project's HTTP client package)

from ringfence import checker, geo, services  # noqa: E402
from ringfence.db import connect, migrate, rows  # noqa: E402
from ringfence.seed import DEFAULT_BUILDINGS, seed  # noqa: E402

D = "munhava"
RING_COUNTS = [1, 2, 4, 8, 12]


def _dist(a, b):
    dy = (a[0] - b[0]) * 110540
    dx = (a[1] - b[1]) * 111320 * math.cos(math.radians(a[0]))
    return math.hypot(dx, dy)


def _centres(conn, n, min_gap_m=320, seed_=7):
    blds = rows(conn, "SELECT lat, lon FROM buildings WHERE district_id=? ORDER BY id", (D,))
    rng = random.Random(seed_)  # noqa: S311 (reproducible placement, not security)
    rng.shuffle(blds)
    out = []
    for b in blds:
        p = (b["lat"], b["lon"])
        if all(_dist(p, q) >= min_gap_m for q in out):
            out.append(p)
        if len(out) == n:
            break
    return out


def fresh(path: Path):
    for s in ("", "-wal", "-shm"):
        Path(str(path) + s).unlink(missing_ok=True)
    c = connect(path)
    migrate(c)
    seed(c, buildings_path=DEFAULT_BUILDINGS)
    return c


def add_rings(conn, centres):
    for i, (lat, lon) in enumerate(centres):
        cs = services.create_case(conn, D, description=f"SURGE synthetic case {i + 1}", location_text=None,
                                  lat=lat, lon=lon, age_band=None, event_id=None)  # fmt: skip
        geo.build_ring(conn, cs["id"])


def add_teams(conn, centres, per_ring):
    """Extra SYNTHETIC teams based at each ring centre (a surge means mobilising more teams)."""
    for i, (lat, lon) in enumerate(centres):
        for j in range(per_ring):
            conn.execute(
                "INSERT INTO teams(id, district_id, name, base_lat, base_lon, homes_per_day) VALUES (?,?,?,?,?,?)",
                (f"tx{i}_{j}", D, f"Surge team {i + 1}.{j + 1}", lat, lon, 25),
            )


def _one_solve(path: Path, n: int, per_ring: int) -> dict:
    c = fresh(path)
    c.execute("UPDATE stock SET qty=100000 WHERE item='hygiene_kit'")  # isolate solver time from kit shortage
    centres = _centres(c, n)
    add_rings(c, centres)
    if per_ring:
        add_teams(c, centres, per_ring)
    snap = services.snapshot(c, D)
    t0 = time.perf_counter()
    solved = services.solve(snap, time_limit_s=20)
    wall = time.perf_counter() - t0
    cp = solved["plans"]["cpsat"]
    c.close()
    r = {
        "rings": n,
        "teams": len(snap["teams"]),
        "targets": len(snap["targets"]),
        "households_est": sum(t["households"] for t in snap["targets"]),
        "cpsat_status": cp["solver_status"],
        "checker_ok": checker.check_plan(snap, cp)["ok"] if solved["feasible"] else None,
        "repair_options": len(solved.get("repair_options", [])) if not solved["feasible"] else None,
        "solve_wall_s": round(wall, 2),
    }
    print(f"  rings={n:>2} teams={r['teams']:>2} targets={r['targets']:>4} status={r['cpsat_status']:<10} "
          f"checker={r['checker_ok']} repairs={r['repair_options']} wall={r['solve_wall_s']} s")  # fmt: skip
    return r


def solver_scaling(tmp: Path) -> dict:
    print(" a) teams grow with rings (4 seeded + 3 synthetic surge teams per ring)")
    grow = [_one_solve(tmp / f"g{n}.db", n, 3) for n in RING_COUNTS]
    print(" b) teams fixed at the 4 seeded teams: does the planner say WHY it cannot meet the rules?")
    fixed = [_one_solve(tmp / f"f{n}.db", n, 0) for n in RING_COUNTS]
    return {"teams_grow_with_rings": grow, "teams_fixed_at_4": fixed}


def _free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def _pct(xs, p):
    xs = sorted(xs)
    return round(xs[min(len(xs) - 1, int(p * len(xs)))], 1)


def api_load(tmp: Path, concurrency=16, total=800, burst=60) -> dict:
    db = tmp / "api.db"
    c = fresh(db)
    add_rings(c, _centres(c, 4))
    c.close()
    port = _free_port()
    env = {**os.environ, "RINGFENCE_DB_PATH": str(db), "RINGFENCE_LLM": "mock", "RINGFENCE_MODE": "demo"}
    proc = subprocess.Popen(  # noqa: S603 (fixed argv, our own server)
        [sys.executable, "-m", "uvicorn", "ringfence.app:app", "--app-dir", str(ROOT / "backend"),
         "--host", "127.0.0.1", "--port", str(port), "--log-level", "warning"],
        cwd=ROOT, env=env,
    )  # fmt: skip
    base = f"http://127.0.0.1:{port}"
    try:
        for _ in range(100):
            try:
                if httpx.get(base + "/health", timeout=1).status_code == 200:
                    break
            except httpx.HTTPError:
                time.sleep(0.2)
        cl = httpx.Client(base_url=base, timeout=30)
        cl.post(
            "/api/login", json={"password": os.getenv("RINGFENCE_DEMO_PASSWORD", "ringfence-demo")}
        ).raise_for_status()
        cookies = dict(cl.cookies)
        bb = cl.get("/api/district").json().get("bbox")
        # exactly what one open console asks for every 6 s (frontend/js/console.js refresh())
        paths = ["/api/metrics/dashboard", "/api/rings", "/api/cases?limit=200", "/api/teams",
                 "/api/plans?limit=1", "/api/runs?limit=40", "/api/ledger?limit=30", "/api/messages?limit=60"]  # fmt: skip
        s, w, n, e = bb
        bld = []
        for _ in range(5):  # the map layer: loaded once per console open and after each action
            t0 = time.perf_counter()
            r = httpx.get(f"{base}/api/buildings?bbox={s},{w},{n},{e}&limit=10000", cookies=cookies,
                          headers={"Accept-Encoding": "gzip"}, timeout=60)  # fmt: skip
            bld.append(
                (
                    (time.perf_counter() - t0) * 1000,
                    len(r.json()["features"]),
                    int(r.headers.get("content-length", 0) or 0),
                )
            )
        planner = cl.post("/api/agents/planner", json={}, timeout=120)

        def hit(i):
            p = paths[i % len(paths)]
            t0 = time.perf_counter()
            r = httpx.get(base + p, cookies=cookies, timeout=30)
            return (time.perf_counter() - t0) * 1000, r.status_code

        t0 = time.perf_counter()
        with ThreadPoolExecutor(concurrency) as ex:
            res = list(ex.map(hit, range(total)))
        wall = time.perf_counter() - t0
        lat = [r[0] for r in res]
        codes = {}
        for _, s in res:
            codes[str(s)] = codes.get(str(s), 0) + 1

        burst_codes = {}
        bt0 = time.perf_counter()
        for i in range(burst):
            r = cl.post(
                "/api/inbound/judge",
                json={
                    "sender_id": "p_clinic",
                    "text": f"Adulto com diarreia aguda, caso {i}, perto do mercado",
                },
            )
            st = r.json().get("status", str(r.status_code)) if r.status_code < 500 else "5xx"
            burst_codes[st] = burst_codes.get(st, 0) + 1
        bwall = time.perf_counter() - bt0
        system = cl.get("/api/metrics/system").json()
        return {
            "server": "uvicorn, 1 worker, SQLite WAL, throwaway DB",
            "planner_agent_run_status": planner.status_code,
            "reads": {
                "what": "the 8 calls one console makes every 6 s, from many consoles at once",
                "concurrency": concurrency, "requests": total, "wall_s": round(wall, 2),
                "throughput_rps": round(total / wall, 1),
                "client_p50_ms": _pct(lat, 0.5), "client_p95_ms": _pct(lat, 0.95), "client_max_ms": round(max(lat), 1),
                "status_codes": codes, "paths": paths,
            },
            "map_layer": {
                "buildings": bld[0][1], "gzip_bytes": bld[0][2],
                "ms_each": [round(b[0], 1) for b in bld],
            },
            "case_report_burst": {
                "messages": burst, "sender": "one clinic phone (limit 20 per 10 min)", "wall_s": round(bwall, 2),
                "outcomes": burst_codes,
            },
            "server_side_metrics": system["requests"],
            "guardrails_by_rule": system["guardrails_by_rule"],
            "ledger": system["ledger"],
        }  # fmt: skip
    finally:
        proc.terminate()
        proc.wait(timeout=10)


def main() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="rf-surge-"))
    print("Part 1: solver scaling on real buildings (synthetic cases, kits unconstrained)")
    scale = solver_scaling(tmp)
    print("Part 2: API load on a throwaway server")
    load = api_load(tmp)
    r = load["reads"]
    print(
        f"  {r['requests']} reads x{r['concurrency']} concurrent: {r['throughput_rps']} req/s, p50 {r['client_p50_ms']} ms, p95 {r['client_p95_ms']} ms, codes {r['status_codes']}"
    )
    print(
        f"  map layer: {load['map_layer']['buildings']} buildings, {load['map_layer']['gzip_bytes']} B gzip, ms {load['map_layer']['ms_each']}"
    )
    print(
        f"  burst of {load['case_report_burst']['messages']} case reports from one phone: {load['case_report_burst']['outcomes']}"
    )
    out = {
        "generated": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "machine": {"os": platform.platform(), "python": platform.python_version(), "cpus": os.cpu_count()},
        "caveats": [
            "Measured on one developer laptop, not a cloud server.",
            "Cases and teams are SYNTHETIC; buildings are real OSM footprints of Munhava.",
            "Kit stock set to 100000 in part 1 so the timing measures the solver, not a shortage.",
            "Part 1a adds SYNTHETIC surge teams (3 per ring, 25 homes/day each) at the ring centres.",
            "LLM = MOCK-LLM (rule-based); live model latency is not included.",
        ],
        "solver_scaling": scale,
        "api_load": load,
    }
    dest = ROOT / "docs" / "results" / "surge.json"
    dest.write_text(json.dumps(out, indent=2) + "\n", encoding="utf-8", newline="\n")
    print(f"wrote {dest.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
