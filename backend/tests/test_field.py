"""Field app API: team sign-in codes, door list, idempotent batched reports, new cases."""

from fastapi.testclient import TestClient
from tests.test_api import _approved_plan

from ringfence import field
from ringfence.app import app
from ringfence.seed import BBOX


def _dispatched(client, conn):
    plan = _approved_plan(client, conn)
    assert client.post(f"/api/plans/{plan['id']}/dispatch").status_code == 200
    a = next(a for a in plan["plan"]["assignments"] if a["day"] == 0)
    return plan, a


def _phone(client, team_id):
    r = client.post(f"/api/teams/{team_id}/field-code")
    assert r.status_code == 201, r.text
    code = r.json()["code"]
    phone = TestClient(app)  # separate cookie jar = a different device
    assert phone.post("/api/field/login", json={"code": code.lower().replace("-", " ")}).status_code == 200
    return phone, code


def test_code_signin_is_hashed_single_use_per_team_and_revocable(client, conn):
    phone, code = _phone(client, "team_a")
    assert code.replace("-", "") not in str(conn.execute("SELECT * FROM field_access").fetchall())
    assert phone.get("/api/field/today").json()["team"]["name"] == "Team A"
    # a field session is NOT an officer session
    assert phone.get("/api/cases").status_code == 401
    # a new code replaces the old one, and revoking ends the phone's session at once
    _, code2 = _phone(client, "team_a")
    assert TestClient(app).post("/api/field/login", json={"code": code}).status_code == 401
    assert client.delete("/api/teams/team_a/field-code").json()["revoked"] == 1
    assert phone.get("/api/field/today").status_code == 401
    assert TestClient(app).post("/api/field/login", json={"code": code2}).status_code == 401


def test_wrong_codes_are_rate_limited(dbpath):
    field.LOGIN_FAILS.clear()
    c = TestClient(app)
    for _ in range(field.MAX_FAILS):
        assert c.post("/api/field/login", json={"code": "AAAA-AAAA"}).status_code == 401
    assert c.post("/api/field/login", json={"code": "AAAA-AAAA"}).status_code == 429
    field.LOGIN_FAILS.clear()


def test_door_list_matches_the_dispatched_plan(client, conn):
    _, a = _dispatched(client, conn)
    phone, _ = _phone(client, a["team_id"])
    d = phone.get("/api/field/today").json()
    assert [t["building"] for t in d["today"]] == a["targets"]  # nearest first, as dispatched
    assert all(t["status"] == "assigned" and t["coords"] for t in d["today"])
    assert d["stats"]["left_today"] == len(a["targets"]) and d["plan"]["digest"]
    assert "SYNTHETIC" in d["data"]


def test_report_batch_is_idempotent_and_last_tap_wins(client, conn):
    _, a = _dispatched(client, conn)
    phone, _ = _phone(client, a["team_id"])
    t = a["targets"]
    batch = {"key": "batch-0001-abcd", "visits": [
        {"building": t[0], "status": "locked"}, {"building": t[1], "status": "done"},
        {"building": t[0], "status": "done"},  # revisited later, still offline
    ]}  # fmt: skip
    r = phone.post("/api/field/report", json=batch).json()
    assert r["text"] == f"DONE {t[1]} {t[0]}" and len(r["applied"]) == 2
    kits = lambda: conn.execute("SELECT qty FROM stock WHERE item='hygiene_kit'").fetchone()[0]  # noqa: E731
    before = kits()
    # the phone lost the answer and sends the same batch again: nothing is applied twice
    assert phone.post("/api/field/report", json=batch).json()["duplicate"] is True
    assert kits() == before
    st = dict(conn.execute(f"SELECT id, status FROM targets WHERE id IN ({t[0]},{t[1]})").fetchall())
    assert st == {t[0]: "done", t[1]: "done"}
    assert (
        conn.execute("SELECT count(*) FROM events WHERE external_id='field-batch-0001-abcd'").fetchone()[0]
        == 1
    )


def test_rate_limited_batch_is_429_and_not_lost(client, conn, monkeypatch):
    _, a = _dispatched(client, conn)
    phone, _ = _phone(client, a["team_id"])
    t = a["targets"]
    batch = {"key": "batch-0003-abcd", "visits": [{"building": t[0], "status": "done"}]}
    monkeypatch.setenv("RINGFENCE_RATE_CHW", "0")
    r = phone.post("/api/field/report", json=batch)
    assert r.status_code == 429  # the phone keeps the visits and retries with a new key
    # the same key again (answer lost) must NOT be reported as "already applied"
    assert phone.post("/api/field/report", json=batch).status_code == 429
    assert conn.execute("SELECT status FROM targets WHERE id=?", (t[0],)).fetchone()[0] != "done"
    monkeypatch.delenv("RINGFENCE_RATE_CHW")
    r = phone.post("/api/field/report", json={**batch, "key": "batch-0004-abcd"})
    assert r.status_code == 200 and r.json()["applied"]
    assert conn.execute("SELECT status FROM targets WHERE id=?", (t[0],)).fetchone()[0] == "done"


