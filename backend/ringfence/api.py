"""REST API. The routes live in ringfence/routes/, one module per area; this module combines them.
Every route except login, the public building map and /health needs the officer session (web.current_user)."""

from __future__ import annotations

from fastapi import APIRouter

from ringfence.routes import (
    agents,
    audit,
    cases,
    demo,
    drill,
    linelist,
    messages,
    operations,
    session,
    strategy,
    timeline,
)

# Re-exported: the scripted demo (scenario.py) calls these route functions directly.
from ringfence.routes.cases import DuplicateDecision, decide_duplicate  # noqa: F401
from ringfence.routes.operations import dispatch, request_approval  # noqa: F401

router = APIRouter()
for _m in (session, linelist, cases, operations, messages, audit, agents, demo, strategy, drill, timeline):
    router.include_router(_m.router)
