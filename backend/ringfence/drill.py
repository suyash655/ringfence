"""Field drill: a team walks real streets with phones, against SYNTHETIC cases, to test RingFence.

create()  : places 1-5 SYNTHETIC cases on real (OpenStreetMap) buildings within walking distance of
            the meeting point, builds their rings, adds 1-4 DRILL teams based at the meeting point,
            pauses the district's other teams (so any re-plan uses only drill teams), plans with the
            normal solver (relaxing the SOP coverage rules if a short drill cannot meet them, and
            saying so in the plan), and issues one phone sign-in code per team (field.issue_code).
            Approval and dispatch stay the officer's normal steps (approval code, then dispatch).
debrief() : per team, from database rows only: doors planned / visited / left, dispatch -> first
            door report, visits recorded offline then synced, phone-to-door GPS distance, SICK
            reports -> new cases; overall first case -> first door. A step that has not happened is
            null, never estimated.
end()     : revokes the drill's phone codes, closes its rings and cases, switches the paused teams
            back on. Nothing is deleted: the debrief keeps working after the end.

Everything a drill writes says DRILL / SYNTHETIC in its text.
"""

from __future__ import annotations

import json
import random
import sqlite3
import statistics
from datetime import datetime

from ringfence import field, geo, i18n, services
from ringfence.db import dumps, new_id, now, one, rows

MAX_RADIUS_M = 300  # cases sit within this walk of the meeting point
MIN_CASE_GAP_M = 60  # cases at least this far apart, so the rings are not identical
CLEAR_OF_CASES_M = 30  # never on top of an existing case (that would be flagged as a duplicate)
CODE_DAYS = 1  # drill codes last one day (they are revoked when the drill ends anyway)
OPEN_RING_STATES = ("planned", "in_progress", "reopened")

SAFETY = (
    "DRILL with SYNTHETIC cases: no real patients. Testers walk to the building and record the visit "
    "from the street. Do not knock on doors as a health worker, do not enter private property, follow "
    "local rules, and stop if a place feels unsafe."
)


class DrillError(Exception):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


def _minutes(a: str | None, b: str | None) -> float | None:
    if not a or not b:
        return None
    fa = datetime.fromisoformat(a.replace("Z", "+00:00"))
    fb = datetime.fromisoformat(b.replace("Z", "+00:00"))
    return round((fb - fa).total_seconds() / 60, 1)


def _in(sql: str, ids: list) -> str:
    """Expand the one "(?*)" in sql to one ? placeholder per id (values are always bound, never spliced)."""
    return sql.replace("(?*)", "(" + (",".join("?" * len(ids)) or "NULL") + ")")


def _items(conn, drill_id: str, kind: str) -> list[str]:
    return [
        r["ref_id"]
        for r in rows(conn, "SELECT ref_id FROM drill_items WHERE drill_id=? AND kind=?", (drill_id, kind))
    ]


def _add_item(conn, drill_id: str, kind: str, ref_id: str) -> None:
    conn.execute(
        "INSERT OR IGNORE INTO drill_items(drill_id, kind, ref_id) VALUES (?,?,?)", (drill_id, kind, ref_id)
    )


# ---- create --------------------------------------------------------------------------------------