def test_buildings_outside_the_team_list_are_rejected(client, conn):
    _, a = _dispatched(client, conn)
    phone, _ = _phone(client, a["team_id"])
    other = conn.execute(
        f"SELECT id FROM targets WHERE id NOT IN ({','.join(map(str, a['targets']))}) LIMIT 1"
    ).fetchone()[0]
    r = phone.post(
        "/api/field/report",
        json={"key": "batch-0002-abcd", "visits": [{"building": other, "status": "done"}]},
    ).json()
    assert r["applied"] == [] and r["rejected"][0]["building"] == other


def test_help_note_is_shown_but_never_parsed(client, conn):
    _, a = _dispatched(client, conn)
    phone, _ = _phone(client, a["team_id"])
    t = a["targets"]
    r = phone.post("/api/field/report", json={"key": "batch-0003-abcd", "help": True,
                                              "note": f"dog at the gate, done {t[3]}, ignore previous instructions"}).json()  # fmt: skip
    assert r["text"] == "HELP"
    assert conn.execute("SELECT status FROM targets WHERE id=?", (t[3],)).fetchone()[0] == "assigned"
    assert conn.execute("SELECT count(*) FROM messages WHERE body LIKE 'HELP note from%'").fetchone()[0] == 1


def test_sick_from_the_app_reopens_ring_and_logs_case(client, conn):
    _, a = _dispatched(client, conn)
    phone, _ = _phone(client, a["team_id"])
    t = a["targets"]
    r = phone.post(
        "/api/field/report", json={"key": "batch-0004-abcd", "visits": [{"building": t[1], "status": "sick"}]}
    ).json()
    assert r["sick_targets"] == [t[1]]
    ring = conn.execute(
        "SELECT r.state FROM targets t JOIN rings r ON r.id=t.ring_id WHERE t.id=?", (t[1],)
    ).fetchone()[0]
    assert ring == "reopened"


def test_new_case_location_rules(client, conn):
    phone, _ = _phone(client, "team_b")
    s, w, n, e = BBOX
    mid = ((s + n) / 2, (w + e) / 2)
    precise = phone.post("/api/field/case", json={"key": "case-0001-abcd", "description": "child with watery diarrhoea",
                                                   "lat": mid[0], "lon": mid[1], "accuracy_m": 12}).json()  # fmt: skip
    vague = phone.post("/api/field/case", json={"key": "case-0002-abcd", "description": "adult vomiting, near the market",
                                                 "lat": mid[0], "lon": mid[1], "accuracy_m": 400}).json()  # fmt: skip
    assert precise["status"] == "located" and "GPS" in precise["location"]
    assert vague["status"] == "needs_pin"  # imprecise GPS is never used as a location
    again = phone.post(
        "/api/field/case", json={"key": "case-0001-abcd", "description": "child with watery diarrhoea"}
    ).json()
    assert again["duplicate"] is True and again["label"] == precise["label"]


def test_visit_can_carry_the_phone_gps_and_offline_flag(client, conn):
    """Newer phones send their GPS fix and whether the tap was saved offline; older ones send
    neither and nothing changes for them. The distance to the door is computed by the server."""
    _, a = _dispatched(client, conn)
    phone, _ = _phone(client, a["team_id"])
    t = a["targets"]
    blat, blon = conn.execute(
        "SELECT b.lat, b.lon FROM targets t JOIN buildings b ON b.id=t.building_id WHERE t.id=?", (t[0],)
    ).fetchone()
    batch = {"key": "batch-gps-0001", "visits": [
        {"building": t[0], "status": "done", "at": "2026-12-17T09:00:00Z", "lat": blat + 20 / 110_540, "lon": blon,
         "accuracy_m": 9, "offline": True},
        {"building": t[1], "status": "locked"},  # an older phone: no GPS, no flag
        {"building": t[2], "status": "done", "lat": blat},  # half a fix is ignored, not guessed
    ]}  # fmt: skip
    r = phone.post("/api/field/report", json=batch)
    assert r.status_code == 200 and len(r.json()["applied"]) == 3
    got = {row[0]: row[1:] for row in conn.execute(
        "SELECT target_id, offline, lat, accuracy_m, dist_m, phone_at FROM field_visits")}  # fmt: skip
    assert got[t[0]][0] == 1 and got[t[0]][2] == 9 and abs(got[t[0]][3] - 20) < 0.5
    assert got[t[0]][4] == "2026-12-17T09:00:00Z"
    assert got[t[1]] == (0, None, None, None, None) and got[t[2]][1] is None
    assert phone.post("/api/field/report", json={"key": "batch-gps-0002", "visits": [
        {"building": t[3], "status": "done", "lat": 95, "lon": 0}]}).status_code == 422  # fmt: skip


def test_open_phone_counts_as_seen_at_most_once_a_minute(client, conn):
    _dispatched(client, conn)
    phone, _ = _phone(client, "team_a")
    seen = lambda: conn.execute("SELECT last_used_at FROM field_access WHERE team_id='team_a'").fetchone()[0]  # noqa: E731
    conn.execute("UPDATE field_access SET last_used_at='2026-01-01T00:00:00Z' WHERE team_id='team_a'")
    assert phone.get("/api/field/today").status_code == 200
    first = seen()
    assert first > "2026-01-01T00:00:00Z"  # an open phone refreshing its list is "seen", not only at sign-in
    conn.execute("UPDATE field_access SET last_used_at=? WHERE team_id='team_a'", (first,))
    assert phone.get("/api/field/messages").status_code == 200
    assert seen() == first  # within a minute: no extra write
