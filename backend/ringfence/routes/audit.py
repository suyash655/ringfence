"""Audit ledger, agent runs, guardrails, kill switch, warnings and metrics."""

from __future__ import annotations

import threading

from fastapi import APIRouter, BackgroundTasks, Depends
from pydantic import BaseModel

from ringfence import alerts, inbound, services
from ringfence.config import load_settings
from ringfence.db import connect, get_setting, ledger_verify, one, rows, set_setting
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
def set_kill(body: KillSwitch, background: BackgroundTasks, db=Depends(get_db), user=Depends(current_user)):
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
    if body.on:
        return {"on": True, "held": 0}
    held = inbound.held_count(db, user["district_id"])
    background.add_task(_release_held)  # reading reports can take a while with a live model
    return {"on": False, "held": held}


def release_held_later(conn) -> None:
    waiting = one(conn, "SELECT 1 FROM events WHERE status='new' AND error=? LIMIT 1", (inbound.HELD,))
    if waiting and get_setting(conn, "kill_switch", "off") != "on":
        threading.Thread(target=_release_held, daemon=True).start()


def _release_held() -> None:
    conn = connect(load_settings().db_path)
    try:
        inbound.release_held(conn)
    finally:
        conn.close()


@router.get("/metrics/dashboard")
def dashboard(db=Depends(get_db), user=Depends(current_user)):
    return services.dashboard(db, user["district_id"])


@router.get("/warnings")
def warnings(db=Depends(get_db), user=Depends(current_user)):
    return alerts.response_warnings(db, user["district_id"])


@router.get("/metrics/curve")
def curve(db=Depends(get_db), user=Depends(current_user)):
    return services.response_curve(db, user["district_id"])
