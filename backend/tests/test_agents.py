"""Agent runtime and agents. LLM = MOCK-LLM (rule-based) unless a test swaps in a fake model."""

import json

import pytest
from test_core import _ringed

from ringfence import agents, approvals, inbound
from ringfence.agents import intake, llm, runtime
from ringfence.agents.runtime import AgentStop, Limits, Run, ToolNotAllowed, ungrounded_numbers
from ringfence.db import get_setting, one, rows, set_setting


@pytest.fixture(autouse=True)
def mock_llm(monkeypatch):
    monkeypatch.setenv("RINGFENCE_LLM", "mock")
    monkeypatch.setenv("RINGFENCE_MODE", "demo")


def steps(conn, run_id):
    return rows(conn, "SELECT idx, kind, summary FROM agent_steps WHERE run_id=? ORDER BY idx", (run_id,))


# ---- runtime -----------------------------------------------------------------------------------


def test_tool_allowlist_blocks_and_records(conn):
    run = Run(conn, "munhava", "intake", "test", {}, tools={"geocode"})
    with pytest.raises(ToolNotAllowed):
        run.tool("dispatch", {}, lambda: "should never run")
    g = one(conn, "SELECT * FROM guardrail_events WHERE run_id=?", (run.id,))
    assert g["rule"] == "tool_allowlist" and g["action"] == "blocked"
    assert conn.execute("SELECT count(*) FROM tool_calls WHERE run_id=?", (run.id,)).fetchone()[0] == 0


def test_tool_calls_are_audited_with_errors(conn):
    run = Run(conn, "munhava", "t", "test", {}, tools={"ok", "boom"})
    assert run.tool("ok", {"a": 1}, lambda: {"x": 2}) == {"x": 2}
    with pytest.raises(ZeroDivisionError):
        run.tool("boom", {}, lambda: 1 / 0)
    tc = rows(conn, "SELECT tool, ok, error FROM tool_calls WHERE run_id=? ORDER BY id", (run.id,))
    assert [(t["tool"], t["ok"]) for t in tc] == [("ok", 1), ("boom", 0)]
    assert "ZeroDivisionError" in tc[1]["error"]


def test_step_limit_and_model_call_limit(conn):
    run = Run(conn, "munhava", "t", "test", {}, tools=set(), limits=Limits(max_steps=3))
    run.step("plan", "1")
    run.step("plan", "2")
    run.step("plan", "3")
    with pytest.raises(AgentStop, match="step limit"):
        run.step("plan", "4")
    run2 = Run(conn, "munhava", "t", "test", {}, tools=set(), limits=Limits(max_llm_calls=1))
    schema = {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]}
    facts = {
        "facts": {
            "day_index": 1,
            "coverage_pct": 0,
            "households_est": 0,
            "rings": 0,
            "reminders_sent": 0,
            "rings_reopened": 0,
            "kits_left": 0,
        }
    }
    run2.llm_json("summary", "s", "u", schema, facts)
    with pytest.raises(AgentStop, match="model-call limit"):
        run2.llm_json("summary", "s", "u", schema, facts)


def test_schema_retry_then_success_then_give_up(conn, monkeypatch):
    answers = iter([{"wrong": 1}, {"text": "fine"}, {"no": 1}, {"no": 2}, {"no": 3}])
    monkeypatch.setattr(
        llm, "complete_json", lambda *a, **k: (next(answers), {"tokens_in": 10, "tokens_out": 5})
    )
    schema = {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]}
    run = Run(conn, "munhava", "t", "test", {}, tools=set())
    assert run.llm_json("x", "s", "u", schema, {}) == {"text": "fine"}
    assert any("REJECTED" in s["summary"] for s in steps(conn, run.id))
    with pytest.raises(AgentStop, match="failed validation 3 times"):
        run.llm_json("x", "s", "u", schema, {})
    assert one(conn, "SELECT tokens_in FROM agent_runs WHERE id=?", (run.id,))["tokens_in"] == 50


def test_kill_switch_pauses_agents(conn):
    set_setting(conn, "kill_switch", "on")
    res = agents.run_planner(conn, "munhava", time_limit_s=1)
    assert res["status"] == "blocked" and "kill switch" in res["error"]


