"""Domain services used by the API and by agent tools. Deterministic; no LLM here."""

from __future__ import annotations

import json
import logging
import re
import sqlite3
from datetime import UTC, datetime, timedelta

from ringfence import approvals, checker, geo, planner, sim
from ringfence.db import dumps, get_setting, new_id, now, one, rows
from ringfence.geo import sop as load_sop

log = logging.getLogger("ringfence")  # the app's structured JSON log (ringfence.web)


SHAPES = ("ring", "cluster")


def snapshot(
    conn: sqlite3.Connection, district_id: str, rules: dict | None = None, shape: str = "ring"
) -> dict:
    """What the planner sees. shape="cluster" re-cuts the open rings into case clusters (see
    strategy.cluster_snapshot); the doors are the same, only the areas teams work change."""
    snap = _ring_snapshot(conn, district_id, rules)
    if shape == "cluster" and snap["rings"]:
        from ringfence import strategy

        return strategy.cluster_snapshot(conn, district_id, snap)
    return snap


def _ring_snapshot(conn: sqlite3.Connection, district_id: str, rules: dict | None = None) -> dict:
    s = load_sop(conn, district_id)
    open_rings = rows(
        conn,
        "SELECT r.id, r.label, r.lat, r.lon,"
        " (SELECT coalesce(sum(households),0) FROM targets t WHERE t.ring_id=r.id) AS hh_total,"
        " (SELECT coalesce(sum(households),0) FROM targets t WHERE t.ring_id=r.id AND t.status='done') AS hh_done"
        " FROM rings r WHERE r.district_id=? AND r.deleted_at IS NULL AND r.state NOT IN ('closed','watching','covered')"
        " ORDER BY r.created_at, r.label",
        (district_id,),
    )
    ring_ids = [r["id"] for r in open_rings]
    targets = []
    if ring_ids:
        q = ",".join("?" * len(ring_ids))
        targets = rows(
            conn,
            f"SELECT id, ring_id, dist_m, households, is_index FROM targets WHERE ring_id IN ({q})"  # noqa: S608
            " AND status IN ('pending','assigned','locked') ORDER BY id",
            ring_ids,
        )
    teams = rows(
        conn,
        "SELECT id, name, base_lat AS lat, base_lon AS lon, homes_per_day AS cap FROM teams"
        " WHERE district_id=? AND active=1 AND deleted_at IS NULL ORDER BY id",
        (district_id,),
    )
    kits = one(conn, "SELECT qty FROM stock WHERE district_id=? AND item='hygiene_kit'", (district_id,))[
        "qty"
    ]
    base_rules = {
        "index_day1": bool(s.get("index_day1", True)),
        "floor_pct_by_day2": float(s.get("day2_floor_pct", 0)),
    }
    return {
        "district_id": district_id,
        "day_index": int(get_setting(conn, "clock_day", "0")),
        "sop": s,
        "rules": {**base_rules, **(rules or {})},
        "kits": kits,
        "rings": open_rings,
        "teams": teams,
        "targets": targets,
    }


def solve(snap: dict, time_limit_s: float = 20.0) -> dict:
    """CP-SAT warm-started from greedy, plus the baselines, all checked independently."""
    greedy = planner.plan_greedy(snap)
    plans = {
        "cpsat": planner.plan_cpsat(snap, time_limit_s=time_limit_s, hint=snap.get("start") or greedy),
        "greedy": greedy,
        "fcfs": planner.plan_fcfs(snap),
        "sop_split": planner.plan_sop_split(snap),
    }
    if (
        plans["cpsat"]["solver_status"] == "UNKNOWN"
        and greedy["assignments"]
        and planner.rules_ok(snap, greedy)
    ):
        # The solver ran out of time before finding a plan, but the greedy plan already meets every
        # rule: use it (the checker still verifies it) rather than leave the officer with nothing.
        plans["cpsat"] = {**greedy, "method": "greedy_fallback", "solver_status": "FEASIBLE",
                          "solve_s": plans["cpsat"].get("solve_s"), "bound": None, "gap_pct": None,
                          "fallback": "solver time limit reached; the greedy plan meets every rule"}  # fmt: skip
    feasible = plans["cpsat"]["solver_status"] in ("OPTIMAL", "FEASIBLE")
    checks = {name: checker.check_plan(snap, p) for name, p in plans.items()} if feasible else {}
    out = {"feasible": feasible, "plans": plans, "checks": checks}
    if not feasible:
        diag = planner.diagnose(snap)
        # Up to 10 s per proof, not a quarter of the limit: on a slow computer with 29 rings a quarter was too short to
        # find the coverage target that IS reachable, and the officer was left with no plan at all.
        diag.update(planner.prove(snap, time_limit_s=min(10.0, max(5.0, time_limit_s))))
        if plans["cpsat"]["solver_status"] == "INFEASIBLE":
            diag["proof_status"] = (
                "impossible"  # the main solve proved it, even if the second proof ran out of time
            )
        out["start"] = diag.pop("start", None)  # a plan, not a diagnosis: kept out of the saved record
        out["diagnosis"] = diag
        out["repair_options"] = planner.repair_options(snap, diag)
    return out


