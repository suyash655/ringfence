"""Telegram channel, offline: updates are fed in exactly as the poller would; sends are captured.
No network, no real bot token."""

import pytest
from conftest import CENTER

from ringfence import approvals, channels, telegram_bot
from ringfence.agents import intake
from ringfence.clients import telegram
from ringfence.db import one, rows

_n = iter(range(1, 10_000))


def upd(chat, text):
    i = next(_n)
    return {
        "update_id": i,
        "message": {"message_id": i, "chat": {"id": chat, "type": "private"}, "text": text},
    }


@pytest.fixture
def bot(monkeypatch):
    sent = []
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123:TEST")
    monkeypatch.setattr(telegram, "send_message", lambda chat, text, **k: sent.append((chat, text)) or "1")
    monkeypatch.setattr(telegram, "get_me", lambda **k: {"username": "ringfence_test_bot"})
    monkeypatch.setattr(
        intake, "geocode", lambda *a, **k: {"found": False, "precise": False, "reason": "offline"}
    )
    monkeypatch.setattr(
        channels, "_telegram", {"ok": None, "error": None, "bot": None, "last_in": None, "polling": False}
    )
    return sent


def test_public_report_needs_notice_then_becomes_a_case(conn, bot):
    n0 = one(conn, "SELECT COUNT(*) AS n FROM cases")["n"]
    # A message before /start is NOT stored: the privacy notice comes first.
    telegram_bot.poll_once_for_tests(conn, [upd(501, "child vomiting near the market")])
    assert one(conn, "SELECT COUNT(*) AS n FROM events WHERE channel='telegram'")["n"] == 0
    assert bot and bot[-1][0] == "501" and "Privacy" in bot[-1][1]  # English by default
    out = telegram_bot.poll_once_for_tests(
        conn, [upd(501, "Meu filho de 6 anos tem diarreia aquosa e vómitos, perto do mercado da Munhava")]
    )[0]
    assert out["kind"] == "case_report", out
    assert one(conn, "SELECT COUNT(*) AS n FROM cases")["n"] == n0 + 1
    assert bot[-1][0] == "501" and "Case" in bot[-1][1]  # reply went back to the same chat
    ev = one(conn, "SELECT * FROM events WHERE channel='telegram' ORDER BY received_at DESC LIMIT 1")
    assert ev["role"] == "unknown" and ev["synthetic"] == 0
    assert "501" not in ev["sender_hash"]  # chat id only ever stored hashed in events
    assert channels.capabilities()["telegram"]["status"] == "LIVE (linked chats only)"


def test_stop_ends_messages_and_start_shows_notice_again(conn, bot):
    telegram_bot.poll_once_for_tests(conn, [upd(502, "/start r_munhava"), upd(502, "/stop")])
    assert one(conn, "SELECT stopped_at FROM telegram_links WHERE chat_id='502'")["stopped_at"]
    before = len(bot)
    telegram_bot.poll_once_for_tests(conn, [upd(502, "watery diarrhoea, age 30, Rua 12")])
    assert one(conn, "SELECT COUNT(*) AS n FROM events WHERE channel='telegram'")["n"] == 0
    assert len(bot) == before + 1 and "/start" in bot[-1][1]  # told to send /start; report not stored
    telegram_bot.poll_once_for_tests(conn, [upd(502, "/start")])
    assert "Privac" in bot[-1][1]  # /start shows the notice again


def test_officer_links_with_one_time_code_and_approves_from_telegram(client, conn, bot):
    r = client.post("/api/telegram/link", json={"person_id": "p_officer"})
    assert r.status_code == 201, r.text
    url = r.json()["url"]
    assert url.startswith("https://t.me/ringfence_test_bot?start=l_") and "<svg" in r.json()["svg"]
    code = url.split("start=l_")[1]
    assert (
        one(conn, "SELECT COUNT(*) AS n FROM telegram_link_codes WHERE code_hash LIKE ?", (f"%{code}%",))["n"]
        == 0
    )
    assert telegram_bot.poll_once_for_tests(conn, [upd(900, f"/start l_{code}")])[0]["status"] == "linked"
    # the code is single use
    assert (
        telegram_bot.poll_once_for_tests(conn, [upd(901, f"/start l_{code}")])[0]["status"] == "link_rejected"
    )
    assert client.get("/api/telegram").json()["people"][0]["linked_at"]
    assert "chat_id" not in str(client.get("/api/telegram").json())

    for dlat, dlon in ((0, 0), (0.0018, 0.0012)):
        cid = client.post("/api/cases", json={"description": "suspected cholera", "lat": CENTER[0] + dlat,
                                              "lon": CENTER[1] + dlon}).json()["id"]  # fmt: skip
        assert client.post(f"/api/cases/{cid}/ring").status_code == 201
    plan = client.post("/api/plans", json={"time_limit_s": 3, "floor_pct_by_day2": 0}).json()
    assert client.post(f"/api/plans/{plan['id']}/request-approval").status_code == 200
    assert bot[-1][0] == "900" and plan["digest"][:8] in bot[-1][1]  # approval card reached the phone

    out = telegram_bot.poll_once_for_tests(
        conn, [upd(900, f"APPROVE {approvals.approval_code(plan['digest'])}")]
    )[0]
    assert out["status"] == "approved", out
    led = rows(
        conn, "SELECT channel, strength FROM ledger WHERE kind='approved' AND plan_id=?", (plan["id"],)
    )
    assert led == [{"channel": "telegram", "strength": "strong"}]


def test_stranger_cannot_approve(client, conn, bot):
    _ = client  # logged-in fixture builds the app
    telegram_bot.poll_once_for_tests(conn, [upd(777, "/start r_munhava")])
    out = telegram_bot.poll_once_for_tests(conn, [upd(777, "APPROVE ABCDEF")])[0]
    assert out["kind"] == "case_report" and out.get("status") != "approved"
    assert one(conn, "SELECT COUNT(*) AS n FROM ledger WHERE kind='approved'")["n"] == 0


def test_link_needs_officer_session_and_own_district(client, bot):
    from fastapi.testclient import TestClient

    from ringfence.app import app

    assert TestClient(app).post("/api/telegram/link", json={"person_id": "p_officer"}).status_code == 401
    assert client.post("/api/telegram/link", json={"person_id": "p_clinic"}).status_code == 404


def test_group_chats_are_ignored(conn, bot):
    u = upd(1, "/start")
    u["message"]["chat"]["type"] = "group"
    assert telegram_bot.handle_update(conn, u)["status"] == "ignored"
    assert bot == []
