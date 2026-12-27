"""Agent endpoints: intake, planner, coordinator, next day, field watch, and system metrics."""

from __future__ import annotations

import json
from typing import Literal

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
    shape: Literal["ring", "cluster"] = "ring"


class NextDayIn(AgentPlanIn):
    # the day the officer sees on screen: two clicks (or two officers) at once must not skip a day
    from_day: int | None = Field(default=None, ge=0)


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
        "prompts": {
            n: prompt(n)[1] for n in ("intake", "repair", "explain", "summary", "coordinator", "fieldwatch")
        },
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

    return run_planner(
        db, user["district_id"], trigger="web", time_limit_s=body.time_limit_s, shape=body.shape
    )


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
def agent_next_day(body: NextDayIn, db=Depends(get_db), user=Depends(current_user)):
    from ringfence.agents import run_next_day

    return run_next_day(
        db, user["district_id"], trigger="web", time_limit_s=body.time_limit_s, from_day=body.from_day
    )


@router.get("/agents/fieldwatch")
def agent_fieldwatch_latest(db=Depends(get_db), user=Depends(current_user)):
    """The latest field-watch run (alerts with evidence and one suggested action each), or an
    empty shape if it has never run. Reading it changes nothing."""
    from ringfence.agents.fieldwatch import latest

    return latest(db, user["district_id"])


@router.post("/agents/fieldwatch")
def agent_fieldwatch_run(db=Depends(get_db), user=Depends(current_user)):
    """Run the field watch now. Read-only: it never approves, dispatches, messages a team or edits a
    plan. Respects the kill switch (status 'blocked') and one run at a time per district."""
    from ringfence.agents.fieldwatch import run_fieldwatch

    return run_fieldwatch(db, user["district_id"], trigger="web")


@router.get("/metrics/system")
def system_metrics(request: Request, db=Depends(get_db), user=Depends(current_user)):
    """Operational metrics. Request latency is in-process since the last restart; the rest is
    computed from the audit tables, so it survives restarts."""
    runs = rows(db, "SELECT agent, status, count(*) AS n, round(avg((julianday(ended_at)-julianday(started_at))*86400), 2) AS avg_s,"
                    " sum(tokens_in) AS tokens_in, sum(tokens_out) AS tokens_out FROM agent_runs WHERE district_id=? GROUP BY agent, status ORDER BY agent, status", (user["district_id"],))  # fmt: skip
    solves = [json.loads(r["plan_json"]).get("solve_s") for r in rows(db, "SELECT plan_json FROM plans WHERE district_id=? ORDER BY created_at DESC, rowid DESC LIMIT 50", (user["district_id"],))]  # fmt: skip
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


# ---- run trace (what the console's Runs tab expands) --------------------------------------------


def run_badge(llm_mode: str, model: str | None, fell_back: bool) -> dict:
    """One plain label per run, so nobody mistakes the rule-based stand-in for a language model."""
    if fell_back:
        return {"kind": "fallback", "text": "FELL BACK TO MOCK",
                "detail": f"the live model ({model}) failed; the rule-based MOCK-LLM read this input"}  # fmt: skip
    if llm_mode == "live":
        return {
            "kind": "live",
            "text": f"LIVE MODEL: {model}",
            "detail": "answers came from the language model",
        }
    if llm_mode == "replay":
        return {
            "kind": "replay",
            "text": f"REPLAY: {model}",
            "detail": "recorded model answers, played back offline",
        }
    if llm_mode == "mock":
        return {"kind": "mock", "text": "MOCK (no model key)",
                "detail": "rule-based stand-in (keywords and templates), not a language model"}  # fmt: skip
    return {"kind": "none", "text": "NO MODEL", "detail": "this agent made no model call"}


@router.get("/agents/runs")
def runs_with_badges(limit: int = 40, db=Depends(get_db), user=Depends(current_user)):
    """The newest runs with the same badge the trace shows (live, mock, fell back, replay)."""
    if not 1 <= limit <= 200:
        raise api_error(422, "bad_pagination", "limit must be 1-200")
    items = rows(db, "SELECT r.id, r.agent, r.trigger, r.status, r.llm_mode, r.model, r.steps, r.tokens_in, r.tokens_out,"
                     " r.error, r.started_at, r.ended_at, EXISTS(SELECT 1 FROM guardrail_events g WHERE g.run_id=r.id"
                     " AND g.rule='model_fallback') AS fell_back FROM agent_runs r WHERE r.district_id=?"
                     " ORDER BY r.started_at DESC LIMIT ?", (user["district_id"], limit))  # fmt: skip
    for it in items:
        it["fell_back"] = bool(it["fell_back"])
        it["badge"] = run_badge(it["llm_mode"], it["model"], it["fell_back"])
    return {"items": items}


@router.get("/agents/runs/{run_id}/trace")
def run_trace(run_id: str, db=Depends(get_db), user=Depends(current_user)):
    """Every recorded step of one run, in order, with its tool call and guardrail events."""
    from ringfence.db import one

    r = one(db, "SELECT id, agent, trigger, status, llm_mode, model, prompt_version, steps, tokens_in, tokens_out,"
                " error, started_at, ended_at FROM agent_runs WHERE id=? AND district_id=?", (run_id, user["district_id"]))  # fmt: skip
    if r is None:
        raise api_error(404, "not_found", "run not found")
    calls: dict[int, dict] = {}
    for t in rows(
        db,
        "SELECT step_idx, tool, args_json, ok, error, ms FROM tool_calls WHERE run_id=? ORDER BY id",
        (run_id,),
    ):
        args = json.loads(t["args_json"] or "{}")
        short = ", ".join(f"{k}={v}" for k, v in args.items()) if isinstance(args, dict) else str(args)
        calls[t["step_idx"]] = {"tool": t["tool"], "args_short": short if len(short) <= 120 else short[:117] + "...",
                                "ok": bool(t["ok"]), "error": t["error"], "ms": t["ms"]}  # fmt: skip
    guards = rows(
        db,
        "SELECT rule, action, detail, created_at FROM guardrail_events WHERE run_id=? ORDER BY id",
        (run_id,),
    )
    steps = [
        {
            "idx": s["idx"],
            "kind": s["kind"],
            "summary": s["summary"],
            "at": s["created_at"],
            "tool": calls.get(s["idx"]),
        }
        for s in rows(
            db,
            "SELECT idx, kind, summary, created_at FROM agent_steps WHERE run_id=? ORDER BY idx",
            (run_id,),
        )
    ]
    fell_back = any(g["rule"] == "model_fallback" for g in guards)
    return {**r, "badge": run_badge(r["llm_mode"], r["model"], fell_back), "fell_back": fell_back,
            "steps_detail": steps, "guardrails": guards}  # fmt: skip