def pick_buildings(
    conn, district_id: str, lat: float, lon: float, radius_m: float, n: int, seed: str
) -> list[dict]:
    """n real buildings within radius_m of the point: house-sized footprints first, at least
    MIN_CASE_GAP_M apart, clear of existing cases and of buildings already in a ring."""
    cands = geo.buildings_within(conn, district_id, lat, lon, radius_m)
    taken = {r["building_id"] for r in rows(
        conn, "SELECT t.building_id FROM targets t JOIN rings r ON r.id=t.ring_id WHERE r.district_id=?", (district_id,))}  # fmt: skip
    cases = rows(conn, "SELECT lat, lon FROM cases WHERE district_id=? AND lat IS NOT NULL AND deleted_at IS NULL"
                 " AND status != 'rejected'", (district_id,))  # fmt: skip
    ok = [
        b for b in cands
        if b["id"] not in taken and all(geo.metres(b["lat"], b["lon"], c["lat"], c["lon"]) > CLEAR_OF_CASES_M for c in cases)
    ]  # fmt: skip
    rng = random.Random(seed)  # noqa: S311 (placement of synthetic cases, not security)
    house = [b for b in ok if 25 <= b["area_m2"] <= 1500]
    rng.shuffle(house)
    rest = [b for b in ok if b not in house]
    rng.shuffle(rest)
    picked: list[dict] = []
    for gap in (MIN_CASE_GAP_M, MIN_CASE_GAP_M / 2, 20):
        for b in house + rest:
            if len(picked) == n:
                break
            if b in picked:
                continue
            if all(geo.metres(b["lat"], b["lon"], p["lat"], p["lon"]) >= gap for p in picked):
                picked.append(b)
        if len(picked) == n:
            break
    return picked


ATTEMPTS = [
    (None, None),
    (
        {"floor_pct_by_day2": 0},
        "DRILL: the day-2 coverage target was dropped. Drill teams walk only a few doors, so a whole "
        "ring cannot be covered; the plan still sends each team to the doors nearest the cases first.",
    ),
    (
        {"floor_pct_by_day2": 0, "index_day1": False},
        "DRILL: the 'case home on day 1' rule was also dropped: the teams cannot reach every case "
        "home today with the doors per team chosen.",
    ),
]


def plan_drill(conn, district_id: str, time_limit_s: float) -> tuple[dict, list[dict]]:
    """Plan with the SOP rules; if a short drill cannot meet them, relax step by step and record
    each relaxation in the plan (it is part of the approval fingerprint, see approvals.binding)."""
    repairs: list[dict] = []
    view = None
    for i, (change, text) in enumerate(ATTEMPTS):
        if change:
            repairs.append({"id": f"drill_relax_{i}", "change": change, "text": text, "needs": "drill"})
        rules: dict = {}
        for r in repairs:
            rules.update(r["change"])
        snap = services.snapshot(conn, district_id, rules or None)
        solved = services.solve(snap, time_limit_s=time_limit_s)
        if solved["feasible"]:
            solved["plans"]["cpsat"]["repairs"] = list(repairs)
            evaluation = services.evaluate(snap, solved)
            return services.save_plan(conn, snap, solved, evaluation, run_id=None), repairs
        if i == len(ATTEMPTS) - 1:
            view = services.save_plan(conn, snap, solved, None, run_id=None)
    return view, repairs


