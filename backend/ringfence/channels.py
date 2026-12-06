"""Outbound channel adapters behind one interface: send(recipient, body) -> {channel, status}.

telegram - Telegram bot. Sends to a chat only after that chat was linked: a person linked with a
           one-time code made by the logged-in officer, or a member of the public who opened the
           bot and saw the privacy notice (replies to their own reports only).
whatsapp - Twilio WhatsApp sandbox. Sends only when credentials exist AND the recipient is the
           single allow-listed number (your own phone).
judge    - SIMULATED: the message only appears in the console's simulated phone.
Order: telegram (if the recipient has a linked chat), then whatsapp (officer only), then judge.
A failed Telegram send is put in the retry queue (outbox.py) and returned as status 'queued', so
the record shows the team has NOT been reached yet; other failures fall back to judge.
A channel is shown as LIVE only after a real send was accepted; a refused send shows FAILING.
"""

from __future__ import annotations

import logging
import os
from contextvars import ContextVar

from ringfence import outbox
from ringfence.clients import telegram, twilio

log = logging.getLogger("ringfence")

# Set by the DEMO scenario: scripted synthetic traffic must never reach a real phone.
simulated_only: ContextVar[bool] = ContextVar("simulated_only", default=False)

# Results of real sends in this process. Keys alone are not proof that messages arrive.
_last_whatsapp: dict = {"ok": None, "error": None}
_telegram: dict = {"ok": None, "error": None, "bot": None, "last_in": None, "polling": False}

_HINTS = {
    "21654": "this Twilio account only sends Twilio's fixed templates (error 21654), not RingFence's text",
}


def _status(configured: bool, last: dict, live: str) -> str:
    if not configured:
        return "NOT CONFIGURED"
    if last["ok"] is True:
        return live
    if last["ok"] is False:
        return f"FAILING: {last['error']}"
    return "CONFIGURED, NOT YET PROVEN"


def capabilities() -> dict:
    tg = _status(telegram.configured(), _telegram, "LIVE (linked chats only)")
    return {
        "judge": {"status": "SIMULATED", "max_len": 2000, "can_show_approval_card": True},
        "telegram": {
            "status": tg,
            "max_len": telegram.MAX_TEXT,
            "can_show_approval_card": True,
            "bot": _telegram["bot"],
            "receiving": _telegram["polling"],
            "last_message_in": _telegram["last_in"],
        },
        "whatsapp": {
            "status": _status(twilio.configured(), _last_whatsapp, "LIVE (own phone only)"),
            "max_len": 1600,
            "can_show_approval_card": True,
        },
        "ussd": {"status": "DESIGN-ONLY", "max_len": 182, "can_show_approval_card": False},
        "sms": {"status": "DESIGN-ONLY", "max_len": 160, "can_show_approval_card": False},
    }


def send(
    recipient_name: str, body: str, *, to_officer: bool = False, telegram_chat: str | None = None
) -> dict:
    """telegram_chat is set by the caller only for a linked, not-stopped chat."""
    if simulated_only.get():
        return {"channel": "judge", "status": "simulated"}
    tg_error = None
    if telegram_chat and telegram.configured():
        try:
            mid = telegram.send_message(telegram_chat, body)
            _telegram.update(ok=True, error=None)
            return {"channel": "telegram", "status": "sent", "provider_id": mid}
        except telegram.ExternalAPIError as e:
            log.warning("telegram send failed, queued for retry: %s", e)
            _telegram.update(ok=False, error=str(e)[:160])
            tg_error = str(e)
    if to_officer and twilio.configured() and os.getenv("TWILIO_OFFICER_TO"):
        try:
            sid = twilio.send_whatsapp(os.environ["TWILIO_OFFICER_TO"], body)
            _last_whatsapp.update(ok=True, error=None)
            return {"channel": "whatsapp", "status": "sent", "provider_id": sid}
        except twilio.ExternalAPIError as e:
            log.warning("whatsapp send failed, falling back to judge inbox: %s", e)
            hint = next((h for code, h in _HINTS.items() if code in str(e)), None)
            _last_whatsapp.update(ok=False, error=hint or str(e)[:160])
    if tg_error is not None:
        try:
            oid = outbox.enqueue(recipient_name, telegram_chat, body, tg_error)
            return {"channel": "telegram", "status": "queued", "outbox_id": oid}
        except Exception:
            log.exception("could not queue failed telegram message; showing it in the judge inbox")
    return {"channel": "judge", "status": "simulated"}
