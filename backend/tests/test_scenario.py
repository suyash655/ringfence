"""The scripted DEMO week runs end to end through the real paths and lights up every new feature."""

from ringfence import scenario


def test_scenario_runs_a_week_through_the_real_paths(client, conn, monkeypatch):
    monkeypatch.setenv("RINGFENCE_SCENARIO_PAUSE", "0")
    monkeypatch.setattr(scenario, "PLAN_TIME_S", 5.0)
    user = {"id": "p_officer", "name": "officer", "role": "officer", "district_id": "munhava"}
    scenario.STATE.update(running=True, stop=False, day=0, log=[], error=None)
    scenario.run(user)  # synchronously: the route starts the same function in a thread
    s = client.get("/api/scenario").json()
    assert s["error"] is None and not s["running"] and "finished" in s["step"], s["log"][-5:]
    q = lambda sql: conn.execute(sql).fetchone()[0]  # noqa: E731
    assert q("SELECT count(*) FROM cases") >= 13
    assert q("SELECT count(*) FROM cases WHERE duplicate_of IS NOT NULL AND status='closed'") == 1
    assert q("SELECT count(*) FROM cases WHERE death_reported=1") == 1
    plan_log = [line for line in s["log"] if "planner" in str(line) or "SICK" in str(line)]
    assert q("SELECT count(*) FROM cases WHERE description LIKE 'SICK reported%'") >= 1, plan_log
    assert q("SELECT count(*) FROM ledger WHERE kind='approved' AND channel='judge'") >= 5
    assert q("SELECT CAST(value AS INTEGER) FROM ops_settings WHERE key='clock_day'") == 6
    curve = client.get("/api/metrics/curve").json()
    assert sum(d["new_cases"] for d in curve["days"]) >= 13 and curve["days"][-1]["coverage_pct"] > 0
    warn = {w["id"] for w in client.get("/api/warnings").json()["items"]}
    assert {"death_reported", "ring_overload"} <= warn
    msgs = " ".join(r[0] for r in conn.execute("SELECT body FROM messages WHERE direction='out'"))
    assert (
        "severe dehydration" in msgs
    )  # the SICK reply named a treatment point and the danger signs (English default)
    assert "Deaths reported" in client.get("/api/reports/sitrep").text


def test_scenario_is_demo_only_and_single(client, monkeypatch):
    monkeypatch.setenv("RINGFENCE_MODE", "live")
    assert client.post("/api/scenario/run").status_code == 403
    monkeypatch.setenv("RINGFENCE_MODE", "demo")
    scenario.STATE["running"] = True
    try:
        assert client.post("/api/scenario/run").status_code == 409
    finally:
        scenario.STATE["running"] = False


def test_beira_replay_runs_real_counts_through_the_real_paths(client, conn, monkeypatch):
    monkeypatch.setenv("RINGFENCE_SCENARIO_PAUSE", "0")
    # Days 7-8 of the replay are tight (29 rings, kits only just enough): with 5 s, CP-SAT sometimes found
    # no plan in time on a busy machine and the day escalated. CP-SAT stops once it proves a plan, so easy
    # days are no slower; the hard days get the headroom the real console has (20 s).
    monkeypatch.setattr(scenario, "PLAN_TIME_S", 10.0)
    inc = scenario.load_incident("beira-2019")
    user = {"id": "p_officer", "name": "officer", "role": "officer", "district_id": "munhava"}
    scenario.STATE.update(running=True, stop=False, day=0, log=[], error=None, script="replay", incident=inc)
    try:
        scenario.run(user, inc)
        s = client.get("/api/scenario").json()
    finally:
        scenario.STATE.update(script="demo", incident=None, day_info=None)
    assert s["error"] is None and "replay finished" in s["step"], s["log"][-5:]
    q = lambda sql: conn.execute(sql).fetchone()[0]  # noqa: E731
    replayed = sum(d["replayed"] for d in inc["replay"]["days"])
    assert q("SELECT count(*) FROM events WHERE status='blocked'") == 0  # three clinics: no rate limit hit
    assert q("SELECT count(*) FROM cases") == replayed
    assert q("SELECT count(*) FROM rings") == replayed
    runs = [
        f"{r[0]}/{r[1]}: {r[2]} {(r[3] or '')[:160]} {(r[4] or '')[:120]}"
        for r in conn.execute(
            "SELECT agent, trigger, status, error, json_extract(output_json, '$.action') FROM agent_runs"
            " WHERE agent IN ('planner','followup') ORDER BY started_at"
        )
    ]  # shown only when the next assert fails: which day stopped being approved, and why
    assert q("SELECT count(*) FROM ledger WHERE kind='approved'") >= len(inc["replay"]["days"]), "\n".join(
        runs + s["log"][-25:]
    )
    assert any(
        "(REAL, WHO/MapAction map, 2 Apr 2019)" in line for line in s["log"]
    )  # the real count and its source are shown