def evaluate(snap: dict, solved: dict) -> dict:
    plans = solved["plans"]
    simres = sim.simulate(snap, {k: plans[k] for k in ("cpsat", "greedy", "fcfs", "sop_split")})
    return {
        "simulation": simres,
        "veto": sim.veto(simres),
        "perturbation": sim.perturbation_tests(snap, plans["cpsat"]),
    }


SIM_WARNING_TEXT = (
    "The outbreak simulator scored this plan worse than the standard split. The simulator is a rough "
    "model, not calibrated; check the plan before approving."
)


def save_plan(
    conn: sqlite3.Connection, snap: dict, solved: dict, evaluation: dict | None, run_id: str | None
) -> dict:
    plan = solved["plans"]["cpsat"]
    plan["rules"] = dict(snap["rules"])
    plan.setdefault("repairs", [])
    if snap.get("zones"):
        # a cluster plan: each assignment names a zone; the zone map says which real rings it covers
        # (it is part of the approval fingerprint, see approvals.binding)
        plan["shape"], plan["zones"] = "cluster", snap["zones"]
    status = "draft" if solved["feasible"] else "infeasible"
    plan.pop("sim_warning", None)
    if solved["feasible"] and evaluation and evaluation["veto"]["vetoed"]:
        # A WARNING, not a veto: the simulator is an uncalibrated toy model, so it must not stop a
        # plan that meets every rule. The plan stays an approvable draft and carries the warning
        # (inside plan_json, so it is part of the fingerprint the officer approves).
        plan["sim_warning"] = {**evaluation["veto"], "message": SIM_WARNING_TEXT}
    digest = approvals.digest_of(conn, plan) if solved["feasible"] else "0" * 64
    checks = {
        "checker": solved["checks"].get("cpsat"),
        "baselines": {
            k: {
                "score": v.get("score"),
                "households": v.get("households"),
                "kits_used": v.get("kits_used"),
                "check_ok": solved["checks"].get(k, {}).get("ok"),
            }
            for k, v in solved["plans"].items()
            if k != "cpsat"
        },
        "rules": snap["rules"],
        "kits_available": snap["kits"],
        **(evaluation or {}),
        **(
            {"diagnosis": solved["diagnosis"], "repair_options": solved["repair_options"]}
            if not solved["feasible"]
            else {}
        ),
    }
    pid = new_id("plan")
    conn.execute(
        "UPDATE plans SET status='superseded', updated_at=? WHERE district_id=? AND status IN ('draft','infeasible')",
        (now(), snap["district_id"]),
    )
    conn.execute(
        "INSERT INTO plans(id, district_id, run_id, day_index, status, digest, plan_json, solver_status, score, bound, checks_json)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        (
            pid,
            snap["district_id"],
            run_id,
            snap["day_index"],
            status,
            digest,
            dumps(plan),
            plan["solver_status"],
            plan.get("score"),
            plan.get("bound"),
            dumps(checks),
        ),
    )
    if plan.get("sim_warning"):
        w = plan["sim_warning"]
        log.warning(
            "simulator warning on plan %s: %s",
            pid,
            SIM_WARNING_TEXT,
            extra={"extra_fields": {"event": "sim_warning", "plan_id": pid, "district_id": snap["district_id"],
                                    "run_id": run_id, "chosen": w.get("chosen"), "reference": w.get("reference"),
                                    "difference": w.get("difference"), "threshold": w.get("threshold")}},
        )  # fmt: skip
    return plan_view(conn, pid)


def plan_view(conn: sqlite3.Connection, plan_id: str) -> dict | None:
    p = one(conn, "SELECT * FROM plans WHERE id=?", (plan_id,))
    if p is None:
        return None
    p["plan"] = json.loads(p.pop("plan_json"))
    p["checks"] = json.loads(p.pop("checks_json"))
    if p["status"] == "draft":
        p["approval_code_hint"] = "sent on approval request"
    return p


# Possible duplicate = the same district, reported in the last 48 h, same age band (or unknown),
# and either within 15 m (the same house: building centroids are rarely closer) or with the same
# place description. Deliberately NOT "same sender": one clinic nurse legitimately reports many
# different patients, and a sick neighbour two houses away is a new case.
DUP_WINDOW_H = 48
DUP_RADIUS_M = 15


def _norm_place(s: str | None) -> str:
    return " ".join(re.findall(r"[^\W_]+", (s or "").lower()))


