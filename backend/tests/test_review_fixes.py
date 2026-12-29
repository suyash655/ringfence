"""Regression tests for the 2026-12-05 code review fixes."""

import json

from conftest import CENTER
from fastapi.testclient import TestClient
from test_telegram import bot, upd  # noqa: F401  (fixture)

from ringfence import alerts, channels, inbound, reports, services, telegram_bot
from ringfence.app import app
from ringfence.db import one


def test_wrong_shape_limits_file_falls_back(client, tmp_path, monkeypatch):
    f = tmp_path / "limits.json"
    monkeypatch.setenv("RINGFENCE_LIMITS_PATH", str(f))
    for raw in ([], {"ring_overload": 5}, {"kits_short": True}):
        f.write_text(json.dumps(raw))
        lim, problem = alerts.load_limits()
        assert (
            problem
            and lim["ring_overload"]["max_new_cases"] == alerts.DEFAULTS["ring_overload"]["max_new_cases"]
        )
        assert client.get("/api/warnings").status_code == 200


def test_scenario_sends_stay_simulated(monkeypatch):
    monkeypatch.setattr(channels.telegram, "configured", lambda: True)
    monkeypatch.setattr(
        channels.telegram, "send_message", lambda *a, **k: (_ for _ in ()).throw(AssertionError)
    )
    tok = channels.simulated_only.set(True)
    try:
        assert channels.send("x", "hi", to_officer=True, telegram_chat="1")["channel"] == "judge"
    finally:
        channels.simulated_only.reset(tok)


def test_unknown_age_band_still_matches_duplicate(conn):
    a = services.create_case(conn, "munhava", description="child 4 watery diarrhoea", location_text=None,
                             lat=CENTER[0], lon=CENTER[1], age_band="under5", event_id=None)  # fmt: skip
    b = services.create_case(conn, "munhava", description="the child at that house", location_text=None,
                             lat=CENTER[0], lon=CENTER[1], age_band="unknown", event_id=None)  # fmt: skip
    assert b["duplicate_of"] == a["id"]


def test_different_person_decision_survives_a_repin(client, conn):
    a = client.post(
        "/api/cases", json={"description": "watery diarrhoea", "lat": CENTER[0], "lon": CENTER[1]}
    ).json()
    b = client.post(
        "/api/cases", json={"description": "watery diarrhoea", "lat": CENTER[0], "lon": CENTER[1]}
    ).json()
    assert b["duplicate_of"] == a["id"]
    r = client.post(f"/api/cases/{b['id']}/duplicate", json={"decision": "different_person"})
    assert r.status_code == 200, r.text
    services.set_pin(conn, b["id"], CENTER[0] + 0.00002, CENTER[1])
    assert one(conn, "SELECT duplicate_of FROM cases WHERE id=?", (b["id"],))["duplicate_of"] is None


def test_csv_cells_cannot_be_formulas():
    assert reports._cell('=HYPERLINK("x")') == '\'=HYPERLINK("x")'
    assert (
        reports._cell("-19.833") == "-19.833"
        and reports._cell("under5") == "under5"
        and reports._cell(1) == 1
    )


def test_staff_message_after_stop_is_processed(client, conn, bot):  # noqa: F811
    code = (
        client.post("/api/telegram/link", json={"person_id": "p_officer"}).json()["url"].split("start=l_")[1]
    )
    telegram_bot.poll_once_for_tests(conn, [upd(700, f"/start l_{code}"), upd(700, "/stop")])
    out = telegram_bot.poll_once_for_tests(conn, [upd(700, "STATUS")])[0]
    assert out.get("status") != "resumed"
    assert one(conn, "SELECT stopped_at FROM telegram_links WHERE chat_id='700'")["stopped_at"] is None


def test_link_code_for_deleted_person_is_rejected_not_burned(client, conn, bot):  # noqa: F811
    code = (
        client.post("/api/telegram/link", json={"person_id": "p_officer"}).json()["url"].split("start=l_")[1]
    )
    conn.execute("UPDATE people SET deleted_at='2026-12-05T00:00:00Z' WHERE id='p_officer'")
    out = telegram_bot.poll_once_for_tests(conn, [upd(701, f"/start l_{code}")])[0]
    assert out["status"] == "link_rejected"
    assert one(conn, "SELECT count(*) AS n FROM telegram_link_codes WHERE used_at IS NOT NULL")["n"] == 0


def test_blocked_messages_are_stored_redacted(conn, monkeypatch):
    """Too-long and rate-limited messages are stored too, so they must be redacted first."""
    long_msg = "phone 84 123 4567 " + "x" * 2100
    res = inbound.receive(conn, "munhava", channel="judge", sender_id="p_clinic", text=long_msg)
    stored = one(conn, "SELECT payload_json FROM events WHERE id=?", (res["event_id"],))["payload_json"]
    assert "123 4567" not in stored
    monkeypatch.setenv("RINGFENCE_RATE_CLINIC", "1")
    inbound.receive(
        conn, "munhava", channel="judge", sender_id="p_clinic", text="watery diarrhoea near the market"
    )
    res = inbound.receive(
        conn, "munhava", channel="judge", sender_id="p_clinic", text="call me on 84 765 4321"
    )
    stored = one(conn, "SELECT payload_json FROM events WHERE id=?", (res["event_id"],))["payload_json"]
    assert "765 4321" not in stored
    bodies = " ".join(r["body"] for r in conn.execute("SELECT body FROM messages").fetchall())
    assert "123 4567" not in bodies and "765 4321" not in bodies


def test_a_visitor_gets_the_officer_session_without_a_log_in(dbpath):
    c = TestClient(app)
    assert c.get("/api/metrics/system").status_code == 401  # nothing is open before the session exists
    r = c.get("/api/session")
    assert r.status_code == 200 and r.json() == {"signed_in": True}
    cookie = r.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=strict" in cookie  # another website cannot use it
    assert c.get("/api/me").json()["role"] == "officer"
    assert "set-cookie" not in c.get("/api/session").headers  # a working session is kept
    assert c.post("/api/login", json={"password": "x"}).status_code in (404, 405)
    assert c.post("/api/logout").status_code in (404, 405)


def test_live_mode_never_hands_out_an_officer_session(dbpath, monkeypatch):
    """Real case data must not be open to every visitor; real officer sign-in is not built."""
    monkeypatch.setenv("RINGFENCE_MODE", "live")
    c = TestClient(app)
    r = c.get("/api/session")
    assert r.status_code == 200 and r.json() == {"signed_in": False} and not c.cookies
    assert c.get("/api/cases").status_code == 401


def test_a_team_phone_session_is_not_an_officer(client, dbpath):
    code = client.post("/api/teams/team_a/field-code").json()["code"]
    phone = TestClient(app)
    assert phone.post("/api/field/login", json={"code": code}).status_code == 200
    assert phone.get("/api/cases").status_code == 401


def test_favicon_served(client):
    r = client.get("/favicon.ico")
    assert r.status_code == 200 and r.headers["content-type"].startswith("image/svg+xml")
