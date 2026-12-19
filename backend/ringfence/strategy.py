"""Response shape: Ring, Cluster or Grid. Deterministic; no LLM here.

The CATI review (Dunoyer, Ratnayake et al., PLOS NTD 2025) advises a case-cluster or grid
approach instead of household rings in "densely populated urban areas with high case-loads and
overwhelmed response capacity". RingFence measures those three conditions as three lights:

  density   buildings per km2 in the grid cells that hold recent cases (real building map)
  caseload  cases reported in the last N response days, located or still waiting for a pin
  capacity  can today's teams and kits meet the day-2 target? (planner.diagnose; a proven
            infeasible plan, if one exists, also turns it red)

0-2 red lights -> Ring (or Cluster when recent cases sit close together); 3 red -> Grid.
The thresholds are RingFence DEFAULTS, not official GTFCC rules; a district can change them in
its SOP under "strategy".

Cluster and grid plans are made by the SAME planner and verified by the SAME independent checker
as ring plans: a cluster or a grid cell is just another zone of buildings.
"""

from __future__ import annotations

import math
import sqlite3
import time
from collections import defaultdict

from ringfence import checker, geo, planner
from ringfence.db import get_setting, one, rows

DEFAULTS = {
    "density_red_per_km2": 2500,
    "caseload_red": 8,
    "window_days": 7,
    "cluster_link_m": 300,  # two cases closer than 2 ring radii share streets
    "grid_cell_m": 250,
    "grid_max_cells": 12,
}

SOURCE = "Dunoyer, Ratnayake et al., PLOS NTD 2025 (review of 18 CATI responses), Discussion"


def settings(sop: dict) -> dict:
    return {**DEFAULTS, **(sop.get("strategy") or {})}


# ---- inputs ------------------------------------------------------------------------------------


def recent_cases(conn: sqlite3.Connection, district_id: str, window_days: int) -> list[dict]:
    """Located, non-rejected, non-duplicate cases reported in the last window. Cases with no
    recorded day (older seeds) count as day 0."""
    today = int(get_setting(conn, "clock_day", "0"))
    return rows(
        conn,
        "SELECT id, label, lat, lon, coalesce(day_index, 0) AS day FROM cases"
        " WHERE district_id=? AND deleted_at IS NULL AND lat IS NOT NULL"
        " AND status NOT IN ('rejected') AND duplicate_of IS NULL"
        " AND coalesce(day_index, 0) > ? ORDER BY reported_at",
        (district_id, today - window_days),
    )


def recent_case_count(conn: sqlite3.Connection, district_id: str, window_days: int) -> tuple[int, int]:
    """(all recent cases, of which still waiting for a pin). Caseload counts cases whether or not they
    are located yet: a case without a pin is still a case the teams must reach."""
    today = int(get_setting(conn, "clock_day", "0"))
    r = one(
        conn,
        "SELECT count(*) AS n, coalesce(sum(lat IS NULL),0) AS unpinned FROM cases"
        " WHERE district_id=? AND deleted_at IS NULL AND status NOT IN ('rejected') AND duplicate_of IS NULL"
        " AND coalesce(day_index, 0) > ?",
        (district_id, today - window_days),
    )
    return r["n"], r["unpinned"]


def _cell_of(lat: float, lon: float, lat0: float, cell_m: float) -> tuple[int, int]:
    """Grid index on a local metric grid anchored at the equator-ward origin; stable per district."""
    kx = 111_320 * math.cos(math.radians(lat0))
    return (math.floor(lat * 110_540 / cell_m), math.floor(lon * kx / cell_m))


def _cell_box(ij: tuple[int, int], lat0: float, cell_m: float) -> tuple[float, float, float, float]:
    kx = 111_320 * math.cos(math.radians(lat0))
    i, j = ij
    s, n = i * cell_m / 110_540, (i + 1) * cell_m / 110_540
    w, e = j * cell_m / kx, (j + 1) * cell_m / kx
    return s, w, n, e