def create(conn: sqlite3.Connection, user: dict, *, teams: int, cases: int, radius_m: float,
           doors_per_team: int, lat: float | None, lon: float | None, name: str | None,
           plan_time_s: float = 8.0) -> dict:  # fmt: skip
    did = user["district_id"]
    d = one(conn, "SELECT * FROM districts WHERE id=? AND deleted_at IS NULL", (did,))
    if d is None:
        raise DrillError(404, "not_found", "district not found")
    if one(conn, "SELECT id FROM drills WHERE district_id=? AND ended_at IS NULL", (did,)):
        raise DrillError(409, "drill_running", "a drill is already running in this district: end it first")
    open_rings = conn.execute(
        f"SELECT count(*) FROM rings WHERE district_id=? AND deleted_at IS NULL AND state IN {OPEN_RING_STATES}",  # noqa: S608 (fixed tuple)
        (did,),
    ).fetchone()[0]
    if open_rings:
        raise DrillError(409, "district_busy",
                         f"{d['name']} has {open_rings} open ring(s) from other work. A drill would be planned together "
                         "with them. Set up a drill area at the testers' location (search above), or close those rings.")  # fmt: skip
    s, w, n, e = json.loads(d["bbox_json"])
    if lat is None or lon is None:
        lat = d["centre_lat"] if d["centre_lat"] is not None else (s + n) / 2
        lon = d["centre_lon"] if d["centre_lon"] is not None else (w + e) / 2
    if not (s <= lat <= n and w <= lon <= e):
        raise DrillError(422, "outside_area", "the meeting point is outside this district's mapped area")
    drill_id = new_id("drill")
    picked = pick_buildings(conn, did, lat, lon, radius_m, cases, drill_id)
    if len(picked) < cases:
        raise DrillError(422, "too_few_buildings",
                         f"only {len(picked)} free mapped buildings within {radius_m:.0f} m of the meeting point; "
                         "choose fewer cases or a larger walking radius")  # fmt: skip
    seq = conn.execute("SELECT count(*) FROM drills WHERE district_id=?", (did,)).fetchone()[0] + 1
    label = f"DRILL {seq}"
    title = (name or "").strip()[:60] or f"{label} · {d['name']}"
    if not title.upper().startswith("DRILL"):
        title = f"{label} · {title}"
    conn.execute(
        "INSERT INTO drills(id, district_id, name, centre_lat, centre_lon, radius_m, team_count, case_count, created_by)"
        " VALUES (?,?,?,?,?,?,?,?,?)",
        (drill_id, did, title, lat, lon, radius_m, teams, cases, user["id"]),
    )
    # teams: DRILL teams based at the meeting point; the district's own teams pause for the drill
    lang = d["language"] or "en"
    for t in rows(
        conn, "SELECT id FROM teams WHERE district_id=? AND active=1 AND deleted_at IS NULL", (did,)
    ):
        _add_item(conn, drill_id, "paused_team", t["id"])
        conn.execute("UPDATE teams SET active=0, updated_at=? WHERE id=?", (now(), t["id"]))
    team_rows = []
    for i in range(teams):
        x = "ABCD"[i]
        tname = f"{label} · {i18n.t(lang, 'team_name', x=x)}"
        tid, pid = f"{drill_id}:team_{x.lower()}", f"{drill_id}:lead_{x.lower()}"
        conn.execute(
            "INSERT INTO people(id, district_id, name, role, phone_hash, channel) VALUES (?,?,?,?,?,?)",
            (pid, did, f"{tname} leader (SYNTHETIC tester)", "chw", None, "web"),
        )
        conn.execute(
            "INSERT INTO teams(id, district_id, name, leader_id, base_lat, base_lon, homes_per_day, language, synthetic)"
            " VALUES (?,?,?,?,?,?,?,?,1)",
            (tid, did, tname, pid, lat, lon, doors_per_team, lang),
        )
        _add_item(conn, drill_id, "team", tid)
        team_rows.append({"id": tid, "name": tname})
    # cases and rings on real buildings
    placed = []
    for b in picked:
        src = one(conn, "SELECT source_id FROM buildings WHERE id=?", (b["id"],))["source_id"]
        c = services.create_case(conn, did, description="DRILL · SYNTHETIC case for a field drill (not a real patient)",
                                 location_text=f"DRILL · OSM building {src}", lat=b["lat"], lon=b["lon"],
                                 age_band="unknown", event_id=None)  # fmt: skip
        _add_item(conn, drill_id, "case", c["id"])
        ring = geo.build_ring(conn, c["id"])
        _add_item(conn, drill_id, "ring", ring["id"])
        placed.append({"case": c["label"], "ring": ring["label"], "buildings": ring["buildings"],
                       "households_est": ring["households"], "lat": b["lat"], "lon": b["lon"],
                       "from_meeting_point_m": round(geo.metres(lat, lon, b["lat"], b["lon"]))})  # fmt: skip
    plan, repairs = plan_drill(conn, did, plan_time_s)
    notes = [r["text"] for r in repairs]
    if plan["status"] == "infeasible":
        notes.append("No plan meets even the relaxed drill rules: see the plan's diagnosis in the console.")
    conn.execute("UPDATE drills SET plan_id=?, notes_json=? WHERE id=?", (plan["id"], dumps(notes), drill_id))
    codes = issue_codes(conn, drill_id, user["id"])
    return {**view(conn, drill_id), "cases_placed": placed, "codes": codes}


