"""Effect-bound approval: the officer approves a fingerprint, and dispatch re-checks it.

digest = SHA-256 of the canonical plan PLUS the current facts it depends on (each planned
building's ring, households and kits). Any edit after approval changes the digest, so the
dispatcher refuses. The 6-character approval code is an HMAC of the digest.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import sqlite3

from ringfence import i18n
from ringfence.db import dumps, get_setting, ledger_append, new_id, now, one, rows


class ApprovalError(Exception):
    pass


def binding(conn: sqlite3.Connection, plan: dict) -> dict:
    tids = sorted({tid for a in plan["assignments"] for tid in a["targets"]})
    facts = []
    for i in range(0, len(tids), 500):
        chunk = tids[i : i + 500]
        q = ",".join("?" * len(chunk))
        facts += rows(
            conn,
            f"SELECT id, ring_id, building_id, households, is_index FROM targets WHERE id IN ({q}) ORDER BY id",  # noqa: S608 (only ? placeholders)
            chunk,
        )
    return {
        "assignments": sorted(
            [
                {
                    "team_id": a["team_id"],
                    "day": a["day"],
                    "ring_id": a["ring_id"],
                    "targets": sorted(a["targets"]),
                }
                for a in plan["assignments"]
            ],
            key=lambda a: (a["day"], a["team_id"]),
        ),
        "day_index": plan["day_index"],
        "kits_used": plan["kits_used"],
        # rules the plan was solved under, and any agent-proposed relaxation: approving the plan
        # approves these too, and changing them afterwards breaks the fingerprint
        "rules": plan.get("rules"),
        "repairs": [{"id": r["id"], "change": r["change"]} for r in plan.get("repairs", [])],
        "facts": facts,
    } | ({"zones": plan["zones"]} if plan.get("zones") else {})


def digest_of(conn: sqlite3.Connection, plan: dict) -> str:
    return hashlib.sha256(dumps(binding(conn, plan)).encode()).hexdigest()


def approval_code(digest: str) -> str:
    key = os.getenv("RINGFENCE_APPROVAL_SECRET", "demo-approval-secret").encode()
    mac = hmac.new(key, digest.encode(), hashlib.sha256).digest()
    return base64.b32encode(mac).decode()[:6]


def _policy(conn, channel):
    p = one(conn, "SELECT * FROM channel_policy WHERE channel = ?", (channel,))
    if p is None:
        raise ApprovalError(f"unknown channel {channel}")
    return p


def _kill_switch(conn):
    if get_setting(conn, "kill_switch", "off") == "on":
        raise ApprovalError("kill switch is ON: approvals and dispatch are paused")


def _plan(conn, plan_id: str, district_id: str | None) -> dict | None:
    """The plan, but only if it belongs to the caller's district (when one is given)."""
    p = one(conn, "SELECT * FROM plans WHERE id = ?", (plan_id,))
    if p is not None and district_id is not None and p["district_id"] != district_id:
        return None
    return p


def request_approval(conn: sqlite3.Connection, plan_id: str, district_id: str | None = None) -> dict:
    p = _plan(conn, plan_id, district_id)
    if p is None or p["status"] != "draft":
        raise ApprovalError("only a draft plan can be sent for approval")
    code = approval_code(p["digest"])
    ledger_append(conn, district_id=p["district_id"], kind="approval_requested", plan_id=plan_id, plan_digest=p["digest"],
                  actor_id=None, channel="system", strength="none", detail={"code_hint": code[:2] + "****"})  # fmt: skip
    return {"plan_id": plan_id, "digest": p["digest"], "code": code}


def approve(conn: sqlite3.Connection, plan_id: str, *, actor_id: str, channel: str, code: str,
            district_id: str | None = None) -> dict:  # fmt: skip
    _kill_switch(conn)
    p = _plan(conn, plan_id, district_id)
    if p is None:
        raise ApprovalError("plan not found")
    if p["status"] != "draft":
        raise ApprovalError(f"plan is {p['status']}, not draft")
    actor = one(conn, "SELECT * FROM people WHERE id = ? AND deleted_at IS NULL", (actor_id,))
    if actor is None or actor["role"] != "officer":
        raise ApprovalError("only a district officer can approve")
    pol = _policy(conn, channel)
    if not pol["can_approve"]:
        raise ApprovalError(f"channel {channel} cannot approve dispatches (policy)")
    if not hmac.compare_digest(code.strip().upper(), approval_code(p["digest"])):
        ledger_append(conn, district_id=p["district_id"], kind="rejected", plan_id=plan_id, plan_digest=p["digest"],
                      actor_id=actor_id, channel=channel, strength=pol["approval_strength"], detail={"reason": "wrong code"})  # fmt: skip
        raise ApprovalError("approval code does not match this plan's fingerprint")
    conn.execute("UPDATE plans SET status='approved', updated_at=? WHERE id=?", (now(), plan_id))
    entry = ledger_append(conn, district_id=p["district_id"], kind="approved", plan_id=plan_id, plan_digest=p["digest"],
                          actor_id=actor_id, channel=channel, strength=pol["approval_strength"], detail={})  # fmt: skip
    return {
        "plan_id": plan_id,
        "status": "approved",
        "strength": pol["approval_strength"],
        "ledger_hash": entry["hash"],
    }


