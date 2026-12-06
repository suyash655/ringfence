"""THROWAWAY SPIKE: does a CP-SAT plan beat simple plans when many cholera cases arrive at once?

SYNTHETIC DATA ONLY. Every household, team, distance and weight here is generated from a seed.
Nothing comes from a real district. The risk weights and day values are ASSUMPTIONS chosen for
the spike, not epidemiological estimates. Use the numbers to decide whether the solver is worth
building, not as evidence about real outbreaks.

Question (risk R1 in docs/SPEC.md): in surge scenarios, does an optimised plan protect more
"risk-weighted homes, early" than
  1. FCFS          - all teams go to the earliest-reported ring until it is done (common practice)
  2. SOP split     - kits split equally per ring, teams rotate across rings (rule-of-thumb)
  3. Greedy-smart  - each team-day goes where it adds the most value right now (a strong heuristic)
Every plan, including the solver's, goes through the same independent checker.

Run:  python spikes/solver_spike.py --seeds 10 --time-limit 5
"""
from __future__ import annotations

import argparse
import json
import math
import statistics
import time
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from ortools.sat.python import cp_model

# ---- assumptions (all illustrative) -------------------------------------------------------
DAY_VALUE = [1.0, 0.6, 0.3]   # a home protected on day 1 is worth more than on day 3 (assumption)
RADIUS_M = 150.0              # ring radius; Nigeria SOP uses 150 m, WHO range 100-250 m
AREA_M = 1000.0               # cases fall inside a 1 km x 1 km neighbourhood
BASE_CAP = 25                 # homes one team can visit per day with no travel (assumption)
CAP_LOSS_PER_100M = 1         # travel from team base costs 1 home per 100 m (assumption)
MIN_CAP = 5
INDEX_WEIGHT = 3.0            # the case's own household
INDEX_KITS = 2                # case household needs 2 kits, others 1 (assumption)


@dataclass
class Scenario:
    seed: int
    n_cases: int
    n_teams: int
    kit_ratio: float
    centres: np.ndarray   # R x 2, in the order cases were reported
    ring: np.ndarray      # household -> ring index
    dist: np.ndarray      # household -> metres to its ring centre
    w: np.ndarray         # risk weight
    need: np.ndarray      # kits needed
    cap: np.ndarray       # T x R homes/day for team t working ring r
    kits: int

    @property
    def H(self): return len(self.ring)

    @property
    def R(self): return self.n_cases

    @property
    def T(self): return self.n_teams

    @property
    def D(self): return len(DAY_VALUE)

    def coef(self, h: int, d: int) -> int:
        return int(round(1000 * self.w[h] * DAY_VALUE[d]))


def make_scenario(seed: int, n_cases: int, n_teams: int, kit_ratio: float) -> Scenario:
    rng = np.random.default_rng(seed)
    centres: list[np.ndarray] = []
    for _ in range(n_cases):
        # surges cluster: 60% of new cases land 150-400 m from an earlier case, so rings overlap
        if centres and rng.random() < 0.6:
            p = centres[rng.integers(len(centres))]
            a, d = rng.uniform(0, 2 * math.pi), rng.uniform(150, 400)
            c = np.clip(p + d * np.array([math.cos(a), math.sin(a)]), 0, AREA_M)
        else:
            c = rng.uniform(0, AREA_M, 2)
        centres.append(c)
    C = np.array(centres)
    pts = []
    for c in C:
        n = int(rng.integers(40, 121))
        r = RADIUS_M * np.sqrt(rng.random(n))
        a = rng.uniform(0, 2 * math.pi, n)
        pts.append(c + np.c_[r * np.cos(a), r * np.sin(a)])
    P = np.vstack(pts)
    dm = np.linalg.norm(P[:, None, :] - C[None, :, :], axis=2)
    ring = np.concatenate([np.arange(n_cases), dm.argmin(1)])       # overlap -> nearest ring, visited once
    dist = np.concatenate([np.zeros(n_cases), dm.min(1)])
    w = 1.0 / (1.0 + dist / 50.0)
    w[:n_cases] = INDEX_WEIGHT
    need = np.ones(len(ring), dtype=int)
    need[:n_cases] = INDEX_KITS
    bases = rng.uniform(0, AREA_M, (n_teams, 2))
    bd = np.linalg.norm(bases[:, None, :] - C[None, :, :], axis=2)
    cap = np.maximum(MIN_CAP, BASE_CAP - CAP_LOSS_PER_100M * np.round(bd / 100)).astype(int)
    kits = int(round(kit_ratio * need.sum()))
    return Scenario(seed, n_cases, n_teams, kit_ratio, C, ring, dist, w, need, cap, kits)


