"""Inbound messages from any channel -> one event envelope -> routed by sender role.

  officer + "APPROVE <code>"  -> approval reply (validated against the plan fingerprint)
  team leader (chw)           -> visit report (deterministic keyword parser); a text about a sick
                                 person is a case report; a text with both is handled as both
  clinic / unknown            -> case report (Intake agent, Layer 5)
Every message first passes guardrails.guard_input (size, hidden chars, rate limit, PII, injection flags).
Message text is DATA. It is stored, parsed and shown, never executed as an instruction.
"""

from __future__ import annotations

import contextvars
import json
import re
import sqlite3

from ringfence import approvals, channels, guardrails, i18n, services, treatment, visits
from ringfence.db import dumps, get_setting, new_id, now, one, rows
from ringfence.seed import phone_hash

APPROVE_RE = re.compile(r"^\s*(approve|aprovar|aprovo)\s+([a-z2-7]{6})\s*$", re.I)
_handlers: dict[str, object] = {}


def register_handler(kind: str, fn) -> None:
    """Agents register themselves here (Layer 5) so this module stays free of LLM code.
    Input guardrails are NOT a handler: they always run (guardrails.guard_input)."""
    _handlers[kind] = fn


def _store_message(
    conn, district_id, direction, channel, party, body, status, event_id=None, plan_id=None
) -> str:
    mid = new_id("msg")
    conn.execute(
        "INSERT INTO messages(id, district_id, direction, channel, party, body, status, event_id, plan_id) VALUES (?,?,?,?,?,?,?,?,?)",
        (mid, district_id, direction, channel, party, body, status, event_id, plan_id),
    )
    return mid


# Set by the Telegram adapter while it handles a message from a member of the public (no person
# record), so the reply to THAT sender goes back to their chat. Messages to anyone else never use it.
reply_chat: contextvars.ContextVar[str | None] = contextvars.ContextVar("reply_chat", default=None)


def linked_chat(conn, person_id: str | None) -> str | None:
    """The person's Telegram chat, if they linked one and have not sent /stop."""
    if not person_id:
        return None
    r = one(
        conn,
        "SELECT chat_id FROM telegram_links WHERE person_id=? AND stopped_at IS NULL",
        (person_id,),
    )
    return r["chat_id"] if r else None


def reply(conn, district_id: str, person: dict, body: str, *, event_id=None, plan_id=None) -> dict:
    chat = linked_chat(conn, person.get("id")) if person.get("id") else reply_chat.get()
    res = channels.send(person["name"], body, to_officer=person.get("role") == "officer", telegram_chat=chat)
    _store_message(
        conn, district_id, "out", res["channel"], person["name"], body, res["status"], event_id, plan_id
    )
    return res


def send_to_team(team: dict, body: str, conn=None) -> dict:
    chat = linked_chat(conn, team.get("leader_id")) if conn is not None else None
    return channels.send(team["name"], body, telegram_chat=chat)


def _rules_line(plan: dict, lang: str = "en") -> str:
    r = plan.get("rules") or {}
    parts = [i18n.t(lang, "rule_index" if r.get("index_day1") else "rule_no_index")]
    if r.get("floor_pct_by_day2"):
        parts.append(i18n.t(lang, "rule_day2", p=f"{r['floor_pct_by_day2']:.0%}"))
    if r.get("floor_by_day3"):
        parts.append(i18n.t(lang, "rule_day3", p=f"{r['floor_by_day3']:.0%}"))
    line = i18n.t(lang, "rules", rules=", ".join(parts)) + "\n"
    for rep in plan.get("repairs", []):  # the repair text itself is the agent's proposal (English)
        line += i18n.t(lang, "relaxed", text=rep["text"]) + "\n"
    return line


