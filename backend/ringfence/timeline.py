"""Operations-room read models: the response clock, the activity feed, door replay and the team board.

Everything here is read-only and computed from database timestamps. Nothing is estimated or
filled in: a step that has not happened is null, never guessed.

Two clocks exist in RingFence and they are kept apart:
- wall clock: the ISO-8601 UTC timestamps the database writes (cases.reported_at, rings.created_at,
  ledger.created_at, targets.visited_at ...). The response clock measures these.
- response day: the simulated day counter (ops_settings clock_day, "Next day" in the console). The
  scripted demo advances it in seconds, so DEMO wall-clock gaps are short. Rows are stamped with
  the day they happened (cases.day_index, rings.day_index, targets.visited_day); those are reported
  next to the wall-clock numbers, never mixed into them.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime
from statistics import median

from ringfence import visits
from ringfence.db import get_setting, one, rows

# Steps of the response clock, in order: (key, from timestamp, to timestamp, label).
STEPS = (
    ("report_to_ring", "reported_at", "ring_built_at", "Report to ring built"),
    ("ring_to_plan", "ring_built_at", "planned_at", "Ring to first plan"),
    ("plan_to_approval", "planned_at", "plan_approved_at", "Plan to officer approval"),
    ("approval_to_dispatch", "plan_approved_at", "dispatched_at", "Approval to teams sent"),
    ("dispatch_to_first_door", "dispatched_at", "first_door_at", "Teams sent to first door"),
)
TOTAL = ("report_to_first_door", "reported_at", "first_door_at", "Report to first door (total)")

CLOCK_NOTE = (
    "Wall-clock time between database timestamps (UTC). The scripted DEMO runs a whole response day "
    "in seconds, so DEMO gaps are short; the response day each step happened on (D0, D1 ...) is the "
    "simulated demo clock and is shown separately. first_door_at is the earliest recorded visit in the "
    "ring; a door's visit time is its LATEST report, so this can be later than the true first knock, "
    "never earlier."
)

# A team with doors left and no contact for this long is flagged on the team board. A RingFence
# DEMO default for the wall screen, not an SOP threshold.
NO_CONTACT_FLAG_MIN = 60


def parse_ts(ts: str | None) -> datetime | None:
    if not ts:
        return None
    try:
        return datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except ValueError:
        return None


def seconds_between(a: str | None, b: str | None) -> int | None:
    ta, tb = parse_ts(a), parse_ts(b)
    if ta is None or tb is None:
        return None
    return max(0, round((tb - ta).total_seconds()))


def _hours(s: int | None) -> float | None:
    return None if s is None else round(s / 3600, 3)


def _now() -> datetime:
    return datetime.now(UTC)


def plan_ring_ids(plan_json: str) -> set[str]:
    """The real rings a plan sends teams into. A cluster plan's assignments name zones; its zone map
    lists the member rings."""
    try:
        p = json.loads(plan_json)
    except ValueError:
        return set()
    zones = p.get("zones") or {}
    out: set[str] = set()
    for a in p.get("assignments", []):
        if not a.get("targets"):
            continue
        rid = a.get("ring_id")
        out.update(zones[rid].get("ring_ids", []) if rid in zones else [rid])
    return out


def _first_by_ring(items: list[tuple[str, str, set[str]]]) -> dict[str, tuple[str, str]]:
    """items: (timestamp, plan_id, ring_ids). Returns ring_id -> (earliest timestamp, plan_id)."""
    out: dict[str, tuple[str, str]] = {}
    for ts, pid, rids in items:
        t = parse_ts(ts)
        for rid in rids:
            cur = out.get(rid)
            if cur is None or t < parse_ts(cur[0]):
                out[rid] = (ts, pid)
    return out


def response_clock(conn: sqlite3.Connection, district_id: str) -> dict:
    """Per case: report -> ring -> first plan -> approval -> dispatch -> first door, with the time
    between each step, plus district medians over the cases where both ends of a step happened."""
    plans = rows(
        conn,
        "SELECT id, created_at, day_index, status, plan_json FROM plans WHERE district_id=? AND status != 'infeasible'",
        (district_id,),
    )
    rings_of = {p["id"]: plan_ring_ids(p["plan_json"]) for p in plans}
    plan_day = {p["id"]: p["day_index"] for p in plans}
    ledger = rows(
        conn,
        "SELECT kind, plan_id, created_at FROM ledger WHERE district_id=? AND kind IN ('approved','dispatch') ORDER BY seq",
        (district_id,),
    )
    planned = _first_by_ring([(p["created_at"], p["id"], rings_of[p["id"]]) for p in plans])
    approved = _first_by_ring(
        [
            (e["created_at"], e["plan_id"], rings_of.get(e["plan_id"], set()))
            for e in ledger
            if e["kind"] == "approved"
        ]
    )
    dispatched = _first_by_ring(
        [
            (e["created_at"], e["plan_id"], rings_of.get(e["plan_id"], set()))
            for e in ledger
            if e["kind"] == "dispatch"
        ]
    )
    first_door = {
        r["ring_id"]: r
        for r in rows(
            conn,
            "SELECT t.ring_id, min(t.visited_at) AS at,"
            " (SELECT t2.visited_day FROM targets t2 WHERE t2.ring_id=t.ring_id AND t2.visited_at IS NOT NULL"
            "  ORDER BY t2.visited_at, t2.id LIMIT 1) AS day"
            " FROM targets t JOIN rings r ON r.id=t.ring_id WHERE r.district_id=? AND t.visited_at IS NOT NULL"
            " GROUP BY t.ring_id",
            (district_id,),
        )
    }
    cases = rows(
        conn,
        "SELECT c.id, c.label, c.status, c.reported_at, c.day_index AS report_day, c.death_reported, c.synthetic,"
        " r.id AS ring_id, r.label AS ring_label, r.state AS ring_state, r.created_at AS ring_built_at,"
        " r.day_index AS ring_day"
        " FROM cases c LEFT JOIN rings r ON r.case_id=c.id AND r.deleted_at IS NULL"
        " WHERE c.district_id=? AND c.deleted_at IS NULL AND c.status != 'rejected'"
        " AND NOT (c.duplicate_of IS NOT NULL AND c.status='closed')"
        " ORDER BY c.reported_at, c.rowid",
        (district_id,),
    )
    now = _now()
    out = []
    for c in cases:
        rid = c["ring_id"]
        pl = planned.get(rid) if rid else None
        ap = approved.get(rid) if rid else None
        dp = dispatched.get(rid) if rid else None
        fd = first_door.get(rid) if rid else None
        item = {
            "case_id": c["id"],
            "label": c["label"],
            "status": c["status"],
            "death_reported": bool(c["death_reported"]),
            "ring_id": rid,
            "ring_label": c["ring_label"],
            "ring_state": c["ring_state"],
            "reported_at": c["reported_at"],
            "ring_built_at": c["ring_built_at"],
            "planned_at": pl[0] if pl else None,
            "plan_approved_at": ap[0] if ap else None,
            "approved_plan_id": ap[1] if ap else None,
            "dispatched_at": dp[0] if dp else None,
            "first_door_at": fd["at"] if fd else None,
            "days": {  # response day (simulated DEMO clock) each step happened on; null = not recorded
                "reported": c["report_day"],
                "ring_built": c["ring_day"],
                "planned": plan_day.get(pl[1]) if pl else None,
                "approved": plan_day.get(ap[1]) if ap else None,
                "first_door": fd["day"] if fd else None,
            },
        }
        item["seconds"] = {k: seconds_between(item[a], item[b]) for k, a, b, _ in (*STEPS, TOTAL)}
        item["hours"] = {k: _hours(v) for k, v in item["seconds"].items()}
        done = {k: v for k, v in item["seconds"].items() if v is not None and k != TOTAL[0]}
        item["slowest_step"] = max(done, key=lambda k: done[k]) if done else None
        # the first step that has not happened yet, and how long the case has waited for it
        nxt = next((k for k, a, b, _ in STEPS if item[a] and not item[b]), None)
        active = c["status"] not in ("closed", "rejected") and nxt is not None
        last = next((item[a] for k, a, _b, _ in STEPS if k == nxt), None) if nxt else None
        item["waiting_for"] = nxt if active else None
        item["waiting_seconds"] = (
            max(0, round((now - parse_ts(last)).total_seconds())) if active and parse_ts(last) else None
        )
        out.append(item)
    medians = {}
    for k, _a, _b, label in (*STEPS, TOTAL):
        vals = [x["seconds"][k] for x in out if x["seconds"][k] is not None]
        m = median(vals) if vals else None
        medians[k] = {
            "label": label,
            "n": len(vals),
            "seconds": m,
            "hours": _hours(m) if m is not None else None,
        }
    return {
        "district_id": district_id,
        "generated_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "clock_day": int(get_setting(conn, "clock_day", "0")),
        "steps": [{"key": k, "from": a, "to": b, "label": lab} for k, a, b, lab in STEPS],
        "total": {"key": TOTAL[0], "from": TOTAL[1], "to": TOTAL[2], "label": TOTAL[3]},
        "cases": out,
        "medians": medians,
        "data_label": "DEMO" if any(c["synthetic"] for c in cases) else "RECORDED",
        "source": "cases.reported_at, rings.created_at, plans.created_at, ledger (approved, dispatch), targets.visited_at",
        "note": CLOCK_NOTE,
    }


# ---- activity feed --------------------------------------------------------------------------------

LEDGER_TEXT = {
    "approval_requested": ("APPROVAL", "Approval code sent to the officer for plan {d}"),
    "approved": ("APPROVED", "Plan {d} approved by the officer ({channel}, {strength})"),
    "rejected": ("REJECTED", "Approval refused for plan {d}: {reason}"),
    "dispatch": ("DISPATCH", "Plan {d} sent to teams ({n} messages)"),
    "dispatch_refused": ("REFUSED", "Dispatch of plan {d} refused: {reason}"),
    "revoked": ("REVOKED", "Plan {d} revoked"),
}


# Within one second, what normally causes what: a message arrives, an agent runs, a case and its ring
# are made, a plan, its approval and dispatch, then the team replies.
FEED_ORDER = {"INBOX": 0, "BLOCKED": 0, "AGENT": 1, "CASE": 2, "RING": 3, "PLAN": 4, "APPROVAL": 5, "GUARD": 5, "CODE": 6,
              "REJECTED": 7, "APPROVED": 7, "DISPATCH": 8, "REFUSED": 8, "REVOKED": 8, "REPLY": 9}  # fmt: skip


def activity_feed(conn: sqlite3.Connection, district_id: str, limit: int = 60) -> dict:
    """The latest events across the response, newest first, as dispatch-log lines. Message bodies are
    shown only for team visit replies (door numbers); case reports show the case label, not the text."""
    items: list[dict] = []

    def add(at, kind, text, *, level="info", source, ref=None):
        if at:
            items.append({"at": at, "kind": kind, "text": text, "level": level, "source": source, "ref": ref})

    for c in rows(
        conn,
        "SELECT id, label, status, reported_at, location_text, death_reported, duplicate_of FROM cases"
        " WHERE district_id=? AND deleted_at IS NULL ORDER BY reported_at DESC LIMIT ?",
        (district_id, limit),
    ):
        extra = " · needs a pin" if c["status"] == "needs_pin" else ""
        extra += " · possible duplicate" if c["duplicate_of"] else ""
        extra += " · death reported" if c["death_reported"] else ""
        add(c["reported_at"], "CASE", f"{c['label']} reported{extra}", source="cases", ref=c["id"],
            level="alert" if c["death_reported"] else "info")  # fmt: skip
    for r in rows(
        conn,
        "SELECT r.id, r.label, r.created_at, c.label AS case_label,"
        " (SELECT count(*) FROM targets t WHERE t.ring_id=r.id) AS buildings,"
        " (SELECT coalesce(sum(households),0) FROM targets t WHERE t.ring_id=r.id) AS hh"
        " FROM rings r JOIN cases c ON c.id=r.case_id WHERE r.district_id=? AND r.deleted_at IS NULL"
        " ORDER BY r.created_at DESC LIMIT ?",
        (district_id, limit),
    ):
        add(r["created_at"], "RING", f"{r['label']} built around {r['case_label']} · {r['buildings']} buildings,"
            f" ~{r['hh']} homes (estimate)", source="rings", ref=r["id"])  # fmt: skip
    for p in rows(
        conn,
        "SELECT id, created_at, status, digest, solver_status, json_extract(plan_json, '$.shape') AS shape"
        " FROM plans WHERE district_id=? ORDER BY created_at DESC, rowid DESC LIMIT ?",
        (district_id, limit),
    ):
        what = "cluster plan" if p["shape"] == "cluster" else "plan"
        if p["status"] == "infeasible":
            add(p["created_at"], "PLAN", f"No {what} meets the rules ({p['solver_status']}): officer must decide",
                level="alert", source="plans", ref=p["id"])  # fmt: skip
        else:
            add(p["created_at"], "PLAN", f"New {what} {p['digest'][:8]} · solver {p['solver_status']}, checked",
                source="plans", ref=p["id"])  # fmt: skip
    for e in rows(
        conn,
        "SELECT seq, kind, plan_digest, channel, strength, detail_json, created_at FROM ledger WHERE district_id=?"
        " ORDER BY seq DESC LIMIT ?",
        (district_id, limit),
    ):
        tag, tpl = LEDGER_TEXT.get(e["kind"], (e["kind"].upper(), "{kind} plan {d}"))
        try:
            det = json.loads(e["detail_json"]) or {}
        except ValueError:
            det = {}
        text = tpl.format(d=e["plan_digest"][:8], channel=e["channel"], strength=e["strength"], kind=e["kind"],
                          reason=det.get("reason", "see ledger"), n=det.get("messages", "?"))  # fmt: skip
        add(e["created_at"], tag, text, source="ledger", ref=f"ledger#{e['seq']}",
            level="alert" if e["kind"] in ("rejected", "dispatch_refused", "revoked") else "info")  # fmt: skip
    for m in rows(
        conn,
        "SELECT m.id, m.party, m.body, m.status, m.created_at, e.kind FROM messages m"
        " LEFT JOIN events e ON e.id=m.event_id WHERE m.district_id=? AND m.direction='in'"
        " ORDER BY m.created_at DESC, m.rowid DESC LIMIT ?",
        (district_id, limit),
    ):
        if m["status"] == "blocked":
            add(m["created_at"], "BLOCKED", f"Message from {m['party']} blocked by a guardrail", level="alert",
                source="messages", ref=m["id"])  # fmt: skip
        elif m["kind"] == "visit_report":
            add(m["created_at"], "REPLY", f"{m['party']}: {m['body'][:90]}", source="messages", ref=m["id"])
        elif m["kind"] == "approval_reply":
            add(m["created_at"], "CODE", f"{m['party']} replied with an approval code", source="messages",
                ref=m["id"])  # fmt: skip
        elif m["kind"] == "case_report":
            add(m["created_at"], "INBOX", f"Case report from {m['party']}", source="messages", ref=m["id"])
        else:
            add(m["created_at"], "INBOX", f"Message from {m['party']}", source="messages", ref=m["id"])
    for g in rows(
        conn,
        "SELECT id, rule, action, detail, created_at FROM guardrail_events WHERE district_id=? OR district_id IS NULL"
        " ORDER BY id DESC LIMIT ?",
        (district_id, limit),
    ):
        add(g["created_at"], "GUARD", f"{g['rule'].replace('_', ' ')} · {g['action']} · {g['detail'][:90]}",
            level="alert" if g["action"] == "blocked" else "info", source="guardrail_events", ref=f"guard#{g['id']}")  # fmt: skip
    for a in rows(
        conn,
        "SELECT id, agent, trigger, status, llm_mode, steps, started_at FROM agent_runs WHERE district_id=?"
        " ORDER BY started_at DESC LIMIT ?",
        (district_id, limit),
    ):
        add(a["started_at"], "AGENT", f"{a['agent']} agent · {a['status']} · {a['steps']} steps · {a['llm_mode']}"
            f" · trigger {a['trigger'][:30]}", level="alert" if a["status"] in ("failed", "blocked") else "info",
            source="agent_runs", ref=a["id"])  # fmt: skip
    epoch = datetime.min.replace(tzinfo=UTC)

    def order(x):  # timestamps have one-second resolution: within a second, list in causal order
        t = parse_ts(x["at"]) or epoch
        return (t.replace(microsecond=0), FEED_ORDER.get(x["kind"], 5))

    items.sort(key=order, reverse=True)
    synthetic = one(
        conn,
        "SELECT (SELECT count(*) FROM cases WHERE district_id=? AND synthetic=1)"
        " + (SELECT count(*) FROM teams WHERE district_id=? AND synthetic=1) AS n",
        (district_id, district_id),
    )["n"]
    return {
        "items": items[:limit],
        "data_label": "DEMO" if synthetic else "RECORDED",
        "source": "cases, rings, plans, ledger, messages (inbound), guardrail_events, agent_runs",
        "note": "Times are database timestamps (UTC). Message text is shown only for team visit replies.",
    }


# ---- door replay -----------------------------------------------------------------------------------


def door_days(conn: sqlite3.Connection, district_id: str) -> dict:
    """For the day scrubber: each ring's response day and each door's last status and the response
    day of its last report. Only the latest status of a door is stored, so a replay shows each door
    in its final recorded state from the day of its last report."""
    ring_rows = rows(
        conn,
        "SELECT id, label, day_index, created_at, lat, lon, radius_m, state FROM rings"
        " WHERE district_id=? AND deleted_at IS NULL ORDER BY created_at",
        (district_id,),
    )
    doors = rows(
        conn,
        "SELECT t.id AS target_id, t.ring_id, t.status, t.households, t.visited_at, t.visited_day"
        " FROM targets t JOIN rings r ON r.id=t.ring_id WHERE r.district_id=? AND r.deleted_at IS NULL ORDER BY t.id",
        (district_id,),
    )
    today = int(get_setting(conn, "clock_day", "0"))
    days = [today] + [r["day_index"] for r in ring_rows if r["day_index"] is not None]
    days += [d["visited_day"] for d in doors if d["visited_day"] is not None]
    return {
        "today": today,
        "last_day": max(days),
        "rings": ring_rows,
        "doors": doors,
        "rings_day_not_recorded": sum(r["day_index"] is None for r in ring_rows),
        "doors_day_not_recorded": sum(
            d["visited_at"] is not None and d["visited_day"] is None for d in doors
        ),
        "source": "rings.day_index, targets.status, targets.visited_day (response day of the last report)",
        "note": "Only each door's latest status is stored: the replay shows it from the day of its last report.",
    }


# ---- team board ------------------------------------------------------------------------------------


def team_board(conn: sqlite3.Connection, district_id: str) -> dict:
    """Per active team: today's door list (day 1 of the latest dispatched plan, the same list the field
    app shows), doors done and left, kits in the bag if the team reported them (STOCK n), and the
    time of the last contact (an inbound message from the team leader, or the field app in use)."""
    plan = one(
        conn,
        "SELECT id, digest, plan_json, day_index, updated_at FROM plans WHERE district_id=? AND status='dispatched'"
        " ORDER BY created_at DESC LIMIT 1",
        (district_id,),
    )
    dispatched_at = None
    lists: dict[str, list[int]] = {}
    all_lists: dict[str, list[int]] = {}
    if plan:
        d = one(
            conn,
            "SELECT min(created_at) AS t FROM ledger WHERE plan_id=? AND kind='dispatch'",
            (plan["id"],),
        )
        dispatched_at = d["t"] if d else None
        for a in json.loads(plan["plan_json"]).get("assignments", []):
            all_lists.setdefault(a["team_id"], []).extend(a["targets"])
            if a["day"] == 0:
                lists.setdefault(a["team_id"], []).extend(a["targets"])
    teams = rows(
        conn,
        "SELECT t.id, t.name, t.homes_per_day, t.synthetic, t.leader_id, p.name AS leader_name FROM teams t"
        " LEFT JOIN people p ON p.id=t.leader_id WHERE t.district_id=? AND t.active=1 AND t.deleted_at IS NULL"
        " ORDER BY t.name",
        (district_id,),
    )
    ids = sorted({i for v in all_lists.values() for i in v})
    status: dict[int, dict] = {}
    for i in range(0, len(ids), 500):
        chunk = ids[i : i + 500]
        q = ",".join("?" * len(chunk))
        status.update(
            {
                r["id"]: r
                for r in rows(conn, f"SELECT id, status, visited_at FROM targets WHERE id IN ({q})", chunk)  # noqa: S608 (only ? placeholders)
            }
        )
    now = _now()
    out = []
    for t in teams:
        today = [status[i] for i in lists.get(t["id"], []) if i in status]
        mine = [status[i] for i in all_lists.get(t["id"], []) if i in status]
        parties = [p for p in (t["leader_name"], t["name"]) if p]
        q = ",".join("?" * len(parties))
        msgs = rows(
            conn,
            f"SELECT body, created_at FROM messages WHERE district_id=? AND direction='in' AND party IN ({q})"  # noqa: S608 (only ? placeholders)
            " ORDER BY created_at DESC, rowid DESC LIMIT 50",
            (district_id, *parties),
        )
        last_msg = msgs[0]["created_at"] if msgs else None
        fa = one(conn, "SELECT max(last_used_at) AS t FROM field_access WHERE team_id=?", (t["id"],))
        last_app = fa["t"] if fa else None
        cands = [(parse_ts(x), x, src) for x, src in ((last_msg, "message"), (last_app, "field app")) if x]
        last = max(cands, key=lambda c: c[0]) if cands else None
        kits = next(
            (
                {"qty": s, "at": m["created_at"]}
                for m in msgs
                if (s := visits.parse(m["body"])["stock_left"]) is not None
            ),
            None,
        )
        last_visit = max((d["visited_at"] for d in mine if d["visited_at"]), default=None)
        left_today = sum(d["status"] in ("pending", "assigned") for d in today)
        minutes = round((now - last[0]).total_seconds() / 60) if last else None
        since_dispatch = (
            round((now - parse_ts(dispatched_at)).total_seconds() / 60) if dispatched_at else None
        )
        silent = minutes if minutes is not None else (since_dispatch if mine else None)
        out.append({
            "team_id": t["id"],
            "name": t["name"],
            "homes_per_day": t["homes_per_day"],
            "doors_today": len(today),
            "done_today": sum(d["status"] == "done" for d in today),
            "visited_today": sum(d["status"] not in ("pending", "assigned") for d in today),
            "left_today": left_today,
            "doors_on_list": len(mine),
            "done_on_list": sum(d["status"] == "done" for d in mine),
            "kits_reported": kits,
            "last_contact_at": last[1] if last else None,
            "last_contact_via": last[2] if last else None,
            "last_visit_at": last_visit,
            "minutes_since_contact": minutes,
            "no_contact_flag": bool(left_today and silent is not None and silent >= NO_CONTACT_FLAG_MIN),
            "synthetic": bool(t["synthetic"]),
        })  # fmt: skip
    return {
        "generated_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "clock_day": int(get_setting(conn, "clock_day", "0")),
        "plan": {
            "id": plan["id"],
            "digest": plan["digest"][:8],
            "day_index": plan["day_index"],
            "dispatched_at": dispatched_at,
        }
        if plan
        else None,  # fmt: skip
        "teams": out,
        "no_contact_flag_min": NO_CONTACT_FLAG_MIN,
        "data_label": "DEMO" if any(t["synthetic"] for t in out) else "RECORDED",
        "source": "plans (latest dispatched, day-1 lists), targets.status, messages (inbound from the team leader),"
        " field_access.last_used_at",
        "note": f"Flag: doors left today and no contact for {NO_CONTACT_FLAG_MIN} min or more (a DEMO default, not an SOP"
        " threshold). Kits in the bag only when the team sent STOCK n.",
    }
