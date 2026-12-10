"""Response shape: Ring, Cluster or Grid (see ringfence/strategy.py)."""

from __future__ import annotations

import threading

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from ringfence import strategy
from ringfence.web import api_error, current_user, get_db

router = APIRouter(prefix="/api")
_compare_lock = threading.Lock()  # one comparison at a time: it runs the solver three times


@router.get("/strategy")
def get_strategy(db=Depends(get_db), user=Depends(current_user)):
    """The three lights, the recommended shape, clusters, hot grid cells and the supply check. Fast."""
    return strategy.assess(db, user["district_id"])


class CompareIn(BaseModel):
    time_limit_s: float = Field(default=4.0, ge=0.5, le=20)


@router.post("/strategy/compare")
def compare_shapes(body: CompareIn | None = None, db=Depends(get_db), user=Depends(current_user)):
    """Plan the same teams and kits as rings, clusters and grid cells; check each plan independently."""
    if not _compare_lock.acquire(blocking=False):
        raise api_error(429, "busy", "A comparison is already running. Try again in a few seconds.")
    try:
        return strategy.compare(db, user["district_id"], time_limit_s=(body or CompareIn()).time_limit_s)
    finally:
        _compare_lock.release()