# A plan: teams[(t, d)] = ring or None; visits = list of (household, day)

def nearest_first(sc: Scenario, homes):
    return sorted(homes, key=lambda h: (-sc.w[h], h))


def take(sc: Scenario, pool, n_max, kits_left):
    """Walk the pool in order, take up to n_max homes that fit in the kits left."""
    chosen, used = [], 0
    for h in pool:
        if len(chosen) >= n_max:
            break
        if used + sc.need[h] <= kits_left:
            chosen.append(h)
            used += sc.need[h]
    return chosen, used


def plan_fcfs(sc: Scenario):
    left = {r: nearest_first(sc, np.flatnonzero(sc.ring == r).tolist()) for r in range(sc.R)}
    kits, teams, visits = sc.kits, {}, []
    for d in range(sc.D):
        for t in range(sc.T):
            r = next((r for r in range(sc.R) if left[r]), None)   # earliest-reported unfinished ring
            teams[(t, d)] = r
            if r is None:
                continue
            chosen, used = take(sc, left[r], sc.cap[t, r], kits)
            kits -= used
            visits += [(h, d) for h in chosen]
            left[r] = [h for h in left[r] if h not in set(chosen)]
    return teams, visits


def plan_sop_split(sc: Scenario):
    left = {r: nearest_first(sc, np.flatnonzero(sc.ring == r).tolist()) for r in range(sc.R)}
    budget = {r: sc.kits // sc.R for r in range(sc.R)}             # equal kits per ring
    kits, teams, visits = sc.kits, {}, []
    for d in range(sc.D):
        for t in range(sc.T):
            start = (d * sc.T + t) % sc.R                          # round-robin rotation
            r = next(((start + k) % sc.R for k in range(sc.R)
                      if left[(start + k) % sc.R] and budget[(start + k) % sc.R] > 0), None)
            teams[(t, d)] = r
            if r is None:
                continue
            chosen, used = take(sc, left[r], sc.cap[t, r], min(kits, budget[r]))
            kits -= used
            budget[r] -= used
            visits += [(h, d) for h in chosen]
            left[r] = [h for h in left[r] if h not in set(chosen)]
    return teams, visits


def plan_greedy(sc: Scenario):
    left = {r: nearest_first(sc, np.flatnonzero(sc.ring == r).tolist()) for r in range(sc.R)}
    kits, teams, visits = sc.kits, {}, []
    for d in range(sc.D):
        free = list(range(sc.T))
        while free:
            best = None
            for t in free:
                for r in range(sc.R):
                    chosen, used = take(sc, left[r], sc.cap[t, r], kits)
                    val = sum(sc.coef(h, d) for h in chosen)
                    if val > 0 and (best is None or val > best[0]):
                        best = (val, t, r, chosen, used)
            if best is None:
                break
            _, t, r, chosen, used = best
            teams[(t, d)] = r
            free.remove(t)
            kits -= used
            visits += [(h, d) for h in chosen]
            left[r] = [h for h in left[r] if h not in set(chosen)]
        for t in free:
            teams[(t, d)] = None
    return teams, visits


def floor_need(sc: Scenario, floor: float):
    """Rule variant: each ring must have >= floor of its homes visited by end of day 2."""
    return {r: math.ceil(floor * int((sc.ring == r).sum())) for r in range(sc.R)}


def plan_cpsat(sc: Scenario, time_limit: float, workers: int, floor: float = 0.0):
    m = cp_model.CpModel()
    x = {(h, d): m.NewBoolVar(f"x{h}_{d}") for h in range(sc.H) for d in range(sc.D)}
    y = {(t, d, r): m.NewBoolVar(f"y{t}_{d}_{r}") for t in range(sc.T) for d in range(sc.D) for r in range(sc.R)}
    for h in range(sc.H):
        m.Add(sum(x[h, d] for d in range(sc.D)) <= 1)
    for t in range(sc.T):
        for d in range(sc.D):
            m.Add(sum(y[t, d, r] for r in range(sc.R)) <= 1)
    members = {r: np.flatnonzero(sc.ring == r).tolist() for r in range(sc.R)}
    for r in range(sc.R):
        for d in range(sc.D):
            m.Add(sum(x[h, d] for h in members[r]) <= sum(int(sc.cap[t, r]) * y[t, d, r] for t in range(sc.T)))
    m.Add(sum(int(sc.need[h]) * x[h, d] for h in range(sc.H) for d in range(sc.D)) <= sc.kits)
    if floor > 0:
        for r, n in floor_need(sc, floor).items():
            m.Add(sum(x[h, d] for h in members[r] for d in (0, 1)) >= n)
    m.Maximize(sum(sc.coef(h, d) * x[h, d] for h in range(sc.H) for d in range(sc.D)))
    s = cp_model.CpSolver()
    s.parameters.max_time_in_seconds = time_limit
    s.parameters.num_workers = workers
    s.parameters.random_seed = 0
    t0 = time.perf_counter()
    status = s.Solve(m)
    secs = time.perf_counter() - t0
    if status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        return None, None, {"status": s.StatusName(status), "secs": secs}
    teams = {}
    for t in range(sc.T):
        for d in range(sc.D):
            rs = [r for r in range(sc.R) if s.Value(y[t, d, r])]
            teams[(t, d)] = rs[0] if rs else None
    visits = [(h, d) for (h, d), v in x.items() if s.Value(v)]
    info = {"status": s.StatusName(status), "secs": secs,
            "objective": s.ObjectiveValue(), "bound": s.BestObjectiveBound()}
    return teams, visits, info


def check(sc: Scenario, teams, visits):
    """Independent checker. Returns (errors, score). Recomputes everything from the raw plan."""
    errs = []
    seen = Counter(h for h, _ in visits)
    dup = [h for h, c in seen.items() if c > 1]
    if dup:
        errs.append(f"{len(dup)} homes visited more than once")
    if any(not (0 <= d < sc.D) or not (0 <= h < sc.H) for h, d in visits):
        errs.append("visit outside horizon or unknown home")
    used = int(sum(sc.need[h] for h, _ in visits))
    if used > sc.kits:
        errs.append(f"kits used {used} > stock {sc.kits}")
    capacity = defaultdict(int)
    for (t, d), r in teams.items():
        if r is not None:
            capacity[(r, d)] += int(sc.cap[t, r])
    load = Counter((int(sc.ring[h]), d) for h, d in visits)
    for k, v in load.items():
        if v > capacity.get(k, 0):
            errs.append(f"ring {k[0]} day {k[1]+1}: {v} visits > team capacity {capacity.get(k, 0)}")
    score = sum(sc.coef(h, d) for h, d in visits)
    return errs, score


def metrics(sc: Scenario, visits, floor: float = 0.0):
    day = dict(visits)
    by2 = Counter(int(sc.ring[h]) for h, d in visits if d <= 1)
    short = [r for r, n in floor_need(sc, floor).items() if by2[r] < n] if floor > 0 else []
    hi = np.flatnonzero(sc.dist <= 50)          # homes within 50 m of a case (index homes included)
    return {
        "homes": len(visits),
        "homes_day1": sum(1 for _, d in visits if d == 0),
        "index_homes_day1": sum(1 for h in range(sc.R) if day.get(h) == 0),
        "near50_by_day2": sum(1 for h in hi if day.get(h, 9) <= 1),
        "near50_total": int(len(hi)),
        "rings_below_floor": len(short),
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seeds", type=int, default=10)
    ap.add_argument("--time-limit", type=float, default=5.0)
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--floor", type=float, default=0.0,
                    help="rule variant: each ring needs this share of homes visited by end of day 2")
    ap.add_argument("--out", default=str(Path(__file__).parent / "results" / "solver_spike_results.json"))
    a = ap.parse_args()

    rows = []
    grid = [(c, t, k) for c in (3, 5, 8) for t in (2, 3, 4) for k in (0.5, 0.8, 1.2)]
    t_start = time.perf_counter()
    for c, t, k in grid:
        for s in range(a.seeds):
            seed = 1000 * c + 100 * t + int(10 * k) + 10007 * s
            sc = make_scenario(seed, c, t, k)
            row = {"seed": seed, "cases": c, "teams": t, "kit_ratio": k, "households": sc.H, "kits": sc.kits}
            for name, fn in (("fcfs", plan_fcfs), ("sop_split", plan_sop_split), ("greedy", plan_greedy)):
                teams, visits = fn(sc)
                errs, score = check(sc, teams, visits)
                row[name] = {"score": score, "errors": errs, **metrics(sc, visits, a.floor)}
            teams, visits, info = plan_cpsat(sc, a.time_limit, a.workers, a.floor)
            if teams is None:
                row["cpsat"] = {"score": None, "errors": [] if info["status"] == "INFEASIBLE" else ["no solution"], **info}
            else:
                errs, score = check(sc, teams, visits)
                if abs(score - info["objective"]) > 0.5:
                    errs.append(f"checker score {score} != solver objective {info['objective']}")
                row["cpsat"] = {"score": score, "errors": errs, **info, **metrics(sc, visits, a.floor)}
            rows.append(row)
        print(f"cases={c} teams={t} kits={k}: done ({time.perf_counter() - t_start:.0f}s elapsed)", flush=True)

    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    meta = {"note": "SYNTHETIC spike data; weights and day values are assumptions",
            "day_value": DAY_VALUE, "radius_m": RADIUS_M, "base_cap": BASE_CAP,
            "floor": a.floor, "seeds_per_config": a.seeds, "time_limit_s": a.time_limit, "workers": a.workers,
            "wall_s": round(time.perf_counter() - t_start, 1)}
    out.write_text(json.dumps({"meta": meta, "rows": rows}, indent=1))
    summarise(rows, a.floor)
    print(f"\nwrote {out}")


def summarise(rows, floor=0.0):
    bad = [(r["seed"], m, r[m]["errors"]) for r in rows for m in ("fcfs", "sop_split", "greedy", "cpsat") if r[m]["errors"]]
    print(f"\nruns: {len(rows)}   checker failures: {len(bad)}")
    for b in bad[:10]:
        print("  ", b)
    ok = [r for r in rows if r["cpsat"]["score"]]
    st = Counter(r["cpsat"]["status"] for r in rows)
    secs = [r["cpsat"]["secs"] for r in ok]
    gaps = [(r["cpsat"]["bound"] - r["cpsat"]["objective"]) / r["cpsat"]["bound"] for r in ok]
    print(f"cp-sat status: {dict(st)}   solve s median {statistics.median(secs):.2f} max {max(secs):.2f}"
          f"   worst gap to bound {100 * max(gaps):.2f}%")

    def gain(rs, base):
        g = [r["cpsat"]["score"] / r[base]["score"] - 1 for r in rs if r[base]["score"] > 0]
        if not g:
            return "no runs with a feasible cp-sat plan"
        win = sum(1 for r in rs if r["cpsat"]["score"] > r[base]["score"] * 1.01)
        loss = sum(1 for r in rs if r["cpsat"]["score"] < r[base]["score"])
        return f"median +{100 * statistics.median(g):5.1f}%  max +{100 * max(g):5.1f}%  win>1% {win:3d}/{len(rs)}  losses {loss}"

    for base in ("fcfs", "sop_split", "greedy"):
        print(f"\nCP-SAT vs {base}: {gain(ok, base)}")
        for key, vals in (("kit_ratio", (0.5, 0.8, 1.2)), ("cases", (3, 5, 8)), ("teams", (2, 3, 4))):
            for v in vals:
                print(f"   {key}={v}: {gain([r for r in ok if r[key] == v], base)}")
    if floor > 0:
        feas = [r for r in rows if r["cpsat"]["score"]]
        print(f"\nrule: every ring >= {floor:.0%} of its homes by end of day 2")
        print(f"  cp-sat proved the rule impossible (INFEASIBLE): {st.get('INFEASIBLE', 0)}/{len(rows)} runs")
        for m in ("fcfs", "sop_split", "greedy", "cpsat"):
            broke = sum(1 for r in feas if r[m]["rings_below_floor"] > 0)
            print(f"  {m:10s} broke the rule in {broke}/{len(feas)} runs where a rule-abiding plan exists")
    print("\nmean per run           homes  day-1 homes  case homes day 1  near-50m by day 2")
    for m in ("fcfs", "sop_split", "greedy", "cpsat"):
        f = lambda k: statistics.mean(r[m][k] for r in ok)
        print(f"  {m:10s}          {f('homes'):6.1f}  {f('homes_day1'):10.1f}  {f('index_homes_day1'):15.2f}"
              f"  {f('near50_by_day2'):8.1f} / {statistics.mean(r['cpsat']['near50_total'] for r in ok):.1f}")


if __name__ == "__main__":
    main()
