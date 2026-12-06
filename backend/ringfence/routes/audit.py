"""Audit ledger, agent runs, guardrails, kill switch, warnings and metrics."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from ringfence import alerts, services
from ringfence.db import get_setting, ledger_verify, one, rows, set_setting
from ringfence.routes._shared import paged
from ringfence.web import (
    api_error,
    current_user,
    get_db,
    page,
)

router = APIRouter(prefix="/api")


# ---- audit, runs, guardrails, ops ----------------------------------------------------------------


@router.get("/ledger")
def ledger(pg=Depends(page), db=Depends(get_db), user=Depends(current_user)):
    return paged(
        db,
        "SELECT seq, kind, plan_id, plan_digest, actor_id, channel, strength, detail_json, hash, created_at FROM ledger WHERE district_id=?",
        [user["district_id"]],
        pg,
        "seq DESC",
    )


@router.get("/ledger/verify")
def ledger_check(db=Depends(get_db), user=Depends(current_user)):
    ok, n, msg = ledger_verify(db)
    return {"ok": ok, "rows_checked": n, "message": msg}


@router.get("/runs")
def list_runs(
    agent: str | None = None,
    status: str | None = None,
    pg=Depends(page),
    db=Depends(get_db),
    user=Depends(current_user),
):
    sql = "SELECT id, agent, trigger, status, llm_mode, model, prompt_version, steps, tokens_in, tokens_out, cost_usd, error, started_at, ended_at FROM agent_runs WHERE district_id=?"
    params: list = [user["district_id"]]
    for col, val in (("agent", agent), ("status", status)):
        if val:
            sql += f" AND {col}=?"
            params.append(val)
    return paged(db, sql, params, pg, "started_at DESC")


@router.get("/runs/{run_id}")
def get_run(run_id: str, db=Depends(get_db), user=Depends(current_user)):
    r = one(db, "SELECT * FROM agent_runs WHERE id=?", (run_id,))
    if r is None:
        raise api_error(404, "not_found", "run not found")
    r["steps_detail"] = rows(
        db,
        "SELECT idx, kind, summary, data_json, created_at FROM agent_steps WHERE run_id=? ORDER BY idx",
        (run_id,),
    )
    r["tool_calls"] = rows(
        db,
        "SELECT step_idx, tool, args_json, ok, error, ms, created_at FROM tool_calls WHERE run_id=? ORDER BY id",
        (run_id,),
    )
    return r


@router.get("/guardrails")
def guardrails(pg=Depends(page), db=Depends(get_db), user=Depends(current_user)):
    return paged(
        db,
        "SELECT * FROM guardrail_events WHERE district_id=? OR district_id IS NULL",
        [user["district_id"]],
        pg,
        "id DESC",
    )


class KillSwitch(BaseModel):
    on: bool


@router.get("/ops/kill-switch")
def get_kill(db=Depends(get_db), user=Depends(current_user)):
    return {"on": get_setting(db, "kill_switch", "off") == "on"}


@router.post("/ops/kill-switch")
def set_kill(body: KillSwitch, db=Depends(get_db), user=Depends(current_user)):
    set_setting(db, "kill_switch", "on" if body.on else "off")
    db.execute(
        "INSERT INTO guardrail_events(district_id, rule, action, detail) VALUES (?,?,?,?)",
        (
            user["district_id"],
            "kill_switch",
            "flagged",
            f"kill switch turned {'ON' if body.on else 'OFF'} by {user['id']}",
        ),
    )
    return {"on": body.on}


@router.get("/metrics/dashboard")
def dashboard(db=Depends(get_db), user=Depends(current_user)):
    return services.dashboard(db, user["district_id"])


@router.get("/warnings")
def warnings(db=Depends(get_db), user=Depends(current_user)):
    return alerts.response_warnings(db, user["district_id"])


@router.get("/metrics/curve")
def curve(db=Depends(get_db), user=Depends(current_user)):
    return services.response_curve(db, user["district_id"])