def deliver_approval_card(conn, district_id: str, plan_id: str, digest: str, code: str) -> None:
    p = one(conn, "SELECT checks_json, plan_json FROM plans WHERE id=?", (plan_id,))
    plan = json.loads(p["plan_json"])
    checks = json.loads(p["checks_json"])
    sim = checks.get("simulation", {}).get("results", {})
    lang = i18n.district_lang(conn, district_id)
    body = (
        i18n.t(lang, "card_head", d=digest[:8])
        + "\n"
        + i18n.t(
            lang,
            "card_counts",
            n=len(plan["assignments"]),
            hh=plan.get("households", 0),
            kits=plan["kits_used"],
        )
        + "\n"
        + i18n.t(
            lang,
            "card_check",
            ok="PASS" if checks.get("checker", {}).get("ok") else "FAIL",
            a=sim.get("cpsat", {}).get("expected_cases_mean", "-"),
            b=sim.get("sop_split", {}).get("expected_cases_mean", "-"),
        )
        + "\n"
        + _rules_line(plan, lang)
        + i18n.t(lang, "card_reply", code=code, fp=digest[:16])
    )
    officer = one(
        conn,
        "SELECT * FROM people WHERE district_id=? AND role='officer' AND deleted_at IS NULL LIMIT 1",
        (district_id,),
    )
    reply(conn, district_id, officer, body, plan_id=plan_id)


def _classify(role: str, text: str) -> str:
    if role == "officer":
        return "approval_reply" if APPROVE_RE.match(text) else "command"
    if role == "chw":
        about_person = visits.ill(text) and not visits.has_doors(text)
        return "case_report" if about_person else "visit_report"
    return "case_report"


def receive(conn: sqlite3.Connection, district_id: str, *, channel: str, sender_id: str | None = None,
            phone: str | None = None, text: str, external_id: str | None = None, synthetic: bool = True,
            sender_key: str | None = None) -> dict:  # fmt: skip
    """sender_key: a stable id for a sender with no person record (e.g. "telegram:<chat>"); it is
    only hashed, for rate limiting and duplicate checks."""
    person = None
    if sender_id:
        person = one(
            conn,
            "SELECT * FROM people WHERE id=? AND district_id=? AND deleted_at IS NULL",
            (sender_id, district_id),
        )
    elif phone:
        person = one(
            conn, "SELECT * FROM people WHERE phone_hash=? AND deleted_at IS NULL", (phone_hash(phone),)
        )
    role = person["role"] if person else "unknown"
    sender_hash = (
        person["phone_hash"]
        if person and person["phone_hash"]
        else phone_hash(phone or sender_key or sender_id or "anon")
    )
    eid = new_id("evt")
    ext = external_id or eid
    raw_len = len(text)
    verdict = guardrails.guard_input(conn, district_id, eid, role, text, sender_hash=sender_hash)
    text = verdict["text"]  # cleaned + PII-redacted; blocked messages are redacted too (guardrails)
    kind = _classify(role, text)
    try:
        conn.execute(
            "INSERT INTO events(id, district_id, channel, external_id, sender_hash, role, kind, payload_json, synthetic, status, error)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (eid, district_id, channel, ext, sender_hash, role, kind, dumps({"text": text, "chars": raw_len, "flags": verdict.get("flags", [])}), int(synthetic),
             "new" if verdict["allowed"] else "blocked", None if verdict["allowed"] else verdict.get("reason")),
        )  # fmt: skip
    except sqlite3.IntegrityError:
        return {"event_id": None, "duplicate": True, "kind": kind}
    party = (
        person["name"]
        if person
        else ("Telegram reporter (public)" if channel == "telegram" else "Unknown sender")
    )
    _store_message(
        conn, district_id, "in", channel, party, text, "received" if verdict["allowed"] else "blocked", eid
    )
    if not verdict["allowed"]:
        return {"event_id": eid, "kind": kind, "status": "blocked", "reason": verdict.get("reason")}

    result: dict = {"event_id": eid, "kind": kind, "role": role}
    if kind == "case_report" and _paused(conn):
        return {**result, **_hold(conn, district_id, eid, person)}
    if kind == "approval_reply":
        result.update(_handle_approval(conn, district_id, person, text, channel, eid))
    elif kind == "visit_report":
        result.update(_handle_visit(conn, district_id, person, text, eid))
        sick_person = visits.case_words(text, opened=set(result.get("sick_targets") or ()))
        if sick_person and _paused(conn):
            result["case"] = _hold(conn, district_id, eid, person)
            if result["status"] == "nothing_applied":
                result["status"] = "held"
            return result
        if sick_person and "case_report" in _handlers:
            c = _handlers["case_report"](conn, district_id, eid, sick_person, person)  # type: ignore[operator]
            result["case"] = c
            if result["status"] == "nothing_applied":
                result["status"] = c["status"]
    elif kind == "case_report" and "case_report" in _handlers:
        result.update(_handlers["case_report"](conn, district_id, eid, text, person))  # type: ignore[operator]
    elif kind == "command" and "command" in _handlers:
        result.update(_handlers["command"](conn, district_id, eid, text, person))  # type: ignore[operator]
    else:
        result["status"] = "queued"
    conn.execute(
        "UPDATE events SET status='processed', processed_at=? WHERE id=? AND status='new'", (now(), eid)
    )
    return result


