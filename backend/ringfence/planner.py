"""Team-level CATI planner (CP-SAT) plus the simple plans it is compared against.

All functions are pure: they take a snapshot dict (built by services.snapshot) and return a
plan dict. Units: capacity and coverage are counted in HOUSEHOLDS (estimates), kits in kits.

Hard SOP rules (switchable per run):
  index_day1        - every case's own building is visited on day 1
  floor_pct_by_day2 - every ring reaches this share of its households by end of day 2
Objective: risk-weighted households protected, earlier days worth more (day_value, DEMO assumption).
The solver is warm-started with the greedy plan, so it is never worse than greedy (spike lesson).
"""

from __future__ import annotations

import math
import time
from collections import defaultdict

from ortools.sat.python import cp_model

from ringfence.config import solver_workers
from ringfence.geo import great_circle_m

WEIGHT_SCALE = 1000


# ---- shared helpers ---------------------------------------------------------------------------


def target_weight(t: dict) -> float:
    base = 3.0 if t["is_index"] else 1.0 / (1.0 + t["dist_m"] / 50.0)
    return base * t["households"]


def target_kits(t: dict, sop: dict) -> int:
    extra = sop["kits_index_household"] - sop["kits_per_household"] if t["is_index"] else 0
    return t["households"] * sop["kits_per_household"] + extra


def team_cap(team: dict, ring: dict) -> int:
    """Households a team can visit per day in a ring: base rate minus 1 per 100 m travel (DEMO assumption).
    Travel is great-circle distance, the same definition the checker uses: an equirectangular
    distance once differed by a few cm at a rounding boundary and gave the planner 1 extra household."""
    return max(
        5, team["cap"] - round(great_circle_m(team["lat"], team["lon"], ring["lat"], ring["lon"]) / 100)
    )


def coef(t: dict, day: int, sop: dict) -> int:
    return int(round(WEIGHT_SCALE * target_weight(t) * sop["day_value"][day]))


def required_by_day2(ring: dict, floor: float) -> int:
    return max(0, math.ceil(floor * ring["hh_total"]) - ring["hh_done"])


def _empty_plan(snap: dict, method: str) -> dict:
    return {"method": method, "day_index": snap["day_index"], "assignments": [], "kits_used": 0, "score": 0}


def _finish(snap: dict, plan: dict, by_team_day: dict) -> dict:
    sop = snap["sop"]
    tmap = {t["id"]: t for t in snap["targets"]}
    for (team_id, day), (ring_id, tids) in sorted(by_team_day.items()):
        if tids:
            tids = sorted(tids, key=lambda i: tmap[i]["dist_m"])
            plan["assignments"].append({"team_id": team_id, "day": day, "ring_id": ring_id, "targets": tids})
    used = [tid for a in plan["assignments"] for tid in a["targets"]]
    plan["kits_used"] = sum(target_kits(tmap[i], sop) for i in used)
    plan["households"] = sum(tmap[i]["households"] for i in used)
    plan["score"] = sum(coef(tmap[i], a["day"], sop) for a in plan["assignments"] for i in a["targets"])
    return plan


# ---- simple plans -------------------------------------------------------------------------------


def _fill(snap, pool, cap, kits_left):
    sop = snap["sop"]
    chosen, used_cap, used_kits = [], 0, 0
    for t in pool:
        k = target_kits(t, sop)
        if used_cap + t["households"] <= cap and used_kits + k <= kits_left:
            chosen.append(t)
            used_cap += t["households"]
            used_kits += k
    return chosen, used_kits


def plan_greedy(snap: dict) -> dict:
    """Each team-day goes where it adds the most value right now."""
    sop, horizon = snap["sop"], snap["sop"]["horizon_days"]
    left = defaultdict(list)
    for t in sorted(snap["targets"], key=lambda t: -target_weight(t)):
        left[t["ring_id"]].append(t)
    rings = {r["id"]: r for r in snap["rings"]}
    kits, out = snap["kits"], {}
    for d in range(horizon):
        free = [tm for tm in snap["teams"]]
        while free:
            best = None
            for tm in free:
                for rid, pool in left.items():
                    chosen, k = _fill(snap, pool, team_cap(tm, rings[rid]), kits)
                    val = sum(coef(t, d, sop) for t in chosen)
                    if val > 0 and (best is None or val > best[0]):
                        best = (val, tm, rid, chosen, k)
            if best is None:
                break
            _, tm, rid, chosen, k = best
            free.remove(tm)
            kits -= k
            ids = {t["id"] for t in chosen}
            left[rid] = [t for t in left[rid] if t["id"] not in ids]
            out[(tm["id"], d)] = (rid, [t["id"] for t in chosen])
    return _finish(snap, _empty_plan(snap, "greedy"), out)


