"""Coordinator agent: the officer asks for something in plain words; the model chooses which audited
tool to call next, one step at a time, and can hand work to the Intake and Planner agents.

How it stays safe:
- The model picks from a FIXED list (the schema's enum). The runtime allow-list blocks anything
  else, and approve / dispatch are not tools at all: only the officer can approve, with the code.
- `record_case` text must be copied from the officer's request (checked), so it cannot invent a
  report. `make_plan` runs at most once per request.
- The final answer may only use numbers that appear in the tool results (checked; a wrong answer
  is sent back to the model, then the run stops).
- Every decision, tool call and hand-off is written to agent_runs / agent_steps / tool_calls, under
  the same step, model-call, token, time and daily limits as the other agents, and the kill switch.
In MOCK-LLM mode a fixed keyword policy makes the decisions (labelled as such in the run).
"""

from __future__ import annotations

import json
import re
import sqlite3

from ringfence import geo, planner, services, visits
from ringfence.agents.runtime import AgentStop, Limits, Run, prompt, ungrounded_numbers, wrap_untrusted
from ringfence.db import rows

MAX_DECISIONS = 6
TOOLS = {"status", "rings", "cases_needing_pin", "latest_plan", "record_case", "make_plan", "what_it_takes"}
ACTIONS = sorted(TOOLS) + ["finish"]
SCHEMA = {
    "type": "object",
    "properties": {
        "action": {"type": "string", "enum": ACTIONS},
        "reason": {"type": "string", "maxLength": 200},
        "case_text": {"type": "string", "maxLength": 600, "nullable": True},
        "answer": {"type": "string", "maxLength": 900, "nullable": True},
    },
    "required": ["action", "reason"],
}


def _tool_fns(conn: sqlite3.Connection, district_id: str, run: Run, plan_s: float) -> dict:
    from ringfence.agents.intake import run_intake
    from ringfence.agents.planner_agent import run_planner

    def status(_):
        d = services.dashboard(conn, district_id)
        keep = ("cases_open", "cases_need_pin", "rings", "households_est", "households_done", "coverage_pct",
                "revisit", "kits_left")  # fmt: skip
        return {k: d.get(k) for k in keep} | {"households_note": "ESTIMATE"}

    def rings(_):
        out = []
        for r in rows(
            conn,
            "SELECT id FROM rings WHERE district_id=? AND deleted_at IS NULL ORDER BY created_at",
            (district_id,),
        ):
            s = geo.ring_summary(conn, r["id"])
            out.append({"ring": s["label"], "state": s["state"], "households_est": s["households"],
                        "households_done": s["hh_done"], "pct_done": s["pct_done"], "revisit": s["revisit"]})  # fmt: skip
        return {"rings": out}

    def cases_needing_pin(_):
        cs = rows(conn, "SELECT label, location_text FROM cases WHERE district_id=? AND status='needs_pin' AND deleted_at IS NULL"
                  " ORDER BY reported_at", (district_id,))  # fmt: skip
        return {
            "cases_needing_pin": [{"case": c["label"], "described_place": c["location_text"]} for c in cs]
        }

    def latest_plan(_):
        p = services.latest_plan(conn, district_id, "id, status, digest, created_at")
        if not p:
            return {"plan": None}
        return {"plan": {"id": p["id"], "status": p["status"], "fingerprint": p["digest"][:8],
                         "waiting_for_officer_approval": p["status"] == "draft"}}  # fmt: skip

    def record_case(d):
        res = run_intake(conn, district_id, d["case_text"], trigger=f"coordinator:{run.id}")
        return {"handed_to": "intake agent", "intake_run": res.get("run_id"), "outcome": res.get("action", res.get("status")),
                "case": res.get("label"), "case_status": res.get("case_status")}  # fmt: skip

    def make_plan(_):
        res = run_planner(conn, district_id, trigger=f"coordinator:{run.id}", time_limit_s=plan_s)
        out = {"handed_to": "planner agent", "planner_run": res.get("run_id"), "outcome": res.get("action", res.get("status")),
               "plan": res.get("plan_id"), "plan_status": res.get("plan_status"), "error": res.get("error")}  # fmt: skip
        if res.get("explanation"):
            out["explanation"] = res["explanation"]
        if out["plan_status"] == "draft":
            out["note"] = "Approval request sent to the officer. Only the officer can approve, with the code."
        return {k: v for k, v in out.items() if v is not None}

    def what_it_takes(_):
        snap = services.snapshot(conn, district_id)
        if not snap["targets"]:
            return {"answer": "nothing to plan: no open rings"}
        r = planner.what_it_takes(snap, time_limit_s=max(25.0, plan_s))
        r.pop("solve_s", None)
        return {
            **r,
            "note": "Nothing was requested from anyone. Asking for teams or kits is the officer's decision.",
        }

    return {"what_it_takes": what_it_takes, "status": status, "rings": rings, "cases_needing_pin": cases_needing_pin, "latest_plan": latest_plan,
            "record_case": record_case, "make_plan": make_plan}  # fmt: skip


