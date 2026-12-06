"""Twilio WhatsApp sandbox client. Sends ONLY to the single allow-listed number
(TWILIO_OFFICER_TO, your own phone that joined the sandbox). Trial accounts can only message
verified numbers anyway; this check makes the rule explicit in code.
"""

from __future__ import annotations

import os
import re

from ringfence.clients.http import ExternalAPIError, HttpClient, require

API = "https://api.twilio.com/2010-04-01/Accounts/{sid}/Messages.json"
E164 = re.compile(r"^\+[1-9]\d{6,14}$")

__all__ = ["ExternalAPIError", "configured", "send_whatsapp"]


def configured() -> bool:
    return all(os.getenv(k) for k in ("TWILIO_ACCOUNT_SID", "TWILIO_AUTH_TOKEN", "TWILIO_WHATSAPP_FROM"))


def _check(body):
    require(isinstance(body, dict) and "sid" in body, "twilio", "missing message sid")


def send_whatsapp(to: str, body: str, *, client: HttpClient | None = None) -> str:
    if not configured():
        raise ExternalAPIError("twilio", "not configured")
    allowed = os.getenv("TWILIO_OFFICER_TO", "")
    if not E164.match(to) or to != allowed:
        raise ExternalAPIError("twilio", "recipient is not the allow-listed number")
    sid = os.environ["TWILIO_ACCOUNT_SID"]
    c = client or HttpClient("twilio", mode="live", timeout_s=15, max_attempts=2)
    res = c.request(
        "POST",
        API.format(sid=sid),
        data={"From": os.environ["TWILIO_WHATSAPP_FROM"], "To": f"whatsapp:{to}", "Body": body[:1600]},
        auth=(sid, os.environ["TWILIO_AUTH_TOKEN"]),
        validate=_check,
        record_key_payload=["whatsapp", len(body)],
    )
    return res["sid"]
