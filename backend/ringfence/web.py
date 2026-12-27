"""Cross-cutting HTTP concerns: request IDs, structured logs, error format, auth, pagination."""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import secrets
import sqlite3
import time
import uuid
from collections.abc import Iterator
from contextvars import ContextVar

from fastapi import Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware

from ringfence.config import load_settings
from ringfence.db import connect, get_setting, one, set_setting

request_id_var: ContextVar[str] = ContextVar("request_id", default="-")
log = logging.getLogger("ringfence")


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        base = {
            "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(record.created)),
            "level": record.levelname,
            "msg": record.getMessage(),
            "request_id": request_id_var.get(),
        }
        base.update(getattr(record, "extra_fields", {}))
        return json.dumps(base)


def setup_logging() -> None:
    h = logging.StreamHandler()
    h.setFormatter(JsonFormatter())
    log.handlers[:] = [h]
    log.setLevel(logging.INFO)
    log.propagate = False


class RequestContext(BaseHTTPMiddleware):
    """Assigns a request ID (or accepts a sane incoming one), times the request, logs one line."""

    async def dispatch(self, request: Request, call_next):
        incoming = request.headers.get("X-Request-ID", "")
        rid = incoming if incoming.isalnum() and len(incoming) <= 64 else uuid.uuid4().hex[:16]
        token = request_id_var.set(rid)
        request.state.request_id = rid  # still there for the crash handler, which runs outside this one
        t0 = time.perf_counter()
        try:
            response = await call_next(request)
        finally:
            request_id_var.reset(token)
        ms = round((time.perf_counter() - t0) * 1000, 1)
        response.headers["X-Request-ID"] = rid
        request.app.state.metrics.observe(request.url.path, response.status_code, ms)
        log.info(
            "request",
            extra={
                "extra_fields": {
                    "request_id": rid,
                    "method": request.method,
                    "path": request.url.path,
                    "status": response.status_code,
                    "ms": ms,
                }
            },
        )
        return response


def error_body(code: str, message: str, status: int) -> JSONResponse:
    return JSONResponse(
        {"error": {"code": code, "message": message, "request_id": request_id_var.get()}}, status_code=status
    )


def api_error(status: int, code: str, message: str) -> HTTPException:
    return HTTPException(status_code=status, detail={"code": code, "message": message})


# ---- DB per request ----------------------------------------------------------------------------


def get_db() -> Iterator[sqlite3.Connection]:
    conn = connect(load_settings().db_path)
    try:
        yield conn
    finally:
        conn.close()


# ---- auth (demo-grade, swappable) --------------------------------------------------------------
# One officer account for the demo. Swap `current_user` for real auth (OIDC, etc.) without
# touching routes: every protected route depends only on this function.

COOKIE = "rf_session"


def _secret() -> bytes:
    return os.getenv("RINGFENCE_SESSION_SECRET", "demo-session-secret").encode()


OFFICER_SESSION_S = 12 * 3600
LOGOUT_KEY = "officer_logged_out_ms"  # officer tokens issued before this moment stop working


def _sign(payload: str) -> str:
    return hmac.new(_secret(), payload.encode(), hashlib.sha256).hexdigest()[:32]


def make_session(user_id: str) -> str:
    """user_id.issued_ms.nonce.signature: a fresh token per sign-in, so it can expire and be revoked."""
    payload = f"{user_id}.{int(time.time() * 1000)}.{secrets.token_hex(6)}"
    return f"{payload}.{_sign(payload)}"


def read_session(value: str | None, max_age_s: int = OFFICER_SESSION_S, not_before_ms: int = 0) -> str | None:
    parts = (value or "").split(".")
    if len(parts) != 4:
        return None
    user_id, issued, _nonce, sig = parts
    if not hmac.compare_digest(sig, _sign(".".join(parts[:3]))) or not issued.isdigit():
        return None
    age_ms = time.time() * 1000 - int(issued)
    if age_ms > max_age_s * 1000 or int(issued) <= not_before_ms:
        return None
    return user_id


def officer_logout(conn: sqlite3.Connection) -> None:
    """One officer account: logging out ends every officer session issued so far (all browsers)."""
    set_setting(conn, LOGOUT_KEY, str(int(time.time() * 1000)))


# Officer log-in attempts: wrong passwords per client address (in-process, single worker).
LOGIN_FAILS: dict[str, list[float]] = {}
MAX_LOGIN_FAILS, LOGIN_FAIL_WINDOW_S = 10, 600


def login_allowed(ip: str) -> bool:
    t = time.monotonic()
    LOGIN_FAILS[ip] = [f for f in LOGIN_FAILS.get(ip, []) if t - f < LOGIN_FAIL_WINDOW_S]
    if not LOGIN_FAILS[ip]:
        del LOGIN_FAILS[ip]  # keep the table small
        return True
    return len(LOGIN_FAILS[ip]) < MAX_LOGIN_FAILS


def login_failed(ip: str) -> None:
    LOGIN_FAILS.setdefault(ip, []).append(time.monotonic())


def check_password(password: str) -> bool:
    expected = os.getenv("RINGFENCE_DEMO_PASSWORD", "ringfence-demo")
    return hmac.compare_digest(password.encode(), expected.encode())


def current_user(request: Request, db: sqlite3.Connection = Depends(get_db)) -> dict:
    token = request.cookies.get(COOKIE)
    auth = request.headers.get("Authorization", "")
    if auth.startswith("Bearer "):
        token = auth[7:]
    uid = (
        read_session(token, OFFICER_SESSION_S, int(get_setting(db, LOGOUT_KEY, "0") or 0)) if token else None
    )
    user = (
        one(db, "SELECT id, name, role, district_id FROM people WHERE id=? AND deleted_at IS NULL", (uid,))
        if uid
        else None
    )
    if user is None:
        raise api_error(401, "unauthenticated", "log in first on /console.html")
    if user["role"] != "officer":  # console and API are officer-only; teams use the field app
        raise api_error(403, "forbidden", "this needs the district officer")
    return user


def page(limit: int = 50, offset: int = 0) -> dict:
    if not 1 <= limit <= 500 or not 0 <= offset <= 1_000_000_000:  # SQLite integers are 64-bit
        raise api_error(422, "bad_pagination", "limit must be 1-500 and offset 0-1000000000")
    return {"limit": limit, "offset": offset}