# ---- kill switch: agents are paused, but a report of a sick person is never dropped ----------------
HELD = "held: kill switch is on"


def _paused(conn) -> bool:
    return get_setting(conn, "kill_switch", "off") == "on"


def _hold(conn, district_id, eid, person) -> dict:
    conn.execute("UPDATE events SET status='new', error=? WHERE id=?", (HELD, eid))
    sender = person or {"name": "Unknown sender", "role": "unknown"}
    reply(conn, district_id, sender, i18n.t(i18n.district_lang(conn, district_id), "held"), event_id=eid)
    return {"status": "held"}


def held_count(conn, district_id: str) -> int:
    return one(
        conn,
        "SELECT count(*) AS n FROM events WHERE district_id=? AND status='new' AND error=?",
        (district_id, HELD),
    )["n"]


def release_held(conn) -> int:
    """Read the case reports that arrived while the kill switch was on, oldest first. Each one is
    claimed first, so two releases at once cannot open a case twice. Stops if the switch goes on again."""
    done = 0
    for e in rows(conn, "SELECT * FROM events WHERE status='new' AND error=? ORDER BY rowid", (HELD,)):
        if _paused(conn):
            break
        if not conn.execute(
            "UPDATE events SET status='processed', processed_at=?, error=NULL WHERE id=? AND status='new' AND error=?",
            (now(), e["id"], HELD),
        ).rowcount:
            continue
        person = one(
            conn,
            "SELECT * FROM people WHERE phone_hash=? AND district_id=? AND deleted_at IS NULL",
            (e["sender_hash"], e["district_id"]),
        )
        text = json.loads(e["payload_json"])["text"]
        if e["kind"] == "visit_report":  # the doors (and any SICK door) were handled when it arrived
            text = visits.case_words(text, opened=True) or visits.case_words(text)
        try:
            res = _handlers["case_report"](conn, e["district_id"], e["id"], text, person)  # type: ignore[operator]
            if res.get("status") == "blocked":  # switched on again in the middle of this one
                conn.execute("UPDATE events SET status='new', error=? WHERE id=?", (HELD, e["id"]))
                break
            done += 1
        except Exception as ex:  # noqa: BLE001 (one bad report must not stop the others)
            conn.execute(
                "UPDATE events SET status='failed', error=? WHERE id=?", (f"after pause: {ex}"[:300], e["id"])
            )
    return done


def _handle_approval(conn, district_id, person, text, channel, eid) -> dict:
    code = APPROVE_RE.match(text).group(2).upper()
    drafts = rows(
        conn,
        "SELECT id, digest FROM plans WHERE district_id=? AND status='draft' ORDER BY created_at DESC, rowid DESC",
        (district_id,),
    )
    plan = next((p for p in drafts if approvals.approval_code(p["digest"]) == code), None)
    lang = i18n.district_lang(conn, district_id)
    if plan is None:
        reply(conn, district_id, person, i18n.t(lang, "no_match"), event_id=eid)
        return {"status": "rejected", "reason": "code matches no draft plan"}
    try:
        out = approvals.approve(conn, plan["id"], actor_id=person["id"], channel=channel, code=code)
    except approvals.ApprovalError as e:
        reply(conn, district_id, person, i18n.t(lang, "not_approved", reason=e), event_id=eid)
        return {"status": "rejected", "reason": str(e)}
    reply(
        conn,
        district_id,
        person,
        i18n.t(lang, "approved", d=plan["digest"][:8], strength=out["strength"]),
        event_id=eid,
        plan_id=plan["id"],
    )
    return {"status": "approved", "plan_id": plan["id"]}


UNDONE = "UNDO by the team, ask them before closing · "


