"""Field drill: SYNTHETIC cases on real buildings near the meeting point, rings, a saved plan, one
phone code per team; the debrief from recorded visits; ending revokes the codes. Test buildings are
the SYNTHETIC grid from conftest (no network)."""

import statistics

from fastapi.testclient import TestClient

from ringfence import approvals, geo
from ringfence.app import app
from ringfence.db import set_setting

CENTRE = (-19.80884, 34.85544)  # the Munhava district centre (seed.py)


def _create(client, **kw):
    body = {"teams": 2, "cases": 3, "radius_m": 250, "doors_per_team": 12, "plan_time_s": 2, **kw}
    r = client.post("/api/drill", json=body)
    assert r.status_code == 201, r.text
    return r.json()


def _dispatch(client, plan_id):
    digest = client.get(f"/api/plans/{plan_id}").json()["digest"]
    assert client.post(f"/api/plans/{plan_id}/request-approval").status_code == 200
    r = client.post(f"/api/plans/{plan_id}/approve", json={"code": approvals.approval_code(digest)})
    assert r.status_code == 200, r.text
    r = client.post(f"/api/plans/{plan_id}/dispatch")
    assert r.status_code == 200, r.text


def _phone(code):
    phone = TestClient(app)
    assert phone.post("/api/field/login", json={"code": code}).status_code == 200
    return phone


def test_drill_places_cases_on_real_buildings_rings_plan_and_codes(client, conn):
    d = _create(client)
    # cases: SYNTHETIC, on buildings of this district, within the walking radius of the meeting point
    assert len(d["cases_placed"]) == 3 and d["centre"] == list(CENTRE)
    rows_ = conn.execute(
        "SELECT c.description, c.location_text, c.lat, c.lon, c.status FROM cases c"
        " JOIN drill_items i ON i.ref_id=c.id AND i.kind='case' WHERE i.drill_id=?",
        (d["id"],),
    ).fetchall()
    assert len(rows_) == 3
    for desc, where, lat, lon, status in rows_:
        assert "DRILL" in desc and "SYNTHETIC" in desc and where.startswith("DRILL")
        assert status == "ringed"
        b = conn.execute(
            "SELECT count(*) FROM buildings WHERE district_id='munhava' AND lat=? AND lon=?", (lat, lon)
        ).fetchone()[0]
        assert b == 1  # exactly on a mapped building's centroid
        assert geo.metres(*CENTRE, lat, lon) <= 250
    # rings with real targets
    assert len(d["rings"]) == 3 and all(r["buildings"] > 0 for r in d["rings"])
    # plan saved; a 2-team drill cannot meet the 30% day-2 floor, so it was relaxed and says so
    p = conn.execute("SELECT status, plan_json FROM plans WHERE id=?", (d["plan"]["id"],)).fetchone()
    assert p[0] == "draft" and d["plan"]["status"] == "draft"
    assert any("DRILL" in n for n in d["notes"]) and '"drill_relax_1"' in p[1]
    # teams: two DRILL teams at the meeting point; the district's own teams are paused
    assert [t["name"] for t in d["teams"]] == ["DRILL 1 · Team A", "DRILL 1 · Team B"]
    assert sum(t["doors_today"] for t in d["teams"]) > 0
    active = conn.execute("SELECT id, base_lat, base_lon FROM teams WHERE active=1").fetchall()
    assert {a[0] for a in active} == {t["id"] for t in d["teams"]}
    assert all((a[1], a[2]) == CENTRE for a in active)
    # one code per team, shown once, stored only as a hash
    assert len(d["codes"]) == 2 and all(c["path"] == "/field/" for c in d["codes"])
    dump = str(conn.execute("SELECT * FROM field_access").fetchall())
    assert all(c["code"].replace("-", "") not in dump for c in d["codes"])
    assert "codes" not in client.get(f"/api/drill/{d['id']}").json()
    # the phone signs in and sees the drill's safety rules; no door list before dispatch
    phone = _phone(d["codes"][0]["code"])
    today = phone.get("/api/field/today").json()
    assert today["drill"]["name"] == d["name"] and "Do not knock" in today["drill"]["rules"]
    # a drill runs in real time: its phones say day 1, whatever the district's scripted demo clock says
    set_setting(conn, "clock_day", "6")
    assert phone.get("/api/field/today").json()["day_index"] == 0
    conn.execute(
        "UPDATE drills SET created_at=strftime('%Y-%m-%dT%H:%M:%SZ','now','-1 day') WHERE id=?", (d["id"],)
    )
    assert phone.get("/api/field/today").json()["day_index"] == 1
    # a second drill in the same district is refused while this one runs
    assert client.post("/api/drill", json={"teams": 1, "cases": 1}).status_code == 409


