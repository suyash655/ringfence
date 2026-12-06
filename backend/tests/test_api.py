"""API tests: every endpoint group, including bad input, auth and the approval guardrail."""

import json

from conftest import CENTER
from fastapi.testclient import TestClient

from ringfence import approvals
from ringfence.app import app


def _case(client, dlat=0.0, dlon=0.0):
    r = client.post(
        "/api/cases",
        json={"description": "suspected cholera", "lat": CENTER[0] + dlat, "lon": CENTER[1] + dlon},
    )
    assert r.status_code == 201, r.text
    cid = r.json()["id"]
    r = client.post(f"/api/cases/{cid}/ring")
    assert r.status_code == 201, r.text
    return cid, r.json()


def _approved_plan(client, conn):
    _case(client)
    _case(client, 0.0018, 0.0012)
    r = client.post("/api/plans", json={"time_limit_s": 3, "floor_pct_by_day2": 0})
    assert r.status_code == 201, r.text
    plan = r.json()
    assert plan["status"] == "draft", plan
    r = client.post(f"/api/plans/{plan['id']}/request-approval")
    assert r.status_code == 200
    code = approvals.approval_code(plan["digest"])
    r = client.post("/api/inbound/judge", json={"sender_id": "p_officer", "text": f"APPROVE {code}"})
    assert r.json()["status"] == "approved", r.json()
    return plan


def test_auth_required_and_error_format(dbpath):
    c = TestClient(app)
    r = c.get("/api/cases")
    assert r.status_code == 401
    body = r.json()["error"]
    assert body["code"] == "unauthenticated" and body["request_id"] == r.headers["X-Request-ID"]
    assert c.post("/api/login", json={"password": "wrong"}).status_code == 401


def test_validation_and_pagination_errors(client):
    r = client.post("/api/cases", json={"description": "x"})
    assert r.status_code == 422 and r.json()["error"]["code"] == "invalid_input"
    assert client.post("/api/cases", json={"description": "abc", "lat": -19.8}).status_code == 422
    assert client.get("/api/cases?limit=0").status_code == 422
    assert client.get("/api/buildings?bbox=1,2,3").status_code == 422
    assert client.get("/api/cases/nope").status_code == 404


def test_case_pin_ring_flow(client):
    r = client.post(
        "/api/cases",
        json={"description": "woman 30s behind the market", "location_text": "behind the market"},
    )
    case = r.json()
    assert case["status"] == "needs_pin"
    assert client.post(f"/api/cases/{case['id']}/ring").status_code == 409
    assert client.patch(f"/api/cases/{case['id']}", json={"lat": 0.0, "lon": 0.0}).status_code == 422
    r = client.patch(f"/api/cases/{case['id']}", json={"lat": CENTER[0], "lon": CENTER[1]})
    assert r.json()["status"] == "located"
    ring = client.post(f"/api/cases/{case['id']}/ring").json()
    assert ring["buildings"] > 50 and ring["households_note"].startswith("ESTIMATE")
    assert client.get(f"/api/rings/{ring['id']}").json()["targets"]
    lst = client.get("/api/cases?limit=1&offset=0").json()
    assert lst["total"] == 1 and len(lst["items"]) == 1
    fc = client.get(
        f"/api/buildings?bbox={CENTER[0] - 0.002},{CENTER[1] - 0.002},{CENTER[0] + 0.002},{CENTER[1] + 0.002}"
    ).json()
    assert fc["type"] == "FeatureCollection" and any(f["properties"]["ring"] for f in fc["features"])


def test_plan_approve_dispatch_and_visits(client, conn):
    plan = _approved_plan(client, conn)
    r = client.post(f"/api/plans/{plan['id']}/dispatch")
    assert r.status_code == 200, r.text
    assert r.json()["messages"] and all(m["status"] == "simulated" for m in r.json()["messages"])
    assert client.get("/api/ledger/verify").json()["ok"]
    a = next(a for a in plan["plan"]["assignments"] if a["day"] == 0)
    leader = f"p_{a['team_id']}"
    t1, t2 = a["targets"][0], a["targets"][1]
    r = client.post(
        "/api/inbound/judge", json={"sender_id": leader, "text": f"DONE {t1}, {t2} locked, DONE 999999"}
    ).json()
    assert r["status"] == "applied" and len(r["applied"]) == 2 and r["rejected"][0]["building"] == 999999
    rings = client.get("/api/rings").json()["items"]
    assert any(x["state"] == "in_progress" for x in rings)
    dash = client.get("/api/metrics/dashboard").json()
    assert dash["households_done"] > 0 and dash["first_dispatch_at"]