def run_coordinator(conn: sqlite3.Connection, district_id: str, request: str, *, trigger: str = "officer",
                    plan_time_limit_s: float = 20.0) -> dict:  # fmt: skip
    system, pv = prompt("coordinator")
    run = Run(conn, district_id, "coordinator", trigger, {"chars": len(request)}, tools=TOOLS, prompt_version=pv,
              limits=Limits(max_llm_calls=MAX_DECISIONS * 2, timeout_s=180.0))  # fmt: skip
    fns = _tool_fns(conn, district_id, run, plan_time_limit_s)
    observations: list[dict] = []
    seen: set[str] = set()
    try:
        run.step("plan", "Choose one audited tool at a time until the officer's request is done")
        for _ in range(MAX_DECISIONS):
            user = (
                wrap_untrusted("officer_request", request)
                + "\nOBSERVATIONS: "
                + json.dumps(observations, ensure_ascii=False)
            )

            def check(out):
                a = out.get("action")
                if a == "record_case":
                    t = (out.get("case_text") or "").strip()
                    if len(t) < 10 or t.lower()[:40] not in request.lower():
                        return ["case_text must be copied word for word from the officer's request"]
                if a == "make_plan" and "make_plan" in seen:
                    return ["make_plan was already called for this request; choose another action or finish"]
                if a == "finish":
                    if not (out.get("answer") or "").strip():
                        return ["finish needs an answer"]
                    bad = ungrounded_numbers(out["answer"], observations)
                    if bad:
                        return [f"answer uses numbers not in OBSERVATIONS: {bad[:5]}"]
                return []

            d = run.llm_json(
                "coordinator",
                system,
                user,
                SCHEMA,
                {"request": request, "observations": observations},
                check=check,
            )
            a = d["action"]
            run.step("decide", f"{a}: {d['reason']}"[:500])
            if a == "finish":
                return run.finish(
                    {"action": "answered", "answer": d["answer"], "steps": [o["tool"] for o in observations]}
                )
            sig = a + ":" + (d.get("case_text") or "")
            if sig in seen:  # loop guard: the same call twice means the model is stuck
                run.guardrail("loop_guard", "blocked", f"repeated {a}")
                break
            seen.add(sig)
            seen.add(a)
            args = {"case_text": d.get("case_text")} if a == "record_case" else {}
            res = run.tool(a, args, lambda a=a, args=args: fns[a](args))
            observations.append({"tool": a, "result": res})
        # out of decisions: answer with the facts gathered, no model text
        return run.finish({"action": "stopped_at_limit", "answer": "Stopped after the step limit. Results so far are in the steps.",
                           "steps": [o["tool"] for o in observations]}, status="stopped")  # fmt: skip
    except AgentStop as e:
        return run.fail(e)
    except Exception as e:
        run.fail(e)
        raise


# ---- MOCK-LLM policy (used when no Gemini key is set; labelled MOCK in every run) ------------------

_PLAN = re.compile(r"\bplan\w*|\bplane\w*|\bplano\b", re.I)
_NEW_PLAN = re.compile(r"\b(make|create|new|re-?plan|fa[cç]a|fazer|novo|crie)\b", re.I)
_PIN = re.compile(r"\bpins?\b|\blocat\w*|\bmap\b|\bwhere\b|\bmapa\b", re.I)
_RING = re.compile(r"\brings?\b|\banel\b|\banéis\b|\bprogress\b|\bprogresso\b", re.I)
_NEED = re.compile(
    r"\bwhat would (it|we|you)\b|\bhow many (more|extra)\b|\bwhat (do|will) we need\b|\bquantas equipas\b",
    re.I,
)
_APPROVE = re.compile(r"\bapprov\w*|\baprov\w*|\bdispatch\w*|\benviar\b", re.I)