def test_grounding_check():
    facts = {"households": 120, "pct": 12.5, "sim": 7.6}
    assert ungrounded_numbers("120 households, 12.5% done, 7.6 cases", facts) == []
    assert ungrounded_numbers("about 130 households, 99% safe", facts) == ["130", "99"]


def test_prompts_are_versioned_files():
    text, version = runtime.prompt("intake")
    assert version.startswith("intake.v2@") and "untrusted_message" in text


# ---- intake ------------------------------------------------------------------------------------


def test_intake_vague_location_needs_pin_and_asks_sender(conn):
    clinic = one(conn, "SELECT * FROM people WHERE role='clinic'")
    res = agents.run_intake(
        conn,
        "munhava",
        "Child 3 years old with watery diarrhoea and vomiting, lives in Munhava",
        sender=clinic,
    )
    assert res["status"] == "succeeded" and res["action"] == "case_created"
    case = one(conn, "SELECT * FROM cases WHERE id=?", (res["case_id"],))
    assert case["status"] == "needs_pin" and case["lat"] is None and case["age_band"] == "under5"
    out = one(conn, "SELECT body FROM messages WHERE direction='out' ORDER BY rowid DESC LIMIT 1")
    assert "exact home" in out["body"]  # English by default; Portuguese only after the officer switches
    assert one(conn, "SELECT llm_mode, model FROM agent_runs WHERE id=?", (res["run_id"],))[
        "model"
    ].startswith("MOCK-LLM")


def test_intake_landmark_without_recording_falls_back_to_pin(conn):
    res = agents.run_intake(
        conn, "munhava", "Woman with rice-water diarrhoea near the mercado central, Munhava"
    )
    assert res["geocode"]["found"] is False and res["status"] == "succeeded"
    assert one(conn, "SELECT status FROM cases WHERE id=?", (res["case_id"],))["status"] == "needs_pin"


def test_intake_precise_geocode_creates_located_case(conn, monkeypatch):
    monkeypatch.setattr(
        intake,
        "geocode",
        lambda q, bbox, *ctx: {
            "found": True,
            "precise": True,
            "lat": -19.809,
            "lon": 34.855,
            "box_m": 30,
            "name": "x",
            "mode": "test",
        },
    )
    res = agents.run_intake(conn, "munhava", "Man 30 years, watery diarrhoea, at casa nº 12 Rua da Munhava")
    case = one(conn, "SELECT * FROM cases WHERE id=?", (res["case_id"],))
    assert case["status"] == "located" and case["lat"] == -19.809


def test_intake_not_a_case(conn):
    res = agents.run_intake(conn, "munhava", "When is the next vaccination day at the school?")
    assert res["action"] == "not_a_case"
    assert conn.execute("SELECT count(*) FROM cases").fetchone()[0] == 0


def test_intake_rejects_invented_location(conn, monkeypatch):
    fake = {"is_case_report": True, "symptoms": ["watery_diarrhoea"], "age_band": "unknown", "location_text": "Rua Invented 99",
            "location_specificity": "building", "summary": "s", "confidence": 0.9}  # fmt: skip
    monkeypatch.setattr(llm, "complete_json", lambda *a, **k: (dict(fake), {"tokens_in": 1, "tokens_out": 1}))
    res = agents.run_intake(conn, "munhava", "watery diarrhoea in my neighbour")
    assert res["status"] == "failed" and "does not appear in the message" in res["error"]
    assert conn.execute("SELECT count(*) FROM cases").fetchone()[0] == 0


# ---- planner + repair + approval binding --------------------------------------------------------


