"""Independent plan checker. Imports NOTHING from planner.py or geo.py on purpose:
distance, capacity, kits, rules and score are re-implemented here from the raw snapshot,
so a bug in the solver code cannot also hide the same bug in the check.
"""

from __future__ import annotations

import math
from collections import Counter, defaultdict


def _haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6_371_000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def _cap(team: dict, ring: dict) -> int:
    travel = _haversine_m(team["lat"], team["lon"], ring["lat"], ring["lon"])
    return max(5, team["cap"] - round(travel / 100))


def _kits(t: dict, sop: dict) -> int:
    return t["households"] * sop["kits_per_household"] + (
        sop["kits_index_household"] - sop["kits_per_household"] if t["is_index"] else 0
    )


def _score(t: dict, day: int, sop: dict) -> int:
    w = (3.0 if t["is_index"] else 1.0 / (1.0 + t["dist_m"] / 50.0)) * t["households"]
    return int(round(1000 * w * sop["day_value"][day]))


def check_plan(snap: dict, plan: dict) -> dict:
    sop, rules = snap["sop"], snap["rules"]
    tmap = {t["id"]: t for t in snap["targets"]}
    teams = {t["id"]: t for t in snap["teams"]}
    rings = {r["id"]: r for r in snap["rings"]}
    v: list[str] = []

    seen = Counter(tid for a in plan["assignments"] for tid in a["targets"])
    v += [f"target {tid} planned {n} times" for tid, n in seen.items() if n > 1]
    v += [f"target {tid} is not an open target" for tid in seen if tid not in tmap]
    team_days = Counter((a["team_id"], a["day"]) for a in plan["assignments"])
    v += [f"team {k[0]} has {n} rings on day {k[1] + 1}" for k, n in team_days.items() if n > 1]

    kits = 0
    hh_by_ring_day: dict[tuple[str, int], int] = defaultdict(int)
    score = 0
    for a in plan["assignments"]:
        if a["team_id"] not in teams:
            v.append(f"unknown team {a['team_id']}")
            continue
        if a["ring_id"] not in rings:
            v.append(f"unknown ring {a['ring_id']}")
            continue
        if not 0 <= a["day"] < sop["horizon_days"]:
            v.append(f"day {a['day']} outside horizon")
            continue
        load = 0
        for tid in a["targets"]:
            t = tmap.get(tid)
            if t is None:
                continue
            if t["ring_id"] != a["ring_id"]:
                v.append(f"target {tid} is not in ring {rings[a['ring_id']]['label']}")
            load += t["households"]
            kits += _kits(t, sop)
            score += _score(t, a["day"], sop)
            hh_by_ring_day[(t["ring_id"], a["day"])] += t["households"]
        cap = _cap(teams[a["team_id"]], rings[a["ring_id"]])
        if load > cap:
            v.append(f"{teams[a['team_id']]['name']} day {a['day'] + 1}: {load} households > capacity {cap}")

    if kits > snap["kits"]:
        v.append(f"kits {kits} > stock {snap['kits']}")
    if rules.get("index_day1"):
        day1 = {tid for a in plan["assignments"] if a["day"] == 0 for tid in a["targets"]}
        for t in snap["targets"]:
            if t["is_index"] and t["id"] not in day1:
                v.append(f"index building {t['id']} not visited on day 1")
    for rule, last_day in (("floor_pct_by_day2", 1), ("floor_by_day3", 2)):
        floor = rules.get(rule) or 0
        if floor <= 0:
            continue
        for r in snap["rings"]:
            need = max(0, math.ceil(floor * r["hh_total"]) - r["hh_done"])
            got = sum(hh_by_ring_day[(r["id"], d)] for d in range(last_day + 1))
            if got < need:
                v.append(
                    f"{r['label']}: {got} households by day {last_day + 1} < required {need} ({floor:.0%})"
                )

    claimed = {"kits_used": plan.get("kits_used"), "score": plan.get("score")}
    recomputed = {"kits_used": kits, "score": score}
    if claimed != recomputed:
        v.append(f"plan claims {claimed} but checker recomputed {recomputed}")
    return {"ok": not v, "violations": v, "recomputed": recomputed}
