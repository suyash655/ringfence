"""Planner agent: solve -> (if impossible) choose a repair -> re-solve, at most 3 repairs ->
check -> simulate -> save -> ask the officer to approve.

The model never writes or edits a plan. It does exactly two things:
  1. when the solver proves the rules impossible, pick ONE id from the solver's repair options
     (options that need outside confirmation, such as more kits or borrowed teams, are shown to
     the officer but never auto-applied);
  2. explain the verified plan in plain words, using only numbers from the facts (checked).
Every relaxed rule is written into the plan and bound into its approval fingerprint.
"""

from __future__ import annotations

import json
import sqlite3

from ringfence import approvals, inbound, planner, services
from ringfence.agents.runtime import AgentStop, Run, prompt, start_alone, ungrounded_numbers

MAX_REPAIRS = 3
AUTO = {"lower_floor", "extend_deadline"}  # rule-only changes; anything else needs a human
TOOLS = {"snapshot", "solve", "evaluate", "save_plan", "request_approval"}

EXPLAIN_SCHEMA = {
    "type": "object",
    "properties": {
        "headline": {"type": "string", "maxLength": 160},
        "bullets": {"type": "array", "maxItems": 6, "items": {"type": "string", "maxLength": 240}},
    },
    "required": ["headline", "bullets"],
}


def repair_schema(ids: list[str]) -> dict:
    return {
        "type": "object",
        "properties": {
            "choice_id": {"type": "string", "enum": ids},
            "rationale": {"type": "string", "maxLength": 400},
        },
        "required": ["choice_id", "rationale"],
    }


def run_planner(conn: sqlite3.Connection, district_id: str, *, trigger: str = "officer",
                time_limit_s: float = 20.0, request_approval: bool = True, shape: str = "ring") -> dict:  # fmt: skip
    _, pv_r = prompt("repair")
    _, pv_e = prompt("explain")
    other, run = start_alone(conn, district_id, "planner", lambda: Run(
        conn, district_id, "planner", trigger, {"time_limit_s": time_limit_s, "shape": shape}, tools=TOOLS,
        prompt_version=f"{pv_r},{pv_e}"))  # fmt: skip
    if run is None:
        return {
            "run_id": other,
            "status": "blocked",
            "llm_mode": None,
            "error": "another plan is already being made; wait until it is ready",
        }
    try:
        run.step(
            "plan",
            f"Snapshot -> solve -> repair (max {MAX_REPAIRS}) -> check -> simulate -> save -> approval request",
        )
        snap = run.tool("snapshot", {"district": district_id, "shape": shape},
                        lambda: services.snapshot(conn, district_id, shape=shape))  # fmt: skip
        if snap.get("zones"):
            run.step("observe", f"Cluster plan: {len(snap['rings'])} work areas from the open rings "
                     f"({', '.join(z['label'] for z in snap['zones'].values())})")  # fmt: skip
        if not snap["targets"]:
            run.step("decide", "No open targets: nothing to plan")
            return run.finish({"action": "nothing_to_plan"})
        repairs: list[dict] = []
        proof = None  # the solver's first proof, kept so the officer sees WHY a rule was changed
        while True:
            solved = run.tool("solve", {"rules": snap["rules"], "kits": snap["kits"], "time_limit_s": time_limit_s},
                              lambda s=snap: services.solve(s, time_limit_s=time_limit_s))  # fmt: skip
            cp = solved["plans"]["cpsat"]
            if solved["feasible"]:
                run.step("observe", f"Solver {cp['solver_status']}: score {cp['score']}, {cp['households']} households, "
                         f"{cp['kits_used']} kits; checker {'PASS' if solved['checks']['cpsat']['ok'] else 'FAIL'}")  # fmt: skip
                break
            diag = solved["diagnosis"]
            if proof is None:
                proof = {k: diag.get(k) for k in ("proof_status", "conflict_rings", "conflict_rules", "deadline_day",
                                                  "best_floor_pct", "best_floor_max_pct", "per_ring_best",
                                                  "index_blocked_by", "index_kits_needed", "kits_available")}  # fmt: skip
                proof["rules"] = dict(snap["rules"])
            verdict = (
                "INFEASIBLE under current rules"
                if cp["solver_status"] == "INFEASIBLE"
                else "No plan found in time (NOT proven impossible)"
            )
            run.step("observe", f"{verdict}: kits short {diag['kits_short_by']}, "
                     f"capacity short {diag['capacity_short_by']} households by day {diag['deadline_day']}", diag)  # fmt: skip
            options = [o for o in solved["repair_options"] if o["id"] in AUTO]
            manual = [o for o in solved["repair_options"] if o["id"] not in AUTO]
            if len(repairs) >= MAX_REPAIRS or not options:
                why = "repair limit reached" if options else "no rule-only repair exists"
                if not manual:  # never stop without a next step
                    manual = [{"id": "more_time", "change": {}, "manual": True, "needs": "about two minutes",
                               "text": "Plan again with more time: no plan was finished, and none was proven impossible"
                               if diag.get("proof_status") != "impossible"
                               else "Ask for more teams or kits: today's cannot meet even the lowered target"}]  # fmt: skip
                    solved["repair_options"] = [*solved["repair_options"], *manual]
                run.step(
                    "decide",
                    f"Stop: {why}. Escalate to the officer with the manual options.",
                    {"manual_options": manual},
                )
                plan = run.tool(
                    "save_plan",
                    {"status": "infeasible"},
                    lambda s=snap, sv=solved: services.save_plan(conn, s, sv, None, run.id),
                )
                return run.finish({"action": "escalated", "reason": why, "plan_id": plan["id"],
                                   "manual_options": manual, "repairs": repairs}, status="stopped")  # fmt: skip
            system, _ = prompt("repair")
            payload = {"diagnosis": diag, "options": options, "current_rules": snap["rules"]}
            choice = run.llm_json("repair", system, json.dumps(payload), repair_schema([o["id"] for o in options]), payload,
                                  check=lambda out, payload=payload: ([f"rationale uses numbers not in the input: {b}"]
                                                     if (b := ungrounded_numbers(out.get("rationale", ""), payload)) else []))  # fmt: skip
            opt = next(
                o for o in options if o["id"] == choice["choice_id"]
            )  # enum-validated; this cannot miss
            repairs.append({"id": opt["id"], "change": opt["change"], "text": opt["text"], "needs": opt["needs"],
                            "rationale": choice["rationale"], "proposed_by": "agent"})  # fmt: skip
            run.step("decide", f"Repair {len(repairs)}: {opt['text']}", repairs[-1])
            snap = planner.apply_option(snap, opt)
            # a lower target: start from the plan the proof step already found for it
            snap["start"] = solved.get("start") if opt["id"] == "lower_floor" else None

        evaluation = run.tool("evaluate", {"runs": "sim"}, lambda: services.evaluate(snap, solved))
        if evaluation["veto"]["vetoed"]:
            run.step(
                "observe",
                "Simulator WARNING (not a veto): plan scored worse than the SOP split; the officer still decides",
                evaluation["veto"],
            )
        cp["repairs"] = repairs
        if proof and repairs:
            cp["proof"] = proof
        plan = run.tool(
            "save_plan",
            {"status": "draft"},
            lambda: services.save_plan(conn, snap, solved, evaluation, run.id),
        )
        facts = _facts(plan, snap, repairs)
        expl = _explain(run, facts)
        conn.execute("UPDATE plans SET checks_json=json_set(checks_json, '$.explanation', json(?)) WHERE id=?",
                     (json.dumps(expl), plan["id"]))  # fmt: skip
        if plan["status"] == "draft" and request_approval:

            def _req():
                out = approvals.request_approval(conn, plan["id"])
                inbound.deliver_approval_card(conn, district_id, plan["id"], out["digest"], out["code"])
                return {"plan_id": plan["id"], "digest": out["digest"]}

            run.tool("request_approval", {"plan_id": plan["id"]}, _req)
            run.step(
                "decide",
                "Waiting for the officer: nothing is dispatched without an approval that matches the fingerprint",
            )
        return run.finish({"action": "plan_ready" if plan["status"] == "draft" else f"plan_{plan['status']}",
                           "plan_id": plan["id"], "plan_status": plan["status"], "digest": plan["digest"],
                           "repairs": repairs, "explanation": expl})  # fmt: skip
    except AgentStop as e:
        return run.fail(e)
    except Exception as e:
        run.fail(e)
        raise