def test_incident_file_rules(tmp_path, monkeypatch, client):
    import json

    good = scenario.load_incident("beira-2019")
    assert all(t["source"] in good["sources"] for t in good["timeline"])
    assert client.get("/api/scenario/incidents/beira-2019").json()["id"] == "beira-2019"
    assert client.get("/api/scenario/incidents/nope").status_code == 404
    monkeypatch.setattr(scenario, "INCIDENT_DIR", tmp_path)
    bad = json.loads(json.dumps(good))
    bad["replay"]["days"][0]["replayed"] = 99  # more than were really reported
    (tmp_path / "bad.json").write_text(json.dumps(bad), encoding="utf-8")
    assert client.get("/api/scenario/incidents/bad").status_code == 422
    bad["replay"]["days"][0].update(replayed=1, source="made-up")  # a real count must name a listed source
    (tmp_path / "bad.json").write_text(json.dumps(bad), encoding="utf-8")
    assert client.get("/api/scenario/incidents/bad").status_code == 422
    assert client.get("/api/scenario").json()["incidents"] == []  # broken files are never offered


def test_harare_replay_moves_to_its_own_map(client, conn, monkeypatch):
    """The second outbreak runs on Glen View's saved buildings, and Beira's replay goes back to Munhava."""
    monkeypatch.setenv("RINGFENCE_SCENARIO_PAUSE", "0")
    monkeypatch.setattr(scenario, "PLAN_TIME_S", 5.0)
    assert client.get("/api/scenario/incidents/harare-2018").json()["map_id"] is None  # not set up yet
    inc = scenario.load_incident("harare-2018")
    did = scenario.use_map(conn, inc, "p_officer")
    assert did != "munhava" and scenario.use_map(conn, inc, "p_officer") == did  # set up once, then reused
    assert client.get("/api/district").json()["id"] == did
    user = {"id": "p_officer", "name": "officer", "role": "officer", "district_id": did}
    short = {**inc, "replay": {**inc["replay"], "days": inc["replay"]["days"][:2]}}
    scenario.STATE.update(
        running=True, stop=False, day=0, log=[], error=None, script="replay", incident=short
    )
    try:
        scenario.run(user, short)
        s = client.get("/api/scenario").json()
    finally:
        scenario.STATE.update(script="demo", incident=None, day_info=None)
    assert s["error"] is None and "replay finished" in s["step"], s["log"][-5:]
    q = lambda sql: conn.execute(sql, (did,)).fetchone()[0]  # noqa: E731
    replayed = sum(d["replayed"] for d in short["replay"]["days"])
    assert q("SELECT count(*) FROM cases WHERE district_id=?") == replayed
    assert q("SELECT count(*) FROM rings WHERE district_id=?") == replayed
    assert q("SELECT count(*) FROM ledger WHERE kind='approved' AND district_id=?") >= 1
    assert any("(REAL, WHO, 20 Sep 2018)" in line for line in s["log"])
    assert client.get("/api/scenario/incidents/harare-2018").json()["map_id"] == did
    assert scenario.use_map(conn, scenario.load_incident("beira-2019"), "p_officer") == "munhava"
    assert client.get("/api/district").json()["id"] == "munhava"


def test_incident_map_file_cannot_leave_the_cache_folder(tmp_path, monkeypatch):
    import json

    import pytest

    bad = {**scenario.load_incident("harare-2018"), "id": "bad"}
    bad["map"] = {**bad["map"], "buildings": "../../.env"}
    (tmp_path / "bad.json").write_text(json.dumps(bad), encoding="utf-8")
    monkeypatch.setattr(scenario, "INCIDENT_DIR", tmp_path)
    with pytest.raises(ValueError, match="plain file name"):
        scenario.load_incident("bad")
