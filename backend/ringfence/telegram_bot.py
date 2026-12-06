"""Telegram as a real phone channel, both ways, with no public web address needed.

Who can talk to the bot:
  - The public (e.g. a judge scanning the "Report a case" QR): /start r_<district> shows the
    privacy notice; after that, each message is a case report (role "unknown") for that district.
    Replies go only to that chat.
  - Staff (the officer, team leaders): the logged-in officer makes a one-time link code
    (10 minutes, single use, only its hash is stored). /start l_<code> binds the chat to that
    person. From then on the chat acts as that person: the officer can approve with
    "APPROVE <code>", a team leader can send DONE/LOCKED/SICK replies.
Commands: /start, /help, /stop (no more messages to this chat).
Every message goes through the same inbound.receive() as the console's simulated phone:
guardrails, rate limit, agents, audit. Nothing here bypasses them.

Receiving uses long polling (getUpdates) in one background thread, so it works on a laptop.
Only one process may poll a bot token: set RINGFENCE_TELEGRAM_POLL=0 on any second server.
"""

from __future__ import annotations

import hashlib
import io
import logging
import os
import re
import secrets
import threading
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from ringfence import channels, i18n, inbound
from ringfence.clients import telegram
from ringfence.clients.http import ExternalAPIError
from ringfence.config import load_settings
from ringfence.db import connect, get_setting, now, one, rows, set_setting
from ringfence.web import api_error, current_user, get_db

log = logging.getLogger("ringfence")
router = APIRouter(prefix="/api/telegram", tags=["telegram"])

LINK_TTL_MIN = 10
_START = re.compile(r"^/start(?:@\w+)?(?:\s+(\S+))?\s*$", re.I)
_CMD = re.compile(r"^/(help|stop)(?:@\w+)?\s*$", re.I)


def _code_hash(code: str) -> str:
    salt = os.getenv("RINGFENCE_HASH_SALT", "demo-salt-change-me")
    return hashlib.sha256(f"{salt}:tglink:{code.upper()}".encode()).hexdigest()


def _district(conn, district_id: str) -> dict | None:
    return one(conn, "SELECT id, name, language FROM districts WHERE id=?", (district_id,))


def _send(conn, district_id: str, chat_id: str, party: str, body: str) -> None:
    res = channels.send(party, body, telegram_chat=chat_id)
    conn.execute(
        "INSERT INTO messages(id, district_id, direction, channel, party, body, status) VALUES (?,?,?,?,?,?,?)",
        (f"msg_{secrets.token_hex(6)}", district_id, "out", res["channel"], party, body, res["status"]),
    )


def _start(conn, chat_id: str, arg: str | None) -> dict:
    link = one(conn, "SELECT * FROM telegram_links WHERE chat_id=?", (chat_id,))
    if arg and arg.lower().startswith("l_"):  # staff link code
        code = arg[2:]
        row = one(
            conn,
            "SELECT * FROM telegram_link_codes WHERE code_hash=? AND used_at IS NULL AND expires_at > ?",
            (_code_hash(code), now()),
        )
        lang = i18n.district_lang(conn, row["district_id"]) if row else "en"
        if row is None:
            _send(conn, link["district_id"] if link else _default_district(conn), chat_id, "Telegram user",
                  i18n.t(lang, "tg_link_bad"))  # fmt: skip
            return {"status": "link_rejected"}
        person = one(conn, "SELECT id, name, district_id FROM people WHERE id=? AND deleted_at IS NULL",
                     (row["person_id"],))  # fmt: skip
        if person is None:
            _send(conn, row["district_id"], chat_id, "Telegram user", i18n.t(lang, "tg_link_bad"))
            return {"status": "link_rejected"}
        conn.execute("UPDATE telegram_link_codes SET used_at=? WHERE code_hash=?", (now(), row["code_hash"]))
        conn.execute("DELETE FROM telegram_links WHERE person_id=? OR chat_id=?", (person["id"], chat_id))
        conn.execute(
            "INSERT INTO telegram_links(chat_id, district_id, person_id, notice_at) VALUES (?,?,?,?)",
            (chat_id, person["district_id"], person["id"], now()),
        )
        d = _district(conn, person["district_id"])
        _send(conn, person["district_id"], chat_id, person["name"],
              i18n.t(lang, "tg_linked", name=person["name"], district=d["name"]))  # fmt: skip
        return {"status": "linked", "person_id": person["id"]}
    did = None
    if arg and arg.lower().startswith("r_") and _district(conn, arg[2:]):
        did = arg[2:]
    did = did or (link["district_id"] if link else _default_district(conn))
    if link and link["notice_at"] and not link["stopped_at"] and link["notice_at"] > _ago(30):
        return {"status": "notice_recent"}  # /start spam: the notice was just sent
    if link and link["person_id"]:  # staff chat: /start just re-opens it
        conn.execute("UPDATE telegram_links SET stopped_at=NULL WHERE chat_id=?", (chat_id,))
        return {"status": "resumed"}
    conn.execute(
        "INSERT INTO telegram_links(chat_id, district_id, notice_at) VALUES (?,?,?) ON CONFLICT(chat_id) DO UPDATE"
        " SET district_id=excluded.district_id, notice_at=excluded.notice_at, stopped_at=NULL",
        (chat_id, did, now()),
    )
    d = _district(conn, did)
    _send(conn, did, chat_id, "Telegram reporter", i18n.t(d["language"], "tg_notice", district=d["name"]))
    return {"status": "notice_sent", "district_id": did}


