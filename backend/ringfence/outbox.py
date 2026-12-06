"""Retry queue for Telegram messages that failed to send (retries, exponential backoff, dead letters).

A failed send is stored with its chat and text. A background thread tries again after 30 s, 60 s,
2 min, 4 min ... (capped at 15 min). After MAX_ATTEMPTS tries the message is 'dead': it is never
sent, its row in `messages` is marked failed, and the officer sees a warning to phone the team.
A chat that sent /stop in the meantime is never retried.
"""

from __future__ import annotations

import logging
import os
import sqlite3
import threading
import time

from ringfence.clients import telegram
from ringfence.config import load_settings
from ringfence.db import connect, new_id, now, one, rows

log = logging.getLogger("ringfence")

MAX_ATTEMPTS = 5
BASE_DELAY_S = 30.0
MAX_DELAY_S = 900.0
TICK_S = 15.0


def delay_s(attempts: int) -> float:
    """Wait before the next try, after `attempts` failed tries: 30 s, 60 s, 120 s ... up to 15 min."""
    return min(MAX_DELAY_S, BASE_DELAY_S * 2 ** max(0, attempts - 1))


def enqueue(party: str, chat_id: str, body: str, error: str, conn: sqlite3.Connection | None = None) -> str:
    """Keep a failed send for retry. Opens its own connection when none is given."""
    own = conn is None
    c = conn or connect(load_settings().db_path)
    try:
        oid = new_id("obx")
        c.execute(
            "INSERT INTO outbox(id, party, chat_id, body, next_at, last_error) VALUES (?,?,?,?,?,?)",
            (oid, party, str(chat_id), body, time.time() + delay_s(1), error[:300]),
        )
        return oid
    finally:
        if own:
            c.close()


def _mark_message(conn: sqlite3.Connection, row: dict, status: str) -> None:
    # The messages row was written by the caller as channel=telegram, status=queued, same party and text.
    conn.execute(
        "UPDATE messages SET status=? WHERE rowid=(SELECT rowid FROM messages WHERE direction='out'"
        " AND channel='telegram' AND status='queued' AND party=? AND body=? ORDER BY created_at DESC LIMIT 1)",
        (status, row["party"], row["body"]),
    )


def run_due(conn: sqlite3.Connection, *, now_s: float | None = None, send=None) -> dict:
    """Try every pending message whose wait is over. Returns counts of sent / retrying / dead."""
    send = send or telegram.send_message
    t = time.time() if now_s is None else now_s
    out = {"sent": 0, "retrying": 0, "dead": 0}
    due = rows(conn, "SELECT * FROM outbox WHERE status='pending' AND next_at<=? ORDER BY next_at", (t,))
    for r in due:
        stopped = one(conn, "SELECT 1 FROM telegram_links WHERE chat_id=? AND stopped_at IS NULL", (r["chat_id"],)) is None  # fmt: skip
        if stopped:
            err, ok = "chat unlinked or sent /stop; not retried", False
        else:
            try:
                send(r["chat_id"], r["body"])
                ok, err = True, None
            except telegram.ExternalAPIError as e:
                ok, err = False, str(e)[:300]
        if ok:
            conn.execute("UPDATE outbox SET status='sent', updated_at=? WHERE id=?", (now(), r["id"]))
            _mark_message(conn, r, "sent")
            out["sent"] += 1
            continue
        attempts = r["attempts"] + 1
        if stopped or attempts >= MAX_ATTEMPTS:
            conn.execute(
                "UPDATE outbox SET status='dead', attempts=?, last_error=?, updated_at=? WHERE id=?",
                (attempts, err, now(), r["id"]),
            )
            _mark_message(conn, r, "failed")
            log.warning("telegram message to %s gave up after %d tries: %s", r["party"], attempts, err)
            out["dead"] += 1
        else:
            conn.execute(
                "UPDATE outbox SET attempts=?, next_at=?, last_error=?, updated_at=? WHERE id=?",
                (attempts, t + delay_s(attempts), err, now(), r["id"]),
            )
            out["retrying"] += 1
    return out


def summary(conn: sqlite3.Connection) -> dict:
    pending = rows(conn, "SELECT party FROM outbox WHERE status='pending' ORDER BY created_at")
    dead = rows(conn, "SELECT party, last_error FROM outbox WHERE status='dead' ORDER BY updated_at DESC")
    return {"pending": pending, "dead": dead}


# ---- background worker ---------------------------------------------------------------------------

_thread: threading.Thread | None = None
_stop = threading.Event()


def _loop() -> None:
    while not _stop.wait(TICK_S):
        conn = connect(load_settings().db_path)
        try:
            run_due(conn)
        except Exception:
            log.exception("outbox retry pass failed")
        finally:
            conn.close()


def start() -> bool:
    global _thread
    if not telegram.configured() or os.getenv("RINGFENCE_OUTBOX", "1") == "0":
        return False
    if _thread and _thread.is_alive():
        return True
    _stop.clear()
    _thread = threading.Thread(target=_loop, name="outbox-retry", daemon=True)
    _thread.start()
    return True


def stop() -> None:
    _stop.set()