def test_debrief_numbers_come_from_recorded_visits(client, conn):
    d = _create(client, teams=1, cases=2)
    _dispatch(client, d["plan"]["id"])
    phone = _phone(d["codes"][0]["code"])
    doors = [t["building"] for t in phone.get("/api/field/today").json()["today"]]
    assert len(doors) >= 4
    pos = {
        t: conn.execute(
            "SELECT b.lat, b.lon FROM targets t JOIN buildings b ON b.id=t.building_id WHERE t.id=?", (t,)
        ).fetchone()
        for t in doors[:4]
    }
    # 1st batch online with GPS ~ 10 m and ~ 30 m north of the doors; 2nd saved offline; 3rd no GPS
    dlat = 1 / 110_540
    b1 = {"key": "drill-0001-abcd", "visits": [
        {"building": doors[0], "status": "done", "lat": pos[doors[0]][0] + 10 * dlat, "lon": pos[doors[0]][1], "accuracy_m": 6},
        {"building": doors[1], "status": "locked", "lat": pos[doors[1]][0] + 30 * dlat, "lon": pos[doors[1]][1], "accuracy_m": 12},
    ]}  # fmt: skip
    b2 = {"key": "drill-0002-abcd", "visits": [
        {"building": doors[2], "status": "sick", "offline": True, "lat": pos[doors[2]][0], "lon": pos[doors[2]][1], "accuracy_m": 8},
    ]}  # fmt: skip
    b3 = {"key": "drill-0003-abcd", "visits": [{"building": doors[3], "status": "done", "offline": True}]}
    for b in (b1, b2, b3):
        r = phone.post("/api/field/report", json=b)
        assert r.status_code == 200 and r.json()["applied"], r.text
    assert phone.post("/api/field/report", json=b1).json()["duplicate"] is True  # re-sent: logged once

    deb = client.get(f"/api/drill/{d['id']}/debrief").json()
    t = deb["teams"][0]
    assert t["doors_planned"] == len(doors) and t["doors_visited"] == 4 and t["doors_left"] == len(doors) - 4
    assert t["by_status"]["done"] == 2 and t["by_status"]["locked"] == 1 and t["by_status"]["sick"] == 1
    assert t["phone_visits"] == 4 and t["offline_then_synced"] == 2
    assert t["gps_fixes"] == 3
    assert abs(t["median_gps_distance_m"] - 10) < 1  # median of ~10, ~30 and 0 m
    assert t["median_gps_accuracy_m"] == statistics.median([6, 12, 8])
    assert t["sick_reports"] == 1 and t["new_cases_from_sick"] == 1
    assert t["minutes_dispatch_to_first_door"] is not None and t["minutes_dispatch_to_first_door"] >= 0
    tl = deb["timeline"]
    assert tl["first_case_at"] and tl["dispatched_at"] and tl["approved_at"] and tl["first_door_at"]
    assert tl["minutes_first_case_to_first_door"] >= 0
    assert deb["totals"]["doors_visited"] == 4 and deb["totals"]["new_cases"] == 1
    assert conn.execute("SELECT count(*) FROM field_visits").fetchone()[0] == 4


