"""The console can expand any agent run into its recorded steps, and every run carries a plain badge:
live model, mock (no key), or fell back to mock after a live call failed."""

from ringfence.agents import intake, llm
from ringfence.clients import gemini
from ringfence.clients.http import ExternalAPIError
from ringfence.routes.agents import run_badge

REPORT = "Child 3 years with watery diarrhoea and vomiting, lives in Munhava near the market"


def test_trace_lists_steps_in_order_with_tools_and_mock_badge(client):
    r = client.post("/api/agents/intake", json={"text": REPORT})
    assert r.status_code == 201, r.text
    run_id = r.json()["run_id"]
    t = client.get(f"/api/agents/runs/{run_id}/trace")
    assert t.status_code == 200
    body = t.json()
    assert body["llm_mode"] == "mock" and body["fell_back"] is False
    assert body["badge"]["text"] == "MOCK (no model key)"
    idx = [s["idx"] for s in body["steps_detail"]]
    assert idx == sorted(idx) and len(idx) == body["steps"]
    tools = [s for s in body["steps_detail"] if s["kind"] == "tool"]
    assert tools and all(s["tool"] and s["tool"]["tool"] and "ms" in s["tool"] for s in tools)
    assert body["steps_detail"][-1]["kind"] == "final"
    listed = client.get("/api/agents/runs?limit=5").json()["items"]
    assert listed[0]["id"] == run_id and listed[0]["badge"]["kind"] == "mock"


def test_trace_shows_fell_back_when_the_live_model_failed(client, conn, monkeypatch):
    monkeypatch.setattr(llm, "mode", lambda: "live")

    def limited(*_a, **_k):
        raise ExternalAPIError("gemini", "HTTP 429", retryable=True)

    monkeypatch.setattr(gemini, "generate_json", limited)
    out = intake.run_intake(conn, "munhava", REPORT)
    body = client.get(f"/api/agents/runs/{out['run_id']}/trace").json()
    assert body["fell_back"] is True and body["badge"]["text"] == "FELL BACK TO MOCK"
    assert any(g["rule"] == "model_fallback" for g in body["guardrails"])
    assert any(s["kind"] == "guardrail" for s in body["steps_detail"])
    listed = {i["id"]: i for i in client.get("/api/agents/runs").json()["items"]}
    assert listed[out["run_id"]]["badge"]["kind"] == "fallback"


def test_live_badge_names_the_model():
    b = run_badge("live", "gemini-2.5-flash", False)
    assert b["kind"] == "live" and b["text"] == "LIVE MODEL: gemini-2.5-flash"
    assert run_badge("mock", llm.MOCK_MODEL, False)["text"] == "MOCK (no model key)"
    assert run_badge("live", "gemini-2.5-flash", True)["kind"] == "fallback"


def test_trace_is_scoped_and_needs_login(client, conn):
    assert client.get("/api/agents/runs/run_nope/trace").status_code == 404
    conn.execute(
        "INSERT INTO districts(id, name, country, sop_json, bbox_json) VALUES ('other','Other','MZ','{}','[0,0,1,1]')"
    )
    conn.execute(
        "INSERT INTO agent_runs(id, district_id, agent, trigger, status, llm_mode, model, input_json)"
        " VALUES ('run_other','other','intake','web','succeeded','mock','m','{}')"
    )
    assert client.get("/api/agents/runs/run_other/trace").status_code == 404
    client.post("/api/logout")
    assert client.get("/api/agents/runs").status_code == 401