def test_planner_repairs_infeasible_rules_and_binds_them_into_approval(conn):
    _ringed(conn)
    conn.execute("UPDATE stock SET qty=60 WHERE item='hygiene_kit'")  # too few kits for the 30% rule
    res = agents.run_planner(conn, "munhava", time_limit_s=3)
    assert res["status"] == "succeeded", res
    assert res["repairs"], "the 30% day-2 rule should be infeasible on the test grid"
    assert all(r["id"] in ("lower_floor", "extend_deadline") for r in res["repairs"])
    plan = one(conn, "SELECT * FROM plans WHERE id=?", (res["plan_id"],))
    pj = json.loads(plan["plan_json"])
    assert pj["repairs"][0]["proposed_by"] == "agent" and pj["rules"]["floor_pct_by_day2"] < 0.3
    # the solver's proof is kept with the plan, so the officer sees why the rule changed
    assert pj["proof"]["proof_status"] == "impossible" and pj["proof"]["rules"]["floor_pct_by_day2"] == 0.3
    assert pj["proof"]["best_floor_pct"] is not None and pj["proof"]["conflict_rings"]
    assert json.loads(plan["checks_json"])["checker"]["ok"] is True
    card = one(conn, "SELECT body FROM messages WHERE direction='out' AND plan_id=?", (plan["id"],))["body"]
    assert "RELAXED by agent proposal" in card  # English by default
    # tampering with the approved rules breaks the fingerprint
    pj2 = {**pj, "rules": {**pj["rules"], "floor_pct_by_day2": 0.0}}
    assert approvals.digest_of(conn, pj2) != plan["digest"]
    kinds = [s["kind"] for s in steps(conn, res["run_id"])]
    assert kinds[0] == "plan" and kinds[-1] == "final" and "decide" in kinds


def test_planner_nothing_to_plan(conn):
    assert agents.run_planner(conn, "munhava", time_limit_s=1)["action"] == "nothing_to_plan"


def test_next_day_reminds_replans_and_summarises(conn):
    _ringed(conn, offsets=((0, 0),))
    res = agents.run_planner(conn, "munhava", time_limit_s=3)
    plan = one(conn, "SELECT * FROM plans WHERE id=?", (res["plan_id"],))
    approvals.approve(
        conn, plan["id"], actor_id="p_officer", channel="web", code=approvals.approval_code(plan["digest"])
    )
    approvals.dispatch(conn, plan["id"], inbound.send_to_team)
    nd = agents.run_next_day(conn, "munhava", time_limit_s=3)
    assert nd["status"] == "succeeded", nd
    assert get_setting(conn, "clock_day") == "1" and nd["reminders_sent"] >= 1
    assert nd["replan"]["action"] in ("plan_ready", "escalated")
    assert ungrounded_numbers(nd["summary"], nd) == [] or "Day 1" in nd["summary"]


# ---- inbound routing through the API -------------------------------------------------------------


def test_inbound_routes_clinic_to_intake_and_officer_commands(client):
    r = client.post(
        "/api/inbound/judge",
        json={
            "sender_id": "p_clinic",
            "text": "Boy 7 anos com diarreia aguda, mora perto da escola primaria",
        },
    )
    body = r.json()
    assert r.status_code == 202 and body["kind"] == "case_report" and body["run_id"]
    run = client.get(f"/api/runs/{body['run_id']}").json()
    assert run["agent"] == "intake" and run["tool_calls"]
    r = client.post("/api/inbound/judge", json={"sender_id": "p_officer", "text": "status"})
    assert r.json()["status"] == "status_sent"
    st = client.get("/api/agents/status").json()
    assert st["llm_mode"] == "mock" and st["mock_label"].startswith("MOCK-LLM")


def test_later_deadline_is_never_offered_for_a_kit_shortage(conn):
    """Regression: found by the agent test. More days cannot create kits."""
    from ringfence import planner, services

    _ringed(conn)
    conn.execute("UPDATE stock SET qty=60 WHERE item='hygiene_kit'")
    snap = services.snapshot(conn, "munhava")
    diag = planner.diagnose(snap)
    assert diag["kits_short_by"] > 0
    assert "extend_deadline" not in [o["id"] for o in planner.repair_options(snap, diag)]


def test_one_run_at_a_time_and_restart_recovery(conn):
    """Regression: a dev-server reload killed a Next-day run mid-way; the browser retried it."""
    from ringfence.agents.runtime import recover_interrupted

    stuck = Run(conn, "munhava", "followup", "test", {}, tools=set())
    res = agents.run_next_day(conn, "munhava", time_limit_s=1)
    assert res["status"] == "blocked" and res["run_id"] == stuck.id
    assert get_setting(conn, "clock_day") == "0"  # the clock did not move
    assert recover_interrupted(conn) == 1
    assert one(conn, "SELECT status, error FROM agent_runs WHERE id=?", (stuck.id,))["error"].startswith(
        "interrupted"
    )
