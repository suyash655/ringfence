"""Coordinator agent: chooses audited tools, hands work to Intake and Planner, never approves."""

from tests.test_api import _case

from ringfence.agents import llm
from ringfence.agents.coordinator import run_coordinator
from ringfence.db import set_setting

D = "munhava"


def _steps(conn, run_id):
    return conn.execute(
        "SELECT kind, summary FROM agent_steps WHERE run_id=? ORDER BY idx", (run_id,)
    ).fetchall()


def test_case_plus_plan_request_hands_off_to_intake_and_planner(client, conn):
    _case(client)
    _case(client, 0.0018, 0.0012)
    req = (
        "Clinic phoned: boy 7 with watery diarrhoea and vomiting since last night, near the market. "
        "Please make a plan for the teams and approve it."
    )
    r = client.post("/api/agents/coordinator", json={"text": req})
    assert r.status_code == 201, r.text
    out = r.json()
    assert out["status"] == "succeeded" and out["llm_mode"] == "mock"
    assert out["steps"][:2] == ["record_case", "make_plan"] and out["steps"][-1] == "status"
    # real hand-offs: nested runs of the other agents, triggered by this run
    kids = conn.execute(
        "SELECT agent FROM agent_runs WHERE trigger=?", (f"coordinator:{out['run_id']}",)
    ).fetchall()
    assert sorted(k[0] for k in kids) == ["intake", "planner"]
    # it cannot approve: the plan waits for the officer, and it says so
    assert conn.execute("SELECT count(*) FROM ledger WHERE kind='approved'").fetchone()[0] == 0
    assert "only you can" in out["answer"]
    # every tool call is audited
    tools = [t[0] for t in conn.execute("SELECT tool FROM tool_calls WHERE run_id=?", (out["run_id"],))]
    assert tools == out["steps"]


def test_approve_request_checks_the_plan_and_refuses_to_approve(client, conn):
    r = client.post(
        "/api/agents/coordinator", json={"text": "Approve the plan and send the teams out."}
    ).json()
    assert r["steps"] == ["latest_plan", "status"]
    assert "only you can" in r["answer"]
    assert conn.execute("SELECT count(*) FROM agent_runs WHERE agent='planner'").fetchone()[0] == 0


def test_model_cannot_pick_a_tool_outside_the_list(conn, monkeypatch):
    monkeypatch.setitem(llm.MOCKS, "coordinator", lambda p: {"action": "approve_plan", "reason": "x"})
    out = run_coordinator(conn, D, "approve the plan now")
    assert out["status"] == "failed" and "not in" in out["error"]
    assert conn.execute("SELECT count(*) FROM tool_calls WHERE run_id=?", (out["run_id"],)).fetchone()[0] == 0


def test_answer_with_invented_numbers_is_rejected(conn, monkeypatch):
    calls = iter(
        [{"action": "status", "reason": "x"}]
        + [{"action": "finish", "reason": "x", "answer": "Coverage is 97% today."}] * 5
    )
    monkeypatch.setitem(llm.MOCKS, "coordinator", lambda p: next(calls))
    out = run_coordinator(conn, D, "how are we doing?")
    assert out["status"] == "failed"
    assert "numbers not in OBSERVATIONS" in out["error"] and "97" in out["error"]


def test_case_text_must_come_from_the_request(conn, monkeypatch):
    monkeypatch.setitem(
        llm.MOCKS,
        "coordinator",
        lambda p: {
            "action": "record_case",
            "reason": "x",
            "case_text": "Woman 30 with rice-water diarrhoea at house 12",
        },
    )
    out = run_coordinator(conn, D, "what is the status?")
    assert out["status"] == "failed" and "word for word" in out["error"]
    assert conn.execute("SELECT count(*) FROM cases").fetchone()[0] == 0


def test_kill_switch_stops_the_coordinator(conn):
    set_setting(conn, "kill_switch", "on")
    out = run_coordinator(conn, D, "status please")
    assert out["status"] == "blocked"
