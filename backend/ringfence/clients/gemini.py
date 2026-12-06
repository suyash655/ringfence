"""Gemini REST client (generateContent with a JSON response schema).

STATUS: the live path is written against Google's public REST docs but is UNVERIFIED in this
build (no API key was available). Verify before relying on it:
  - endpoint  POST https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent
  - auth      header x-goog-api-key
  - JSON mode generationConfig.responseMimeType = application/json + responseSchema
  - model     GEMINI_MODEL (default below) must exist on your key's free tier
Record mode saves responses (keyed by model + prompt + schema hash, never the key) so a judge
demo can replay them offline.
"""

from __future__ import annotations

import hashlib
import json
import os

from ringfence.clients.http import ExternalAPIError, HttpClient, require

BASE = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
DEFAULT_MODEL = "gemini-2.5-flash"  # verify availability on the free tier


def configured() -> bool:
    return bool(os.getenv("GEMINI_API_KEY"))


def model_name() -> str:
    return os.getenv("GEMINI_MODEL", DEFAULT_MODEL)


def _check(body):
    require(isinstance(body, dict), "gemini", "not an object")
    cands = body.get("candidates") or []
    require(bool(cands), "gemini", f"no candidates (promptFeedback={body.get('promptFeedback')})")
    parts = (cands[0].get("content") or {}).get("parts") or []
    require(bool(parts) and "text" in parts[0], "gemini", "no text part")


def generate_json(system: str, user: str, schema: dict, *, mode: str = "live", temperature: float = 0.1,
                  client: HttpClient | None = None, timeout_s: float = 30.0) -> tuple[dict, dict]:  # fmt: skip
    """Returns (parsed_json, usage). Raises ExternalAPIError on transport, HTTP or non-JSON output."""
    if mode in ("live", "record") and not configured():
        raise ExternalAPIError("gemini", "GEMINI_API_KEY not set")
    model = model_name()
    body = {
        "systemInstruction": {"parts": [{"text": system}]},
        "contents": [{"role": "user", "parts": [{"text": user}]}],
        "generationConfig": {
            "temperature": temperature,
            "responseMimeType": "application/json",
            "responseSchema": schema,
        },
    }
    key_payload = hashlib.sha256(
        json.dumps([model, system, user, schema], sort_keys=True).encode()
    ).hexdigest()
    c = client or HttpClient("gemini", mode=mode, timeout_s=timeout_s, max_attempts=3)
    headers = {"x-goog-api-key": os.getenv("GEMINI_API_KEY", ""), "Content-Type": "application/json"}
    res = c.request(
        "POST",
        BASE.format(model=model),
        json_body=body,
        headers=headers,
        validate=_check,
        record_key_payload=key_payload,
    )
    text = res["candidates"][0]["content"]["parts"][0]["text"]
    try:
        parsed = json.loads(text)
    except ValueError as e:
        raise ExternalAPIError("gemini", "model output is not valid JSON") from e
    um = res.get("usageMetadata") or {}
    usage = {
        "tokens_in": int(um.get("promptTokenCount", 0)),
        "tokens_out": int(um.get("candidatesTokenCount", 0)),
        "model": model,
    }
    return parsed, usage
