"""Regression tests for the second whole-codebase review (2026-12-05, evening)."""

import pytest
from fastapi.testclient import TestClient
from tests.test_api import _approved_plan
from tests.test_field import _dispatched, _phone

from ringfence import approvals, inbound, web
from ringfence.app import app
from ringfence.web import COOKIE


def _other_district(conn):
    """A second district row (a copy of the seeded one) so cross-district access can be tried."""
    cols = [r[1] for r in conn.execute("PRAGMA table_info(districts)")]
    sel = ",".join("'elsewhere'" if c == "id" else c for c in cols)
    conn.execute(f"INSERT INTO districts({','.join(cols)}) SELECT {sel} FROM districts LIMIT 1")  # noqa: S608


def _kits(conn):
    return conn.execute("SELECT qty FROM stock WHERE item='hygiene_kit'").fetchone()[0]


def test_kits_leave_once_per_building_and_undo_returns_them(client, conn):
    _, a = _dispatched(client, conn)
    leader, t = f"p_{a['team_id']}", a["targets"][0]
    hh = conn.execute("SELECT households FROM targets WHERE id=?", (t,)).fetchone()[0]
    before = _kits(conn)
    for _ in range(2):  # a resent or retried DONE must not hand out the kits twice
        client.post("/api/inbound/judge", json={"sender_id": leader, "text": f"DONE {t}"})
    assert _kits(conn) == before - hh
    client.post("/api/inbound/judge", json={"sender_id": leader, "text": f"UNDO {t}"})
    assert _kits(conn) == before


def test_a_stale_second_dispatch_sends_nothing(client, conn, monkeypatch):
    plan = _approved_plan(client, conn)
    assert client.post(f"/api/plans/{plan['id']}/dispatch").status_code == 200
    sent_before = conn.execute("SELECT count(*) FROM messages WHERE direction='out' AND plan_id=?", (plan["id"],)).fetchone()[0]  # fmt: skip
    # Simulate the race: the second request read the plan while it was still 'approved'.
    real = approvals._plan
    monkeypatch.setattr(approvals, "_plan", lambda c, pid, d: {**real(c, pid, d), "status": "approved"})
    with pytest.raises(approvals.ApprovalError):
        approvals.dispatch(conn, plan["id"], lambda team, body: inbound.send_to_team(team, body, conn=conn))
    sent_after = conn.execute("SELECT count(*) FROM messages WHERE direction='out' AND plan_id=?", (plan["id"],)).fetchone()[0]  # fmt: skip
    assert sent_after == sent_before
    assert conn.execute("SELECT status FROM plans WHERE id=?", (plan["id"],)).fetchone()[0] == "dispatched"


def test_other_districts_plans_and_teams_are_out_of_reach(client, conn):
    plan = _approved_plan(client, conn)
    _other_district(conn)
    conn.execute("UPDATE plans SET district_id='elsewhere' WHERE id=?", (plan["id"],))
    assert client.get(f"/api/plans/{plan['id']}").status_code == 404
    assert client.post(f"/api/plans/{plan['id']}/dispatch").status_code == 409
    assert conn.execute("SELECT status FROM plans WHERE id=?", (plan["id"],)).fetchone()[0] == "approved"
    conn.execute("UPDATE teams SET district_id='elsewhere' WHERE id='team_c'")
    assert client.patch("/api/teams/team_c", json={"active": False}).status_code == 404
    assert client.post("/api/teams/team_c/field-code").status_code == 404


def test_leaderless_team_reports_are_refused_not_read_as_cases(client, conn):
    _, a = _dispatched(client, conn)
    phone, _ = _phone(client, a["team_id"])
    conn.execute("UPDATE teams SET leader_id=NULL WHERE id=?", (a["team_id"],))
    r = phone.post("/api/field/report", json={"key": "batch-9001-abcd", "visits": [{"building": a["targets"][0], "status": "done"}]})  # fmt: skip
    assert r.status_code == 409
    assert conn.execute("SELECT count(*) FROM events WHERE kind='case_report'").fetchone()[0] == 0


def test_field_case_ignores_another_districts_building(client, conn):
    _, a = _dispatched(client, conn)
    t = a["targets"][0]
    _other_district(conn)
    conn.execute(
        "UPDATE rings SET district_id='elsewhere' WHERE id=(SELECT ring_id FROM targets WHERE id=?)", (t,)
    )
    phone, _ = _phone(client, "team_b")
    r = phone.post("/api/field/case", json={"key": "case-9001-abcd", "description": "adult vomiting", "building": t}).json()  # fmt: skip
    assert r["status"] == "needs_pin"


def test_officer_login_is_rate_limited(dbpath):
    web.LOGIN_FAILS.clear()
    c = TestClient(app)
    for _ in range(web.MAX_LOGIN_FAILS):
        assert c.post("/api/login", json={"password": "wrong"}).status_code == 401
    assert c.post("/api/login", json={"password": "ringfence-demo"}).status_code == 429
    web.LOGIN_FAILS.clear()


def test_logout_revokes_a_copied_session(client):
    stolen = client.cookies.get(COOKIE)
    assert client.get("/api/me").status_code == 200
    client.post("/api/logout")
    thief = TestClient(app)
    thief.cookies.set(COOKIE, stolen)
    assert thief.get("/api/me").status_code == 401
    # a fresh sign-in works again, and each sign-in gets a different token
    assert client.post("/api/login", json={"password": "ringfence-demo"}).status_code == 200
    assert client.cookies.get(COOKIE) != stolen and client.get("/api/me").status_code == 200


def test_expired_session_is_refused():
    tok = web.make_session("p_officer")
    assert web.read_session(tok) == "p_officer"
    assert web.read_session(tok, max_age_s=-1) is None
    assert web.read_session(tok.replace(".", "x", 1)) is None
