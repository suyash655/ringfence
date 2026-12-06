"""RingFence as an A2A agent: other organisations' agents can call it (Agent2Agent protocol 1.0,
official `a2a-sdk`, JSON-RPC binding).

Discovery: GET /.well-known/agent-card.json (public). Calls: POST /a2a (partner key required).

Skills
- report_case: a partner agent reports a suspected case in plain words (optionally with a GPS fix).
  The text enters through `inbound.receive`, exactly like an SMS: the same guardrails (injection,
  PII redaction, size and rate limits), the same Intake agent, the same audit trail. The A2A
  message id is the idempotency key, so a retried call never opens a second case.
- ring_status: read-only state of the response (rings, coverage, kits). Ring centres are rounded to
  about 100 m so a partner cannot pinpoint a patient's home.

Never over A2A: approving or dispatching a plan. That stays with the officer (HMAC approval code).

Auth: `Authorization: Bearer <partner key>`. The officer creates a key per partner in the console;
only an HMAC of it is stored, and revoking it stops the partner at once. Each partner is also a
`people` row with role 'partner', so per-sender rate limits apply.

Tasks are stored in SQLite (`a2a_tasks`), scoped to the partner that created them: a partner can
read its own tasks after a server restart, and never another partner's.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import os
import secrets

from a2a.auth.user import UnauthenticatedUser, User
from a2a.helpers import (
    get_data_parts,
    get_message_text,
    new_data_part,
    new_task_from_user_message,
    new_text_part,
)
from a2a.server.agent_execution import AgentExecutor, RequestContext
from a2a.server.context import ServerCallContext
from a2a.server.events import EventQueue
from a2a.server.request_handlers import DefaultRequestHandler
from a2a.server.request_handlers.response_helpers import agent_card_to_dict
from a2a.server.routes import DefaultServerCallContextBuilder, create_jsonrpc_routes
from a2a.server.tasks import TaskStore, TaskUpdater
from a2a.types import (
    AgentCapabilities,
    AgentCard,
    AgentInterface,
    AgentProvider,
    AgentSkill,
    HTTPAuthSecurityScheme,
    ListTasksRequest,
    ListTasksResponse,
    SecurityRequirement,
    SecurityScheme,
    StringList,
    Task,
)
from a2a.utils.constants import AGENT_CARD_WELL_KNOWN_PATH
from fastapi import APIRouter, Depends, FastAPI, Request
from fastapi.responses import JSONResponse
from google.protobuf.json_format import MessageToDict
from pydantic import BaseModel, Field

from ringfence import __version__, geo, inbound, services
from ringfence.config import load_settings
from ringfence.db import connect, new_id, now, one, rows
from ringfence.web import _secret, api_error, current_user, get_db

DISTRICT = "munhava"
RPC_PATH = "/a2a"
GPS_MAX_ERROR_M = 50  # same rule as the field app: a fix worse than this is not a location
SKILLS = ("report_case", "ring_status")


# ---- partner keys ---------------------------------------------------------------------------------


def key_hash(key: str) -> str:
    return hmac.new(_secret(), b"a2a:" + key.encode(), hashlib.sha256).hexdigest()


def create_partner(conn, name: str, created_by: str | None) -> dict:
    """New partner + key. The key is returned once and never stored in clear."""
    pid, person = new_id("ptn"), new_id("p")
    owner = one(conn, "SELECT district_id FROM people WHERE id=?", (created_by,)) if created_by else None
    district = owner["district_id"] if owner else DISTRICT  # the partner reports into the officer's district
    conn.execute(
        "INSERT INTO people(id, district_id, name, role, phone_hash, channel) VALUES (?,?,?,?,?,?)",
        (person, district, name, "partner", None, "web"),
    )
    key = "rfp_" + secrets.token_urlsafe(24)
    conn.execute(
        "INSERT INTO a2a_partners(id, name, person_id, key_hash, created_by) VALUES (?,?,?,?,?)",
        (pid, name, person, key_hash(key), created_by),
    )
    return {"id": pid, "name": name, "key": key}


def partner_for_key(conn, authorization: str | None) -> dict | None:
    if not authorization or not authorization.lower().startswith("bearer "):
        return None
    key = authorization.split(None, 1)[1].strip()
    p = one(
        conn,
        "SELECT a.id, a.name, a.person_id, p.district_id FROM a2a_partners a JOIN people p ON p.id=a.person_id"
        " WHERE a.key_hash=? AND a.revoked_at IS NULL AND p.deleted_at IS NULL",
        (key_hash(key),),
    )
    if p:
        conn.execute("UPDATE a2a_partners SET last_used_at=? WHERE id=?", (now(), p["id"]))
    return p


def _db():
    return connect(load_settings().db_path)


# ---- the agent card -------------------------------------------------------------------------------


def base_url(request: Request | None = None) -> str:
    env = os.getenv("RINGFENCE_PUBLIC_URL", "").rstrip("/")
    if env:
        return env
    if request is not None:
        return str(request.base_url).rstrip("/")
    return f"http://127.0.0.1:{os.getenv('PORT') or os.getenv('RINGFENCE_PORT', '8000')}"


def agent_card(base: str) -> AgentCard:
    return AgentCard(
        name="RingFence",
        description=(
            "Verified planning of cholera case-area targeted interventions (CATI). Partner agents can "
            "report suspected cases and read the state of the response. A human district officer "
            "approves every plan; no plan can be approved or dispatched over A2A. "
            "DEMO BUILD: synthetic cases and teams, real OpenStreetMap buildings (Munhava, Beira)."
        ),
        version=__version__,
        provider=AgentProvider(organization="RingFence (hackathon demo build)", url=base),
        documentation_url=f"{base}/docs",
        capabilities=AgentCapabilities(streaming=False, push_notifications=False),
        supported_interfaces=[
            AgentInterface(protocol_binding="JSONRPC", url=base + RPC_PATH, protocol_version="1.0")
        ],
        security_schemes={
            "partnerKey": SecurityScheme(
                http_auth_security_scheme=HTTPAuthSecurityScheme(
                    scheme="Bearer",
                    description="Partner key issued by the district officer (console: Partners).",
                )
            )
        },
        security_requirements=[SecurityRequirement(schemes={"partnerKey": StringList()})],
        default_input_modes=["text/plain", "application/json"],
        default_output_modes=["application/json", "text/plain"],
        skills=[
            AgentSkill(
                id="report_case",
                name="Report a suspected cholera case",
                description=(
                    "Plain-language report (who, symptoms, where). Optional data part "
                    '{"lat", "lon", "accuracy_m"}: used only if accurate to 50 m and inside the district. '
                    "Goes through the same guardrails and Intake agent as SMS. Returns the case label and "
                    "whether it is located or needs the officer to place a pin. The officer draws the ring."
                ),
                tags=["cholera", "surveillance", "intake"],
                examples=[
                    "Child about 6 with rice-water diarrhoea and vomiting since last night, near the market"
                ],
                input_modes=["text/plain", "application/json"],
                output_modes=["application/json", "text/plain"],
            ),
            AgentSkill(
                id="ring_status",
                name="Response status",
                description=(
                    "Rings (label, state, radius, centre rounded to ~100 m, estimated households, % done), "
                    'district coverage and hygiene kits left. Read-only. Send metadata {"skill": "ring_status"}.'
                ),
                tags=["cholera", "status", "read-only"],
                examples=["status"],
                input_modes=["text/plain"],
                output_modes=["application/json"],
            ),
        ],
    )


# ---- the work (sync, one SQLite connection per call, run in a worker thread) ----------------------


def report_case(partner: dict, text: str, message_id: str, gps: dict | None) -> dict:
    conn = _db()
    try:
        ext = f"a2a-{partner['id']}-{message_id}"[:160]
        prev = one(conn, "SELECT id, status, error FROM events WHERE channel='web' AND external_id=?", (ext,))
        if prev:  # the partner retried: report what already happened, change nothing
            c = one(conn, "SELECT label, status FROM cases WHERE event_id=?", (prev["id"],))
            return {"outcome": "already_received", "event_id": prev["id"], "event_status": prev["status"],
                    "case": c}  # fmt: skip
        res = inbound.receive(
            conn,
            partner["district_id"],
            channel="web",
            sender_id=partner["person_id"],
            text=text,
            external_id=ext,
        )
        eid = res.get("event_id")
        # Shown as A2A in the inbox; the reply is delivered in the A2A response, so it is 'sent'.
        conn.execute("UPDATE messages SET channel='a2a' WHERE event_id=?", (eid,))
        conn.execute("UPDATE messages SET status='sent' WHERE event_id=? AND direction='out'", (eid,))
        if res.get("status") == "blocked":
            return {"outcome": "blocked", "reason": res.get("reason"), "event_id": eid}
        out = {"outcome": res.get("status"), "event_id": eid, "run_id": res.get("run_id")}
        case = (
            one(conn, "SELECT id, label, status FROM cases WHERE id=?", (res.get("case_id"),))
            if res.get("case_id")
            else None
        )
        ev = one(conn, "SELECT payload_json FROM events WHERE id=?", (eid,))
        out["guardrail_flags"] = json.loads(ev["payload_json"]).get("flags", []) if ev else []
        if case and case["status"] == "needs_pin" and gps:
            out["gps"] = _apply_gps(conn, case["id"], gps)
            case = one(conn, "SELECT id, label, status FROM cases WHERE id=?", (case["id"],))
            if case["status"] == "located":
                body = (f"Case {case['label']} is now located from your GPS fix. "
                        "The district officer will review the response ring.")  # fmt: skip
                inbound._store_message(
                    conn, partner["district_id"], "out", "a2a", partner["name"], body, "sent", eid
                )
        if case:
            out["case"] = {
                "label": case["label"],
                "status": case["status"],
                "located": case["status"] != "needs_pin",
            }
        r = one(
            conn,
            "SELECT body FROM messages WHERE event_id=? AND direction='out' ORDER BY rowid DESC LIMIT 1",
            (eid,),
        )
        out["reply"] = r["body"] if r else None
        return out
    finally:
        conn.close()


def _apply_gps(conn, case_id: str, gps: dict) -> str:
    try:
        lat, lon, acc = float(gps["lat"]), float(gps["lon"]), float(gps.get("accuracy_m", 1e9))
    except (KeyError, TypeError, ValueError):
        return "ignored: lat, lon and accuracy_m must be numbers"
    if acc > GPS_MAX_ERROR_M:
        return f"ignored: accuracy {acc:.0f} m is worse than {GPS_MAX_ERROR_M} m; the officer places the pin"
    try:
        services.set_pin(conn, case_id, lat, lon)
    except ValueError as e:
        return f"ignored: {e}"
    conn.execute(
        "UPDATE cases SET location_text=coalesce(location_text,'') || ? WHERE id=?",
        (f" (partner GPS ±{acc:.0f} m)", case_id),
    )
    return f"used: partner GPS ±{acc:.0f} m"


def ring_status(partner: dict) -> dict:
    conn = _db()
    try:
        d = services.dashboard(conn, partner["district_id"])
        rings_ = []
        for r in rows(
            conn,
            "SELECT id FROM rings WHERE district_id=? AND deleted_at IS NULL ORDER BY created_at",
            (partner["district_id"],),
        ):
            s = geo.ring_summary(conn, r["id"])
            rings_.append({
                "label": s["label"], "state": s["state"], "radius_m": s["radius_m"],
                "centre_approx": [round(s["lat"], 3), round(s["lon"], 3)],  # ~100 m: never a patient's door
                "households_est": s["households"], "households_done": s["hh_done"], "pct_done": s["pct_done"],
                "revisit": s["revisit"],
            })  # fmt: skip
        keep = (
            "rings",
            "coverage_pct",
            "households_est",
            "households_done",
            "kits_left",
            "cases_open",
            "cases_need_pin",
        )
        return {
            "district": "Munhava, Beira",
            "summary": {k: d.get(k) for k in keep},
            "rings": rings_,
            "households_note": "ESTIMATE from building footprint area",
            "data": "SYNTHETIC demo data (cases, teams); buildings are real OpenStreetMap footprints",
        }
    finally:
        conn.close()


# ---- A2A plumbing ---------------------------------------------------------------------------------


class PartnerUser(User):
    def __init__(self, partner: dict):
        self.partner = partner

    @property
    def is_authenticated(self) -> bool:
        return True

    @property
    def user_name(self) -> str:
        return self.partner["id"]


class PartnerContextBuilder(DefaultServerCallContextBuilder):
    def build_user(self, request: Request) -> User:
        p = request.scope.get("rf_partner")
        return PartnerUser(p) if p else UnauthenticatedUser()

    def build(self, request: Request) -> ServerCallContext:
        ctx = super().build(request)
        ctx.state.get("headers", {}).pop("authorization", None)  # never keep the key around
        ctx.state["partner"] = request.scope.get("rf_partner")
        return ctx


def _skill(message) -> str:
    meta = MessageToDict(message.metadata) if message.HasField("metadata") else {}
    for d in get_data_parts(message.parts):
        if isinstance(d, dict) and d.get("skill"):
            return str(d["skill"])
    if meta.get("skill"):
        return str(meta["skill"])
    return (
        "ring_status" if get_message_text(message).strip().lower() in ("status", "estado") else "report_case"
    )


class RingFenceExecutor(AgentExecutor):
    async def execute(self, context: RequestContext, event_queue: EventQueue) -> None:
        msg = context.message
        partner = context.call_context.state.get("partner")
        task = context.current_task or new_task_from_user_message(msg)
        if not context.current_task:
            await event_queue.enqueue_event(task)
        up = TaskUpdater(event_queue=event_queue, task_id=task.id, context_id=task.context_id)

        def say(text: str):
            return up.new_agent_message(parts=[new_text_part(text=text)])

        if not partner:  # the route already refuses this; defence in depth
            await up.reject(say("A partner key is required."))
            return
        skill = _skill(msg)
        if skill not in SKILLS:
            await up.reject(say(f"Unknown skill {skill!r}. Skills: {', '.join(SKILLS)}."))
            return
        await up.start_work(say(f"RingFence is handling {skill}."))
        if skill == "ring_status":
            res = await asyncio.to_thread(ring_status, partner)
            await up.add_artifact(parts=[new_data_part(res)], name="ring_status")
            await up.complete(
                say(
                    f"{len(res['rings'])} rings; coverage {res['summary']['coverage_pct']}% of estimated households."
                )
            )
            return
        text = get_message_text(msg).strip()
        if not text:
            await up.reject(say("Send the report as text: who, symptoms, and where."))
            return
        gps = next((d for d in get_data_parts(msg.parts) if isinstance(d, dict) and "lat" in d), None)
        res = await asyncio.to_thread(report_case, partner, text, msg.message_id, gps)
        await up.add_artifact(parts=[new_data_part(res)], name="case_report_result")
        if res["outcome"] == "blocked":
            await up.reject(say(f"Not accepted: {res.get('reason')}. Nothing was recorded as a case."))
            return
        await up.complete(say(res.get("reply") or f"Outcome: {res['outcome']}."))

    async def cancel(self, context: RequestContext, event_queue: EventQueue) -> None:
        raise NotImplementedError("tasks finish in one call; there is nothing to cancel")


class SqliteTaskStore(TaskStore):
    """Durable, partner-scoped A2A task store (the SDK's default store is in memory)."""

    @staticmethod
    def _owner(context: ServerCallContext) -> str:
        return context.user.user_name if context and context.user.is_authenticated else ""

    async def save(self, task: Task, context: ServerCallContext) -> None:
        owner = self._owner(context)

        def _save():
            conn = _db()
            try:
                conn.execute(
                    "INSERT INTO a2a_tasks(id, owner, context_id, state, data, updated_at) VALUES (?,?,?,?,?,?)"
                    " ON CONFLICT(id) DO UPDATE SET state=excluded.state, data=excluded.data, updated_at=excluded.updated_at"
                    " WHERE a2a_tasks.owner=excluded.owner",
                    (
                        task.id,
                        owner,
                        task.context_id,
                        int(task.status.state),
                        task.SerializeToString(),
                        now(),
                    ),
                )
            finally:
                conn.close()

        await asyncio.to_thread(_save)

    async def get(self, task_id: str, context: ServerCallContext) -> Task | None:
        owner = self._owner(context)

        def _get():
            conn = _db()
            try:
                r = one(conn, "SELECT data FROM a2a_tasks WHERE id=? AND owner=?", (task_id, owner))
                return Task.FromString(r["data"]) if r else None
            finally:
                conn.close()

        return await asyncio.to_thread(_get)

    async def list(self, params: ListTasksRequest, context: ServerCallContext) -> ListTasksResponse:
        owner = self._owner(context)
        size = min(params.page_size or 50, 100)
        start = int(params.page_token) if params.page_token.isdigit() else 0

        def _list():
            conn = _db()
            try:
                sql, args = "SELECT data FROM a2a_tasks WHERE owner=?", [owner]
                if params.context_id:
                    sql, args = sql + " AND context_id=?", [*args, params.context_id]
                if params.status:
                    sql, args = sql + " AND state=?", [*args, int(params.status)]
                total = conn.execute(f"SELECT count(*) FROM ({sql})", args).fetchone()[0]  # noqa: S608 (fixed fragments)
                got = conn.execute(
                    sql + " ORDER BY updated_at DESC, id DESC LIMIT ? OFFSET ?", [*args, size, start]
                ).fetchall()
                return total, [Task.FromString(r["data"]) for r in got]
            finally:
                conn.close()

        total, tasks = await asyncio.to_thread(_list)
        if not params.include_artifacts:
            for t in tasks:
                del t.artifacts[:]
        nxt = str(start + size) if start + size < total else ""
        return ListTasksResponse(tasks=tasks, next_page_token=nxt, page_size=size, total_size=total)

    async def delete(self, task_id: str, context: ServerCallContext) -> None:
        owner = self._owner(context)

        def _delete():
            conn = _db()
            try:
                conn.execute("DELETE FROM a2a_tasks WHERE id=? AND owner=?", (task_id, owner))
            finally:
                conn.close()

        await asyncio.to_thread(_delete)


def mount(app: FastAPI) -> None:
    """Adds the agent card and the JSON-RPC endpoint. Call before the static files are mounted."""
    handler = DefaultRequestHandler(
        agent_executor=RingFenceExecutor(), task_store=SqliteTaskStore(), agent_card=agent_card(base_url())
    )
    (rpc,) = create_jsonrpc_routes(handler, rpc_url=RPC_PATH, context_builder=PartnerContextBuilder())

    async def card(request: Request):
        return JSONResponse(agent_card_to_dict(agent_card(base_url(request))))

    async def guarded(request: Request):
        def _check():
            conn = _db()
            try:
                return partner_for_key(conn, request.headers.get("authorization"))
            finally:
                conn.close()

        partner = await asyncio.to_thread(_check)
        if partner is None:
            return JSONResponse(
                {
                    "error": {
                        "code": "unauthorized",
                        "message": "a valid partner key is required (Authorization: Bearer ...)",
                    }
                },
                status_code=401,
                headers={"WWW-Authenticate": 'Bearer realm="ringfence-a2a"'},
            )
        request.scope["rf_partner"] = dict(partner)
        return await rpc.endpoint(request)

    app.add_route(AGENT_CARD_WELL_KNOWN_PATH, card, methods=["GET"])
    app.add_route(RPC_PATH, guarded, methods=["POST"])


# ---- officer API: partners and the simulated partner demo -----------------------------------------

router = APIRouter(prefix="/api")


class PartnerIn(BaseModel):
    name: str = Field(min_length=3, max_length=80)


@router.post("/partners", status_code=201)
def new_partner(body: PartnerIn, db=Depends(get_db), user=Depends(current_user)):
    p = create_partner(db, body.name.strip(), user["id"])
    return {**p, "note": "Shown once. Give it to the partner's agent as: Authorization: Bearer <key>",
            "agent_card": AGENT_CARD_WELL_KNOWN_PATH, "endpoint": RPC_PATH}  # fmt: skip


@router.get("/partners")
def list_partners(db=Depends(get_db), user=Depends(current_user)):
    items = rows(
        db,
        "SELECT a.id, a.name, a.created_at, a.revoked_at, a.last_used_at, d.name AS district,"
        " (SELECT count(*) FROM a2a_tasks t WHERE t.owner=a.id) AS tasks"
        " FROM a2a_partners a JOIN people p ON p.id=a.person_id JOIN districts d ON d.id=p.district_id"
        " ORDER BY a.created_at DESC",
    )
    return {"items": items, "agent_card": AGENT_CARD_WELL_KNOWN_PATH}


@router.delete("/partners/{partner_id}")
def revoke_partner(partner_id: str, db=Depends(get_db), user=Depends(current_user)):
    n = db.execute(
        "UPDATE a2a_partners SET revoked_at=? WHERE id=? AND revoked_at IS NULL", (now(), partner_id)
    ).rowcount
    if not n:
        raise api_error(404, "not_found", "no active partner with that id")
    return {"revoked": n}


@router.post("/a2a/demo-partner")
async def demo_partner(request: Request, user=Depends(current_user)):
    """Judge mode: run the SIMULATED partner agent (a separate A2A client) against this server over
    real HTTP. It gets a fresh key each run; older demo keys are revoked."""
    from ringfence import partner_agent

    if load_settings().mode != "demo":
        raise api_error(403, "demo_only", "the simulated partner runs only in demo mode")

    def _key():
        conn = _db()
        try:
            conn.execute(
                "UPDATE a2a_partners SET revoked_at=? WHERE name=? AND revoked_at IS NULL",
                (now(), partner_agent.NAME),
            )
            return create_partner(conn, partner_agent.NAME, user["id"])["key"]
        finally:
            conn.close()

    key = await asyncio.to_thread(_key)
    log = await partner_agent.run(base_url(request), key)
    return {"partner": partner_agent.NAME, "simulated": True, "exchanges": log}
