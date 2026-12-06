"""Telegram Bot API client (https://core.telegram.org/bots/api). Free, no message templates, and
it works from a laptop with no public address: RingFence long-polls getUpdates instead of
receiving webhooks.

The bot token is part of every request URL, so URLs are never logged, recorded or put in errors.
"""

from __future__ import annotations

import os

from ringfence.clients.http import ExternalAPIError, HttpClient, require

API = "https://api.telegram.org/bot{token}/{method}"
MAX_TEXT = 4096  # Telegram's limit for one message

__all__ = ["ExternalAPIError", "configured", "get_me", "get_updates", "send_message"]


def configured() -> bool:
    return bool(os.getenv("TELEGRAM_BOT_TOKEN", "").strip())


def _check(body):
    require(isinstance(body, dict) and body.get("ok") is True, "telegram", "response not ok")


def _call(method: str, payload: dict, *, client: HttpClient | None = None, timeout_s: float = 15) -> dict:
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    if not token:
        raise ExternalAPIError("telegram", "TELEGRAM_BOT_TOKEN is not set")
    c = client or HttpClient("telegram", mode="live", timeout_s=timeout_s, max_attempts=2)
    try:
        body = c.request(
            "POST",
            API.format(token=token, method=method),
            json_body=payload,
            validate=_check,
            record_key_payload=[method],  # never the token
        )
    except ExternalAPIError as e:
        raise ExternalAPIError("telegram", str(e).replace(token, "<token>"), e.retryable) from None
    return body["result"]


def get_me(*, client: HttpClient | None = None) -> dict:
    return _call("getMe", {}, client=client)


def get_updates(offset: int | None, *, wait_s: int = 25, client: HttpClient | None = None) -> list[dict]:
    """Long poll: returns as soon as a message arrives, or empty after wait_s seconds."""
    payload: dict = {"timeout": wait_s, "allowed_updates": ["message"]}
    if offset is not None:
        payload["offset"] = offset
    return _call("getUpdates", payload, client=client, timeout_s=wait_s + 10)


def send_message(chat_id: str, text: str, *, client: HttpClient | None = None) -> str:
    """Plain text (no parse_mode), so nothing in a message can be read as markup."""
    res = _call(
        "sendMessage",
        {"chat_id": chat_id, "text": text[:MAX_TEXT], "disable_web_page_preview": True},
        client=client,
    )
    return str(res.get("message_id", ""))
