"""Field app API: the phone app a team leader uses at the door (frontend/field/).

Sign-in: the officer creates a one-time code for a team (shown once; only an HMAC of it is stored).
The phone trades the code for a session tied to that code, so revoking the code ends the session.

Reports: the app sends structured taps (building + status). They are turned into the SAME keyword
text an SMS reply would carry ("DONE 14 15, LOCKED 16") and go through inbound.receive, so the
guardrails, the parser, the audit trail and the SICK -> new case rule are one code path for every
channel. The client sends an idempotency key per batch; a retried batch is applied once.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets
import sqlite3
import time
from datetime import UTC, datetime, timedelta
from typing import Literal

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, Field

from ringfence import guardrails, inbound, services
from ringfence.db import dumps, get_setting, new_id, now, one, rows
from ringfence.geo import great_circle_m
from ringfence.web import _secret, api_error, current_user, get_db, make_session, read_session

router = APIRouter(prefix="/api")
FIELD_COOKIE = "rf_field"
CODE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"  # no 0/O, 1/I/L
CODE_DAYS = 7
LOGIN_FAILS: dict[str, list[float]] = {}  # client ip -> failure times (in-process, single worker)
MAX_FAILS, FAIL_WINDOW_S = 10, 600


def code_hash(code: str) -> str:
    return hmac.new(_secret(), b"field:" + code.encode(), hashlib.sha256).hexdigest()


def normalise_code(raw: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", raw.upper())


# ---- officer side: create / revoke / list codes --------------------------------------------------


@router.post("/teams/{team_id}/field-code", status_code=201)
def create_field_code(team_id: str, db=Depends(get_db), user=Depends(current_user)):
    team = one(
        db,
        "SELECT id, name FROM teams WHERE id=? AND district_id=? AND deleted_at IS NULL",
        (team_id, user["district_id"]),
    )
    if team is None:
        raise api_error(404, "not_found", "team not found")
    return {"team": team, **issue_code(db, team_id, user["id"])}


def issue_code(db: sqlite3.Connection, team_id: str, created_by: str | None, days: float = CODE_DAYS) -> dict:
    """A new sign-in code for a team (also used by the field drill). Older codes for the team stop
    working. The code is returned ONCE and never stored in clear, only its keyed hash."""
    code = "".join(secrets.choice(CODE_ALPHABET) for _ in range(8))
    expires = (datetime.now(UTC) + timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
    db.execute(
        "UPDATE field_access SET revoked_at=? WHERE team_id=? AND revoked_at IS NULL", (now(), team_id)
    )
    db.execute(
        "INSERT INTO field_access(id, team_id, code_hash, created_by, expires_at) VALUES (?,?,?,?,?)",
        (new_id("fa"), team_id, code_hash(code), created_by, expires),
    )
    return {"code": f"{code[:4]}-{code[4:]}", "expires_at": expires, "path": "/field/"}


@router.delete("/teams/{team_id}/field-code")
def revoke_field_code(team_id: str, db=Depends(get_db), user=Depends(current_user)):
    n = db.execute(
        "UPDATE field_access SET revoked_at=? WHERE team_id=? AND revoked_at IS NULL"
        " AND team_id IN (SELECT id FROM teams WHERE district_id=?)",
        (now(), team_id, user["district_id"]),
    ).rowcount
    return {"revoked": n}


@router.get("/field-access")
def field_access(db=Depends(get_db), user=Depends(current_user)):
    return {
        "items": rows(
            db,
            "SELECT t.id AS team_id, t.name, fa.expires_at, fa.last_used_at, fa.created_at FROM teams t"
            " LEFT JOIN field_access fa ON fa.team_id=t.id AND fa.revoked_at IS NULL AND fa.expires_at > ?"
            " WHERE t.district_id=? AND t.deleted_at IS NULL ORDER BY t.name",
            (now(), user["district_id"]),
        )
    }


# ---- phone side ------------------------------------------------------------------------------------


def field_user(request: Request, db: sqlite3.Connection = Depends(get_db)) -> dict:
    token = request.cookies.get(FIELD_COOKIE)
    auth = request.headers.get("Authorization", "")
    if auth.startswith("Bearer "):
        token = auth[7:]
    aid = read_session(token, CODE_DAYS * 86400)
    acc = (
        one(
            db,
            "SELECT fa.id AS access_id, fa.last_used_at, t.id AS team_id, t.name AS team_name, t.district_id, t.homes_per_day,"
            " t.language, t.base_lat, t.base_lon, p.id AS leader_id, p.name AS leader_name"
            " FROM field_access fa JOIN teams t ON t.id=fa.team_id LEFT JOIN people p ON p.id=t.leader_id"
            " WHERE fa.id=? AND fa.revoked_at IS NULL AND fa.expires_at > ? AND t.deleted_at IS NULL",
            (aid, now()),
        )
        if aid and aid.startswith("fa_")
        else None
    )
    if acc is None:
        raise api_error(401, "field_unauthenticated", "sign in with the team code from your district officer")
    _seen(db, acc)
    return acc


SEEN_EVERY_S = 60  # the app reloads its list every 60 s while open; one write a minute at most


def _seen(db: sqlite3.Connection, acc: dict) -> None:
    """Heartbeat: every signed-in request marks the phone as seen (field_access.last_used_at), so the
    ops room and the field watch can tell an open phone from a lost one, not only the sign-in time."""
    last = acc.get("last_used_at")
    t = now()
    if last and (datetime.fromisoformat(t.replace("Z", "+00:00"))
                 - datetime.fromisoformat(last.replace("Z", "+00:00"))).total_seconds() < SEEN_EVERY_S:  # fmt: skip
        return
    db.execute("UPDATE field_access SET last_used_at=? WHERE id=?", (t, acc["access_id"]))


class FieldLogin(BaseModel):
    code: str = Field(min_length=4, max_length=20)


@router.post("/field/login")
def field_login(body: FieldLogin, request: Request, response: Response, db=Depends(get_db)):
    ip = request.client.host if request.client else "?"
    t = time.monotonic()
    fails = [f for f in LOGIN_FAILS.get(ip, []) if t - f < FAIL_WINDOW_S]
    LOGIN_FAILS[ip] = fails
    if len(fails) >= MAX_FAILS:
        raise api_error(429, "too_many_attempts", "too many wrong codes; wait 10 minutes")
    acc = one(
        db,
        "SELECT fa.id, fa.team_id, t.name FROM field_access fa JOIN teams t ON t.id=fa.team_id"
        " WHERE fa.code_hash=? AND fa.revoked_at IS NULL AND fa.expires_at > ?",
        (code_hash(normalise_code(body.code)), now()),
    )
    if acc is None:
        fails.append(t)
        raise api_error(401, "bad_code", "that code is not valid (ask your district officer for a new one)")
    db.execute("UPDATE field_access SET last_used_at=? WHERE id=?", (now(), acc["id"]))
    response.set_cookie(
        FIELD_COOKIE, make_session(acc["id"]), httponly=True, samesite="strict", max_age=CODE_DAYS * 86400
    )
    return {"team": acc["name"], "team_id": acc["team_id"]}


@router.post("/field/logout")
def field_logout(response: Response):
    response.delete_cookie(FIELD_COOKIE)
    return {"ok": True}


def _team_plan(db, team_id: str) -> tuple[dict | None, list[dict]]:
    plan = one(
        db,
        "SELECT id, digest, plan_json, day_index, updated_at FROM plans WHERE status='dispatched'"
        " AND district_id=(SELECT district_id FROM teams WHERE id=?)"
        " ORDER BY created_at DESC, rowid DESC LIMIT 1",
        (team_id,),
    )
    if plan is None:
        return None, []
    return plan, [a for a in json.loads(plan["plan_json"])["assignments"] if a["team_id"] == team_id]


def _targets(db, ids: list[int]) -> dict[int, dict]:
    if not ids:
        return {}
    q = ",".join("?" * len(ids))
    out = rows(
        db,
        f"SELECT t.id AS building, t.status, t.households, t.is_index, t.dist_m, t.ring_id, r.label AS ring,"  # noqa: S608 (only ? placeholders)
        f" b.lat, b.lon, b.geometry_json FROM targets t JOIN buildings b ON b.id=t.building_id"
        f" JOIN rings r ON r.id=t.ring_id WHERE t.id IN ({q})",
        ids,
    )
    for r in out:
        r["coords"] = json.loads(r.pop("geometry_json"))["coordinates"][0]
    return {r["building"]: r for r in out}


@router.get("/field/today")
def field_today(db=Depends(get_db), me=Depends(field_user)):
    plan, mine = _team_plan(db, me["team_id"])
    drill = _drill_of(db, me["team_id"])
    all_ids = [t for a in mine for t in a["targets"]]
    tg = _targets(db, all_ids)
    today = [tg[t] for a in mine if a["day"] == 0 for t in a["targets"] if t in tg]
    later = [{"day": a["day"], "ring": tg[a["targets"][0]]["ring"] if a["targets"] else None, "buildings": len(a["targets"])}
             for a in mine if a["day"] > 0]  # fmt: skip
    ring_ids = sorted({t["ring_id"] for t in tg.values()})
    rings = []
    for rid in ring_ids:
        r = one(db, "SELECT id, label, lat, lon, radius_m, state FROM rings WHERE id=?", (rid,))
        c = one(
            db,
            "SELECT sum(households) AS hh, sum(CASE WHEN status='done' THEN households ELSE 0 END) AS done"
            " FROM targets WHERE ring_id=?",
            (rid,),
        )
        rings.append({**r, "households": c["hh"] or 0, "hh_done": c["done"] or 0})
    mine_t = list(tg.values())
    d = one(db, "SELECT name, sop_json, bbox_json FROM districts WHERE id=?", (me["district_id"],))
    kits = one(db, "SELECT qty FROM stock WHERE district_id=? AND item='hygiene_kit'", (me["district_id"],))
    return {
        "data": "SYNTHETIC team, cases and plan · real OpenStreetMap buildings · household counts are ESTIMATES",
        "team": {
            "id": me["team_id"],
            "name": me["team_name"],
            "homes_per_day": me["homes_per_day"],
            "language": me["language"],
            "base": [me["base_lat"], me["base_lon"]],
        },  # fmt: skip
        "leader": me["leader_name"],
        "district": {
            "id": me["district_id"],
            "name": d["name"],
            "bbox": json.loads(d["bbox_json"]),
            "sop": json.loads(d["sop_json"]),
        },
        # a drill team counts days from the drill's start; everyone else follows the district clock
        "day_index": drill["day_index"] if drill else int(get_setting(db, "clock_day", "0")),
        "plan": {
            "digest": plan["digest"][:8],
            "day_index": plan["day_index"],
            "dispatched_at": plan["updated_at"],
        }
        if plan
        else None,
        "today": today,
        "later": later,
        "revisit": [t for t in mine_t if t["status"] in ("locked", "refused") and t not in today],
        "rings": rings,
        "stats": {
            "homes_done": sum(t["status"] == "done" for t in mine_t),
            "households_done": sum(t["households"] for t in mine_t if t["status"] == "done"),
            "households_listed": sum(t["households"] for t in mine_t),
            "to_revisit": sum(t["status"] in ("locked", "refused") for t in mine_t),
            "sick": sum(t["status"] == "sick" for t in mine_t),
            "left_today": sum(t["status"] in ("pending", "assigned") for t in today),
        },
        "kits_in_store": kits["qty"] if kits else None,
        "drill": drill,
    }


def _drill_of(db, team_id: str) -> dict | None:
    """If this team belongs to a running field drill: its name and the safety rules for the phone."""
    d = one(
        db,
        "SELECT d.id, d.name, d.created_at FROM drill_items i JOIN drills d ON d.id=i.drill_id"
        " WHERE i.kind='team' AND i.ref_id=? AND d.ended_at IS NULL",
        (team_id,),
    )
    if d is None:
        return None
    started = datetime.fromisoformat(d["created_at"].replace("Z", "+00:00")).date()
    d["day_index"] = max(
        0, (datetime.now(UTC).date() - started).days
    )  # a drill runs in real time: day 1 = its first day
    return {**d, "rules": "DRILL with SYNTHETIC cases: no real patients. Walk to the building and record the "
            "visit from the street. Do not knock on doors or enter private property. Follow local rules."}  # fmt: skip


@router.get("/field/messages")
def field_messages(db=Depends(get_db), me=Depends(field_user)):
    """Messages to and from this team (dispatch lists, officer replies), newest first."""
    return {
        "items": rows(
            db,
            "SELECT id, direction, channel, party, body, status, created_at FROM messages"
            " WHERE district_id=? AND party IN (?, ?) ORDER BY created_at DESC LIMIT 20",
            (me["district_id"], me["team_name"], me["leader_name"] or ""),
        )
    }


Status = Literal["done", "partial", "locked", "refused", "sick", "undo"]


class Visit(BaseModel):
    building: int = Field(ge=1, le=10_000_000)
    status: Status
    at: str | None = Field(default=None, max_length=40, description="phone time of the tap (informational)")
    # Optional, sent by newer phones: the phone's GPS fix at the tap, and whether the tap was saved
    # without a connection. Older phones send none of these and work as before.
    lat: float | None = Field(default=None, ge=-90, le=90)
    lon: float | None = Field(default=None, ge=-180, le=180)
    accuracy_m: float | None = Field(default=None, ge=0, le=100000)
    offline: bool = False


class FieldReport(BaseModel):
    key: str = Field(pattern=r"^[A-Za-z0-9-]{8,64}$", description="idempotency key, one per batch")
    visits: list[Visit] = Field(default_factory=list, max_length=60)
    stock_left: int | None = Field(default=None, ge=0, le=10000)
    help: bool = False
    note: str | None = Field(default=None, max_length=300)
    team_id: str | None = Field(default=None, max_length=64, description="the team that made these reports")


def _same_team(team_id: str | None, me: dict) -> None:
    """A phone can change hands with reports still waiting. They are never stored under another team."""
    if team_id and team_id != me["team_id"]:
        raise api_error(409, "wrong_team", "these reports were made by another team; sign in with its code")


def report_text(visits: list[Visit], stock_left: int | None, help_: bool) -> str:
    """Same grammar as an SMS reply. The LAST tap per building wins (offline batches can hold two)."""
    last: dict[int, str] = {}
    for v in visits:
        last.pop(v.building, None)
        last[v.building] = v.status
    groups: dict[str, list[int]] = {}
    for b, s in last.items():
        groups.setdefault(s, []).append(b)
    order = ["undo", "partial", "locked", "refused", "done", "sick"]  # sick last: it reopens the ring
    parts = [f"{s.upper()} {' '.join(map(str, groups[s]))}" for s in order if s in groups]
    if stock_left is not None:
        parts.append(f"STOCK {stock_left}")
    if help_:
        parts.append("HELP")
    return ", ".join(parts)


@router.post("/field/report")
def field_report(body: FieldReport, db=Depends(get_db), me=Depends(field_user)):
    _same_team(body.team_id, me)
    if not me["leader_id"]:
        # Without a leader the report would be read as an anonymous case report, not visit results.
        raise api_error(409, "no_leader", "this team has no leader; ask the district officer to assign one")
    ext = "field-" + body.key
    prev = one(db, "SELECT id, status, error FROM events WHERE channel='web' AND external_id=?", (ext,))
    if prev and prev["status"] == "blocked":
        # A blocked batch applied nothing; its key is used up. 429 tells the phone to retry with a new key.
        raise api_error(429, "blocked", prev["error"] or "blocked")
    if prev:
        return {"duplicate": True, "status": "already_applied"}
    text = report_text(body.visits, body.stock_left, body.help)
    if not text:
        raise api_error(422, "empty_report", "nothing to send")
    res = inbound.receive(
        db, me["district_id"], channel="web", sender_id=me["leader_id"], text=text, external_id=ext
    )
    if res.get("status") == "blocked":
        raise api_error(429, "blocked", res.get("reason") or "blocked")
    if res.get("event_id") and res.get("applied"):
        _log_visits(db, me["team_id"], res["event_id"], body.visits, res["applied"])
    if body.help and body.note and res.get("event_id"):
        # The note is shown to the officer as DATA. It never goes through the keyword parser, so a
        # note like "done 14" cannot change a building.
        v = guardrails.guard_input(db, me["district_id"], None, "chw", body.note)
        if v["allowed"]:
            inbound._store_message(db, me["district_id"], "in", "web", me["leader_name"],
                                   f"HELP note from {me['team_name']}: {v['text']}", "received", res["event_id"])  # fmt: skip
    return {"text": text, **res}


def _log_visits(db, team_id: str, event_id: str, taps: list[Visit], applied: list[dict]) -> None:
    """One field_visits row per building the batch changed, from the LAST tap for it (the one that
    was applied). The phone's fix is kept only when both coordinates came; the distance to the
    building is computed here, never taken from the phone."""
    last = {v.building: v for v in taps}
    for a in applied:
        v = last.get(a["building"])
        if v is None:
            continue
        gps = v.lat is not None and v.lon is not None
        dist = None
        if gps:
            b = one(db, "SELECT b.lat, b.lon FROM targets t JOIN buildings b ON b.id=t.building_id WHERE t.id=?",
                    (a["building"],))  # fmt: skip
            dist = round(great_circle_m(v.lat, v.lon, b["lat"], b["lon"]), 1) if b else None
        db.execute(
            "INSERT INTO field_visits(event_id, team_id, target_id, status, phone_at, offline, lat, lon, accuracy_m, dist_m)"
            " VALUES (?,?,?,?,?,?,?,?,?,?)",
            (event_id, team_id, a["building"], a["status"], v.at, int(v.offline), v.lat if gps else None,
             v.lon if gps else None, v.accuracy_m if gps else None, dist),
        )  # fmt: skip


class FieldCase(BaseModel):
    key: str = Field(pattern=r"^[A-Za-z0-9-]{8,64}$")
    description: str = Field(min_length=3, max_length=500)
    building: int | None = Field(default=None, ge=1)
    lat: float | None = Field(default=None, ge=-90, le=90)
    lon: float | None = Field(default=None, ge=-180, le=180)
    accuracy_m: float | None = Field(default=None, ge=0, le=100000)
    place: str | None = Field(default=None, max_length=200)
    team_id: str | None = Field(default=None, max_length=64)


GPS_MAX_ERROR_M = 50


@router.post("/field/case", status_code=201)
def field_case(body: FieldCase, db=Depends(get_db), me=Depends(field_user)):
    """A team leader reports a suspected case they met. Location: a building number from the
    district, or the phone's GPS if it is precise (<= 50 m) and inside the district. Otherwise
    the case 'needs a pin' and the officer places it. The officer always draws the ring."""
    _same_team(body.team_id, me)
    ext = "fieldcase-" + body.key
    dup = one(db, "SELECT id FROM events WHERE channel='web' AND external_id=?", (ext,))
    if dup:
        c = one(db, "SELECT label, status FROM cases WHERE event_id=?", (dup["id"],))
        return {"duplicate": True, **(c or {})}
    eid = new_id("evt")
    v = guardrails.guard_input(
        db, me["district_id"], None, "chw", body.description, sender_hash=_sender(db, me)
    )
    if not v["allowed"]:
        raise api_error(429 if "rate" in v.get("reason", "") else 422, "blocked", v.get("reason", "blocked"))
    lat = lon = None
    where = (body.place or "").strip()[:200] or None
    if body.building:
        b = one(
            db,
            "SELECT b.lat, b.lon FROM targets t JOIN buildings b ON b.id=t.building_id"
            " JOIN rings r ON r.id=t.ring_id WHERE t.id=? AND r.district_id=?",
            (body.building, me["district_id"]),
        )
        if b:
            lat, lon, where = (
                b["lat"],
                b["lon"],
                f"building {body.building}" + (f" · {where}" if where else ""),
            )
    if lat is None and body.lat is not None and body.lon is not None:
        s, w, n, e = json.loads(
            one(db, "SELECT bbox_json FROM districts WHERE id=?", (me["district_id"],))["bbox_json"]
        )
        precise = body.accuracy_m is not None and body.accuracy_m <= GPS_MAX_ERROR_M
        if precise and s <= body.lat <= n and w <= body.lon <= e:
            lat, lon = body.lat, body.lon
            where = f"phone GPS ±{body.accuracy_m:.0f} m" + (f" · {where}" if where else "")
    db.execute(
        "INSERT INTO events(id, district_id, channel, external_id, sender_hash, role, kind, payload_json, synthetic, status, processed_at)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        (eid, me["district_id"], "web", ext, _sender(db, me), "chw", "case_report",
         dumps({"text": v["text"], "flags": v.get("flags", []), "source": "field_app"}), 1, "processed", now()),
    )  # fmt: skip
    case = services.create_case(db, me["district_id"], description=f"Field report by {me['team_name']}: {v['text']}",
                                location_text=where, lat=lat, lon=lon, age_band=None, event_id=eid)  # fmt: skip
    inbound._store_message(db, me["district_id"], "in", "web", me["leader_name"] or me["team_name"],
                           f"NEW CASE from field app ({case['label']}, {'located' if lat is not None else 'needs a pin'}): {v['text']}",
                           "received", eid)  # fmt: skip
    return {"label": case["label"], "status": case["status"], "location": where, "flags": v.get("flags", [])}


def _sender(db, me) -> str:
    p = one(db, "SELECT phone_hash FROM people WHERE id=?", (me["leader_id"],))
    return (p and p["phone_hash"]) or "field:" + me["team_id"]
