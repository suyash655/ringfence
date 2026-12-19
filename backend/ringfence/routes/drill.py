"""Field drill API (officer only): set up a drill on real streets, re-issue phone codes, debrief, end.
See ringfence/drill.py and docs/FIELD_TEST.md. Phone codes appear only in the create / codes answers."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from ringfence import drill
from ringfence.web import api_error, current_user, get_db

router = APIRouter(prefix="/api/drill")


class DrillIn(BaseModel):
    teams: int = Field(default=2, ge=1, le=4)
    cases: int = Field(default=3, ge=1, le=5)
    radius_m: float = Field(
        default=250, ge=50, le=drill.MAX_RADIUS_M, description="cases within this walk of the meeting point"
    )
    doors_per_team: int = Field(
        default=12, ge=5, le=60, description="households one team can reach today (planner capacity)"
    )
    lat: float | None = Field(
        default=None, ge=-90, le=90, description="meeting point; default: the district centre"
    )
    lon: float | None = Field(default=None, ge=-180, le=180)
    name: str | None = Field(default=None, max_length=60)
    plan_time_s: float = Field(default=8.0, ge=1, le=20)


def _err(e: drill.DrillError):
    return api_error(e.status, e.code, e.message)


@router.get("")
def list_drills(db=Depends(get_db), user=Depends(current_user)):
    items = drill.list_drills(db)
    active = next(
        (d["id"] for d in items if d["district_id"] == user["district_id"] and not d["ended_at"]), None
    )
    return {"items": items, "active": active, "safety": drill.SAFETY}


@router.post("", status_code=201)
def create_drill(body: DrillIn, db=Depends(get_db), user=Depends(current_user)):
    """Places SYNTHETIC cases on real buildings near the meeting point, builds rings, plans, and
    returns one phone sign-in code per team. The codes are in this answer only."""
    if (body.lat is None) != (body.lon is None):
        raise api_error(422, "invalid_input", "give both lat and lon, or neither")
    try:
        return drill.create(db, user, teams=body.teams, cases=body.cases, radius_m=body.radius_m,
                            doors_per_team=body.doors_per_team, lat=body.lat, lon=body.lon, name=body.name,
                            plan_time_s=body.plan_time_s)  # fmt: skip
    except drill.DrillError as e:
        raise _err(e) from e


@router.get("/{drill_id}")
def get_drill(drill_id: str, db=Depends(get_db), user=Depends(current_user)):
    try:
        return drill.view(db, drill_id)
    except drill.DrillError as e:
        raise _err(e) from e


@router.post("/{drill_id}/codes")
def new_codes(drill_id: str, db=Depends(get_db), user=Depends(current_user)):
    """New phone codes for every drill team (the old ones stop working). For a lost card or page."""
    try:
        v = drill.view(db, drill_id)
    except drill.DrillError as e:
        raise _err(e) from e
    if v["ended_at"]:
        raise api_error(409, "drill_ended", "this drill has ended; its phone codes stay revoked")
    return {**v, "codes": drill.issue_codes(db, drill_id, user["id"])}


@router.get("/{drill_id}/debrief")
def debrief(drill_id: str, db=Depends(get_db), user=Depends(current_user)):
    try:
        return drill.debrief(db, drill_id)
    except drill.DrillError as e:
        raise _err(e) from e


@router.post("/{drill_id}/end")
def end_drill(drill_id: str, db=Depends(get_db), user=Depends(current_user)):
    try:
        return drill.end(db, drill_id, user["id"])
    except drill.DrillError as e:
        raise _err(e) from e