def _handle_visit(conn, district_id, person, text, eid) -> dict:
    team = one(conn, "SELECT * FROM teams WHERE leader_id=? AND deleted_at IS NULL", (person["id"],))
    if team is None:
        return {"status": "rejected", "reason": "sender leads no team"}
    res = visits.apply_report(conn, team["id"], text)
    sick_at, new_cases = [], 0
    # {door: what the leader wrote about the person there}, when it says more than "SICK 17"
    said = {n: w for n, w in visits.people(text)[0].items() if visits.parse(w)["unrecognised"]}
    for tid in res["undone_sick"]:
        conn.execute(
            "UPDATE cases SET description = ? || description, updated_at=? WHERE district_id=? AND location_text=?"
            " AND description LIKE 'SICK reported%' AND status NOT IN ('closed','rejected') AND instr(description, ?) = 0",
            (UNDONE, now(), district_id, f"building {tid}", UNDONE),
        )
    for tid in res["sick_targets"]:
        b = one(
            conn,
            "SELECT b.lat, b.lon, t.ring_id FROM targets t JOIN buildings b ON b.id=t.building_id WHERE t.id=?",
            (tid,),
        )
        # SICK, UNDO, SICK on one door is one person: take the UNDO mark off instead of opening a second case
        again = conn.execute(
            "UPDATE cases SET description = replace(description, ?, ''), updated_at=? WHERE district_id=? AND location_text=?"
            " AND status NOT IN ('closed','rejected') AND instr(description, ?) > 0",
            (UNDONE, now(), district_id, f"building {tid}", UNDONE),
        ).rowcount
        if not again:
            new_cases += 1
            services.create_case(conn, district_id, description=f"SICK reported by {team['name']} at building {tid}" + (f": {said[tid]}" if said.get(tid) else ""),
                                 location_text=f"building {tid}", lat=b["lat"], lon=b["lon"], age_band=None, event_id=eid)  # fmt: skip
        sick_at.append((b["lat"], b["lon"]))
    # SICK for a door that is not on the team's list ("SICK 200"): the officer finds out where. With symptoms
    # in the text the intake agent opens the case (visits.case_words).
    asked: list[int] = []
    off_list = {r["building"] for r in res["rejected"]}
    for tid in visits.parse(text)["actions"].get("sick", []):
        if tid in off_list and not visits.case_words(text, opened=set(res["sick_targets"])):
            asked.append(tid)
            services.create_case(conn, district_id, description=f"SICK reported by {team['name']} at building {tid}, which is not on its list. Ask the team where"
                                 + (f": {said[tid]}" if said.get(tid) else ""), location_text=f"building {tid}?", lat=None, lon=None, age_band=None, event_id=eid)  # fmt: skip
    lang = i18n.district_lang(conn, district_id)
    n = len(res["applied"])
    parts = [i18n.t(lang, "visit_updated_one" if n == 1 else "visit_updated", n=n)]
    if res["undone_sick"]:
        parts.append(i18n.t(lang, "sick_undone", ids=" ".join(map(str, res["undone_sick"]))))
    if res["rejected"]:
        ids = " ".join(str(r["building"]) for r in res["rejected"][:8])
        parts.append(i18n.t(lang, "visit_not_in_list", n=len(res["rejected"]), ids=ids))
    if asked:
        parts.append(i18n.t(lang, "sick_where", ids=" ".join(map(str, asked))))
    if res["sick_targets"]:
        parts.append(i18n.t(lang, "visit_sick" if new_cases else "sick_again"))
        tp = treatment.nearest(conn, district_id, *sick_at[0]) if sick_at else None
        if tp:
            src = "OpenStreetMap" if tp["source"] == "osm" else i18n.t(lang, "tp_officer")
            parts.append(
                i18n.t(lang, "sick_refer", name=tp["name"], km=f"{tp['distance_m'] / 1000:.1f}", source=src)
            )
        else:
            parts.append(i18n.t(lang, "sick_no_point"))
    if res["help"]:
        parts.append(i18n.t(lang, "visit_help"))
    counted = bool(res["applied"] or res["help"] or res["stock_left"] is not None)
    if res["unsure"]:
        parts.append(i18n.t(lang, "numbers_not_used", ids=" ".join(map(str, res["unsure"][:12]))))
    if not counted:
        parts.append(i18n.t(lang, "visit_format"))
    reply(conn, district_id, {**person, "role": "chw"}, " · ".join(parts), event_id=eid)
    return {
        "status": "applied" if counted else "nothing_applied",
        "team": team["name"],
        **{k: res[k] for k in ("applied", "rejected", "sick_targets", "kits_used", "unsure", "unrecognised")},
    }
