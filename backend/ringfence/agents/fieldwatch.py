"""Field watch agent: while teams are in the field, tell the officer what needs attention now.

It watches the live field data (visits, the dispatched plan, kits, SICK replies, field-app phones)
and returns alerts, each with ONE suggested action. It never acts: it has no tool that approves,
dispatches, sends a message or edits a plan. See docs/FIELD_WATCH.md.

Split of work:
  1. snapshot(): one read of the database (the only DB access);
  2. six detectors: pure functions over the snapshot, fixed thresholds, every alert carries the
     raw numbers it used in `evidence`;
  3. the model (or the rule-based MOCK-LLM) only ranks the alerts, words them and picks one action
     per alert from that alert's allowed list. Its output is schema-checked and every number it
     writes must appear in that alert's evidence (runtime.ungrounded_numbers). If it keeps failing,
     the fixed template wording is used and the trace says so.
"""

from __future__ import annotations

import json
import math
import sqlite3
from datetime import UTC, datetime

from ringfence import guardrails
from ringfence.agents.runtime import AgentStop, Run, prompt, start_alone, ungrounded_numbers
from ringfence.db import get_setting, one, rows
from ringfence.geo import sop as load_sop
from ringfence.seed import phone_hash

AGENT = "fieldwatch"
# Read-only tools. Nothing here can approve, dispatch, message a team or change a plan.
TOOLS = {
    "snapshot",
    "detect_team_idle",
    "detect_gps_mismatch",
    "detect_behind_plan",
    "detect_kits_low",
    "detect_sick_unhandled",
    "detect_phone_offline",
}

# Thresholds. A district can override any of them in its SOP under "field_watch" (same keys).
DEFAULTS = {
    "idle_min": 45,  # no visit for this long while the team has doors left today
    "phone_offline_min": 60,  # field app not seen for this long while the team has doors left today
    "sick_case_min": 30,  # a SICK reply not turned into a ringed, planned case after this long
    "gps_mismatch_m": 100,  # visit GPS fix farther than this from the building (after its accuracy)
    "work_hours": 8,  # length of a field day, for the pace check on the day of dispatch
    "pace_share": 0.6,  # behind pace if fewer than this share of the doors expected by now are visited
    "pace_min_elapsed_min": 60,  # no pace check in the first hour after dispatch
}
OPEN = ("pending", "assigned")  # doors not yet visited
REMAINING = ("pending", "assigned", "locked")  # doors that still need kits (locked = revisit)
LEVELS = {"urgent": 0, "warn": 1, "info": 2}
# The rule-based action for each SICK follow-up state (it must match the template's suggestion).
SICK_ACTION = {"no_case": "place_pin", "needs_pin": "place_pin", "possible_duplicate": "call_team",
               "no_ring": "replan", "ring_not_planned": "replan"}  # fmt: skip
KIND_ORDER = ["sick_unhandled", "kits_low", "team_idle", "behind_plan", "phone_offline", "gps_mismatch"]

ACTIONS = {
    "call_team": "Call the team",
    "replan": "Re-plan",
    "move_kits": "Move kits",
    "place_pin": "Ask the officer to place the pin",
    "no_action": "No action",
}
ALLOWED = {  # per kind; the first one is the rule-based default
    "team_idle": ["call_team", "replan", "no_action"],
    "gps_mismatch": ["call_team", "no_action"],
    "behind_plan": ["call_team", "replan", "no_action"],
    "kits_low": ["move_kits", "replan", "no_action"],
    "sick_unhandled": ["place_pin", "replan", "call_team"],
    "phone_offline": ["call_team", "no_action"],
}
# Optional visit GPS: the table `field_visits` (team_id, the visit's target, dist_m = server-computed
# metres from the phone fix to the door, accuracy_m, offline 0/1, received_at) is added by the
# field-drill branch (migration 011). It is read only if it exists; until then gps_mismatch is
# skipped and says so, and phone_offline uses sign-ins and field-app reports only.
FIELD_VISITS = "field_visits"
_TARGET_COLS = ("target_id", "target", "building", "building_id")  # whichever names the visit's door


# ---- time helpers ----------------------------------------------------------------------------------


def _ts(s: str | None) -> datetime | None:
    if not s:
        return None
    d = datetime.fromisoformat(s.replace("Z", "+00:00"))
    return d if d.tzinfo else d.replace(tzinfo=UTC)