def test_edit_after_approval_blocks_dispatch(client, conn):
    plan = _approved_plan(client, conn)
    tid = plan["plan"]["assignments"][0]["targets"][0]
    conn.execute("UPDATE targets SET households = households + 1 WHERE id=?", (tid,))
    r = client.post(f"/api/plans/{plan['id']}/dispatch")
    assert r.status_code == 409 and "no longer valid" in r.json()["error"]["message"]
    kinds = [x["kind"] for x in client.get("/api/ledger").json()["items"]]
    assert "dispatch_refused" in kinds
    assert client.get("/api/guardrails").json()["items"][0]["rule"] == "approval_digest_mismatch"
    assert client.get("/api/ledger/verify").json()["ok"]


def test_wrong_code_and_weak_channels_cannot_approve(client, conn):
    _case(client)
    plan = client.post("/api/plans", json={"time_limit_s": 2, "floor_pct_by_day2": 0}).json()
    assert client.post(f"/api/plans/{plan['id']}/approve", json={"code": "AAAAAA"}).status_code == 409
    code = approvals.approval_code(plan["digest"])
    r = client.post(f"/api/plans/{plan['id']}/approve", json={"code": code, "channel": "ussd"})
    assert r.status_code == 409 and "cannot approve" in r.json()["error"]["message"]
    r = client.post("/api/inbound/judge", json={"sender_id": "p_clinic", "text": f"APPROVE {code}"}).json()
    assert r["kind"] == "case_report"  # a clinic saying APPROVE is just a message, never an approval


def test_kill_switch_pauses_approval(client, conn):
    _case(client)
    plan = client.post("/api/plans", json={"time_limit_s": 2, "floor_pct_by_day2": 0}).json()
    assert client.post("/api/ops/kill-switch", json={"on": True}).json()["on"]
    code = approvals.approval_code(plan["digest"])
    r = client.post(f"/api/plans/{plan['id']}/approve", json={"code": code})
    assert r.status_code == 409 and "kill switch" in r.json()["error"]["message"]


def test_infeasible_plan_saved_with_diagnosis(client, conn):
    _case(client)
    _case(client, 0.0018, 0.0012)
    client.patch("/api/stock/hygiene_kit", json={"qty": 30})
    p = client.post("/api/plans", json={"time_limit_s": 3, "floor_pct_by_day2": 0.5}).json()
    assert p["status"] == "infeasible"
    assert p["checks"]["diagnosis"]["kits_short_by"] > 0 and p["checks"]["repair_options"]


def test_duplicate_inbound_is_ignored(client):
    body = {"sender_id": "p_clinic", "text": "suspected case near school", "external_id": "wamid-1"}
    client.post("/api/inbound/judge", json=body)
    assert client.post("/api/inbound/judge", json=body).json()["duplicate"]


def test_runs_teams_stock_people_endpoints(client):
    assert client.get("/api/runs").json()["total"] == 0
    teams = client.get("/api/teams").json()["items"]
    assert len(teams) == 4
    assert client.patch(f"/api/teams/{teams[0]['id']}", json={"homes_per_day": 0}).status_code == 422
    assert client.patch(f"/api/teams/{teams[0]['id']}", json={"active": False}).json()["active"] == 0
    assert client.get("/api/stock").json()["items"][0]["item"] == "hygiene_kit"
    assert {p["role"] for p in client.get("/api/people").json()["items"]} >= {"officer", "chw", "clinic"}
    assert json.loads(json.dumps(client.get("/api/district").json()))["sop"]["ring_radius_m"] == 150


def test_system_metrics_and_building_layer(client):
    assert client.get("/api/buildings?bbox=-19.82,34.84,-19.80,34.86").json()["type"] == "FeatureCollection"
    client.get("/api/rings")
    m = client.get("/api/metrics/system").json()
    assert m["requests"]["api_requests"] >= 1
    assert m["ledger"]["ok"] is True
    assert {"agent_runs", "guardrails_by_rule", "events_by_status", "solver_seconds_last_50"} <= m.keys()


def test_sick_report_reopens_ring_once_until_redispatch(client, conn):
    plan = _approved_plan(client, conn)
    assert client.post(f"/api/plans/{plan['id']}/dispatch").status_code == 200
    a = next(a for a in plan["plan"]["assignments"] if a["day"] == 0)
    leader, t = f"p_{a['team_id']}", a["targets"]
    r = client.post(
        "/api/inbound/judge", json={"sender_id": leader, "text": f"DONE {t[0]}, SICK {t[1]}"}
    ).json()
    assert r["sick_targets"] == [t[1]]
    ring_id = conn.execute("SELECT ring_id FROM targets WHERE id=?", (t[1],)).fetchone()[0]
    state = lambda: conn.execute("SELECT state FROM rings WHERE id=?", (ring_id,)).fetchone()[0]  # noqa: E731
    assert state() == "reopened"
    # a later ordinary report must NOT flip it back (old bug: reopened <-> in_progress)
    client.post("/api/inbound/judge", json={"sender_id": leader, "text": f"DONE {t[2]}"})
    assert state() == "reopened"
    assert (
        conn.execute("SELECT count(*) FROM cases WHERE description LIKE 'SICK reported%'").fetchone()[0] == 1
    )