def test_debrief_before_dispatch_is_null_not_guessed(client):
    d = _create(client, teams=1, cases=1)
    deb = client.get(f"/api/drill/{d['id']}/debrief").json()
    assert deb["timeline"]["dispatched_at"] is None and deb["timeline"]["first_door_at"] is None
    assert deb["timeline"]["minutes_first_case_to_first_door"] is None
    assert deb["teams"][0]["doors_visited"] == 0 and deb["teams"][0]["median_gps_distance_m"] is None


def test_end_revokes_codes_restores_teams_and_keeps_the_debrief(client, conn):
    d = _create(client, teams=2, cases=1)
    _dispatch(client, d["plan"]["id"])
    phones = [_phone(c["code"]) for c in d["codes"]]
    assert all(p.get("/api/field/today").status_code == 200 for p in phones)
    r = client.post(f"/api/drill/{d['id']}/end")
    assert r.status_code == 200 and r.json()["revoked_codes"] == 2 and r.json()["status"] == "ended"
    assert all(p.get("/api/field/today").status_code == 401 for p in phones)
    assert TestClient(app).post("/api/field/login", json={"code": d["codes"][0]["code"]}).status_code == 401
    active = {r[0] for r in conn.execute("SELECT id FROM teams WHERE active=1")}
    assert active == {"team_a", "team_b", "team_c", "team_d"}
    assert {r[0] for r in conn.execute("SELECT state FROM rings")} == {"closed"}
    assert (
        conn.execute("SELECT status FROM plans WHERE id=?", (d["plan"]["id"],)).fetchone()[0] == "superseded"
    )
    assert client.get(f"/api/drill/{d['id']}/debrief").status_code == 200
    assert client.post(f"/api/drill/{d['id']}/end").json()["already_ended"] is True
    assert client.post(f"/api/drill/{d['id']}/codes").status_code == 409
    # the area is free again: a new drill can start
    assert client.post("/api/drill", json={"teams": 1, "cases": 1, "plan_time_s": 2}).status_code == 201


def test_new_codes_replace_the_old_ones(client):
    d = _create(client, teams=1, cases=1)
    old = d["codes"][0]["code"]
    new = client.post(f"/api/drill/{d['id']}/codes").json()["codes"][0]["code"]
    assert new != old
    assert TestClient(app).post("/api/field/login", json={"code": old}).status_code == 401
    assert TestClient(app).post("/api/field/login", json={"code": new}).status_code == 200


def test_drill_needs_the_officer_and_a_free_area(client, conn, dbpath):
    anon = TestClient(app)
    for method, path in (("get", "/api/drill"), ("post", "/api/drill"), ("get", "/api/drill/x/debrief"),
                         ("post", "/api/drill/x/end"), ("post", "/api/drill/x/codes")):  # fmt: skip
        assert getattr(anon, method)(path).status_code == 401
    # a phone session is not an officer session
    d = _create(client, teams=1, cases=1)
    assert _phone(d["codes"][0]["code"]).get(f"/api/drill/{d['id']}/debrief").status_code == 401
    client.post(f"/api/drill/{d['id']}/end")
    # an area with other open rings is refused (the drill would be planned together with them)
    case = client.post(
        "/api/cases", json={"description": "DEMO case", "lat": -19.8135, "lon": 34.8505}
    ).json()
    assert client.post(f"/api/cases/{case['id']}/ring").status_code == 201
    r = client.post("/api/drill", json={"teams": 1, "cases": 1})
    assert r.status_code == 409 and r.json()["error"]["code"] == "district_busy"
    assert client.get("/api/drill/nope").status_code == 404


def test_meeting_point_must_be_inside_the_area(client):
    r = client.post("/api/drill", json={"teams": 1, "cases": 1, "lat": 10.0, "lon": 10.0})
    assert r.status_code == 422 and r.json()["error"]["code"] == "outside_area"
    assert client.post("/api/drill", json={"teams": 1, "cases": 1, "lat": 10.0}).status_code == 422
    assert client.post("/api/drill", json={"teams": 5, "cases": 1}).status_code == 422
    assert client.post("/api/drill", json={"teams": 1, "cases": 6}).status_code == 422
