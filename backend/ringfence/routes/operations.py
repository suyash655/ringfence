"""Rings, teams, stock, plans, approval and dispatch."""

from __future__ import annotations

import threading
from typing import Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from ringfence import approvals, geo, inbound, planner, services
from ringfence.db import now, one, rows
from ringfence.routes._shared import paged
from ringfence.web import (
    api_error,
    current_user,
    get_db,
    page,
)

router = APIRouter(prefix="/api")
_help_lock = threading.Lock()  # one what-it-takes proof at a time: it uses the whole processor


# ---- rings, teams, stock --------------------------------------------------------------------------


@router.get("/rings")
def list_rings(state: str | None = None, db=Depends(get_db), user=Depends(current_user)):
    sql, params = "SELECT id FROM rings WHERE district_id=? AND deleted_at IS NULL", [user["district_id"]]
    if state:
        sql += " AND state=?"
        params.append(state)
    return {"items": [geo.ring_summary(db, r["id"]) for r in rows(db, sql + " ORDER BY created_at", params)]}


@router.get("/rings/{ring_id}")
def get_ring(ring_id: str, db=Depends(get_db), user=Depends(current_user)):
    if not one(db, "SELECT id FROM rings WHERE id=? AND district_id=?", (ring_id, user["district_id"])):
        raise api_error(404, "not_found", "ring not found")
    s = geo.ring_summary(db, ring_id)
    s["targets"] = rows(
        db,
        "SELECT id, building_id, dist_m, households, is_index, in_overlap, status FROM targets WHERE ring_id=? ORDER BY dist_m",
        (ring_id,),
    )
    return s


class TeamPatch(BaseModel):
    active: bool | None = None
    homes_per_day: int | None = Field(default=None, ge=1, le=200)


@router.get("/teams")
def list_teams(db=Depends(get_db), user=Depends(current_user)):
    return {
        "items": rows(
            db,
            "SELECT id, name, leader_id, base_lat, base_lon, homes_per_day, language, active, synthetic FROM teams WHERE district_id=? AND deleted_at IS NULL ORDER BY name",
            (user["district_id"],),
        )
    }


@router.patch("/teams/{team_id}")
def patch_team(team_id: str, body: TeamPatch, db=Depends(get_db), user=Depends(current_user)):
    if not one(db, "SELECT id FROM teams WHERE id=? AND district_id=?", (team_id, user["district_id"])):
        raise api_error(404, "not_found", "team not found")
    if body.active is not None:
        db.execute("UPDATE teams SET active=?, updated_at=? WHERE id=?", (int(body.active), now(), team_id))
    if body.homes_per_day is not None:
        db.execute(
            "UPDATE teams SET homes_per_day=?, updated_at=? WHERE id=?", (body.homes_per_day, now(), team_id)
        )
    return one(db, "SELECT * FROM teams WHERE id=?", (team_id,))


class StockPatch(BaseModel):
    qty: int = Field(ge=0, le=100000)


@router.get("/stock")
def get_stock(db=Depends(get_db), user=Depends(current_user)):
    return {
        "items": rows(
            db, "SELECT item, qty, updated_at FROM stock WHERE district_id=?", (user["district_id"],)
        )
    }


@router.patch("/stock/{item}")
def patch_stock(item: str, body: StockPatch, db=Depends(get_db), user=Depends(current_user)):
    cur = db.execute(
        "UPDATE stock SET qty=?, updated_at=? WHERE district_id=? AND item=?",
        (body.qty, now(), user["district_id"], item),
    )
    if cur.rowcount == 0:
        raise api_error(404, "not_found", "stock item not found")
    return get_stock(db, user)


# ---- plans, approval, dispatch ---------------------------------------------------------------------


@router.get("/plans")
def list_plans(status: str | None = None, pg=Depends(page), db=Depends(get_db), user=Depends(current_user)):
    sql, params = (
        "SELECT id, run_id, day_index, status, digest, solver_status, score, bound, created_at FROM plans WHERE district_id=?",
        [user["district_id"]],
    )
    if status:
        sql += " AND status=?"
        params.append(status)
    return paged(db, sql, params, pg, "created_at DESC")


