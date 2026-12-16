"""Operations room read models (see ringfence/timeline.py). All read-only, all need the officer session."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query

from ringfence import timeline
from ringfence.web import current_user, get_db

router = APIRouter(prefix="/api")


@router.get("/metrics/clock")
def response_clock(db=Depends(get_db), user=Depends(current_user)):
    """Response clock: per case report -> ring -> plan -> approval -> dispatch -> first door, in
    wall-clock time from database timestamps, plus district medians. Null where a step has not happened."""
    return timeline.response_clock(db, user["district_id"])


@router.get("/timeline/feed")
def activity_feed(limit: int = Query(60, ge=1, le=200), db=Depends(get_db), user=Depends(current_user)):
    """The latest response events across tables, newest first."""
    return timeline.activity_feed(db, user["district_id"], limit)


@router.get("/timeline/doors")
def door_days(db=Depends(get_db), user=Depends(current_user)):
    """Ring and door response days, for the operations-room day scrubber."""
    return timeline.door_days(db, user["district_id"])


@router.get("/timeline/teams")
def team_board(db=Depends(get_db), user=Depends(current_user)):
    """Per team: today's doors done and left, kits reported, last contact."""
    return timeline.team_board(db, user["district_id"])