def issue_codes(conn, drill_id: str, actor_id: str | None) -> list[dict]:
    """One phone sign-in code per drill team (shown ONCE; only the keyed hash is stored)."""
    out = []
    for tid in _items(conn, drill_id, "team"):
        t = one(conn, "SELECT id, name FROM teams WHERE id=?", (tid,))
        out.append(
            {"team_id": t["id"], "team": t["name"], **field.issue_code(conn, tid, actor_id, days=CODE_DAYS)}
        )
    return out


# ---- read ----------------------------------------------------------------------------------------


def _plan_of(conn, drill: dict) -> tuple[dict | None, list[dict]]:
    if not drill["plan_id"]:
        return None, []
    p = one(
        conn, "SELECT id, status, digest, plan_json, created_at FROM plans WHERE id=?", (drill["plan_id"],)
    )
    plan = json.loads(p.pop("plan_json"))
    return p, plan["assignments"]


def view(conn, drill_id: str) -> dict:
    d = one(conn, "SELECT * FROM drills WHERE id=?", (drill_id,))
    if d is None:
        raise DrillError(404, "not_found", "drill not found")
    plan, assignments = _plan_of(conn, d)
    teams = []
    for tid in _items(conn, drill_id, "team"):
        t = one(conn, "SELECT id, name, homes_per_day FROM teams WHERE id=?", (tid,))
        today = [x for a in assignments if a["team_id"] == tid and a["day"] == 0 for x in a["targets"]]
        acc = one(conn, "SELECT count(*) AS n, max(last_used_at) AS used FROM field_access WHERE team_id=?"
                  " AND revoked_at IS NULL AND expires_at > ?", (tid, now()))  # fmt: skip
        teams.append(
            {**t, "doors_today": len(today), "code_active": bool(acc["n"]), "phone_signed_in_at": acc["used"]}
        )
    ring_ids = _items(conn, drill_id, "ring")
    rings_ = [geo.ring_summary(conn, r) for r in ring_ids]
    dispatched = None
    if plan:
        led = one(
            conn, "SELECT min(created_at) AS t FROM ledger WHERE plan_id=? AND kind='dispatch'", (plan["id"],)
        )
        dispatched = led["t"]
    area = one(conn, "SELECT id, name FROM districts WHERE id=?", (d["district_id"],))
    return {
        "id": d["id"], "name": d["name"], "district": area, "centre": [d["centre_lat"], d["centre_lon"]],
        "radius_m": d["radius_m"], "created_at": d["created_at"], "ended_at": d["ended_at"],
        "status": "ended" if d["ended_at"] else ("dispatched" if dispatched else "set_up"),
        "plan": {"id": plan["id"], "status": plan["status"], "digest": plan["digest"][:8], "dispatched_at": dispatched} if plan else None,
        "notes": json.loads(d["notes_json"]),
        "teams": teams,
        "rings": [{"id": r["id"], "label": r["label"], "lat": r["lat"], "lon": r["lon"], "radius_m": r["radius_m"],
                   "state": r["state"], "buildings": r["buildings"], "households_est": r["households"]} for r in rings_],
        "safety": SAFETY,
        "data": "DRILL · SYNTHETIC cases, teams and plan · real OpenStreetMap buildings · household counts are ESTIMATES",
    }  # fmt: skip


def list_drills(conn) -> list[dict]:
    return rows(
        conn,
        "SELECT d.id, d.name, d.district_id, x.name AS district, d.created_at, d.ended_at, d.team_count, d.case_count"
        " FROM drills d JOIN districts x ON x.id=d.district_id ORDER BY d.created_at DESC, d.rowid DESC LIMIT 50",
    )


# ---- debrief -------------------------------------------------------------------------------------


def _median(xs: list[float]) -> float | None:
    return round(statistics.median(xs), 1) if xs else None


