"""Agent endpoints: intake, planner, coordinator, next day, and system metrics."""

from __future__ import annotations

import json

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

from ringfence.db import get_setting, ledger_verify, now, rows
from ringfence.web import (
    api_error,
    current_user,
    get_db,
)

router = APIRouter(prefix="/api")


# ---- agents ------------------------------------------------------------------------------------


class IntakeIn(BaseModel):
    text: str = Field(min_length=1, max_length=2000)


class AgentPlanIn(BaseModel):
    time_limit_s: float = Field(default=20.0, ge=0.5, le=60)


@router.get("/guardrails/summary")
def guardrail_summary(db=Depends(get_db), user=Depends(current_user)):
    from ringfence import guardrails

    counts = rows(
        db,
        "SELECT rule, action, count(*) AS n FROM guardrail_events WHERE district_id=? GROUP BY rule, action ORDER BY n DESC",
        (user["district_id"],),
    )
    return {
        "active": ["size_limit", "hidden_characters", "rate_limit", "pii_redaction", "prompt_injection (flag)",
                   "tool_allowlist", "schema_validation", "number_grounding", "daily_llm_cap", "kill_switch",
                   "fingerprint_bound_approval"],
        "rate_limits_per_10_min": guardrails.LIMITS,
        "max_chars": guardrails.MAX_CHARS,
        "counts": counts,
    }  # fmt: skip


@router.get("/agents/status")
def agents_status(db=Depends(get_db), user=Depends(current_user)):
    from ringfence.agents import llm
    from ringfence.agents.runtime import Limits, prompt

    day = now()[:10]
    return {
        "llm_mode": llm.mode(),
        "model": llm.model_label(),
        "mock_label": "MOCK-LLM: rule-based stand-in, not a language model" if llm.mode() == "mock" else None,
        "prompts": {n: prompt(n)[1] for n in ("intake", "repair", "explain", "summary", "coordinator")},
        "limits": Limits().__dict__,
        "llm_calls_today": int(get_setting(db, f"llm_calls:{user['district_id']}:{day}", "0")),
    }


@router.post("/agents/intake", status_code=201)
def agent_intake(body: IntakeIn, db=Depends(get_db), user=Depends(current_user)):
    """The officer pastes a report received elsewhere (phone call, paper). No reply is sent.
    The pasted text is third-party content, so it gets the same guardrails as a clinic message."""
    from ringfence import guardrails
    from ringfence.agents import run_intake

    v = guardrails.guard_input(db, user["district_id"], "web-intake", "clinic", body.text)
    if not v["allowed"]:
        raise api_error(422, "blocked", v["reason"])
    return {**run_intake(db, user["district_id"], v["text"], trigger="web"), "guardrail_flags": v["flags"]}


@router.post("/agents/planner", status_code=201)
def agent_planner(body: AgentPlanIn, db=Depends(get_db), user=Depends(current_user)):
    from ringfence.agents import run_planner

    return run_planner(db, user["district_id"], trigger="web", time_limit_s=body.time_limit_s)


@router.post("/agents/coordinator", status_code=201)
def agent_coordinator(body: IntakeIn, db=Depends(get_db), user=Depends(current_user)):
    """The officer asks in plain words; the Coordinator chooses audited tools step by step and can
    hand work to the Intake and Planner agents. It can never approve or dispatch. The request may
    contain pasted third-party text, so it gets the same guardrails as a clinic message."""
    from ringfence import guardrails
    from ringfence.agents import run_coordinator

    v = guardrails.guard_input(db, user["district_id"], "web-coordinator", "clinic", body.text)
    if not v["allowed"]:
        raise api_error(422, "blocked", v["reason"])
    return {
        **run_coordinator(db, user["district_id"], v["text"], trigger="web"),
        "guardrail_flags": v["flags"],
    }


@router.post("/agents/next-day", status_code=201)
def agent_next_day(body: AgentPlanIn, db=Depends(get_db), user=Depends(current_user)):
    from ringfence.agents import run_next_day

    return run_next_day(db, user["district_id"], trigger="web", time_limit_s=body.time_limit_s)


@router.get("/metrics/system")
def system_metrics(request: Request, db=Depends(get_db), user=Depends(current_user)):
    """Operational metrics. Request latency is in-process since the last restart; the rest is
    computed from the audit tables, so it survives restarts."""
    runs = rows(db, "SELECT agent, status, count(*) AS n, round(avg((julianday(ended_at)-julianday(started_at))*86400), 2) AS avg_s,"
                    " sum(tokens_in) AS tokens_in, sum(tokens_out) AS tokens_out FROM agent_runs WHERE district_id=? GROUP BY agent, status ORDER BY agent, status", (user["district_id"],))  # fmt: skip
    solves = [json.loads(r["plan_json"]).get("solve_s") for r in rows(db, "SELECT plan_json FROM plans WHERE district_id=? ORDER BY created_at DESC LIMIT 50", (user["district_id"],))]  # fmt: skip
    solves = sorted(s for s in solves if isinstance(s, (int, float)))
    ok, n, _ = ledger_verify(db)
    return {
        "requests": request.app.state.metrics.snapshot(),
        "agent_runs": runs,
        "llm_calls_today": int(get_setting(db, f"llm_calls:{user["district_id"]}:{now()[:10]}", "0")),
        "solver_seconds_last_50": {"n": len(solves), "median": solves[len(solves) // 2] if solves else None, "max": solves[-1] if solves else None},
        "events_by_status": rows(db, "SELECT status, count(*) AS n FROM events WHERE district_id=? GROUP BY status", (user["district_id"],)),
        "guardrails_by_rule": rows(db, "SELECT rule, action, count(*) AS n FROM guardrail_events WHERE district_id=? GROUP BY rule, action", (user["district_id"],)),
        "ledger": {"ok": ok, "rows": n},
        "app_errors": db.execute("SELECT count(*) FROM app_errors").fetchone()[0],
    }  # fmt: skip