def plan_fcfs(snap: dict) -> dict:
    """All teams work the earliest-reported ring until it is done, nearest homes first."""
    horizon = snap["sop"]["horizon_days"]
    order = [r["id"] for r in snap["rings"]]  # rings are listed in report order
    left = {
        rid: sorted([t for t in snap["targets"] if t["ring_id"] == rid], key=lambda t: t["dist_m"])
        for rid in order
    }
    rings = {r["id"]: r for r in snap["rings"]}
    kits, out = snap["kits"], {}
    for d in range(horizon):
        for tm in snap["teams"]:
            rid = next((r for r in order if left[r]), None)
            if rid is None:
                continue
            chosen, k = _fill(snap, left[rid], team_cap(tm, rings[rid]), kits)
            kits -= k
            ids = {t["id"] for t in chosen}
            left[rid] = [t for t in left[rid] if t["id"] not in ids]
            out[(tm["id"], d)] = (rid, [t["id"] for t in chosen])
    return _finish(snap, _empty_plan(snap, "fcfs"), out)


def plan_sop_split(snap: dict) -> dict:
    """SOP default: equal kits per ring, teams rotate across rings, nearest homes first."""
    horizon = snap["sop"]["horizon_days"]
    order = [r["id"] for r in snap["rings"]]
    if not order:
        return _empty_plan(snap, "sop_split")
    left = {
        rid: sorted([t for t in snap["targets"] if t["ring_id"] == rid], key=lambda t: t["dist_m"])
        for rid in order
    }
    budget = {rid: snap["kits"] // len(order) for rid in order}
    rings = {r["id"]: r for r in snap["rings"]}
    out = {}
    for d in range(horizon):
        for i, tm in enumerate(snap["teams"]):
            start = (d * len(snap["teams"]) + i) % len(order)
            rid = next(
                (
                    order[(start + k) % len(order)]
                    for k in range(len(order))
                    if left[order[(start + k) % len(order)]] and budget[order[(start + k) % len(order)]] > 0
                ),
                None,
            )
            if rid is None:
                continue
            chosen, k = _fill(snap, left[rid], team_cap(tm, rings[rid]), budget[rid])
            budget[rid] -= k
            ids = {t["id"] for t in chosen}
            left[rid] = [t for t in left[rid] if t["id"] not in ids]
            out[(tm["id"], d)] = (rid, [t["id"] for t in chosen])
    return _finish(snap, _empty_plan(snap, "sop_split"), out)


# ---- the solver ---------------------------------------------------------------------------------


def plan_cpsat(
    snap: dict, time_limit_s: float = 5.0, workers: int | None = None, hint: dict | None = None
) -> dict:
    """Two-stage solve. Stage 1 (CP-SAT): which home on which day, which team in which ring,
    with every rule. Stage 2 (small exact CP-SAT per ring-day): split those homes between the
    teams working that ring. If indivisible buildings would break a rule in stage 2, stage 1 is
    re-solved once with a little capacity slack. The checker verifies the final team-level plan."""
    if workers is None:
        workers = solver_workers()
    t0 = time.perf_counter()
    plan = None
    for slack in (0, 3):
        stage1 = _stage1(snap, max(1.0, time_limit_s - (time.perf_counter() - t0)), workers, hint, slack)
        if stage1["status"] not in ("OPTIMAL", "FEASIBLE"):
            plan = _empty_plan(snap, "cpsat")
            plan.update(
                {
                    # with slack the model is stricter than the real rules, so "infeasible" proves nothing then
                    "solver_status": "UNKNOWN" if slack else stage1["status"],
                    "solve_s": round(time.perf_counter() - t0, 2),
                    "bound": None,
                }
            )
            return plan
        out, dropped = _stage2(snap, stage1["ring_day"], stage1["team_ring_day"])
        plan = _finish(snap, _empty_plan(snap, "cpsat"), out)
        plan.update({"solver_status": stage1["status"], "bound": stage1["bound"], "stage1_score": stage1["score"],
                     "dropped_in_split": dropped, "capacity_slack": slack})  # fmt: skip
        if not dropped or rules_ok(snap, plan):
            break
    plan["solve_s"] = round(time.perf_counter() - t0, 2)
    plan["gap_pct"] = (
        round(100 * (plan["bound"] - plan["score"]) / plan["bound"], 2) if plan["bound"] else 0.0
    )
    return plan


def rules_ok(snap: dict, plan: dict) -> bool:
    tmap = {t["id"]: t for t in snap["targets"]}
    day1 = {tid for a in plan["assignments"] if a["day"] == 0 for tid in a["targets"]}
    if snap["rules"].get("index_day1") and any(
        t["is_index"] and t["id"] not in day1 for t in snap["targets"]
    ):
        return False
    for rule, last_day in (("floor_pct_by_day2", 1), ("floor_by_day3", 2)):
        floor = snap["rules"].get(rule) or 0
        for r in snap["rings"] if floor else []:
            got = sum(
                tmap[i]["households"]
                for a in plan["assignments"]
                if a["day"] <= last_day and a["ring_id"] == r["id"]
                for i in a["targets"]
            )
            if got < required_by_day2(r, floor):
                return False
    return True


def _stage1(snap: dict, time_limit_s: float, workers: int, hint: dict | None, slack: int) -> dict:
    sop, horizon, rules = snap["sop"], snap["sop"]["horizon_days"], snap["rules"]
    targets, teams, rings = snap["targets"], snap["teams"], snap["rings"]
    m = cp_model.CpModel()
    D, T = range(horizon), range(len(teams))
    x = {(t["id"], d): m.NewBoolVar(f"x{t['id']}_{d}") for t in targets for d in D}
    y = {(k, d, r["id"]): m.NewBoolVar(f"y{k}_{d}_{r['id']}") for k in T for d in D for r in rings}
    by_ring: dict[str, list[dict]] = defaultdict(list)
    for t in targets:
        by_ring[t["ring_id"]].append(t)
        m.Add(sum(x[t["id"], d] for d in D) <= 1)
    for k in T:
        for d in D:
            m.Add(sum(y[k, d, r["id"]] for r in rings) <= 1)
    for r in rings:
        for d in D:
            m.Add(sum(t["households"] * x[t["id"], d] for t in by_ring[r["id"]])
                  <= sum(max(1, team_cap(teams[k], r) - slack) * y[k, d, r["id"]] for k in T))  # fmt: skip
    m.Add(sum(target_kits(t, sop) * x[t["id"], d] for t in targets for d in D) <= snap["kits"])
    if rules.get("index_day1"):
        for t in targets:
            if t["is_index"]:
                m.Add(x[t["id"], 0] == 1)
    for rule, last_day in (("floor_pct_by_day2", 1), ("floor_by_day3", 2)):
        floor = rules.get(rule) or 0
        for r in rings if floor > 0 else []:
            need = required_by_day2(r, floor)
            if need:
                m.Add(
                    sum(t["households"] * x[t["id"], d] for t in by_ring[r["id"]] for d in D if d <= last_day)
                    >= need
                )
    m.Maximize(sum(coef(t, d, sop) * x[t["id"], d] for t in targets for d in D))
    if hint:
        tidx = {tm["id"]: k for k, tm in enumerate(teams)}
        if "x" in hint:  # the plan the proof step found (see prove)
            hx, hy = hint["x"], hint["y"]
        else:
            hx = {(tid, a["day"]) for a in hint["assignments"] for tid in a["targets"]}
            hy = {(tidx[a["team_id"]], a["day"], a["ring_id"]) for a in hint["assignments"]}
        for key, var in x.items():
            m.AddHint(var, 1 if key in hx else 0)
        for key, var in y.items():
            m.AddHint(var, 1 if key in hy else 0)
    s = cp_model.CpSolver()
    s.parameters.max_time_in_seconds = time_limit_s
    s.parameters.num_workers = workers
    s.parameters.random_seed = 0
    status = s.StatusName(s.Solve(m))
    if status not in ("OPTIMAL", "FEASIBLE"):
        return {"status": status}
    ring_day: dict[tuple[str, int], list[int]] = defaultdict(list)
    for t in targets:
        for d in D:
            if s.Value(x[t["id"], d]):
                ring_day[(t["ring_id"], d)].append(t["id"])
    team_ring_day = {(k, d): r["id"] for k in T for d in D for r in rings if s.Value(y[k, d, r["id"]])}
    return {
        "status": status,
        "score": int(s.ObjectiveValue()),
        "bound": s.BestObjectiveBound(),
        "ring_day": ring_day,
        "team_ring_day": team_ring_day,
    }


def _stage2(snap: dict, ring_day: dict, team_ring_day: dict) -> tuple[dict, list[int]]:
    """Exact split of each ring-day's homes across the teams working there (tiny models)."""
    sop, teams = snap["sop"], snap["teams"]
    tmap = {t["id"]: t for t in snap["targets"]}
    rmap = {r["id"]: r for r in snap["rings"]}
    out: dict = {}
    dropped: list[int] = []
    for (rid, d), tids in ring_day.items():
        ks = [k for (k, dd), r in team_ring_day.items() if dd == d and r == rid]
        if not ks:
            dropped += tids
            continue
        if len(ks) == 1:
            out[(teams[ks[0]]["id"], d)] = (rid, list(tids))
            continue
        m = cp_model.CpModel()
        z = {(i, k): m.NewBoolVar(f"z{i}_{k}") for i in tids for k in ks}
        for i in tids:
            m.Add(sum(z[i, k] for k in ks) <= 1)
            if tmap[i]["is_index"] and d == 0:
                m.Add(sum(z[i, k] for k in ks) == 1)
        for k in ks:
            m.Add(sum(tmap[i]["households"] * z[i, k] for i in tids) <= team_cap(teams[k], rmap[rid]))
        m.Maximize(sum(coef(tmap[i], d, sop) * z[i, k] for i in tids for k in ks))
        s = cp_model.CpSolver()
        s.parameters.max_time_in_seconds = 2.0
        s.parameters.num_workers = min(4, solver_workers())
        if s.StatusName(s.Solve(m)) not in ("OPTIMAL", "FEASIBLE"):
            dropped += tids
            continue
        for k in ks:
            got = [i for i in tids if s.Value(z[i, k])]
            if got:
                out[(teams[k]["id"], d)] = (rid, got)
        dropped += [i for i in tids if not any(s.Value(z[i, k]) for k in ks)]
    return out, dropped


def _active_floor(rules: dict) -> tuple[float, int]:
    """The coverage rule in force: (fraction, deadline day). Day-2 rule wins if both are set."""
    if rules.get("floor_pct_by_day2"):
        return float(rules["floor_pct_by_day2"]), 2
    if rules.get("floor_by_day3"):
        return float(rules["floor_by_day3"]), 3
    return 0.0, 2


def diagnose(snap: dict) -> dict:
    """Why can't the rules be met? Plain numbers the officer and the Repair agent can act on."""
    sop, rules = snap["sop"], snap["rules"]
    floor, deadline = _active_floor(rules)
    tmap = defaultdict(list)
    for t in snap["targets"]:
        tmap[t["ring_id"]].append(t)
    kits_needed = 0
    hh_needed = 0
    per_ring = []
    for r in snap["rings"]:
        need_hh = required_by_day2(r, floor)
        idx = [t for t in tmap[r["id"]] if t["is_index"]] if rules.get("index_day1") else []
        idx_hh = sum(t["households"] for t in idx)
        hh = max(need_hh, idx_hh)
        kits = hh * sop["kits_per_household"] + len(idx) * (
            sop["kits_index_household"] - sop["kits_per_household"]
        )
        kits_needed += kits
        hh_needed += hh
        best_cap = max((team_cap(tm, r) for tm in snap["teams"]), default=0)
        per_ring.append(
            {
                "ring": r["label"],
                "households_needed_by_day2": hh,
                "kits_needed_at_least": kits,
                "best_team_cap_per_day": best_cap,
            }
        )
    team_days_cap = sum(
        max((team_cap(tm, r) for r in snap["rings"]), default=0) * deadline for tm in snap["teams"]
    )
    return {
        "deadline_day": deadline,  # the *_by_day2 fields below are "by the deadline day"
        "kits_available": snap["kits"],
        "kits_needed_at_least": kits_needed,
        "kits_short_by": max(0, kits_needed - snap["kits"]),
        "households_needed_by_day2": hh_needed,
        "team_capacity_by_day2_at_most": team_days_cap,
        "capacity_short_by": max(0, hh_needed - team_days_cap),
        "per_ring": per_ring,
        "note": "lower bounds: real needs can be higher because buildings are indivisible",
    }


def _base_model(snap: dict):
    """The stage-1 variables and the always-on limits (one visit per home, one ring per team-day,
    team capacity, kits). Coverage rules are added by the caller."""
    sop, horizon = snap["sop"], snap["sop"]["horizon_days"]
    targets, teams, rings = snap["targets"], snap["teams"], snap["rings"]
    m = cp_model.CpModel()
    D, T = range(horizon), range(len(teams))
    x = {(t["id"], d): m.NewBoolVar(f"x{t['id']}_{d}") for t in targets for d in D}
    y = {(k, d, r["id"]): m.NewBoolVar(f"y{k}_{d}_{r['id']}") for k in T for d in D for r in rings}
    by_ring: dict[str, list[dict]] = defaultdict(list)
    for t in targets:
        by_ring[t["ring_id"]].append(t)
        m.Add(sum(x[t["id"], d] for d in D) <= 1)
    for k in T:
        for d in D:
            m.Add(sum(y[k, d, r["id"]] for r in rings) <= 1)
    for r in rings:
        for d in D:
            m.Add(sum(t["households"] * x[t["id"], d] for t in by_ring[r["id"]])
                  <= sum(team_cap(teams[k], r) * y[k, d, r["id"]] for k in T))  # fmt: skip
    m.Add(sum(target_kits(t, sop) * x[t["id"], d] for t in targets for d in D) <= snap["kits"])
    return m, x, y, by_ring, D


def prove(snap: dict, time_limit_s: float = 4.0) -> dict:
    """Ask the solver itself why the rules fail, instead of estimating.

    1. Each ring's rules are switched on by their own yes/no "assumption". When the model is
       infeasible, CP-SAT returns a set of assumptions that cannot all hold together (an unsat core):
       the rings whose targets clash, typically because they compete for the same teams and kits.
    2. A second solve finds the highest coverage target (whole percent) that EVERY ring can reach by
       the deadline with today's teams and kits, keeping the "case's own home on day 1" rule, plus the
       solver's proven upper bound on it. The plan behind it shows, ring by ring, what is reachable.
    Returns status 'impossible' (proven), 'not_proven' (time ran out first) or 'possible'.
    """
    rules, rings = snap["rules"], snap["rings"]
    floor, deadline = _active_floor(rules)
    last_day = deadline - 1
    labels = {r["id"]: r["label"] for r in rings}
    out: dict = {"proof_status": "possible", "conflict_rings": [], "conflict_rules": []}

    # 1. unsat core over per-ring rule switches
    status, core = _core(snap, floor, last_day, time_limit_s)
    if status == "INFEASIBLE":
        out["proof_status"] = "impossible"
        out["conflict_rings"] = sorted({labels[rid] for rid, _ in core})
        out["conflict_rules"] = sorted({rule for _, rule in core})
    elif status not in ("OPTIMAL", "FEASIBLE", None):
        out["proof_status"] = "not_proven"

    # 2. the best target every ring can reach by the deadline
    if rings and any(r["hh_total"] for r in rings):
        m, x, y, by_ring, D = _base_model(snap)
        if rules.get("index_day1"):
            for t in snap["targets"]:
                if t["is_index"]:
                    m.Add(x[t["id"], 0] == 1)
        p = m.NewIntVar(0, 100, "pct")
        reach = {}
        for r in rings:
            got = sum(t["households"] * x[t["id"], d] for t in by_ring[r["id"]] for d in D if d <= last_day)
            reach[r["id"]] = got
            if r["hh_total"]:
                m.Add(100 * (got + r["hh_done"]) >= p * r["hh_total"])
        m.Maximize(p)
        s = cp_model.CpSolver()
        s.parameters.max_time_in_seconds = time_limit_s
        s.parameters.num_workers = solver_workers()
        s.parameters.random_seed = 0
        status = s.StatusName(s.Solve(m))
        if status in ("OPTIMAL", "FEASIBLE"):
            out["best_floor_pct"] = int(s.Value(p))
            out["best_floor_max_pct"] = int(s.BestObjectiveBound())
            out["best_floor_proven"] = status == "OPTIMAL"
            # the plan behind that target: the next solve starts from it instead of searching again
            out["start"] = {
                "x": {k for k, v in x.items() if s.Value(v)},
                "y": {k for k, v in y.items() if s.Value(v)},
            }
            out["per_ring_best"] = [
                {
                    "ring": r["label"],
                    "households": r["hh_total"],
                    "needed_by_deadline": required_by_day2(r, floor) + r["hh_done"] if floor else None,
                    "reachable_by_deadline": int(s.Value(reach[r["id"]])) + r["hh_done"]
                    if not isinstance(reach[r["id"]], int)
                    else r["hh_done"],
                }
                for r in rings
            ]
        elif status == "INFEASIBLE":
            # Even the day-1 rule for the cases' own homes cannot be met, whatever the target. A core
            # is only *sufficient*, so step 1 may have blamed the coverage target alone: prove the
            # index rule on its own so the officer is told the real reason.
            out["best_floor_pct"] = None
            st2, core2 = _core(snap, 0.0, last_day, time_limit_s)
            if st2 == "INFEASIBLE":
                out["proof_status"] = "impossible"
                out["conflict_rings"] = sorted({labels[rid] for rid, _ in core2}) or out["conflict_rings"]
                out["conflict_rules"] = ["index_day1"]
    if rules.get("index_day1"):
        need = sum(target_kits(t, snap["sop"]) for t in snap["targets"] if t["is_index"])
        out["index_kits_needed"] = need
        if "index_day1" in out["conflict_rules"]:
            # what blocks the cases' own homes: not enough kits for them, or not enough teams on day 1
            out["index_blocked_by"] = "kits" if need > snap["kits"] else "teams"
    return out


def _core(snap: dict, floor: float, last_day: int, time_limit_s: float) -> tuple[str | None, list]:
    """Solve with each ring's rules behind its own assumption; on INFEASIBLE return the clashing
    (ring id, rule) pairs. Status None means there was no rule to test."""
    rules, rings = snap["rules"], snap["rings"]
    m, x, _, by_ring, D = _base_model(snap)
    lits: dict[int, tuple[str, str]] = {}
    assumed = []
    for r in rings:
        if rules.get("index_day1"):
            idx = [t for t in by_ring[r["id"]] if t["is_index"]]
            if idx:
                a = m.NewBoolVar(f"idx_{r['id']}")
                for t in idx:
                    m.Add(x[t["id"], 0] == 1).OnlyEnforceIf(a)
                lits[a.Index()] = (r["id"], "index_day1")
                assumed.append(a)
        need = required_by_day2(r, floor) if floor else 0
        if need:
            a = m.NewBoolVar(f"floor_{r['id']}")
            m.Add(sum(t["households"] * x[t["id"], d] for t in by_ring[r["id"]] for d in D if d <= last_day)
                  >= need).OnlyEnforceIf(a)  # fmt: skip
            lits[a.Index()] = (r["id"], "floor")
            assumed.append(a)
    if not lits:
        return None, []
    m.AddAssumptions(assumed)
    s = cp_model.CpSolver()
    s.parameters.max_time_in_seconds = time_limit_s
    s.parameters.num_workers = 1  # the core is reliable with one worker
    s.parameters.random_seed = 0
    status = s.StatusName(s.Solve(m))
    if status != "INFEASIBLE":
        return status, []
    return status, [lits[i] for i in s.SufficientAssumptionsForInfeasibility() if i in lits]


def repair_options(snap: dict, diag: dict) -> list[dict]:
    """The ONLY fixes the Repair agent may choose from. Each is a concrete, reversible change."""
    opts = []
    if diag["kits_short_by"] > 0:
        opts.append(
            {
                "id": "request_kits",
                "change": {"kits_add": diag["kits_short_by"] + 10},
                "needs": "partner warehouse confirmation",
                "text": f"Request {diag['kits_short_by'] + 10} kits from the partner warehouse",
            }
        )
    floor, deadline = _active_floor(snap["rules"])
    key = "floor_pct_by_day2" if deadline == 2 else "floor_by_day3"
    if floor > 0:
        tot = sum(r["hh_total"] for r in snap["rings"]) or 1
        # 0.9 = slack because buildings are indivisible; both kits AND team capacity must suffice
        by_kits = (snap["kits"] * 0.9) / (tot * snap["sop"]["kits_per_household"])
        by_capacity = (diag["team_capacity_by_day2_at_most"] * 0.9) / tot
        best = diag.get("best_floor_pct")
        if best is not None and best > 0:
            # the solver found a plan that reaches this target in every ring: a tested, not estimated, repair
            new_floor, how = best / 100, "the highest target the solver found a plan for"
        else:
            new_floor = math.floor(max(0.0, min(floor, by_kits, by_capacity)) * 20) / 20  # round down to 5%
            how = "estimate from kits and team capacity"
        if new_floor >= floor > 0.05 and diag.get("proof_status") != "impossible":
            # nothing says the target is out of reach, yet no plan was finished in time: ask for a
            # little less, never leave the officer without a next step
            new_floor, how = round(floor - 0.05, 2), "no plan was finished in time at the present target"
        if 0 < new_floor < floor:
            opts.append({"id": "lower_floor", "change": {key: new_floor}, "needs": "officer override of SOP target",
                         "text": f"Lower the day-{deadline} coverage target from {floor:.0%} to {new_floor:.0%} ({how})"})  # fmt: skip
        # a later deadline only helps when the shortage is team time, never when it is kits
        cap_day3 = diag["team_capacity_by_day2_at_most"] * 1.5
        if (
            deadline == 2
            and diag["kits_short_by"] == 0
            and cap_day3 * 0.9 >= diag["households_needed_by_day2"]
        ):
            opts.append({"id": "extend_deadline", "change": {"floor_pct_by_day2": 0, "floor_by_day3": floor}, "needs": "officer override of SOP deadline",
                         "text": f"Keep the {floor:.0%} target but allow until end of day 3"})  # fmt: skip
        if diag["capacity_short_by"] > 0:
            opts.append({"id": "request_teams", "change": {}, "needs": "neighbouring district agreement (manual)", "manual": True,
                         "text": f"Ask a neighbouring district for teams: about {diag['capacity_short_by']} households short by day {deadline}"})  # fmt: skip
    if diag.get("proof_status") == "impossible" and "index_day1" in diag.get("conflict_rules", []):
        short = diag.get("index_kits_needed", 0) - snap["kits"]
        if diag.get("index_blocked_by") == "kits" and short > 0:
            kit = next((o for o in opts if o["id"] == "request_kits"), None)
            if kit is None or kit["change"]["kits_add"] < short:
                opts = [o for o in opts if o["id"] != "request_kits"]
                opts.insert(0, {"id": "request_kits", "change": {"kits_add": short}, "needs": "partner warehouse confirmation",
                                "text": f"Request {short} kits from the partner warehouse: the cases' own homes alone need "
                                        f"{diag['index_kits_needed']} and {snap['kits']} are in stock"})  # fmt: skip
    if (
        diag.get("proof_status") == "impossible"
        and "index_day1" in diag.get("conflict_rules", [])
        and diag.get("index_blocked_by") != "kits"
        and not any(o["id"] == "request_teams" for o in opts)
    ):
        rings = ", ".join(diag.get("conflict_rings", []))
        opts.append({"id": "request_teams", "change": {}, "needs": "neighbouring district agreement (manual)", "manual": True,
                     "text": f"Ask for more teams: the cases' own homes in {rings} cannot all be visited on day 1 "
                             f"with {len(snap['teams'])} team(s)"})  # fmt: skip
    return opts


def apply_option(snap: dict, option: dict) -> dict:
    s = {**snap, "rules": dict(snap["rules"])}
    ch = option["change"]
    if "kits_add" in ch:
        s["kits"] = snap["kits"] + ch["kits_add"]
    if "floor_pct_by_day2" in ch:
        s["rules"]["floor_pct_by_day2"] = ch["floor_pct_by_day2"]
    if "floor_by_day3" in ch:
        s["rules"]["floor_by_day3"] = ch["floor_by_day3"]
    return s


MAX_EXTRA_TEAMS = 12


def _with_extra(snap: dict, n: int, kits_add: int = 0) -> dict:
    """The same day with n borrowed teams, each like this district's middle team (rate and base), and more kits."""
    like = sorted(snap["teams"], key=lambda t: (t["cap"], str(t["id"])))[len(snap["teams"]) // 2]
    extra = [{**like, "id": f"extra_{i + 1}", "name": f"Extra team {i + 1}"} for i in range(n)]
    return {**snap, "teams": [*snap["teams"], *extra], "kits": snap["kits"] + kits_add}


def _least_kits(snap: dict, time_limit_s: float) -> tuple[str, int | None]:
    """Can these teams meet every rule if kits were no limit, and what is the least number of kits that does it?"""
    rules = snap["rules"]
    floor, deadline = _active_floor(rules)
    sop = snap["sop"]
    total = sum(target_kits(t, sop) for t in snap["targets"])
    # nothing after the deadline can help meet the rule, so those days are left out of the model
    m, x, _, by_ring, D = _base_model({**snap, "kits": total, "sop": {**sop, "horizon_days": deadline}})
    for t in snap["targets"] if rules.get("index_day1") else []:
        if t["is_index"]:
            m.Add(x[t["id"], 0] == 1)
    for r in snap["rings"]:
        # a building with more homes than any one team can visit in a day cannot be assigned at all
        most = max(team_cap(k, r) for k in snap["teams"])
        for t in by_ring[r["id"]]:
            if t["households"] > most:
                m.Add(sum(x[t["id"], d] for d in D) == 0)
        need = required_by_day2(r, floor) if floor else 0
        if need:
            m.Add(sum(t["households"] * x[t["id"], d] for t in by_ring[r["id"]] for d in D) >= need)
    m.Minimize(sum(target_kits(t, sop) * x[t["id"], d] for t in snap["targets"] for d in D))
    s = cp_model.CpSolver()
    s.parameters.max_time_in_seconds = time_limit_s
    s.parameters.num_workers = solver_workers()
    s.parameters.random_seed = 0
    status = s.StatusName(s.Solve(m))
    return status, int(s.ObjectiveValue()) if status in ("OPTIMAL", "FEASIBLE") else None


def what_it_takes(snap: dict, time_limit_s: float = 25.0) -> dict:
    """The least help that makes the SOP's own goal possible: fewest extra teams first, then fewest extra kits.

    Every smaller number of teams is PROVEN not enough (the solver returns INFEASIBLE even with unlimited kits).
    The answer is then tried for real: a full plan is made with it and must pass the independent checker.
    `teams_at_least` is the proven minimum. `extra_teams` is the number that was tested and works. When they differ
    (whole buildings did not split between that few teams, or time ran out), `teams_proven` is False.
    """
    from ringfence import checker

    t0 = time.perf_counter()
    floor, deadline = _active_floor(snap["rules"])
    out = {"goal_pct": round(100 * floor), "deadline_day": deadline, "teams_now": len(snap["teams"]), "kits_now": snap["kits"],
           "teams_at_least": 0, "extra_teams": None, "extra_kits": None, "teams_proven": True, "kits_proven": False, "tested": False,
           "assumption": "an extra team works like this district's middle team and starts from the same base"}  # fmt: skip
    if not snap["teams"] or not snap["targets"]:
        return {**out, "teams_proven": False, "status": "nothing_to_answer"}

    def left():
        return time_limit_s - (time.perf_counter() - t0)

    for n in range(MAX_EXTRA_TEAMS + 1):
        if left() < 1:
            break
        more = _with_extra(snap, n)
        status, kits = _least_kits(more, min(8.0, left()))
        if status == "INFEASIBLE":
            if out["teams_proven"]:
                out["teams_at_least"] = n + 1
            continue
        add = None if kits is None else max(0, kits - snap["kits"])
        for spare in (
            (0, 10, 40) if kits is not None else ()
        ):  # exact kits can leave no room to share out buildings
            if left() < 1 or (spare and kits + spare <= snap["kits"]):
                continue
            trial = _with_extra(snap, n, max(0, kits + spare - snap["kits"]))
            plan = plan_cpsat(trial, time_limit_s=max(2.0, min(6.0, left())), hint=plan_greedy(trial))
            if plan["solver_status"] in ("OPTIMAL", "FEASIBLE") and checker.check_plan(trial, plan)["ok"]:
                add = trial["kits"] - snap["kits"]
                out.update(extra_teams=n, extra_kits=add, tested=True, status="answered",
                           kits_proven=add == 0 or (status == "OPTIMAL" and spare == 0))  # fmt: skip
                break
        if out["tested"]:
            break
        out["teams_proven"] = False  # not proven too few, but no checked plan either: try one more team
    else:
        out["status"] = "more_than_limit"
    out.setdefault("status", "not_answered_in_time")
    out["solve_s"] = round(time.perf_counter() - t0, 2)
    return out