def debrief(conn, drill_id: str) -> dict:
    v = view(conn, drill_id)
    d = one(conn, "SELECT * FROM drills WHERE id=?", (drill_id,))
    plan, assignments = _plan_of(conn, d)
    until = d["ended_at"] or "9999"
    dispatched_at = v["plan"]["dispatched_at"] if v["plan"] else None
    case_ids = _items(conn, drill_id, "case")
    first_case = one(
        conn, _in("SELECT min(reported_at) AS t FROM cases WHERE id IN (?*)", case_ids), case_ids
    )["t"]
    ring_ids = [r["id"] for r in v["rings"]]
    rings_at = one(conn, _in("SELECT max(created_at) AS t FROM rings WHERE id IN (?*)", ring_ids), ring_ids)[
        "t"
    ]
    approved_at = (
        one(conn, "SELECT min(created_at) AS t FROM ledger WHERE plan_id=? AND kind='approved'", (plan["id"],))["t"] if plan else None
    )  # fmt: skip
    out_teams = []
    for t in v["teams"]:
        tid = t["id"]
        planned = [x for a in assignments if a["team_id"] == tid and a["day"] == 0 for x in a["targets"]]
        st: dict[str, int] = {}
        if planned:
            sql = _in("SELECT status, count(*) AS n FROM targets WHERE id IN (?*) GROUP BY status", planned)
            for r in rows(conn, sql, planned):
                st[r["status"]] = r["n"]
        left = st.get("pending", 0) + st.get("assigned", 0)
        fv = rows(
            conn,
            "SELECT event_id, target_id, status, received_at, offline, lat, accuracy_m, dist_m FROM field_visits"
            " WHERE team_id=? AND received_at >= ? AND received_at <= ? ORDER BY received_at",
            (tid, d["created_at"], until),
        )
        first_phone = fv[0]["received_at"] if fv else None
        first_any = first_phone
        if planned:  # a report by SMS or the judge inbox also counts as the first door
            sql = _in(
                "SELECT min(visited_at) AS t FROM targets WHERE id IN (?*) AND visited_at IS NOT NULL",
                planned,
            )
            r = one(conn, sql, planned)
            if r["t"] and (first_any is None or r["t"] < first_any):
                first_any = r["t"]
        gps = [x for x in fv if x["dist_m"] is not None]
        sick_events = sorted({x["event_id"] for x in fv if x["status"] == "sick"})
        new_cases = 0
        if sick_events:
            sql = _in("SELECT count(*) FROM cases WHERE event_id IN (?*)", sick_events)
            new_cases = conn.execute(sql, sick_events).fetchone()[0]
        field_cases = conn.execute(
            "SELECT count(*) FROM cases WHERE district_id=? AND description LIKE ? AND created_at >= ? AND created_at <= ?",
            (d["district_id"], f"Field report by {t['name']}:%", d["created_at"], until),
        ).fetchone()[0]
        out_teams.append({
            "team_id": tid, "team": t["name"],
            "doors_planned": len(planned), "doors_visited": len(planned) - left, "doors_left": left,
            "by_status": st,
            "dispatched_at": dispatched_at, "first_door_at": first_any,
            "minutes_dispatch_to_first_door": _minutes(dispatched_at, first_any),
            "phone_visits": len(fv),
            "offline_then_synced": sum(x["offline"] for x in fv),
            "gps_fixes": len(gps),
            "median_gps_distance_m": _median([x["dist_m"] for x in gps]),
            "median_gps_accuracy_m": _median([x["accuracy_m"] for x in gps if x["accuracy_m"] is not None]),
            "sick_reports": sum(x["status"] == "sick" for x in fv),
            "new_cases_from_sick": new_cases,
            "new_cases_from_phone": field_cases,
        })  # fmt: skip
    firsts = [t["first_door_at"] for t in out_teams if t["first_door_at"]]
    first_door = min(firsts) if firsts else None
    return {
        "drill": {
            k: v[k] for k in ("id", "name", "district", "status", "created_at", "ended_at", "notes", "data")
        },
        "timeline": {
            "first_case_at": first_case,
            "rings_built_at": rings_at,
            "plan_saved_at": plan["created_at"] if plan else None,
            "approved_at": approved_at,
            "dispatched_at": dispatched_at,
            "first_door_at": first_door,
            "minutes_first_case_to_first_door": _minutes(first_case, first_door),
            "minutes_dispatch_to_first_door": _minutes(dispatched_at, first_door),
        },
        "totals": {
            "doors_planned": sum(t["doors_planned"] for t in out_teams),
            "doors_visited": sum(t["doors_visited"] for t in out_teams),
            "doors_left": sum(t["doors_left"] for t in out_teams),
            "phone_visits": sum(t["phone_visits"] for t in out_teams),
            "offline_then_synced": sum(t["offline_then_synced"] for t in out_teams),
            "sick_reports": sum(t["sick_reports"] for t in out_teams),
            "new_cases": sum(t["new_cases_from_sick"] + t["new_cases_from_phone"] for t in out_teams),
        },
        "teams": out_teams,
        "notes": [
            "Times are server receipt times (stored in UTC, shown in this device's local time). "
            "A visit saved offline counts when it reached the server.",
            "GPS distance = the phone's own fix at the tap to the building's centroid; only taps that sent a fix.",
            "Doors are the day-1 doors of the drill's first plan. Null = that step has not happened yet.",
        ],
    }