def find_duplicate(conn: sqlite3.Connection, district_id: str, *, lat: float | None, lon: float | None,
                   age_band: str | None, location_text: str | None, exclude_id: str | None = None) -> dict | None:  # fmt: skip
    since = (datetime.now(UTC) - timedelta(hours=DUP_WINDOW_H)).strftime("%Y-%m-%dT%H:%M:%SZ")
    place = _norm_place(location_text)
    for c in rows(
        conn,
        "SELECT id, label, lat, lon, age_band, location_text FROM cases WHERE district_id=? AND reported_at >= ?"
        " AND deleted_at IS NULL AND status != 'rejected' AND duplicate_of IS NULL AND id != ? ORDER BY reported_at",
        (district_id, since, exclude_id or ""),
    ):
        known = {age_band, c["age_band"]} - {None, "", "unknown"}
        if len(known) > 1:
            continue
        if lat is not None and c["lat"] is not None:
            d = geo.great_circle_m(lat, lon, c["lat"], c["lon"])
            if d <= DUP_RADIUS_M:
                return {
                    **c,
                    "reason": f"{round(d)} m from {c['label']}, same age group, within {DUP_WINDOW_H} h",
                }
        elif place and len(place) >= 6 and place == _norm_place(c["location_text"]):
            return {**c, "reason": f"same place description as {c['label']}, within {DUP_WINDOW_H} h"}
    return None


def create_case(conn: sqlite3.Connection, district_id: str, *, description: str, location_text: str | None,
                lat: float | None, lon: float | None, age_band: str | None, event_id: str | None,
                death_reported: bool = False) -> dict:  # fmt: skip
    dup = find_duplicate(conn, district_id, lat=lat, lon=lon, age_band=age_band, location_text=location_text)
    n = conn.execute("SELECT count(*) FROM cases WHERE district_id=?", (district_id,)).fetchone()[0]
    cid = new_id("case")
    status = "located" if lat is not None else "needs_pin"
    conn.execute(
        "INSERT INTO cases(id, district_id, event_id, label, reported_at, description, age_band, location_text, lat, lon, status,"
        " death_reported) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            cid,
            district_id,
            event_id,
            f"C{n + 1}",
            now(),
            description[:500],
            age_band,
            location_text,
            lat,
            lon,
            status,
            int(death_reported),
        ),
    )
    if dup:
        conn.execute(
            "UPDATE cases SET duplicate_of=?, duplicate_reason=? WHERE id=?", (dup["id"], dup["reason"], cid)
        )
    return one(conn, "SELECT * FROM cases WHERE id=?", (cid,))


def set_pin(conn: sqlite3.Connection, case_id: str, lat: float, lon: float) -> dict:
    c = one(conn, "SELECT * FROM cases WHERE id=? AND deleted_at IS NULL", (case_id,))
    if c is None:
        raise ValueError("case not found")
    d = one(conn, "SELECT bbox_json FROM districts WHERE id=?", (c["district_id"],))
    s, w, n, e = json.loads(d["bbox_json"])
    if not (s <= lat <= n and w <= lon <= e):
        raise ValueError("pin is outside the district's mapped area")
    conn.execute(
        "UPDATE cases SET lat=?, lon=?, status='located', updated_at=? WHERE id=?", (lat, lon, now(), case_id)
    )
    if (
        c["duplicate_of"] is None and c["duplicate_reason"] != "officer: different person"
    ):  # a pin can reveal that two vague reports are the same house
        dup = find_duplicate(conn, c["district_id"], lat=lat, lon=lon, age_band=c["age_band"],
                             location_text=None, exclude_id=case_id)  # fmt: skip
        if dup and dup["id"] != case_id:
            conn.execute(
                "UPDATE cases SET duplicate_of=?, duplicate_reason=? WHERE id=?",
                (dup["id"], dup["reason"], case_id),
            )
    return one(conn, "SELECT * FROM cases WHERE id=?", (case_id,))


