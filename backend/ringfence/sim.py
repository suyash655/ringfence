"""SIMULATED, UNCALIBRATED outbreak model used only to compare plans with each other.

Every number below is a DEMO ASSUMPTION, not an epidemiological estimate:
  - daily infection hazard per household = BASE_HAZARD x (3 for the case's home, else 1/(1+d/50))
  - a protected household's hazard drops by EFFICACY from the day after the visit
  - each team-day completes a random 70-100% of its list (seeded), the rest is missed that day
The output is "expected cases over 7 days" per plan. It ranks plans; it does not predict outbreaks.
"""

from __future__ import annotations

import random
import statistics

from ringfence import checker, planner

BASE_HAZARD = 0.004
EFFICACY = 0.5
DAYS = 7
RUNS = 200
LABEL = "SIMULATED, UNCALIBRATED (demo assumptions)"


def _expected_cases(snap: dict, plan: dict, seed: int) -> float:
    rng = random.Random(seed)  # noqa: S311 (seeded simulation, not security)
    protected_from: dict[int, int] = {}
    for a in sorted(plan["assignments"], key=lambda a: (a["day"], a["team_id"])):
        done = int(len(a["targets"]) * rng.uniform(0.7, 1.0) + 0.5)
        for tid in a["targets"][:done]:
            protected_from.setdefault(tid, a["day"] + 1)
    total = 0.0
    for t in snap["targets"]:
        h = BASE_HAZARD * (3.0 if t["is_index"] else 1.0 / (1.0 + t["dist_m"] / 50.0))
        p = protected_from.get(t["id"], DAYS + 1)
        days_unprotected = min(DAYS, p)
        total += t["households"] * h * (days_unprotected + (DAYS - days_unprotected) * (1 - EFFICACY))
    return total


def simulate(snap: dict, plans: dict[str, dict]) -> dict:
    out = {}
    raw: dict[str, list[float]] = {}
    for name, plan in plans.items():
        vals = [_expected_cases(snap, plan, s) for s in range(RUNS)]
        raw[name] = list(vals)  # same seeds for every plan: paired comparison
        vals = sorted(vals)
        out[name] = {
            "expected_cases_mean": round(statistics.mean(vals), 2),
            "p5": round(vals[int(0.05 * RUNS)], 2),
            "p95": round(vals[int(0.95 * RUNS)], 2),
        }
    no_action = {"assignments": []}
    out["no_action"] = {"expected_cases_mean": round(_expected_cases(snap, no_action, 0), 2)}
    paired = {}
    if "cpsat" in raw and "sop_split" in raw:
        d = [a - b for a, b in zip(raw["cpsat"], raw["sop_split"], strict=True)]
        paired["cpsat_minus_sop_split"] = {
            "mean": round(statistics.mean(d), 4),
            "se": round(statistics.stdev(d) / len(d) ** 0.5, 4) if len(d) > 1 else 0.0,
        }
    return {"label": LABEL, "runs": RUNS, "results": out, "paired": paired}


MARGIN = 0.01  # differences under 1% of the reference count as "no worse" (demo rule)


def veto(sim: dict, chosen: str = "cpsat", reference: str = "sop_split") -> dict:
    """Veto the chosen plan if it is CLEARLY worse than the SOP default: the paired difference
    (same random seeds) must exceed 2 standard errors AND 1% of the reference. A plain
    "mean is higher" rule vetoed equal plans on Monte Carlo noise (1.85 vs 1.84, found by the
    red-team runner)."""
    r = sim["results"]
    c, ref = r[chosen]["expected_cases_mean"], r[reference]["expected_cases_mean"]
    pd = (sim.get("paired") or {}).get(f"{chosen}_minus_{reference}")
    if pd is None:
        diff, se = c - ref, 0.0
    else:
        diff, se = pd["mean"], pd["se"]
    threshold = 2 * se + MARGIN * ref
    return {"vetoed": diff > threshold, "chosen": c, "reference": ref, "difference": round(diff, 4), "threshold": round(threshold, 4),
            "rule": f"veto if {chosen} - {reference} > 2 SE + {MARGIN:.0%} of {reference} (paired, same seeds)"}  # fmt: skip


def perturbation_tests(snap: dict, plan: dict) -> list[dict]:
    """How fragile is the plan? Re-plans use the fast greedy heuristic (labelled)."""
    tests = []
    base_hh = plan.get("households", 0) or 1
    for tm in snap["teams"]:
        s = {**snap, "teams": [t for t in snap["teams"] if t["id"] != tm["id"]]}
        p = planner.plan_greedy(s)
        rules_ok = not [v for v in checker.check_plan(s, p)["violations"] if "required" in v or "index" in v]
        tests.append(
            {
                "test": f"{tm['name']} unavailable",
                "households_kept_pct": round(100 * p.get("households", 0) / base_hh, 1),
                "greedy_replan_meets_rules": rules_ok,
                "replanned_with": "greedy (ignores SOP rules)",
            }
        )
    s = {**snap, "kits": int(snap["kits"] * 0.9)}
    p = planner.plan_greedy(s)
    tests.append(
        {
            "test": "10% fewer kits",
            "households_kept_pct": round(100 * p.get("households", 0) / base_hh, 1),
            "greedy_replan_meets_rules": checker.check_plan(s, p)["ok"],
            "replanned_with": "greedy (ignores SOP rules)",
        }
    )
    # household estimates 20% too low: does THIS plan overload any team-day?
    s = {
        **snap,
        "targets": [{**t, "households": max(1, round(t["households"] * 1.2))} for t in snap["targets"]],
    }
    over = [
        v
        for v in checker.check_plan(s, {**plan, "kits_used": None, "score": None})["violations"]
        if "capacity" in v
    ]
    tests.append(
        {
            "test": "households 20% above estimate",
            "overloaded_team_days": len(over),
            "plan_still_fits": not over,
            "replanned_with": "none (same plan)",
        }
    )
    return tests
