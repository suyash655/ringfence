"""Field replies -> building status -> ring progress. The text itself is read in fieldtext.py."""

from __future__ import annotations

import json
import sqlite3

from ringfence.db import now, one, rows
from ringfence.fieldtext import case_words, has_doors, ill, parse, people

__all__ = ["apply_report", "case_words", "has_doors", "ill", "parse", "people", "update_ring_state"]


def apply_report(conn: sqlite3.Connection, team_id: str, text: str) -> dict:
    """Apply a team's reply. Only buildings assigned to this team's ring(s) can be changed."""
    parsed = parse(text)
    team = one(conn, "SELECT * FROM teams WHERE id = ?", (team_id,))
    plan = one(
        conn,
        "SELECT * FROM plans WHERE district_id=? AND status='dispatched' ORDER BY created_at DESC, rowid DESC LIMIT 1",
        (team["district_id"],),
    )
    allowed: set[int] = set()
    if plan:
        for a in json.loads(plan["plan_json"])["assignments"]:
            if a["team_id"] == team_id:
                allowed.update(a["targets"])
    # Doors from an EARLIER plan this team was sent: a phone without signal can report them after the
    # officer has sent a new plan. The visit happened, so it counts, unless the door is already done.
    earlier: set[int] = set()
    for old in rows(
        conn,
        "SELECT plan_json FROM plans WHERE district_id=? AND status='superseded'"
        " AND id IN (SELECT plan_id FROM ledger WHERE kind='dispatch')",
        (team["district_id"],),
    ):
        for a in json.loads(old["plan_json"])["assignments"]:
            if a["team_id"] == team_id:
                earlier.update(a["targets"])
    earlier -= allowed
    allowed |= earlier
    applied, rejected, sick_targets = [], [], []
    undone_sick: list[int] = []  # a SICK taken back: the officer decides about the case
    kit_delta = 0
    # one query for every building number in the reply (parse() caps how many)
    wanted = sorted({n for nums in parsed["actions"].values() for n in nums} & allowed)
    found: dict[int, dict] = {}
    for i in range(0, len(wanted), 500):
        chunk = wanted[i : i + 500]
        q = ",".join("?" * len(chunk))
        found.update({r["id"]: r for r in rows(conn, f"SELECT * FROM targets WHERE id IN ({q})", chunk)})  # noqa: S608 (only ? placeholders)
    for action, nums in parsed["actions"].items():
        for n in nums:
            t = found.get(n)
            if t is None or n not in allowed:
                rejected.append({"building": n, "reason": "not in this team's dispatched list"})
                continue
            if n in earlier and t["status"] == "done" and action != "done":
                rejected.append({"building": n, "reason": "already done under a newer plan"})
                continue
            if t["status"] != "done" and action == "done":
                kit_delta += t["households"]  # kits go out once per building, not per report
            elif t["status"] == "done" and action == "undo":
                kit_delta -= t["households"]  # undoing a DONE puts its kits back
            found[n] = {
                **t,
                "status": "assigned" if action == "undo" else action,
            }  # a repeat in one reply sees this
            if action == "undo":
                conn.execute(
                    "UPDATE targets SET status='assigned', visited_at=NULL, updated_at=? WHERE id=?",
                    (now(), n),
                )
            else:
                conn.execute(
                    "UPDATE targets SET status=?, visited_at=?, updated_at=? WHERE id=?",
                    (action, now(), now(), n),
                )
            if action == "sick":
                sick_targets.append(n)
            elif action == "undo" and t["status"] == "sick":
                undone_sick.append(n)
            applied.append({"building": n, "status": action})
    if kit_delta:
        conn.execute(
            "UPDATE stock SET qty = max(0, qty - ?), updated_at=? WHERE district_id=? AND item='hygiene_kit'",
            (kit_delta, now(), team["district_id"]),
        )
    rings_touched = {found[a["building"]]["ring_id"] for a in applied}
    for rid in rings_touched:
        update_ring_state(conn, rid)
    # A NEW sick person inside a ring means the ring needs re-planning. This is an event, set once
    # here; it stays 'reopened' until a new plan is dispatched (approvals.dispatch -> in_progress).
    for n in sick_targets:
        rid = found[n]["ring_id"]
        conn.execute(
            "UPDATE rings SET state='reopened', state_note=?, updated_at=? WHERE id=? AND state IN ('in_progress','covered','watching')",
            (f"SICK reported at building {n}", now(), rid),
        )
    return {
        **parsed,
        "applied": applied,
        "rejected": rejected,
        "sick_targets": sick_targets,
        "undone_sick": undone_sick,
        "kits_used": kit_delta,  # negative when an UNDO returned kits
    }


def update_ring_state(conn: sqlite3.Connection, ring_id: str) -> str:
    r = one(conn, "SELECT * FROM rings WHERE id=?", (ring_id,))
    c = one(
        conn,
        "SELECT sum(CASE WHEN status IN ('pending','assigned') THEN 1 ELSE 0 END) AS open,"
        " sum(CASE WHEN status='done' THEN households ELSE 0 END) AS hh_done, sum(households) AS hh,"
        " sum(CASE WHEN status='sick' THEN 1 ELSE 0 END) AS sick FROM targets WHERE ring_id=?",
        (ring_id,),
    )
    state = r["state"]
    # 'reopened' is set only by a new SICK report (apply_report) and cleared only by dispatch, so a
    # ring cannot flip back and forth on later reports from the same old SICK building.
    if state in ("planned", "in_progress") and c["hh_done"]:
        state = "covered" if not c["open"] and c["hh_done"] >= 0.8 * (c["hh"] or 1) else "in_progress"
    if state != r["state"]:
        conn.execute("UPDATE rings SET state=?, updated_at=? WHERE id=?", (state, now(), ring_id))
    return state