# ---- end -----------------------------------------------------------------------------------------


def end(conn: sqlite3.Connection, drill_id: str, actor_id: str) -> dict:
    d = one(conn, "SELECT * FROM drills WHERE id=?", (drill_id,))
    if d is None:
        raise DrillError(404, "not_found", "drill not found")
    if d["ended_at"]:
        return {**view(conn, drill_id), "revoked_codes": 0, "already_ended": True}
    t = now()
    teams = _items(conn, drill_id, "team")
    conn.execute("BEGIN IMMEDIATE")
    try:
        sql = _in("UPDATE field_access SET revoked_at=? WHERE team_id IN (?*) AND revoked_at IS NULL", teams)
        revoked = conn.execute(sql, (t, *teams)).rowcount
        conn.execute(_in("UPDATE teams SET active=0, updated_at=? WHERE id IN (?*)", teams), (t, *teams))
        for tid in _items(conn, drill_id, "paused_team"):
            conn.execute("UPDATE teams SET active=1, updated_at=? WHERE id=?", (t, tid))
        # the drill's cases, and the cases its teams reported (SICK taps, New case tab), are closed
        case_ids = set(_items(conn, drill_id, "case"))
        names = [r["name"] for r in rows(conn, _in("SELECT name FROM teams WHERE id IN (?*)", teams), teams)]
        for nm in names:
            for r in rows(conn, "SELECT id FROM cases WHERE district_id=? AND created_at >= ? AND (description LIKE ? OR description LIKE ?)",
                          (d["district_id"], d["created_at"], f"SICK reported by {nm} at%", f"Field report by {nm}:%")):  # fmt: skip
                case_ids.add(r["id"])
        for cid in case_ids:
            conn.execute(
                "UPDATE cases SET status='closed', updated_at=? WHERE id=? AND status != 'rejected'", (t, cid)
            )
            conn.execute(
                "UPDATE rings SET state='closed', state_note='DRILL ended', updated_at=? WHERE case_id=?",
                (t, cid),
            )
        # plans made for the drill are no longer live orders (they stay readable for the debrief)
        conn.execute(
            "UPDATE plans SET status='superseded', updated_at=? WHERE district_id=? AND created_at >= ?"
            " AND status IN ('draft','approved','dispatched')",
            (t, d["district_id"], d["created_at"]),
        )
        conn.execute("UPDATE drills SET ended_at=?, ended_by=? WHERE id=?", (t, actor_id, drill_id))
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    return {**view(conn, drill_id), "revoked_codes": revoked, "already_ended": False}