def _ago(seconds: int) -> str:
    return (datetime.now(UTC) - timedelta(seconds=seconds)).strftime("%Y-%m-%dT%H:%M:%SZ")


def _default_district(conn) -> str:
    return get_setting(conn, "active_district", "munhava") or "munhava"


def handle_update(conn, update: dict) -> dict:
    """One Telegram update -> at most one inbound event. Returns what happened (for tests/logs)."""
    msg = update.get("message") or {}
    chat = msg.get("chat") or {}
    if chat.get("type") != "private" or "id" not in chat:
        return {"status": "ignored", "reason": "only private chats"}
    chat_id = str(chat["id"])
    text = (msg.get("text") or "").strip()
    if msg.get("location") and not text:  # a shared pin becomes coordinates text
        loc = msg["location"]
        text = f"Location pin: {loc.get('latitude'):.6f}, {loc.get('longitude'):.6f}"
    if not text:
        return {"status": "ignored", "reason": "no text"}
    channels._telegram["last_in"] = now()

    m = _START.match(text)
    if m:
        return _start(conn, chat_id, m.group(1))
    link = one(conn, "SELECT * FROM telegram_links WHERE chat_id=?", (chat_id,))
    cmd = _CMD.match(text)
    if cmd and cmd.group(1).lower() == "stop":
        if link:
            lang = i18n.district_lang(conn, link["district_id"])
            _send(conn, link["district_id"], chat_id, "Telegram user", i18n.t(lang, "tg_stopped"))
            conn.execute("UPDATE telegram_links SET stopped_at=? WHERE chat_id=?", (now(), chat_id))
        return {"status": "stopped"}
    if link and link["stopped_at"] and link["notice_at"]:
        if link["person_id"]:  # staff chat: writing again re-opens it, and this message still counts
            conn.execute("UPDATE telegram_links SET stopped_at=NULL WHERE chat_id=?", (chat_id,))
            link = {**link, "stopped_at": None}
        else:  # public chat: say so instead of dropping the message silently
            _send(conn, link["district_id"], chat_id, "Telegram user",
                  i18n.t(i18n.district_lang(conn, link["district_id"]), "tg_stopped"))  # fmt: skip
            return {"status": "stopped", "reason": "send /start first"}
    if link is None or not link["notice_at"]:
        # Never store a report from someone who has not seen the privacy notice.
        return _start(conn, chat_id, None)
    if cmd and cmd.group(1).lower() == "help":
        _send(conn, link["district_id"], chat_id, "Telegram user",
              i18n.t(i18n.district_lang(conn, link["district_id"]), "tg_help"))  # fmt: skip
        return {"status": "help_sent"}

    ext = f"{chat_id}:{msg.get('message_id', update.get('update_id'))}"
    if link["person_id"]:
        person = one(conn, "SELECT id, district_id FROM people WHERE id=? AND deleted_at IS NULL",
                     (link["person_id"],))  # fmt: skip
        if person is None:
            return {"status": "ignored", "reason": "linked person no longer exists"}
        return inbound.receive(conn, person["district_id"], channel="telegram", sender_id=person["id"],
                               text=text, external_id=ext, synthetic=False)  # fmt: skip
    token = inbound.reply_chat.set(chat_id)
    try:
        return inbound.receive(conn, link["district_id"], channel="telegram", sender_key=f"telegram:{chat_id}",
                               text=text, external_id=ext, synthetic=False)  # fmt: skip
    finally:
        inbound.reply_chat.reset(token)


# ---- background long-poll ------------------------------------------------------------------------

_thread: threading.Thread | None = None
_stop = threading.Event()


def _loop() -> None:
    db_path = load_settings().db_path
    backoff = 2.0
    try:
        me = telegram.get_me()
        channels._telegram["bot"] = me.get("username")
    except ExternalAPIError as e:
        channels._telegram.update(ok=False, error=str(e)[:160])
        log.warning("telegram getMe failed: %s", e)
    while not _stop.is_set():
        conn = connect(db_path)
        try:
            off = get_setting(conn, "telegram_offset")
            updates = telegram.get_updates(int(off) if off else None, wait_s=25)
            channels._telegram["polling"] = True
            for u in updates:
                set_setting(conn, "telegram_offset", str(u["update_id"] + 1))  # never re-handle one
                try:
                    handle_update(conn, u)
                except Exception:
                    log.exception("telegram update failed")
            backoff = 2.0
        except ExternalAPIError as e:
            channels._telegram.update(polling=False, ok=False, error=str(e)[:160])
            log.warning("telegram poll failed: %s", e)
            _stop.wait(backoff)
            backoff = min(60.0, backoff * 2)
        finally:
            conn.close()