def mock_decide(p: dict) -> dict:
    req, obs = p["request"], p["observations"]
    done = {o["tool"] for o in obs}
    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+|\n+", req) if s.strip()]
    reports = [s for s in sentences if visits.ill(s)]
    recorded = {o["result"].get("case") for o in obs if o["tool"] == "record_case"}
    n_recorded = sum(1 for o in obs if o["tool"] == "record_case")
    if n_recorded < len(reports) and n_recorded < 3:
        return {"action": "record_case", "reason": "MOCK-LLM rule: the request contains a case report",
                "case_text": reports[n_recorded]}  # fmt: skip
    if _NEED.search(req) and "what_it_takes" not in done:
        return {
            "action": "what_it_takes",
            "reason": "MOCK-LLM rule: the officer asked what the goal would need",
        }
    if _PLAN.search(req) and _NEW_PLAN.search(req) and "make_plan" not in done:
        return {"action": "make_plan", "reason": "MOCK-LLM rule: the officer asked for a new plan"}
    if (_PLAN.search(req) or _APPROVE.search(req)) and not {"make_plan", "latest_plan"} & done:
        return {"action": "latest_plan", "reason": "MOCK-LLM rule: the officer asked about the current plan"}
    if _PIN.search(req) and "cases_needing_pin" not in done:
        return {"action": "cases_needing_pin", "reason": "MOCK-LLM rule: the officer asked about locations"}
    if _RING.search(req) and "rings" not in done:
        return {"action": "rings", "reason": "MOCK-LLM rule: the officer asked about rings"}
    if "status" not in done:
        return {"action": "status", "reason": "MOCK-LLM rule: always finish with the district numbers"}
    return {
        "action": "finish",
        "reason": "MOCK-LLM rule: request handled",
        "answer": _mock_answer(req, obs, recorded),
    }


def _mock_answer(req: str, obs: list[dict], recorded: set) -> str:
    out = []
    for o in obs:
        r = o["result"]
        if o["tool"] == "record_case":
            if r.get("case"):
                where = "located" if r.get("case_status") == "located" else "needs a pin from you"
                out.append(f"Intake agent recorded case {r['case']} ({where}).")
            else:
                out.append("Intake agent did not open a case: the text did not read as a case report.")
        elif o["tool"] == "make_plan":
            if r.get("plan_status") == "draft":
                out.append("Planner agent made a verified plan; it is waiting for your approval code.")
            else:
                out.append(f"Planner agent result: {r.get('outcome')}.")
        elif o["tool"] == "what_it_takes":
            if r.get("extra_teams") is not None:
                out.append(f"Reaching {r['goal_pct']}% by day {r['deadline_day']} needs {r['extra_teams']} extra teams and "
                           f"{r['extra_kits']} extra kits; the solver proved that fewer than {r['teams_at_least']} extra "
                           "teams cannot do it.")  # fmt: skip
            else:
                out.append("The solver did not find an amount of help that reaches the goal.")
        elif o["tool"] == "latest_plan":
            pl = r.get("plan")
            if not pl:
                out.append("There is no plan yet.")
            elif pl["waiting_for_officer_approval"]:
                out.append(f"Plan {pl['fingerprint']} is waiting for your approval code.")
            else:
                out.append(f"Latest plan {pl['fingerprint']} is {pl['status']}.")
        elif o["tool"] == "cases_needing_pin":
            labels = [c["case"] for c in r["cases_needing_pin"]]
            out.append(
                ("Cases needing a pin: " + ", ".join(labels) + ".") if labels else "No case needs a pin."
            )
        elif o["tool"] == "rings":
            for g in r["rings"][:4]:
                out.append(f"{g['ring']}: {g['state']}, {g['pct_done']}% of estimated households done.")
        elif o["tool"] == "status":
            out.append(f"Coverage {r['coverage_pct']}% of {r['households_est']} estimated households; "
                       f"{r['kits_left']} kits left; cases needing a pin: {r['cases_need_pin']}.")  # fmt: skip
    if _APPROVE.search(req):
        out.append("I cannot approve or dispatch: only you can, with the approval code.")
    return " ".join(out)[:900]
