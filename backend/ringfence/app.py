"""RingFence API entry point: middleware, error format, routers, static frontend."""

from __future__ import annotations

import mimetypes
import os
from contextlib import asynccontextmanager
from datetime import UTC, datetime

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException

from ringfence import __version__, a2a_server, agents, channels, reports, scenario, telegram_bot, treatment  # noqa: F401 (agents registers inbound handlers)
from ringfence.api import router
from ringfence.config import REPO_ROOT, load_settings, public_deploy_problems, solver_workers, usable_cpus
from ringfence.db import connect, migrate
from ringfence.districts import router as districts_router
from ringfence.field import router as field_router
from ringfence.metrics import Metrics
from ringfence.outbox import start as start_outbox
from ringfence.outbox import stop as stop_outbox
from ringfence.web import RequestContext, error_body, log, request_id_var, setup_logging

settings = load_settings()
mimetypes.add_type("application/manifest+json", ".webmanifest")  # field app install manifest


@asynccontextmanager
async def lifespan(app: FastAPI):
    setup_logging()
    bad = public_deploy_problems()
    if bad:  # names only; values are never logged
        raise RuntimeError(
            f"RINGFENCE_PUBLIC_DEPLOY=1 but these are unset, demo defaults or too short: {', '.join(bad)}"
        )
    conn = connect(settings.db_path)
    applied = migrate(conn)
    from ringfence.agents.runtime import recover_interrupted

    interrupted = recover_interrupted(conn)
    seeded = None
    if settings.mode == "demo" and os.getenv("RINGFENCE_AUTO_SEED", "1") != "0":
        from ringfence.seed import seed_if_empty

        seeded = seed_if_empty(conn)
    from ringfence.routes.audit import release_held_later

    release_held_later(conn)  # reports saved during a kill-switch pause that a restart cut short
    conn.close()
    if seeded:
        log.info("first start: empty database got the DEMO starting state", extra={"extra_fields": seeded})
    log.info(
        "startup",
        extra={
            "extra_fields": {
                "migrations_applied": applied,
                "mode": settings.mode,
                "runs_interrupted": interrupted,
            }
        },
    )
    if telegram_bot.start_polling():
        log.info("telegram polling started")
    if start_outbox():
        log.info("telegram retry queue started")
    yield
    telegram_bot.stop_polling()
    stop_outbox()


app = FastAPI(title="RingFence API", version=__version__, lifespan=lifespan)
app.state.metrics = Metrics()
app.add_middleware(GZipMiddleware, minimum_size=2048)  # the building layer is ~1 MB of JSON
app.add_middleware(RequestContext)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        o
        for o in os.getenv("RINGFENCE_CORS_ORIGINS", "http://127.0.0.1:8000,http://localhost:8000").split(",")
        if o
    ],
    allow_credentials=True,
    allow_methods=["GET", "POST", "PATCH", "DELETE"],
    allow_headers=["Content-Type", "Authorization", "X-Request-ID"],
)


@app.exception_handler(StarletteHTTPException)
async def http_error(request: Request, exc: StarletteHTTPException):
    if isinstance(exc.detail, dict):
        return error_body(exc.detail.get("code", "error"), exc.detail.get("message", ""), exc.status_code)
    return error_body(
        "not_found" if exc.status_code == 404 else "http_error", str(exc.detail), exc.status_code
    )


@app.exception_handler(RequestValidationError)
async def validation_error(request: Request, exc: RequestValidationError):
    first = exc.errors()[0] if exc.errors() else {}
    where = ".".join(str(p) for p in first.get("loc", []) if p != "body")
    return error_body("invalid_input", f"{where}: {first.get('msg', 'invalid')}", 422)


@app.exception_handler(Exception)
async def unhandled(request: Request, exc: Exception):
    request_id_var.set(getattr(request.state, "request_id", "-"))
    log.exception("unhandled error")
    try:
        conn = connect(settings.db_path)
        conn.execute(
            "INSERT INTO app_errors(request_id, path, error) VALUES (?,?,?)",
            (request_id_var.get(), request.url.path, f"{type(exc).__name__}: {exc}"[:500]),
        )
        conn.close()
    except Exception:  # noqa: S110 (never let error logging raise)
        pass
    return error_body(
        "internal_error", "something went wrong; the error was logged with this request id", 500
    )


@app.get("/health")
def health() -> dict:
    """Liveness plus honest labels: what is real, what is mocked. No secret values."""
    return {
        "status": "ok",
        "version": __version__,
        "mode": settings.mode,
        "data": "SYNTHETIC - demo data only, no real patients",
        "integrations": settings.integrations(),
        "channels": channels.capabilities(),
        "solver_workers": solver_workers(),
        "cpu_count": os.cpu_count(),
        "usable_cpus": round(usable_cpus(), 2),
        "time_utc": datetime.now(UTC).isoformat(timespec="seconds"),
        "commit": build_commit(),
    }


def build_commit() -> str | None:
    """The git commit this server runs, so anyone can see which version is live. Render sets
    RENDER_GIT_COMMIT; other hosts (AWS, docker build --build-arg GIT_COMMIT=...) set
    RINGFENCE_GIT_COMMIT. Only a hex SHA is shown, first 7 characters; anything else is None."""
    for name in ("RINGFENCE_GIT_COMMIT", "RENDER_GIT_COMMIT"):
        sha = os.getenv(name, "").strip().lower()
        if 7 <= len(sha) <= 40 and all(c in "0123456789abcdef" for c in sha):
            return sha[:7]
    return None


app.include_router(router)
app.include_router(districts_router)
app.include_router(field_router)
app.include_router(telegram_bot.router)
app.include_router(reports.router)
app.include_router(treatment.router)
app.include_router(scenario.router)
app.include_router(a2a_server.router)
a2a_server.mount(app)  # A2A agent card + JSON-RPC endpoint (partner agents)


@app.get("/favicon.ico", include_in_schema=False)
def favicon():
    """Pages served by the API itself (daily report, /docs) have no <link rel=icon>; browsers ask here."""
    return FileResponse(REPO_ROOT / "frontend" / "field" / "icon.svg", media_type="image/svg+xml")


# Mounted last so /health and /api routes take precedence.
class Frontend(StaticFiles):
    """Static files that the browser re-checks every time (ETag -> cheap 304), so an updated
    console never runs new JavaScript against a stale stylesheet."""

    def file_response(self, *args, **kwargs):
        resp = super().file_response(*args, **kwargs)
        resp.headers["Cache-Control"] = "no-cache"
        return resp


app.mount("/", Frontend(directory=REPO_ROOT / "frontend", html=True), name="frontend")
