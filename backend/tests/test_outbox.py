"""Failed Telegram sends are queued, retried with backoff, and given up (dead letter) with a warning."""

import pytest
from tests.test_api import _approved_plan

from ringfence import alerts, outbox
from ringfence.clients import telegram


def _boom(*_a, **_k):
    raise telegram.ExternalAPIError("telegram", "HTTP 502", retryable=True)


@pytest.fixture
def tg_down(conn, monkeypatch):
    """Telegram is configured, every leader has a linked chat, and the Telegram API is down."""
    monkeypatch.setattr(telegram, "configured", lambda: True)
    monkeypatch.setattr(telegram, "send_message", _boom)
    for i, (leader, district) in enumerate(conn.execute("SELECT leader_id, district_id FROM teams WHERE leader_id IS NOT NULL").fetchall()):  # fmt: skip
        conn.execute("INSERT INTO telegram_links(chat_id, district_id, person_id) VALUES (?,?,?)", (f"chat{i}", district, leader))  # fmt: skip


def _dispatch(client, conn):
    plan = _approved_plan(client, conn)
    r = client.post(f"/api/plans/{plan['id']}/dispatch")
    assert r.status_code == 200, r.text
    return plan


def _out(conn, plan_id):
    return [
        r[0]
        for r in conn.execute(
            "SELECT status FROM messages WHERE direction='out' AND channel='telegram' AND plan_id=?",
            (plan_id,),
        )
    ]


def test_backoff_doubles_and_is_capped():
    assert [outbox.delay_s(n) for n in (1, 2, 3, 4)] == [30, 60, 120, 240]
    assert outbox.delay_s(50) == outbox.MAX_DELAY_S


def test_failed_dispatch_is_queued_then_sent_on_retry(client, conn, tg_down):
    plan = _dispatch(client, conn)
    assert set(_out(conn, plan["id"])) == {"queued"}  # not shown as delivered
    pending = conn.execute("SELECT count(*) FROM outbox WHERE status='pending'").fetchone()[0]
    assert pending == len(_out(conn, plan["id"]))
    # not due yet: nothing is tried
    sent = []
    assert outbox.run_due(conn, send=lambda c, b: sent.append(c))["sent"] == 0 and not sent
    # Telegram is back; the wait is over
    res = outbox.run_due(conn, now_s=10**10, send=lambda c, b: sent.append(c))
    assert res["sent"] == pending and len(sent) == pending
    assert set(_out(conn, plan["id"])) == {"sent"}
    ids = {i["id"] for i in alerts.response_warnings(conn, plan["district_id"])["items"]}
    assert not ids & {"messages_dead", "messages_retrying"}


def test_gives_up_after_max_attempts_and_warns(client, conn, tg_down):
    plan = _dispatch(client, conn)
    ids = {i["id"] for i in alerts.response_warnings(conn, plan["district_id"])["items"]}
    assert "messages_retrying" in ids
    for i in range(outbox.MAX_ATTEMPTS):  # each pass is after the previous (growing) wait
        outbox.run_due(conn, now_s=10**10 + i * 10**4, send=_boom)
    assert conn.execute("SELECT count(*) FROM outbox WHERE status<>'dead'").fetchone()[0] == 0
    assert set(_out(conn, plan["id"])) == {"failed"}
    items = {i["id"]: i for i in alerts.response_warnings(conn, plan["district_id"])["items"]}
    assert items["messages_dead"]["level"] == "urgent" and "messages_retrying" not in items


def test_a_stopped_chat_is_not_retried(client, conn, tg_down):
    _dispatch(client, conn)
    conn.execute("UPDATE telegram_links SET stopped_at='2026-12-06T00:00:00Z'")
    sent = []
    res = outbox.run_due(conn, now_s=10**10, send=lambda c, b: sent.append(c))
    assert not sent and res["dead"] > 0 and res["sent"] == 0
