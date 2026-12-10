"""Reset demo: the officer puts the shared demo back to its first-start state without stopping the
server. DEMO mode only, one reset a minute, recorded in the audit trail, refused mid-scenario."""

from ringfence import scenario
from ringfence.routes import demo

REPORT = "Woman 30 years with rice-water diarrhoea near the Munhava market"


def _fresh_limits(monkeypatch):
    monkeypatch.setitem(demo._last, "t", 0.0)


def test_reset_restores_the_seeded_demo_and_is_audited(client, conn, monkeypatch):
    _fresh_limits(monkeypatch)
    client.post("/api/agents/intake", json={"text": REPORT})
    conn.execute("UPDATE stock SET qty = 3 WHERE item='hygiene_kit'")
    assert conn.execute("SELECT count(*) FROM agent_runs").fetchone()[0] >= 1

    r = client.post("/api/demo/reset")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["ok"] and len(body["staged"]) == 2

    q = lambda sql: conn.execute(sql).fetchone()[0]  # noqa: E731
    assert q("SELECT count(*) FROM agent_runs") == 0
    assert q("SELECT count(*) FROM cases") == 2  # the two staged DEMO cases, as on first start
    assert q("SELECT qty FROM stock WHERE item='hygiene_kit'") == 260
    assert q("SELECT count(*) FROM people WHERE id='p_officer'") == 1
    audit = conn.execute("SELECT detail FROM guardrail_events WHERE rule='demo_reset'").fetchall()
    assert len(audit) == 1 and "p_officer" in audit[0][0]
    assert q("PRAGMA integrity_check") == "ok"
    # the officer stays logged in and the app keeps working on the reset database
    assert client.get("/api/agents/runs").status_code == 200
    assert client.get("/api/ledger/verify").json()["ok"] is True


def test_reset_is_rate_limited(client, monkeypatch):
    _fresh_limits(monkeypatch)
    assert client.post("/api/demo/reset").status_code == 200
    again = client.post("/api/demo/reset")
    assert again.status_code == 429 and again.json()["error"]["code"] == "rate_limited"


def test_reset_is_demo_only_officer_only_and_not_mid_scenario(client, monkeypatch):
    _fresh_limits(monkeypatch)
    monkeypatch.setenv("RINGFENCE_MODE", "live")
    assert client.post("/api/demo/reset").status_code == 403
    monkeypatch.setenv("RINGFENCE_MODE", "demo")
    monkeypatch.setitem(scenario.STATE, "running", True)
    assert client.post("/api/demo/reset").status_code == 409
    monkeypatch.setitem(scenario.STATE, "running", False)
    client.post("/api/logout")
    assert client.post("/api/demo/reset").status_code == 401