def _facts(plan: dict, snap: dict, repairs: list[dict]) -> dict:
    p = plan["plan"]
    sim = plan["checks"].get("simulation", {}).get("results", {})
    return {
        "team_days": len(p["assignments"]),
        "days": len({a["day"] for a in p["assignments"]}),
        "households": p.get("households", 0),
        "rings": len(snap["rings"]),
        "kits_used": p["kits_used"],
        "kits_available": snap["kits"],
        "checker_ok": bool((plan["checks"].get("checker") or {}).get("ok")),
        "sim_plan": sim.get("cpsat", {}).get("expected_cases_mean"),
        "sim_sop": sim.get("sop_split", {}).get("expected_cases_mean"),
        "repairs": [r["text"] for r in repairs],
    }


def _explain(run: Run, facts: dict) -> dict:
    """Model explanation, number-checked; if the model keeps inventing numbers, use a template."""
    system, _ = prompt("explain")

    def check(out):
        bad = ungrounded_numbers(out.get("headline", "") + " " + " ".join(out.get("bullets", [])), facts)
        return [f"numbers not in FACTS: {bad}"] if bad else []

    try:
        return {**run.llm_json("explain", system, "FACTS: " + json.dumps(facts), EXPLAIN_SCHEMA, {"facts": facts}, check=check),
                "source": ("MOCK-LLM template" if run.llm_mode == "mock" else "model") + " (number-checked)"}  # fmt: skip
    except AgentStop as e:
        if e.status != "failed":
            raise
        run.step("decide", "Explanation failed the number check; using the fixed template instead")
        from ringfence.agents.llm import MOCKS

        return {**MOCKS["explain"]({"facts": facts}), "source": "template (model output rejected)"}