def response_curve(conn: sqlite3.Connection, district_id: str) -> dict:
    """Per response day: new cases (by day REPORTED; RingFence does not record symptom onset),
    rings opened, households reached, and cumulative coverage of today's estimated households.
    Cases closed as 'same person' duplicates are not counted twice."""
    today = int(get_setting(conn, "clock_day", "0"))
    case_rows = rows(
        conn,
        "SELECT day_index AS d, count(*) AS n FROM cases WHERE district_id=? AND deleted_at IS NULL"
        " AND status != 'rejected' AND NOT (duplicate_of IS NOT NULL AND status = 'closed') GROUP BY day_index",
        (district_id,),
    )
    ring_rows = rows(
        conn,
        "SELECT day_index AS d, count(*) AS n FROM rings WHERE district_id=? AND deleted_at IS NULL GROUP BY day_index",
        (district_id,),
    )
    visit_rows = rows(
        conn,
        "SELECT t.visited_day AS d, sum(t.households) AS hh FROM targets t JOIN rings r ON r.id=t.ring_id"
        " WHERE r.district_id=? AND t.status='done' AND t.visited_at IS NOT NULL GROUP BY t.visited_day",
        (district_id,),
    )
    total_hh = one(
        conn,
        "SELECT coalesce(sum(t.households),0) AS n FROM targets t JOIN rings r ON r.id=t.ring_id WHERE r.district_id=?",
        (district_id,),
    )["n"]
    by = lambda rs, k: {r["d"]: r[k] for r in rs if r["d"] is not None}  # noqa: E731
    cases_d, rings_d, hh_d = by(case_rows, "n"), by(ring_rows, "n"), by(visit_rows, "hh")
    last = max([today, *cases_d, *rings_d, *hh_d])
    days, cum = [], 0
    for d in range(0, last + 1):
        cum += hh_d.get(d, 0) or 0
        days.append({
            "day": d,
            "new_cases": cases_d.get(d, 0),
            "rings_opened": rings_d.get(d, 0),
            "households_reached": hh_d.get(d, 0) or 0,
            "coverage_pct": round(100 * cum / total_hh, 1) if total_hh else 0.0,
        })  # fmt: skip
    untracked = sum(r["n"] for r in case_rows if r["d"] is None)
    return {
        "today": today,
        "days": days,
        "households_est_total": total_hh,
        "cases_day_not_recorded": untracked,
        "note": "Cases by day reported, not symptom onset. Households are ESTIMATES from footprint area.",
    }


def dashboard(conn: sqlite3.Connection, district_id: str) -> dict:
    rings_ = rows(conn, "SELECT id FROM rings WHERE district_id=? AND deleted_at IS NULL", (district_id,))
    agg = one(
        conn,
        "SELECT coalesce(sum(t.households),0) AS hh, coalesce(sum(CASE WHEN t.status='done' THEN t.households END),0) AS hh_done,"
        " count(*) AS buildings, coalesce(sum(CASE WHEN t.status IN ('locked','refused') THEN 1 END),0) AS revisit"
        " FROM targets t JOIN rings r ON r.id=t.ring_id WHERE r.district_id=?",
        (district_id,),
    )
    kits = one(conn, "SELECT qty FROM stock WHERE district_id=? AND item='hygiene_kit'", (district_id,))[
        "qty"
    ]
    cases_open = one(
        conn,
        "SELECT count(*) AS n FROM cases WHERE district_id=? AND status NOT IN ('closed','rejected') AND deleted_at IS NULL",
        (district_id,),
    )["n"]
    needs_pin = one(
        conn,
        "SELECT count(*) AS n FROM cases WHERE district_id=? AND status='needs_pin' AND deleted_at IS NULL",
        (district_id,),
    )["n"]
    teams_active = one(
        conn,
        "SELECT count(*) AS n FROM teams WHERE district_id=? AND active=1 AND deleted_at IS NULL",
        (district_id,),
    )["n"]
    last_plan = latest_plan(conn, district_id, "id, status, digest, created_at")
    first_case = one(conn, "SELECT min(reported_at) AS t FROM cases WHERE district_id=?", (district_id,))["t"]
    first_dispatch = one(
        conn,
        "SELECT min(created_at) AS t FROM ledger WHERE district_id=? AND kind='dispatch'",
        (district_id,),
    )["t"]
    return {
        "cases_open": cases_open,
        "cases_need_pin": needs_pin,
        "rings": len(rings_),
        "buildings_in_rings": agg["buildings"],
        "households_est": agg["hh"],
        "households_done": agg["hh_done"],
        "coverage_pct": round(100 * agg["hh_done"] / agg["hh"], 1) if agg["hh"] else 0.0,
        "revisit": agg["revisit"],
        "kits_left": kits,
        "teams_active": teams_active,
        "last_plan": last_plan,
        "first_case_at": first_case,
        "first_dispatch_at": first_dispatch,
        "day_index": int(get_setting(conn, "clock_day", "0")),
        "kill_switch": get_setting(conn, "kill_switch", "off"),
    }


def latest_plan(conn: sqlite3.Connection, district_id: str, cols: str = "*") -> dict | None:
    """The district's newest plan. created_at has one-second precision, so two plans saved in the same
    second (a fast scripted replay, a re-plan right after dispatch) tie; rowid breaks the tie: the plan
    inserted last wins."""
    return one(conn, f"SELECT {cols} FROM plans WHERE district_id=? ORDER BY created_at DESC, rowid DESC LIMIT 1",  # noqa: S608 (cols is code, never input)
               (district_id,))  # fmt: skip