class PlanRequest(BaseModel):
    time_limit_s: float = Field(default=20.0, ge=0.5, le=60)
    floor_pct_by_day2: float | None = Field(default=None, ge=0, le=1)
    shape: Literal["ring", "cluster"] = "ring"


@router.post("/plans", status_code=201)
def create_plan(body: PlanRequest, db=Depends(get_db), user=Depends(current_user)):
    """Deterministic planning (no LLM): solve, check, simulate, save. The agent version with
    the Repair loop is POST /api/agents/planner."""
    rules = {"floor_pct_by_day2": body.floor_pct_by_day2} if body.floor_pct_by_day2 is not None else None
    snap = services.snapshot(db, user["district_id"], rules, shape=body.shape)
    if not snap["targets"]:
        raise api_error(
            409, "nothing_to_plan", "no open targets: add a located case and build its ring first"
        )
    solved = services.solve(snap, time_limit_s=body.time_limit_s)
    evaluation = services.evaluate(snap, solved) if solved["feasible"] else None
    return services.save_plan(db, snap, solved, evaluation, run_id=None)


class HelpRequest(BaseModel):
    goal_pct: int | None = Field(default=None, ge=1, le=100)
    time_limit_s: float = Field(default=45.0, ge=2, le=90)


@router.post("/what-it-takes")
def what_it_takes(body: HelpRequest, db=Depends(get_db), user=Depends(current_user)):
    """The fewest extra teams and kits that make the coverage goal possible, proven by the solver (no LLM, saves nothing)."""
    rules = {"floor_pct_by_day2": body.goal_pct / 100} if body.goal_pct else None
    snap = services.snapshot(db, user["district_id"], rules)
    if not snap["targets"]:
        raise api_error(
            409, "nothing_to_plan", "no open targets: add a located case and build its ring first"
        )
    if not _help_lock.acquire(blocking=False):
        raise api_error(
            409, "busy", "the solver is already answering this question; try again in a few seconds"
        )
    try:
        return planner.what_it_takes(snap, time_limit_s=body.time_limit_s)
    finally:
        _help_lock.release()


@router.get("/plans/{plan_id}")
def get_plan(plan_id: str, db=Depends(get_db), user=Depends(current_user)):
    p = services.plan_view(db, plan_id)
    if p is None or p["district_id"] != user["district_id"]:
        raise api_error(404, "not_found", "plan not found")
    return p


@router.post("/plans/{plan_id}/request-approval")
def request_approval(plan_id: str, db=Depends(get_db), user=Depends(current_user)):
    try:
        out = approvals.request_approval(db, plan_id, user["district_id"])
    except approvals.ApprovalError as e:
        raise api_error(409, "approval", str(e)) from e
    inbound.deliver_approval_card(db, user["district_id"], plan_id, out["digest"], out["code"])
    return {
        "plan_id": plan_id,
        "digest": out["digest"],
        "sent_to": "officer (judge inbox / WhatsApp if configured)",
    }


class ApproveIn(BaseModel):
    code: str = Field(min_length=6, max_length=6)
    channel: Literal["web", "whatsapp", "sms", "ussd", "judge"] = "web"


@router.post("/plans/{plan_id}/approve")
def approve(plan_id: str, body: ApproveIn, db=Depends(get_db), user=Depends(current_user)):
    try:
        return approvals.approve(db, plan_id, actor_id=user["id"], channel=body.channel, code=body.code,
                                 district_id=user["district_id"])  # fmt: skip
    except approvals.ApprovalError as e:
        raise api_error(409, "approval", str(e)) from e


@router.post("/plans/{plan_id}/dispatch")
def dispatch(plan_id: str, db=Depends(get_db), user=Depends(current_user)):
    try:
        return approvals.dispatch(db, plan_id, lambda team, body: inbound.send_to_team(team, body, conn=db),
                                  district_id=user["district_id"])  # fmt: skip
    except approvals.ApprovalError as e:
        raise api_error(409, "dispatch_refused", str(e)) from e
