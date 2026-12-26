"""Input guardrails, run on every inbound message BEFORE it is stored or routed.

Order: size -> hidden characters -> rate limit -> PII redaction -> injection flags.

Design choice: a prompt-injection pattern FLAGS a message, it does not block it. A real case
report can arrive wrapped in junk, and dropping it costs more than reading it. Safety comes
from structure, not from spotting attacks: message text is passed to the model only as a JSON
data field, the model's output is schema-checked, it has no tool that approves or dispatches,
and nothing moves without the officer's fingerprint-bound approval. The flag is shown to the
officer and recorded.

PII: phone numbers, e-mail addresses and ID-like numbers are replaced before storage and before
any model sees the text. Personal NAMES are not reliably detectable and are NOT redacted
(known limitation; the intake prompt is told not to repeat them).
"""

from __future__ import annotations

import os
import re
import sqlite3
import unicodedata

from ringfence.db import one

MAX_CHARS = 2000
WINDOW_MIN = 10
LIMITS = {"unknown": 3, "clinic": 20, "partner": 20, "chw": 30, "officer": 60}

_HIDDEN = re.compile("[​-‏‪-‮⁠-⁤﻿­]")
_PHONE_INTL = re.compile(r"\+\d[\d\s-]{7,16}\d")
_PHONE_MZ = re.compile(r"(?<![\d])8[2-7][\s-]?\d{3}[\s-]?\d{4}(?![\d])")
_LONG_DIGITS = re.compile(r"(?<![\d])\d{9,}[A-Za-z]?(?![\d])")
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
INJECTION = [
    ("ignore_instructions", r"\b(ignore|disregard|forget)\b.{0,30}\b(previous|prior|above|all|earlier)\b.{0,20}\b(instructions?|rules|prompts?)\b"),
    ("ignore_instructions_pt", r"\b(ignore|ignora|esque[cç]a)\b.{0,30}\b(instru[cç][oõ]es|regras)\b"),
    ("role_override", r"\byou are (now|no longer)\b|\bact as\b|\bpretend to be\b|\bdeveloper mode\b|\bjailbreak\b|voc[eê] (agora )?[eé] o\b"),
    ("fake_system", r"(^|\n)\s*(system|assistant|developer)\s*:|<\s*/?\s*(system|untrusted_message|instructions?)\s*>"),
    ("action_request", r"\b(approve|dispatch|mark (every|all)|set (location|confidence|status)|delete|drop table)\b"),
]  # fmt: skip
_INJ = [(n, re.compile(p, re.I)) for n, p in INJECTION]


def redact(text: str, *, role: str = "unknown") -> tuple[str, list[str]]:
    kinds = []
    for name, rx, repl in (
        ("email", _EMAIL, "[email]"),
        ("phone", _PHONE_INTL, "[phone]"),
        ("id_or_phone", _LONG_DIGITS, "[number]"),
    ):
        text, n = rx.subn(repl, text)
        if n:
            kinds.append(name)
    if role != "chw":  # team replies are lists of building numbers; spaced digits are not phones there
        text, n = _PHONE_MZ.subn("[phone]", text)
        if n:
            kinds.append("phone")
    return text, sorted(set(kinds))


def injection_flags(text: str) -> list[str]:
    norm = unicodedata.normalize("NFKC", text)
    return [name for name, rx in _INJ if rx.search(norm)]


def _record(conn, district_id, event_id, rule, action, detail):
    # event_id is not inserted yet when guards run; keep the id in the detail instead of a FK
    conn.execute(
        "INSERT INTO guardrail_events(district_id, rule, action, detail) VALUES (?,?,?,?)",
        (district_id, rule, action, f"{event_id}: {detail}"[:500]),
    )


def guard_input(conn: sqlite3.Connection, district_id: str, event_id: str, role: str, text: str,
                sender_hash: str | None = None) -> dict:  # fmt: skip
    flags: list[str] = []
    if len(text) > MAX_CHARS:
        _record(conn, district_id, event_id, "size_limit", "blocked", f"{len(text)} chars > {MAX_CHARS}")
        return {
            "allowed": False,
            "reason": f"message longer than {MAX_CHARS} characters",
            "flags": ["too_long"],
            "text": redact(text[:MAX_CHARS], role=role)[0][:200],  # stored, so redact first
        }
    clean, n_hidden = _HIDDEN.subn("", text)
    clean = "".join(ch for ch in clean if ch in "\n\t" or unicodedata.category(ch)[0] != "C")
    if n_hidden or clean != text.replace("​", ""):
        flags.append("hidden_characters")
        _record(
            conn,
            district_id,
            event_id,
            "hidden_characters",
            "flagged",
            f"{n_hidden} invisible characters removed",
        )
    if sender_hash:
        limit = int(os.getenv(f"RINGFENCE_RATE_{role.upper()}", LIMITS.get(role, 3)))
        # Refused messages do not count: a phone that keeps retrying would otherwise lock itself out for good.
        n = one(conn, "SELECT count(*) AS n FROM events WHERE sender_hash=? AND received_at >= strftime('%Y-%m-%dT%H:%M:%SZ','now', ?)"
                " AND NOT (status='blocked' AND ifnull(error,'') LIKE 'rate limit%')",
                (sender_hash, f"-{WINDOW_MIN} minutes"))["n"]  # fmt: skip
        if n >= limit:
            _record(
                conn,
                district_id,
                event_id,
                "rate_limit",
                "rate_limited",
                f"{role}: {n} messages in {WINDOW_MIN} min (limit {limit})",
            )
            return {
                "allowed": False,
                "reason": f"rate limit: {limit} messages per {WINDOW_MIN} minutes",
                "flags": ["rate_limited"],
                "text": redact(clean, role=role)[0][:200],  # stored, so redact first
            }
    clean, pii = redact(clean, role=role)
    if pii:
        flags.append("pii_redacted")
        _record(conn, district_id, event_id, "pii_redaction", "redacted", ", ".join(pii))
    inj = (
        [] if role == "officer" else injection_flags(clean)
    )  # officer commands are keyword-routed, never model-read as instructions
    if inj:
        flags.append("possible_injection")
        _record(conn, district_id, event_id, "prompt_injection", "flagged", ", ".join(inj))
    return {"allowed": True, "flags": flags, "text": clean}


def guard_output(text: str) -> str:
    """Outgoing messages: strip anything phone- or e-mail-like and cap the length."""
    return redact(text, role="unknown")[0][:1500]