def dispatch(conn: sqlite3.Connection, plan_id: str, send, district_id: str | None = None) -> dict:
    """Re-check the fingerprint against current facts, then send one message per team-day 1."""
    _kill_switch(conn)
    p = _plan(conn, plan_id, district_id)
    if p is None or p["status"] != "approved":
        raise ApprovalError("only an approved plan can be dispatched")
    plan = json.loads(p["plan_json"])
    current = digest_of(conn, plan)
    if current != p["digest"]:
        detail = {
            "approved_digest": p["digest"],
            "current_digest": current,
            "reason": "plan or its facts changed after approval",
        }
        ledger_append(conn, district_id=p["district_id"], kind="dispatch_refused", plan_id=plan_id, plan_digest=p["digest"],
                      actor_id=None, channel="system", strength="none", detail=detail)  # fmt: skip
        conn.execute("UPDATE plans SET status='rejected', updated_at=? WHERE id=?", (now(), plan_id))
        conn.execute(
            "INSERT INTO guardrail_events(district_id, rule, action, detail) VALUES (?,?,?,?)",
            (
                p["district_id"],
                "approval_digest_mismatch",
                "blocked",
                f"plan {plan_id}: approval no longer valid",
            ),
        )
        raise ApprovalError(
            "Approval no longer valid: the plan or its data changed after approval. Re-plan and re-approve."
        )
    teams = {t["id"]: t for t in rows(conn, "SELECT * FROM teams")}
    rings = {r["id"]: r for r in rows(conn, "SELECT id, label FROM rings")}
    zones = plan.get("zones") or {}

    def label(zone_or_ring: str) -> str:
        z = zones.get(zone_or_ring)
        return f"{z['label']} (cluster)" if z else rings[zone_or_ring]["label"]

    conn.execute("BEGIN IMMEDIATE")
    try:
        # Claim the plan inside the write lock: a second, concurrent dispatch finds it no longer
        # 'approved' and stops, so teams never get the same orders twice.
        claimed = conn.execute(
            "UPDATE plans SET status='dispatched', updated_at=? WHERE id=? AND status='approved'",
            (now(), plan_id),
        ).rowcount
        if not claimed:
            raise ApprovalError("only an approved plan can be dispatched (it may have just been sent)")
        conn.execute(
            "UPDATE plans SET status='superseded', updated_at=? WHERE district_id=? AND status='dispatched' AND id<>?",
            (now(), p["district_id"], plan_id),
        )
        for a in plan["assignments"]:
            q = ",".join("?" * len(a["targets"]))
            conn.execute(
                f"UPDATE targets SET status='assigned', updated_at=? WHERE id IN ({q}) AND status IN ('pending','locked')",  # noqa: S608 (only ? placeholders)
                (now(), *a["targets"]),
            )
            for rid in zones[a["ring_id"]]["ring_ids"] if a["ring_id"] in zones else [a["ring_id"]]:
                conn.execute(
                    "UPDATE rings SET state='in_progress', updated_at=? WHERE id=? AND state IN ('planned','reopened')",
                    (now(), rid),
                )
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    sent = []
    lang = i18n.district_lang(conn, p["district_id"])
    for a in [a for a in plan["assignments"] if a["day"] == 0]:
        team = teams[a["team_id"]]
        body = i18n.t(lang, "dispatch", team=team["name"], day=plan["day_index"] + 1, ring=label(a["ring_id"]),
                      ids=" ".join(str(t) for t in a["targets"]), d=p["digest"][:8])  # fmt: skip
        status = send(team, body)
        mid = new_id("msg")
        conn.execute(
            "INSERT INTO messages(id, district_id, direction, channel, party, body, status, plan_id) VALUES (?,?,?,?,?,?,?,?)",
            (mid, p["district_id"], "out", status["channel"], team["name"], body, status["status"], plan_id),
        )
        sent.append({"team": team["name"], **status})
    ledger_append(conn, district_id=p["district_id"], kind="dispatch", plan_id=plan_id, plan_digest=p["digest"],
                  actor_id=None, channel="system", strength="none", detail={"messages": len(sent)})  # fmt: skip
    return {"plan_id": plan_id, "status": "dispatched", "messages": sent}