def _mins(now: datetime, s: str | None) -> int | None:
    t = _ts(s)
    return None if t is None else int((now - t).total_seconds() // 60)


def _dur(m: int) -> str:
    """Minutes as people say them: "47 min" or, from 2 hours, "19 h 26 min"."""
    return f"{m} min" if m < 120 else f"{m // 60} h {m % 60} min"


def _iso(d: datetime) -> str:
    return d.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


# ---- 1. snapshot (the only database read) ----------------------------------------------------------


def thresholds(sop: dict) -> dict:
    over = sop.get("field_watch") or {}
    return {k: type(v)(over.get(k, v)) for k, v in DEFAULTS.items()}


def has_field_visits(conn: sqlite3.Connection) -> bool:
    return (
        one(conn, "SELECT 1 AS ok FROM sqlite_master WHERE type='table' AND name=?", (FIELD_VISITS,))
        is not None
    )


def _field_visits(conn: sqlite3.Connection, team_ids: list[str], since: str | None) -> list[dict]:
    """Visits with a GPS distance since dispatch, for the plan's teams (empty if the table is absent)."""
    cols = {r[1] for r in conn.execute(f"PRAGMA table_info({FIELD_VISITS})")}
    tcol = next((c for c in _TARGET_COLS if c in cols), None)
    if not team_ids or not {"team_id", "dist_m", "received_at"} <= cols:
        return []
    acc = "accuracy_m" if "accuracy_m" in cols else "NULL"
    off = "offline" if "offline" in cols else "0"
    q = ",".join("?" * len(team_ids))
    return rows(conn, f"SELECT team_id, {tcol or 'NULL'} AS target, dist_m, {acc} AS accuracy_m, {off} AS offline,"  # noqa: S608 (column names from PRAGMA, values are ?)
                      f" received_at FROM {FIELD_VISITS} WHERE team_id IN ({q}) AND received_at >= ? AND dist_m IS NOT NULL"
                      " ORDER BY received_at LIMIT 5000", (*team_ids, since or ""))  # fmt: skip


def snapshot(conn: sqlite3.Connection, district_id: str, at: datetime | None = None) -> dict:
    now = at or datetime.now(UTC)
    sop = load_sop(conn, district_id)
    th = thresholds(sop)
    clock_day = int(get_setting(conn, "clock_day", "0"))
    has_gps = has_field_visits(conn)
    plan_row = one(conn, "SELECT id, day_index, plan_json, updated_at FROM plans WHERE district_id=? AND status='dispatched'"
                         " ORDER BY created_at DESC LIMIT 1", (district_id,))  # fmt: skip
    plan, teams, targets = None, [], {}
    if plan_row:
        pj = json.loads(plan_row["plan_json"])
        led = one(conn, "SELECT created_at FROM ledger WHERE plan_id=? AND kind='dispatch' ORDER BY seq DESC LIMIT 1",
                  (plan_row["id"],))  # fmt: skip
        offset = max(0, clock_day - int(plan_row["day_index"] or 0))
        zones = pj.get("zones") or {}
        ring_ids = set()
        for a in pj["assignments"]:
            ring_ids.update(zones[a["ring_id"]]["ring_ids"] if a["ring_id"] in zones else [a["ring_id"]])
        plan = {
            "id": plan_row["id"],
            "day_index": plan_row["day_index"],
            "offset": offset,  # which plan day is "today" on the response clock
            "dispatched_at": led["created_at"] if led else plan_row["updated_at"],
            "floor_pct_by_day2": (pj.get("rules") or {}).get("floor_pct_by_day2"),
            "ring_ids": sorted(ring_ids),
        }
        by_team: dict[str, dict] = {}
        for a in pj["assignments"]:
            d = by_team.setdefault(a["team_id"], {"today": [], "earlier": [], "all": []})
            d["all"] += a["targets"]
            if a["day"] == offset:
                d["today"] += a["targets"]
            elif a["day"] < offset:
                d["earlier"] += a["targets"]
        names = {t["id"]: t for t in rows(conn, "SELECT id, name, leader_id FROM teams WHERE district_id=?", (district_id,))}  # fmt: skip
        for tid in sorted(by_team):
            t = names.get(tid, {"name": tid, "leader_id": None})
            teams.append({"id": tid, "name": t["name"], "leader_id": t["leader_id"], **by_team[tid]})
        ids = sorted({i for t in teams for i in t["all"]})
        for i in range(0, len(ids), 500):
            chunk = ids[i : i + 500]
            q = ",".join("?" * len(chunk))
            for r in rows(conn, f"SELECT t.id, t.status, t.households, t.is_index, t.visited_at, t.ring_id, b.lat, b.lon"  # noqa: S608 (only ? placeholders)
                                f" FROM targets t JOIN buildings b ON b.id=t.building_id WHERE t.id IN ({q})", chunk):  # fmt: skip
                targets[r["id"]] = r
    rings = rows(conn, "SELECT r.id, r.label, r.state, r.day_index,"
                       " (SELECT coalesce(sum(households),0) FROM targets t WHERE t.ring_id=r.id) AS hh_total,"
                       " (SELECT coalesce(sum(households),0) FROM targets t WHERE t.ring_id=r.id AND t.status='done') AS hh_done"
                       " FROM rings r WHERE r.district_id=? AND r.deleted_at IS NULL ORDER BY r.created_at, r.label", (district_id,))  # fmt: skip
    kits = one(conn, "SELECT qty FROM stock WHERE district_id=? AND item='hygiene_kit'", (district_id,))
    visits = (
        _field_visits(conn, [t["id"] for t in teams], plan["dispatched_at"] if plan else None)
        if has_gps
        else []
    )
    field = {}
    for t in teams:
        fa = one(conn, "SELECT created_at, last_used_at FROM field_access WHERE team_id=? AND revoked_at IS NULL AND expires_at > ?"
                       " ORDER BY created_at DESC LIMIT 1", (t["id"], _iso(now)))  # fmt: skip
        if fa is None:
            continue  # this team does not use the field app (SMS / chat replies only)
        senders = {"field:" + t["id"]}
        if t["leader_id"]:
            p = one(conn, "SELECT phone_hash FROM people WHERE id=?", (t["leader_id"],))
            senders |= {p["phone_hash"]} if p and p["phone_hash"] else {phone_hash(t["leader_id"])}
        q = ",".join("?" * len(senders))
        ev = one(conn, f"SELECT max(received_at) AS at FROM events WHERE district_id=? AND channel='web' AND sender_hash IN ({q})"  # noqa: S608 (only ? placeholders)
                       " AND (external_id LIKE 'field-%' OR external_id LIKE 'fieldcase-%')", (district_id, *sorted(senders)))  # fmt: skip
        seen = [v["received_at"] for v in visits if v["team_id"] == t["id"]]
        field[t["id"]] = {"code_created_at": fa["created_at"], "last_login_at": fa["last_used_at"],
                          "last_report_at": max([x for x in (ev["at"] if ev else None, *seen) if x], default=None)}  # fmt: skip
    sick = []
    for s in rows(conn, "SELECT t.id, t.visited_at FROM targets t JOIN rings r ON r.id=t.ring_id"
                        " WHERE r.district_id=? AND t.status='sick' ORDER BY t.id", (district_id,)):  # fmt: skip
        case = one(conn, "SELECT id, label, status, duplicate_of FROM cases WHERE district_id=? AND location_text=?"
                         " AND deleted_at IS NULL ORDER BY created_at DESC LIMIT 1", (district_id, f"building {s['id']}"))  # fmt: skip
        ring = (
            one(conn, "SELECT id, label, state FROM rings WHERE case_id=?", (case["id"],)) if case else None
        )
        sick.append({"building": s["id"], "visited_at": s["visited_at"], "case": case, "ring": ring,
                     "ring_in_plan": bool(ring and plan and ring["id"] in plan["ring_ids"])})  # fmt: skip
    return {
        "district_id": district_id,
        "now": _iso(now),
        "clock_day": clock_day,
        "thresholds": th,
        "day2_floor_pct": float(sop.get("day2_floor_pct", 0) or 0),
        "kits_per_household": int(sop.get("kits_per_household", 1)),
        "kits_index_household": int(sop.get("kits_index_household", sop.get("kits_per_household", 1))),
        "kits_in_store": kits["qty"] if kits else None,
        "plan": plan,
        "teams": teams,
        "targets": list(targets.values()),
        "rings": rings,
        "field": field,
        "sick": sick,
        "gps_stored": has_gps,
        "field_visits": visits,
    }


# ---- 2. detectors (pure functions over the snapshot) -----------------------------------------------


def _now(snap) -> datetime:
    return _ts(snap["now"])  # type: ignore[return-value]


def _tmap(snap) -> dict[int, dict]:
    return {t["id"]: t for t in snap["targets"]}


def _alert(kind: str, level: str, team: dict | None, evidence: dict) -> dict:
    return {"kind": kind, "level": level, "team_id": team["id"] if team else None,
            "team": team["name"] if team else None, "evidence": evidence}  # fmt: skip


def detect_team_idle(snap: dict) -> list[dict]:
    """A team with doors left today that has recorded no visit for `idle_min` minutes (counted from
    its last visit, or from dispatch if it has not visited anything since)."""
    if not snap["plan"]:
        return []
    now, tm, lim = _now(snap), _tmap(snap), snap["thresholds"]["idle_min"]
    out = []
    for team in snap["teams"]:
        left = [i for i in team["today"] if i in tm and tm[i]["status"] in OPEN]
        if not left:
            continue
        visits = [tm[i]["visited_at"] for i in team["all"] if i in tm and tm[i]["visited_at"]]
        last_visit = max(visits) if visits else None
        since = max(v for v in (last_visit, snap["plan"]["dispatched_at"]) if v)
        idle = _mins(now, since)
        if idle is None or idle < lim:
            continue
        out.append(_alert("team_idle", "urgent" if idle >= 2 * lim else "warn", team, {
            "minutes_idle": idle, "duration": _dur(idle), "doors_left_today": len(left), "threshold_min": lim,
            "last_visit_at": last_visit, "dispatched_at": snap["plan"]["dispatched_at"]}))  # fmt: skip
    return out


def detect_gps_mismatch(snap: dict) -> list[dict]:
    """Field-app visits since dispatch whose phone fix was more than `gps_mismatch_m` from the door,
    after taking off the fix's own accuracy (dist_m is computed by the server). One alert per team,
    naming the farthest visit. Skipped while the field_visits table does not exist."""
    if not snap["gps_stored"] or not snap["plan"]:
        return []
    lim = snap["thresholds"]["gps_mismatch_m"]
    out = []
    for team in snap["teams"]:
        far = []
        for v in snap["field_visits"]:
            if v["team_id"] != team["id"]:
                continue
            acc = v["accuracy_m"] or 0
            if v["dist_m"] - acc > lim:
                far.append((round(v["dist_m"]), v["target"], round(acc), int(v["offline"] or 0)))
        if far:
            far.sort(key=lambda x: x[0], reverse=True)
            out.append(_alert("gps_mismatch", "warn", team, {
                "visits_far": len(far), "farthest_m": far[0][0], "building": far[0][1], "accuracy_m": far[0][2],
                "limit_m": lim, "recorded_offline": sum(x[3] for x in far),
                "buildings": [x[1] for x in far[:10] if x[1] is not None]}))  # fmt: skip
    return out


def detect_behind_plan(snap: dict) -> list[dict]:
    """Three checks: (a) a team still has doors from earlier plan days; (b) on the day of dispatch,
    a team has visited fewer than `pace_share` of the doors expected by now (straight-line pace over
    a `work_hours` day); (c) a ring is on or past its day-2 deadline below the day-2 floor."""
    out = []
    th, plan = snap["thresholds"], snap["plan"]
    if plan:
        now, tm = _now(snap), _tmap(snap)
        for team in snap["teams"]:
            carry = [i for i in team["earlier"] if i in tm and tm[i]["status"] in OPEN]
            if carry:
                out.append(_alert("behind_plan", "warn", team, {
                    "scope": "team_carryover", "doors_open_from_earlier_days": len(carry),
                    "plan_day": plan["offset"] + 1}))  # fmt: skip
            elapsed = _mins(now, plan["dispatched_at"])
            planned = len(team["today"])
            if plan["offset"] != 0 or not planned or elapsed is None or elapsed < th["pace_min_elapsed_min"]:
                continue
            visited = sum(1 for i in team["today"] if i in tm and tm[i]["status"] not in OPEN)
            expected = math.floor(planned * min(1.0, elapsed / (th["work_hours"] * 60)))
            if expected and visited < th["pace_share"] * expected:
                out.append(_alert("behind_plan", "warn", team, {
                    "scope": "team_pace", "doors_visited_today": visited, "doors_planned_today": planned,
                    "doors_expected_by_now": expected, "minutes_since_dispatch": elapsed,
                    "work_hours": th["work_hours"]}))  # fmt: skip
    floor = (
        plan["floor_pct_by_day2"]
        if plan and plan.get("floor_pct_by_day2") is not None
        else snap["day2_floor_pct"]
    )
    if floor > 0:
        for r in snap["rings"]:
            if r["state"] not in ("planned", "in_progress", "reopened") or r["day_index"] is None:
                continue
            ring_day = snap["clock_day"] - r["day_index"] + 1  # 1 = the day the ring was drawn
            need = math.ceil(floor * r["hh_total"])
            if ring_day < 2 or r["hh_done"] >= need:
                continue
            out.append(_alert("behind_plan", "warn" if ring_day == 2 else "urgent", None, {
                "scope": "ring_day2_floor", "ring": r["label"], "households_done": r["hh_done"],
                "households_total": r["hh_total"], "households_needed": need,
                "floor_pct": round(floor * 100), "deadline_day": 2, "ring_day": ring_day}))  # fmt: skip
    return out


def _kits(t: dict, snap: dict) -> int:
    extra = snap["kits_index_household"] - snap["kits_per_household"] if t["is_index"] else 0
    return t["households"] * snap["kits_per_household"] + extra


def detect_kits_low(snap: dict) -> list[dict]:
    """Kits in store vs kits needed for the dispatched plan's remaining doors (same kit rule as the
    planner: households x kits per household, plus the index-household extra)."""
    if not snap["plan"] or snap["kits_in_store"] is None:
        return []
    tm = _tmap(snap)
    today = {i for team in snap["teams"] for i in team["today"]}
    left_today = [tm[i] for i in today if i in tm and tm[i]["status"] in OPEN]
    left_plan = [t for t in tm.values() if t["status"] in REMAINING]
    need_today = sum(_kits(t, snap) for t in left_today)
    need_plan = sum(_kits(t, snap) for t in left_plan)
    have = snap["kits_in_store"]
    if have >= need_plan:
        return []
    return [_alert("kits_low", "urgent" if have < need_today else "warn", None, {
        "kits_in_store": have, "kits_needed_today": need_today, "kits_needed_plan": need_plan,
        "doors_left_today": len(left_today), "doors_left_plan": len(left_plan),
        "kits_short_plan": need_plan - have})]  # fmt: skip


def detect_sick_unhandled(snap: dict) -> list[dict]:
    """A SICK reply more than `sick_case_min` minutes old whose case is missing, needs a pin, is held
    as a possible duplicate, has no ring, or whose ring is not in the dispatched plan yet."""
    now, lim = _now(snap), snap["thresholds"]["sick_case_min"]
    out = []
    for s in snap["sick"]:
        age = _mins(now, s["visited_at"])
        if age is None or age < lim:
            continue
        c, r = s["case"], s["ring"]
        ev = {"building": s["building"], "minutes_since_report": age, "threshold_min": lim,
              "case": c["label"] if c else None, "case_status": c["status"] if c else None,
              "ring": r["label"] if r else None}  # fmt: skip
        if c and c["status"] in ("closed", "rejected"):
            continue  # the officer decided
        if c is None:
            state, level = "no_case", "urgent"
        elif c["status"] == "needs_pin":
            state, level = "needs_pin", "urgent"
        elif c["duplicate_of"]:
            state, level = "possible_duplicate", "warn"
        elif r is None:
            state, level = "no_ring", "urgent"
        elif not s["ring_in_plan"] and r["state"] == "planned":
            state, level = "ring_not_planned", "warn"
        else:
            continue
        out.append(_alert("sick_unhandled", level, None, {**ev, "state": state}))
    return out


def detect_phone_offline(snap: dict) -> list[dict]:
    """A team with an active field-app code and doors left today whose phone has not been seen
    (app open, sign-in or report) for `phone_offline_min` minutes. Teams on SMS/chat only are skipped."""
    if not snap["plan"]:
        return []
    now, tm, lim = _now(snap), _tmap(snap), snap["thresholds"]["phone_offline_min"]
    out = []
    for team in snap["teams"]:
        f = snap["field"].get(team["id"])
        left = [i for i in team["today"] if i in tm and tm[i]["status"] in OPEN]
        if not f or not left:
            continue
        seen = [v for v in (f["last_login_at"], f["last_report_at"]) if v]
        last = max(seen) if seen else None
        m = _mins(now, last or f["code_created_at"])
        if m is None or m < lim:
            continue
        out.append(_alert("phone_offline", "warn", team, {
            "minutes_since_seen": m, "duration": _dur(m), "last_seen_at": last, "never_seen": last is None,
            "doors_left_today": len(left), "threshold_min": lim}))  # fmt: skip
    return out


DETECTORS = [
    ("team_idle", detect_team_idle),
    ("gps_mismatch", detect_gps_mismatch),
    ("behind_plan", detect_behind_plan),
    ("kits_low", detect_kits_low),
    ("sick_unhandled", detect_sick_unhandled),
    ("phone_offline", detect_phone_offline),
]


def detect_all(snap: dict) -> list[dict]:
    """Every detector, ordered (urgent first, then a fixed kind order, then team), with ids fw-1..n."""
    found = [a for _, fn in DETECTORS for a in fn(snap)]
    found.sort(
        key=lambda a: (
            LEVELS[a["level"]],
            KIND_ORDER.index(a["kind"]),
            a["team"] or "",
            json.dumps(a["evidence"], sort_keys=True),
        )
    )
    return [{"id": f"fw-{i}", **a} for i, a in enumerate(found, 1)]


# ---- 3. wording: MOCK-LLM rules, and the checked model call ----------------------------------------


def template(a: dict) -> dict:
    """Fixed wording from the evidence (MOCK-LLM, and the fallback when the model output is rejected)."""
    e, team, k = a["evidence"], a["team"], a["kind"]
    act = None  # None = the first allowed action for this kind
    if k == "team_idle":
        msg = f"{team} has recorded no visit for {e.get('duration') or str(e['minutes_idle']) + ' min'} and has {e['doors_left_today']} doors left today."
        sug = f"Call the team leader; if the team is blocked, re-plan without {team}."
    elif k == "gps_mismatch":
        where = f"building {e['building']}" if e["building"] is not None else "the farthest visit"
        msg = (f"{team} recorded {e['visits_far']} visit(s) far from the door: {where} "
               f"was recorded {e['farthest_m']} m away (limit {e['limit_m']} m).")  # fmt: skip
        sug = f"Call the team leader to confirm {where}."
    elif k == "behind_plan" and e["scope"] == "team_carryover":
        msg = f"{team} still has {e['doors_open_from_earlier_days']} doors open from earlier plan days."
        sug = f"Call the team leader; re-plan if {team} cannot finish them today."
    elif k == "behind_plan" and e["scope"] == "team_pace":
        msg = (f"{team} has visited {e['doors_visited_today']} of {e['doors_planned_today']} doors today; "
               f"about {e['doors_expected_by_now']} were expected by now.")  # fmt: skip
        sug = "Call the team leader to ask what is slowing them down."
    elif k == "behind_plan":
        when = "today is the deadline" if e["ring_day"] == e["deadline_day"] else "the deadline has passed"
        msg = (f"Ring {e['ring']}: {e['households_done']} of {e['households_total']} households done, the day-2 floor "
               f"needs {e['households_needed']} ({e['floor_pct']}%); {when}.")  # fmt: skip
        sug, act = f"Re-plan so ring {e['ring']} gets more team time.", "replan"
    elif k == "kits_low":
        msg = (f"{e['kits_in_store']} kits in store; today's remaining doors need {e['kits_needed_today']} "
               f"and the whole plan needs {e['kits_needed_plan']}.")  # fmt: skip
        sug = "Move kits to the teams or order more; re-plan if none can arrive."
    elif k == "sick_unhandled":
        b, m = e["building"], e["minutes_since_report"]
        msg, sug = {
            "no_case": (f"SICK reported at building {b} {m} min ago, but no case was created.",
                        f"Add the case at building {b} and place its pin, then draw its ring."),
            "needs_pin": (f"SICK at building {b} ({m} min ago): case {e['case']} still needs a pin.",
                          f"Place the pin for case {e['case']} so its ring can be drawn."),
            "possible_duplicate": (f"SICK at building {b} ({m} min ago): case {e['case']} is held as a possible duplicate.",
                                   f"Call the team to check whether case {e['case']} is a new person, then decide in Cases."),
            "no_ring": (f"SICK at building {b} ({m} min ago): case {e['case']} has no ring yet.",
                        f"Draw the ring for case {e['case']} and re-plan."),
            "ring_not_planned": (f"SICK at building {b} ({m} min ago): ring {e['ring']} is drawn but no plan covers it yet.",
                                 f"Re-plan to send a team to ring {e['ring']}."),
        }[e["state"]]  # fmt: skip
    elif k == "phone_offline":
        if e["never_seen"]:
            msg = f"{team}'s field phone has not signed in for {e.get('duration') or str(e['minutes_since_seen']) + ' min'}; {e['doors_left_today']} doors left today."
        else:
            msg = f"{team}'s field phone was last seen {e.get('duration') or str(e['minutes_since_seen']) + ' min'} ago; {e['doors_left_today']} doors left today."
        sug = "Call the team leader; visits can also be sent by SMS."
    else:  # pragma: no cover - every kind above has wording
        msg, sug = f"{k} alert.", "Check the field data."
    if k == "sick_unhandled":
        act = SICK_ACTION[e["state"]]
    return {"id": a["id"], "message": msg, "action": act or ALLOWED[k][0], "suggestion": sug}


def _counts(alerts: list[dict]) -> dict:
    return {"alerts": len(alerts), **{lv: sum(a["level"] == lv for a in alerts) for lv in LEVELS}}


def template_summary(alerts: list[dict], has_plan: bool) -> str:
    c = _counts(alerts)
    if not alerts:
        return (
            "No field issues found."
            if has_plan
            else "No plan is dispatched; only SICK replies were checked. No issues found."
        )
    parts = [f"{c[lv]} {lv}" for lv in LEVELS if c[lv]]
    return f"{c['alerts']} field alert(s): {', '.join(parts)}. Most urgent first."


def mock_word(payload: dict) -> dict:
    """MOCK-LLM rule set for task 'fieldwatch': keep the detector order, template wording."""
    alerts = payload["alerts"]
    return {
        "summary": template_summary(alerts, payload.get("has_plan", True)),
        "alerts": [template(a) for a in alerts],
    }


def word_schema(ids: list[str]) -> dict:
    return {
        "type": "object",
        "properties": {
            "summary": {"type": "string", "maxLength": 400},
            "alerts": {
                "type": "array",
                "maxItems": len(ids),
                "items": {
                    "type": "object",
                    "properties": {
                        "id": {"type": "string", "enum": ids},
                        "message": {"type": "string", "maxLength": 240},
                        "action": {"type": "string", "enum": list(ACTIONS)},
                        "suggestion": {"type": "string", "maxLength": 240},
                    },
                    "required": ["id", "message", "action", "suggestion"],
                },
            },
        },
        "required": ["summary", "alerts"],
    }


def check_words(out: dict, alerts: list[dict]) -> list[str]:
    """Every alert exactly once, an allowed action, and no number that is not in its evidence."""
    by_id = {a["id"]: a for a in alerts}
    got = [x.get("id") for x in out.get("alerts", [])]
    errs = []
    if sorted(got) != sorted(by_id):
        errs.append(f"return every alert id exactly once: expected {sorted(by_id)}, got {got}")
    for x in out.get("alerts", []):
        a = by_id.get(x.get("id"))
        if a is None:
            continue
        if x.get("action") not in ALLOWED[a["kind"]]:
            errs.append(f"{a['id']}: action {x.get('action')!r} not in {ALLOWED[a['kind']]}")
        facts = {"team": a["team"], "evidence": a["evidence"]}
        bad = ungrounded_numbers(f"{x.get('message', '')} {x.get('suggestion', '')}", facts)
        if bad:
            errs.append(f"{a['id']}: numbers not in its evidence: {bad}")
    bad = ungrounded_numbers(out.get("summary", ""), {"counts": _counts(alerts), "alerts": [{"team": a["team"], "evidence": a["evidence"]} for a in alerts]})  # fmt: skip
    if bad:
        errs.append(f"summary: numbers not in the alerts: {bad}")
    return errs


def _word(run: Run, alerts: list[dict], has_plan: bool) -> tuple[dict, str]:
    system, _ = prompt("fieldwatch")
    payload = {"has_plan": has_plan, "alerts": [{**{k: a[k] for k in ("id", "kind", "level", "team", "evidence")},
                                                 "allowed_actions": ALLOWED[a["kind"]]} for a in alerts]}  # fmt: skip
    try:
        out = run.llm_json("fieldwatch", system, "ALERTS: " + json.dumps(payload), word_schema([a["id"] for a in alerts]),
                           payload, check=lambda o: check_words(o, alerts))  # fmt: skip
        return out, ("MOCK-LLM template" if run.llm_mode == "mock" else "model") + " (number-checked)"
    except AgentStop as e:
        if e.status != "failed":
            raise
        run.step("decide", "Model wording failed the checks; using the fixed template wording instead")
        return mock_word(payload), "template (model output rejected)"


# ---- the run ----------------------------------------------------------------------------------------


def run_fieldwatch(conn: sqlite3.Connection, district_id: str, *, trigger: str = "officer",
                   at: datetime | None = None) -> dict:  # fmt: skip
    """Snapshot -> detectors -> ranked, worded alerts. Returns the field-watch API shape."""
    _, pv = prompt("fieldwatch")
    other, run = start_alone(conn, district_id, AGENT, lambda: Run(
        conn, district_id, AGENT, trigger, {"at": _iso(at) if at else None}, tools=TOOLS, prompt_version=pv))  # fmt: skip
    if run is None:
        return {**empty(), "run_id": other, "status": "blocked", "error": "another field watch run is already in progress",
                "summary": "Field watch is already running; try again in a moment."}  # fmt: skip
    try:
        run.step("plan", "Snapshot -> 6 fixed detectors -> model ranks and words the alerts (number-checked)"
                         " -> the officer decides. Read-only: no approve, dispatch, message or plan tool.")  # fmt: skip
        snap = run.tool("snapshot", {"district": district_id}, lambda: snapshot(conn, district_id, at))
        skipped = []
        if not snap["gps_stored"]:
            skipped.append("gps_mismatch: visits carry no phone GPS yet (no field_visits table)")
        if not snap["plan"]:
            skipped.append("no dispatched plan: only SICK replies were checked")
        for s in skipped:
            run.step("observe", f"skipped {s}")
        for name, fn in DETECTORS:
            found = run.tool(f"detect_{name}", {}, lambda fn=fn: fn(snap))
            if found:
                run.step("observe", f"{name}: {len(found)} alert(s)")
        alerts = detect_all(snap)
        if alerts:
            words, source = _word(run, alerts, bool(snap["plan"]))
            pos = {x["id"]: i for i, x in enumerate(words["alerts"])}
            w = {x["id"]: x for x in words["alerts"]}
            alerts.sort(
                key=lambda a: (LEVELS[a["level"]], pos.get(a["id"], 999))
            )  # model ranks within a level
            alerts = [{**a, "message": guardrails.guard_output(w[a["id"]]["message"]), "action": w[a["id"]]["action"],
                       "suggestion": guardrails.guard_output(w[a["id"]]["suggestion"])} for a in alerts]  # fmt: skip
            summary = guardrails.guard_output(words["summary"])
            run.step("decide", f"{len(alerts)} alert(s) for the officer; the agent takes no action itself")
        else:
            summary, source = template_summary([], bool(snap["plan"])), "rules (no alerts, no model call)"
            run.step("decide", "No alerts: no model call")
        out = {"action": f"{len(alerts)} alert(s)", "at": snap["now"], "summary": summary,
               "alerts": [_public(a) for a in alerts], "wording": source, "skipped": skipped,
               "thresholds": snap["thresholds"], "plan_id": snap["plan"]["id"] if snap["plan"] else None,
               "counts": _counts(alerts)}  # fmt: skip
        return view_output(run.finish(out))
    except AgentStop as e:
        return view_failed(run.fail(e), _iso(datetime.now(UTC)))
    except Exception as e:
        run.fail(e)
        raise


def _public(a: dict) -> dict:
    return {
        k: a[k]
        for k in ("id", "level", "kind", "team_id", "team", "message", "suggestion", "action", "evidence")
    }


# ---- API shape ---------------------------------------------------------------------------------------


def empty() -> dict:
    from ringfence.agents import llm

    return {"run_id": None, "at": None, "llm_mode": llm.mode(), "status": None,
            "summary": "Field watch has not run yet.", "alerts": []}  # fmt: skip


def view_output(res: dict) -> dict:
    return {
        "run_id": res["run_id"],
        "at": res["at"],
        "llm_mode": res["llm_mode"],
        "status": res["status"],
        "summary": res["summary"],
        "alerts": res["alerts"],
        **{k: res.get(k) for k in ("wording", "skipped", "thresholds", "plan_id", "counts")},
    }


def view_failed(res: dict, at: str | None = None) -> dict:
    err = (res.get("error") or "").removeprefix("AgentStop: ")  # the stored error carries the class name
    return {**empty(), "run_id": res["run_id"], "at": at, "llm_mode": res["llm_mode"], "status": res["status"],
            "error": err, "summary": f"Field watch did not run: {err}"}  # fmt: skip


def latest(conn: sqlite3.Connection, district_id: str) -> dict:
    """The newest finished field-watch run as the API shape, or the empty shape."""
    r = one(conn, "SELECT id, status, llm_mode, output_json, error, started_at, ended_at FROM agent_runs"
                  " WHERE district_id=? AND agent=? AND status != 'running' ORDER BY started_at DESC LIMIT 1",
            (district_id, AGENT))  # fmt: skip
    if r is None:
        return empty()
    if r["status"] == "succeeded" and r["output_json"]:
        return view_output(
            {
                "run_id": r["id"],
                "status": r["status"],
                "llm_mode": r["llm_mode"],
                **json.loads(r["output_json"]),
            }
        )
    return view_failed({"run_id": r["id"], "llm_mode": r["llm_mode"], "status": r["status"], "error": r["error"]},
                       _iso(_ts(r["ended_at"])) if r["ended_at"] else None)  # fmt: skip
