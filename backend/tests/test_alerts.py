"""Response warnings: death reported, ring overload, kits short, and an editable/broken limits file."""

import json

from conftest import CENTER

from ringfence import alerts
from ringfence.db import set_setting


def _ids(client):
    return [w["id"] for w in client.get("/api/warnings").json()["items"]]


def test_no_warnings_on_a_quiet_day(client):
    w = client.get("/api/warnings").json()
    assert w["items"] == [] and "DEMO DEFAULTS" in w["note"] and w["limits_problem"] is None


def test_death_reported_through_intake_raises_urgent_warning(client, conn):
    r = client.post("/api/agents/intake", json={"text": "Child died after watery diarrhoea near the market"})
    assert r.status_code == 201, r.text
    assert conn.execute("SELECT count(*) FROM cases WHERE death_reported=1").fetchone()[0] == 1
    w = client.get("/api/warnings").json()["items"]
    assert w[0]["id"] == "death_reported" and w[0]["level"] == "urgent" and "verify" in w[0]["action"]
    assert "Deaths reported" in client.get("/api/reports/sitrep").text


def test_overload_limit_comes_from_the_editable_file(client, conn, tmp_path, monkeypatch):
    f = tmp_path / "limits.json"
    f.write_text(
        json.dumps(
            {"ring_overload": {"max_new_cases": 2, "window_days": 2}, "kits_short": {"enabled": False}}
        )
    )
    monkeypatch.setenv("RINGFENCE_LIMITS_PATH", str(f))
    for i in range(3):
        client.post(
            "/api/cases",
            json={"description": "watery diarrhoea", "lat": CENTER[0] + i * 0.002, "lon": CENTER[1]},
        )
    assert _ids(client) == ["ring_overload"]
    detail = client.get("/api/warnings").json()["items"][0]["detail"]
    assert "3 new cases in the last 2 day(s) (limit 2)" in detail
    set_setting(conn, "clock_day", "5")  # the cases age out of the window
    conn.commit()
    assert _ids(client) == []


def test_kits_short_when_stock_below_homes_left(client, conn):
    client.post("/api/cases", json={"description": "watery diarrhoea", "lat": CENTER[0], "lon": CENTER[1]})
    cid = conn.execute("SELECT id FROM cases").fetchone()[0]
    client.post(f"/api/cases/{cid}/ring")
    conn.execute("UPDATE stock SET qty=3 WHERE item='hygiene_kit'")
    conn.commit()
    w = {x["id"]: x for x in client.get("/api/warnings").json()["items"]}
    assert "kits_short" in w and "3 in store" in w["kits_short"]["detail"]


def test_broken_limits_file_falls_back_and_says_so(tmp_path, monkeypatch):
    f = tmp_path / "limits.json"
    f.write_text("{ not json")
    monkeypatch.setenv("RINGFENCE_LIMITS_PATH", str(f))
    lim, problem = alerts.load_limits()
    assert lim == alerts.DEFAULTS and "could not be read" in problem
    f.write_text(json.dumps({"ring_overload": {"max_new_cases": "ten", "window_days": 0}}))
    lim, problem = alerts.load_limits()
    assert (
        problem is None
        and lim["ring_overload"]["max_new_cases"] == 10
        and lim["ring_overload"]["window_days"] == 3
    )


def test_shipped_limits_file_is_valid():
    raw = json.loads(alerts.limits_path().read_text(encoding="utf-8"))
    assert "verify" in raw["_about"] and set(alerts.DEFAULTS) <= set(raw)