def test_same_house_within_48h_is_a_possible_duplicate(client, conn):
    """A second report at the same house cannot get a second ring until the officer decides."""
    first, _ = _case(client)
    r = client.post(
        "/api/cases", json={"description": "same child again", "lat": CENTER[0] + 0.00005, "lon": CENTER[1]}
    )
    dup = r.json()
    assert dup["duplicate_of"] == first and "m from" in dup["duplicate_reason"]
    r = client.post(f"/api/cases/{dup['id']}/ring")
    assert r.status_code == 409 and r.json()["error"]["code"] == "possible_duplicate"
    # a sick neighbour ~40 m away is a NEW case
    r = client.post(
        "/api/cases", json={"description": "neighbour", "lat": CENTER[0] + 0.00036, "lon": CENTER[1]}
    )
    assert r.json()["duplicate_of"] is None
    # the officer says "different person": the flag clears, the ring can be drawn, the decision is logged
    r = client.post(f"/api/cases/{dup['id']}/duplicate", json={"decision": "different_person"})
    assert r.status_code == 200 and r.json()["duplicate_of"] is None
    assert client.post(f"/api/cases/{dup['id']}/ring").status_code == 201
    logged = conn.execute(
        "SELECT detail FROM guardrail_events WHERE rule='possible_duplicate_resolved'"
    ).fetchall()
    assert len(logged) == 1 and "different person" in logged[0][0]


def test_duplicate_closed_as_same_person(client):
    _case(client)
    dup = client.post("/api/cases", json={"description": "again", "lat": CENTER[0], "lon": CENTER[1]}).json()
    r = client.post(f"/api/cases/{dup['id']}/duplicate", json={"decision": "same_person"})
    assert r.json()["status"] == "closed"
    assert (
        client.post(f"/api/cases/{dup['id']}/duplicate", json={"decision": "same_person"}).status_code == 409
    )


def test_case_curve_counts_by_response_day(client, conn):
    """Cases, rings and visits are stamped with the response day; duplicates closed as the same
    person are not counted twice; nothing is projected beyond today."""
    from ringfence.db import set_setting

    _case(client)  # day 0: one case, one ring
    set_setting(conn, "clock_day", "2")
    conn.commit()
    _case(client, 0.0018, 0.0012)  # day 2: a second case and ring far away
    dup = client.post("/api/cases", json={"description": "again", "lat": CENTER[0], "lon": CENTER[1]}).json()
    client.post(f"/api/cases/{dup['id']}/duplicate", json={"decision": "same_person"})
    t = conn.execute("SELECT id FROM targets LIMIT 1").fetchone()[0]
    conn.execute("UPDATE targets SET status='done', visited_at=datetime('now') WHERE id=?", (t,))
    conn.commit()
    c = client.get("/api/metrics/curve").json()
    assert c["today"] == 2 and [d["day"] for d in c["days"]] == [0, 1, 2]
    assert [d["new_cases"] for d in c["days"]] == [1, 0, 1]
    assert [d["rings_opened"] for d in c["days"]] == [1, 0, 1]
    assert c["days"][2]["households_reached"] > 0 and c["days"][0]["households_reached"] == 0
    assert 0 < c["days"][2]["coverage_pct"] <= 100 and c["cases_day_not_recorded"] == 0
    assert "not symptom onset" in c["note"]


def test_sitrep_and_anonymised_csv(client):
    _case(client)
    client.post(
        "/api/cases",
        json={"description": "Maria Silva, child, near the blue church", "location_text": "blue church"},
    )
    r = client.get("/api/reports/sitrep")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/html")
    page = r.text
    assert "daily activity report" in page and "DEMO DATA" in page and "not symptom onset" in page
    assert "Maria" not in page and "blue church" not in page  # no free text leaves through the report
    assert "1 case(s) still need a map pin" in page
    r = client.get("/api/reports/cases.csv")
    assert r.status_code == 200 and "DEMO-" in r.headers["content-disposition"]
    lines = r.text.strip().splitlines()
    assert lines[0].startswith("case,reported_at_utc,response_day,status") and len(lines) == 3
    assert "Maria" not in r.text and "church" not in r.text
    lat = lines[1].split(",")[5]
    assert len(lat.split(".")[1]) == 3  # rounded to ~100 m
    assert TestClient(app).get("/api/reports/cases.csv").status_code == 401