def start_polling() -> bool:
    global _thread
    if not telegram.configured() or os.getenv("RINGFENCE_TELEGRAM_POLL", "1") == "0":
        return False
    if _thread and _thread.is_alive():
        return True
    _stop.clear()
    _thread = threading.Thread(target=_loop, name="telegram-poll", daemon=True)
    _thread.start()
    return True


def stop_polling() -> None:
    _stop.set()


# ---- console API -------------------------------------------------------------------------------


class LinkIn(BaseModel):
    person_id: str


def _bot_username() -> str:
    name = channels._telegram.get("bot")
    if not name and telegram.configured():
        try:
            name = telegram.get_me().get("username")
            channels._telegram["bot"] = name
        except ExternalAPIError as e:
            raise api_error(502, "telegram_unreachable", str(e)) from None
    if not name:
        raise api_error(409, "telegram_not_configured", "set TELEGRAM_BOT_TOKEN in .env and restart")
    return name


def _qr_svg(url: str) -> str:
    import segno

    buf = io.BytesIO()
    segno.make(url, error="m").save(buf, kind="svg", scale=6, border=2, dark="#111", light="#fff")
    return buf.getvalue().decode()


@router.get("")
def status(db=Depends(get_db), user=Depends(current_user)):
    did = user["district_id"]
    people_ = rows(
        db,
        "SELECT p.id, p.name, p.role, t.name AS team, l.linked_at, l.stopped_at FROM people p"
        " LEFT JOIN teams t ON t.leader_id=p.id LEFT JOIN telegram_links l ON l.person_id=p.id"
        " WHERE p.district_id=? AND p.role IN ('officer','chw') AND p.deleted_at IS NULL ORDER BY p.role DESC, p.id",
        (did,),
    )
    reporters = one(
        db,
        "SELECT COUNT(*) AS n FROM telegram_links WHERE district_id=? AND person_id IS NULL AND stopped_at IS NULL",
        (did,),
    )["n"]
    cap = channels.capabilities()["telegram"]
    return {
        "configured": telegram.configured(),
        "status": cap["status"],
        "bot": cap["bot"],
        "receiving": cap["receiving"],
        "last_message_in": cap["last_message_in"],
        "people": people_,  # never chat ids
        "public_reporters": reporters,
    }


@router.get("/report-qr")
def report_qr(db=Depends(get_db), user=Depends(current_user)):
    """QR for the public: opens the bot with this district's report flow."""
    url = f"https://t.me/{_bot_username()}?start=r_{user['district_id']}"
    return {"url": url, "svg": _qr_svg(url)}


@router.post("/link", status_code=201)
def make_link(body: LinkIn, db=Depends(get_db), user=Depends(current_user)):
    p = one(
        db,
        "SELECT id, name, role FROM people WHERE id=? AND district_id=? AND role IN ('officer','chw') AND deleted_at IS NULL",
        (body.person_id, user["district_id"]),
    )
    if p is None:
        raise api_error(404, "not_found", "no officer or team leader with that id in this district")
    code = secrets.token_hex(5).upper()  # 40 bits, single use, 10 minutes
    expires = (datetime.now(UTC) + timedelta(minutes=LINK_TTL_MIN)).strftime("%Y-%m-%dT%H:%M:%SZ")
    db.execute(
        "INSERT INTO telegram_link_codes(code_hash, person_id, district_id, created_by, expires_at) VALUES (?,?,?,?,?)",
        (_code_hash(code), p["id"], user["district_id"], user["id"], expires),
    )
    url = f"https://t.me/{_bot_username()}?start=l_{code}"
    return {"person": p["name"], "url": url, "svg": _qr_svg(url), "expires_at": expires}


@router.delete("/link/{person_id}")
def unlink(person_id: str, db=Depends(get_db), user=Depends(current_user)):
    n = db.execute(
        "DELETE FROM telegram_links WHERE person_id=? AND person_id IN (SELECT id FROM people WHERE district_id=?)",
        (person_id, user["district_id"]),
    ).rowcount
    return {"unlinked": n}


def poll_once_for_tests(conn, updates: list[dict]) -> list[dict]:
    """Handle a list of updates exactly as the poller would (no network)."""
    out = []
    for u in updates:
        set_setting(conn, "telegram_offset", str(u["update_id"] + 1))
        out.append(handle_update(conn, u))
    return out