def _buildings_in_box(conn, district_id, box) -> list[dict]:
    s, w, n, e = box
    return rows(
        conn,
        "SELECT id, lat, lon, area_m2 FROM buildings WHERE district_id=? AND lat >= ? AND lat < ?"
        " AND lon >= ? AND lon < ?",
        (district_id, s, n, w, e),
    )


def clusters(cases: list[dict], link_m: float) -> list[list[dict]]:
    """Connected groups of cases: two cases are linked when closer than link_m."""
    parent = list(range(len(cases)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i in range(len(cases)):
        for j in range(i + 1, len(cases)):
            if geo.metres(cases[i]["lat"], cases[i]["lon"], cases[j]["lat"], cases[j]["lon"]) <= link_m:
                parent[find(i)] = find(j)
    groups = defaultdict(list)
    for i, c in enumerate(cases):
        groups[find(i)].append(c)
    return sorted(groups.values(), key=lambda g: (-len(g), g[0]["label"]))


def hot_cells(conn, district_id: str, cases: list[dict], st: dict) -> list[dict]:
    """Grid cells that hold at least one recent case, most cases first."""
    if not cases:
        return []
    lat0 = sum(c["lat"] for c in cases) / len(cases)
    by_cell = defaultdict(list)
    for c in cases:
        by_cell[_cell_of(c["lat"], c["lon"], lat0, st["grid_cell_m"])].append(c)
    out = []
    for ij, cs in by_cell.items():
        box = _cell_box(ij, lat0, st["grid_cell_m"])
        out.append(
            {"ij": ij, "box": box, "cases": cs, "buildings": _buildings_in_box(conn, district_id, box)}
        )
    out.sort(key=lambda c: (-len(c["cases"]), -len(c["buildings"])))
    for k, c in enumerate(out, start=1):
        c["label"] = f"G{k}"
    return out[: st["grid_max_cells"]]


# ---- the three lights --------------------------------------------------------------------------


def assess(conn: sqlite3.Connection, district_id: str, snap: dict | None = None) -> dict:
    from ringfence import services  # local import: services imports many modules

    snap = snap or services.snapshot(conn, district_id)
    st = settings(snap["sop"])
    cases = recent_cases(conn, district_id, st["window_days"])
    n_recent, n_unpinned = recent_case_count(conn, district_id, st["window_days"])
    cells = hot_cells(conn, district_id, cases, st)
    cell_km2 = (st["grid_cell_m"] / 1000) ** 2
    n_b = sum(len(c["buildings"]) for c in cells)
    density = round(n_b / (len(cells) * cell_km2)) if cells else 0

    diag = planner.diagnose(snap) if snap["rings"] else None
    latest = conn.execute(
        "SELECT status FROM plans WHERE district_id=? ORDER BY created_at DESC, rowid DESC LIMIT 1",
        (district_id,),
    ).fetchone()
    proven = bool(latest and latest["status"] == "infeasible")
    short_hh = diag["capacity_short_by"] if diag else 0
    short_kits = diag["kits_short_by"] if diag else 0
    cap_red = proven or short_hh > 0 or short_kits > 0

    lights = [
        {
            "key": "density",
            "label": "Dense area",
            "red": density >= st["density_red_per_km2"],
            "value": density,
            "unit": "buildings per km²",
            "threshold": st["density_red_per_km2"],
            "detail": f"{n_b} mapped buildings in {len(cells)} grid cell(s) of {st['grid_cell_m']} m with recent cases",
        },
        {
            "key": "caseload",
            "label": "High caseload",
            "red": n_recent >= st["caseload_red"],
            "value": n_recent,
            "unit": f"cases reported in the last {st['window_days']} days",
            "threshold": st["caseload_red"],
            "detail": (", ".join(c["label"] for c in cases[:20]) or "none located")
            + (f"; plus {n_unpinned} still waiting for a pin" if n_unpinned else ""),
        },
        {
            "key": "capacity",
            "label": "Capacity overwhelmed",
            "red": cap_red,
            "value": short_hh,
            "unit": "homes short of the day-2 target",
            "threshold": 1,
            "detail": (
                ("The solver PROVED the current rules cannot be met. " if proven else "")
                + (
                    f"Needed by day 2: {diag['households_needed_by_day2']} homes, {diag['kits_needed_at_least']} kits. "
                    f"Available: at most {diag['team_capacity_by_day2_at_most']} homes, {diag['kits_available']} kits."
                    if diag
                    else "No open rings."
                )
            ),
        },
    ]
    reds = sum(1 for lt in lights if lt["red"])
    groups = clusters(cases, st["cluster_link_m"])
    multi = [g for g in groups if len(g) >= 2]
    if reds == 3:
        mode = "grid"
        reason = ("All three conditions hold: dense area, high caseload, capacity overwhelmed. "
                  "The CATI review advises a case-cluster or grid approach here instead of household rings.")  # fmt: skip
    elif multi:
        mode = "cluster"
        reason = (f"{len(multi)} group(s) of cases lie within {st['cluster_link_m']} m of each other. "
                  "Planning each group as one zone stops teams being split across rings that share streets.")  # fmt: skip
    else:
        mode = "ring"
        reason = "Scattered cases: one ring per case (CATI), as recommended for early, scattered cases."
    if reds == 2 and mode != "grid":
        reason += " Two of the three grid conditions are red: watch the third."
    return {
        "mode": mode,
        "reason": reason,
        "red_lights": reds,
        "lights": lights,
        "clusters": [
            {
                "label": f"K{k}",
                "cases": [c["label"] for c in g],
                "lat": round(sum(c["lat"] for c in g) / len(g), 6),
                "lon": round(sum(c["lon"] for c in g) / len(g), 6),
            }
            for k, g in enumerate(multi, start=1)
        ],  # fmt: skip
        "grid_cells": [_cell_geo(c) for c in cells],
        "supply": supply_truth(snap),
        "settings": st,
        "source": SOURCE,
        "note": "Thresholds are RingFence defaults, not official GTFCC rules. The officer decides.",
    }


def _cell_geo(c: dict) -> dict:
    s, w, n, e = c["box"]
    return {
        "label": c["label"],
        "cases": [x["label"] for x in c["cases"]],
        "buildings": len(c["buildings"]),
        "polygon": [[w, s], [e, s], [e, n], [w, n], [w, s]],
        "lat": round((s + n) / 2, 6),
        "lon": round((w + e) / 2, 6),
    }


# ---- supply truth ------------------------------------------------------------------------------


def supply_truth(snap: dict) -> dict:
    """Two numbers, as the Nigeria CATI study reported them: homes the teams could VISIT, and homes
    that would get the FULL package (kits). A home is only planned when its kits are counted, so
    the gap between the two is the kit shortage, visible before anyone leaves."""
    sop = snap["sop"]
    if not snap["rings"]:
        return {"open_households": 0, "kits_in_stock": snap["kits"], "note": "No open rings."}
    with_kits = planner.plan_greedy(snap)
    no_kit_limit = planner.plan_greedy({**snap, "kits": 10**9})
    open_hh = sum(t["households"] for t in snap["targets"])
    kits_all = sum(planner.target_kits(t, sop) for t in snap["targets"])
    diag = planner.diagnose(snap)
    tmap = defaultdict(list)
    for t in snap["targets"]:
        tmap[t["ring_id"]].append(t)
    per_ring = [
        {"ring": r["label"], "households_open": sum(t["households"] for t in tmap[r["id"]]),
         "kits_for_all": sum(planner.target_kits(t, sop) for t in tmap[r["id"]])}
        for r in snap["rings"]
    ]  # fmt: skip
    visit_hh = no_kit_limit.get("households", 0)
    full_hh = with_kits.get("households", 0)
    return {
        "open_households": open_hh,
        "kits_in_stock": snap["kits"],
        "horizon_days": sop["horizon_days"],
        "homes_teams_can_visit": visit_hh,
        "homes_with_full_package": full_hh,
        "full_package_pct_of_visits": round(100 * full_hh / visit_hh, 1) if visit_hh else 100.0,
        "homes_without_kits": max(0, visit_hh - full_hh),
        "resupply_request": {
            "kits_short_for_day2_target": diag["kits_short_by"],
            "kits_short_for_all_open_homes": max(0, kits_all - snap["kits"]),
            "kits_needed_for_all_open_homes": kits_all,
            "per_ring": per_ring,
        },
        "method": "greedy plans with and without the kit limit (fast estimate; the approved plan is the solver's)",
        "note": "RingFence cannot create kits. It shows the shortage on day 0 instead of at the door.",
    }


# ---- plans for each shape ----------------------------------------------------------------------


def _zone_snap(snap: dict, zones: list[dict]) -> dict:
    """A snapshot where each zone (cluster or grid cell) plays the part of a ring."""
    return {**snap, "rings": [z["ring"] for z in zones], "targets": [t for z in zones for t in z["targets"]]}


def cluster_zones(snap: dict, groups_by_ring: dict[str, str]) -> list[dict]:
    """Merge open rings that belong to one case cluster into one zone."""
    rings = {r["id"]: r for r in snap["rings"]}
    members = defaultdict(list)
    for rid in rings:
        members[groups_by_ring.get(rid, rid)].append(rings[rid])
    zones = []
    for zid, rs in sorted(members.items()):
        ring = {
            "id": f"zone-{zid}",
            "label": "+".join(r["label"] for r in rs) if len(rs) > 1 else rs[0]["label"],
            "lat": sum(r["lat"] for r in rs) / len(rs),
            "lon": sum(r["lon"] for r in rs) / len(rs),
            "hh_total": sum(r["hh_total"] for r in rs),
            "hh_done": sum(r["hh_done"] for r in rs),
        }
        ids = {r["id"] for r in rs}
        targets = [{**t, "ring_id": ring["id"]} for t in snap["targets"] if t["ring_id"] in ids]
        zones.append({"ring": ring, "targets": targets, "members": sorted(ids)})
    return zones


def grid_zones(snap: dict, cells: list[dict], cases_by_cell: dict) -> list[dict]:
    sop = snap["sop"]
    zones = []
    for c in cells:
        s, w, n, e = c["box"]
        lat, lon = (s + n) / 2, (w + e) / 2
        targets = []
        for b in c["buildings"]:
            d = min(geo.metres(x["lat"], x["lon"], b["lat"], b["lon"]) for x in cases_by_cell[c["label"]])
            targets.append({
                "id": f"b{b['id']}", "ring_id": f"cell-{c['label']}", "dist_m": round(d, 1),
                "households": geo.households_estimate(b["area_m2"], sop["m2_per_household"]),
                "is_index": 1 if d <= 25 else 0,
            })  # fmt: skip
        # only the nearest building to each case is its index home
        idx_seen = set()
        for t in sorted(targets, key=lambda t: t["dist_m"]):
            if t["is_index"] and len(idx_seen) < len(cases_by_cell[c["label"]]):
                idx_seen.add(t["id"])
            else:
                t["is_index"] = 0
        hh = sum(t["households"] for t in targets)
        zones.append({"ring": {"id": f"cell-{c['label']}", "label": c["label"], "lat": lat, "lon": lon,
                               "hh_total": hh, "hh_done": 0}, "targets": targets})  # fmt: skip
    return zones


def _run(snap: dict, time_limit_s: float) -> dict:
    t0 = time.perf_counter()
    greedy = planner.plan_greedy(snap)
    plan = planner.plan_cpsat(snap, time_limit_s=time_limit_s, hint=greedy)
    if (
        plan["solver_status"] not in ("OPTIMAL", "FEASIBLE")
        and greedy["assignments"]
        and planner.rules_ok(snap, greedy)
    ):
        plan = {**greedy, "solver_status": "FEASIBLE", "method": "greedy_fallback"}
    check = (
        checker.check_plan(snap, plan) if plan["assignments"] else {"ok": False, "violations": ["empty plan"]}
    )
    tmap = {t["id"]: t for t in snap["targets"]}
    by2 = sum(tmap[i]["households"] for a in plan["assignments"] if a["day"] <= 1 for i in a["targets"])
    total = sum(t["households"] for t in snap["targets"])
    zones = defaultdict(int)
    for a in plan["assignments"]:
        zones[a["ring_id"]] += sum(tmap[i]["households"] for i in a["targets"])
    labels = {r["id"]: r["label"] for r in snap["rings"]}
    return {
        "zones": len(snap["rings"]),
        "households_in_zones": total,
        "households_planned": plan.get("households", 0),
        "households_by_day2": by2,
        "kits_used": plan.get("kits_used", 0),
        "team_days": len(plan["assignments"]),
        "solver_status": plan.get("solver_status"),
        "method": plan.get("method"),
        "checker_ok": bool(check.get("ok")),
        "checker_violations": check.get("violations", [])[:5],
        "per_zone": [{"zone": labels[k], "households_planned": v} for k, v in sorted(zones.items(), key=lambda kv: labels[kv[0]])],
        "seconds": round(time.perf_counter() - t0, 2),
    }  # fmt: skip


def cluster_groups(
    conn: sqlite3.Connection, district_id: str, window_days: int, link_m: float
) -> dict[str, str]:
    """ring id -> cluster key, for rings whose cases fall in one case cluster (cases within link_m)."""
    cases = recent_cases(conn, district_id, window_days)
    ring_of_case = {
        r["case_id"]: r["id"]
        for r in rows(conn, "SELECT id, case_id FROM rings WHERE district_id=?", (district_id,))
    }
    groups_by_ring = {}
    for k, g in enumerate(clusters(cases, link_m)):
        for c in g:
            if c["id"] in ring_of_case:
                groups_by_ring[ring_of_case[c["id"]]] = f"k{k}"
    return groups_by_ring


def cluster_snapshot(conn: sqlite3.Connection, district_id: str, snap: dict) -> dict:
    """The snapshot re-cut into clusters: rings whose cases are close become ONE zone that teams
    work as one area. Targets keep their real ids (they are the same doors), so the plan can be
    approved and dispatched like a ring plan. snap["zones"] maps each zone to its member rings."""
    st = settings(snap["sop"])
    zones = cluster_zones(snap, cluster_groups(conn, district_id, st["window_days"], st["cluster_link_m"]))
    out = _zone_snap(snap, zones)
    out["zones"] = {z["ring"]["id"]: {"label": z["ring"]["label"], "ring_ids": z["members"]} for z in zones}
    return out


def compare(conn: sqlite3.Connection, district_id: str, time_limit_s: float = 4.0) -> dict:
    """Plan the same teams and kits three ways and check each plan independently.
    No hard coverage rules here, so the three shapes are compared on what they REACH with the same
    teams and kits, not on whether one rule can be met (that is the proof's job). Index homes still
    weigh 3x in the objective, as in every RingFence plan."""
    from ringfence import services

    base = services.snapshot(conn, district_id)
    a = assess(conn, district_id, base)
    st = a["settings"]
    rules = {"index_day1": False, "floor_pct_by_day2": 0}
    out = {"recommended": a["mode"], "reason": a["reason"], "rules": rules, "shapes": {}}

    ring_snap = {**base, "rules": rules}
    out["shapes"]["ring"] = _run(ring_snap, time_limit_s) if base["rings"] else None

    cases = recent_cases(conn, district_id, st["window_days"])
    groups_by_ring = cluster_groups(conn, district_id, st["window_days"], st["cluster_link_m"])
    zones = cluster_zones(ring_snap, groups_by_ring) if base["rings"] else []
    out["shapes"]["cluster"] = _run(_zone_snap(ring_snap, zones), time_limit_s) if zones else None

    cells = hot_cells(conn, district_id, cases, st)
    gz = grid_zones(ring_snap, cells, {c["label"]: c["cases"] for c in cells})
    gsnap = _zone_snap(ring_snap, gz)
    out["shapes"]["grid"] = _run(gsnap, time_limit_s) if gz else None
    out["grid_cells"] = [_cell_geo(c) for c in cells]
    out["note"] = ("Same teams, same kits, same solver, same independent checker for every shape. "
                   "Households are ESTIMATES from footprint area. A grid cell covers every mapped building in it, "
                   "so it reaches more homes far from cases; rings reach the homes nearest each case.")  # fmt: skip
    return out
