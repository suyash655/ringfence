"""District, buildings, cases (create, edit, duplicates) and ring building."""

from __future__ import annotations

import json
from typing import Literal

from fastapi import APIRouter, Depends, Query, Response
from pydantic import BaseModel, Field

from ringfence import geo, i18n, services
from ringfence.db import now, one, rows
from ringfence.routes._shared import paged
from ringfence.web import (
    api_error,
    current_user,
    get_db,
    page,
)

router = APIRouter(prefix="/api")


# ---- district, buildings ------------------------------------------------------------------------


@router.get("/district")
def district(db=Depends(get_db), user=Depends(current_user)):
    d = one(db, "SELECT id, name, country, country_name, language, source, data_mode, centre_lat, centre_lon, sop_json,"
            " bbox_json, policy_json FROM districts WHERE id=?", (user["district_id"],))  # fmt: skip
    pol = d.pop("policy_json")
    return {
        **d,
        "language_name": i18n.LANG_NAMES.get(d["language"], d["language"]),
        "policy": json.loads(pol) if pol else None,
        "sop": json.loads(d.pop("sop_json")),
        "bbox": json.loads(d.pop("bbox_json")),
        "buildings": db.execute("SELECT count(*) FROM buildings WHERE district_id=?", (d["id"],)).fetchone()[
            0
        ],
    }


@router.get("/buildings")
def buildings(
    bbox: str = Query(..., description="south,west,north,east"),
    limit: int = 5000,
    db=Depends(get_db),
    user=Depends(current_user),
):
    try:
        s, w, n, e = (float(x) for x in bbox.split(","))
    except ValueError as err:
        raise api_error(422, "bad_bbox", "bbox must be four numbers: south,west,north,east") from err
    if not (s < n and w < e) or (n - s) * (e - w) > 0.001 or not 1 <= limit <= 10000:
        raise api_error(422, "bad_bbox", "bbox must be valid and at most ~3 km x 3 km; limit 1-10000")
    feats = rows(
        db,
        "SELECT b.id, b.geometry_json, b.area_m2, t.id AS target_id, t.status, t.households, r.label AS ring"
        " FROM buildings b LEFT JOIN targets t ON t.building_id=b.id LEFT JOIN rings r ON r.id=t.ring_id"
        " WHERE b.lat BETWEEN ? AND ? AND b.lon BETWEEN ? AND ? LIMIT ?",
        (s, n, w, e, limit),
    )
    # Geometry is stored as validated GeoJSON text, so it is spliced in rather than parsed and
    # re-serialised (5,000+ footprints: ~0.9 s -> a fraction of that). Properties still go through json.
    parts = [
        f'{{"type":"Feature","id":{json.dumps(f["id"])},"geometry":{f.pop("geometry_json")},"properties":{json.dumps(f)}}}'
        for f in feats
    ]
    body = (
        '{"type":"FeatureCollection","attribution":"Buildings (c) OpenStreetMap contributors (ODbL)","features":['
        + ",".join(parts)
        + "]}"
    )
    return Response(content=body, media_type="application/json")


# ---- cases ----------------------------------------------------------------------------------------


class CaseIn(BaseModel):
    description: str = Field(min_length=3, max_length=500)
    location_text: str | None = Field(default=None, max_length=200)
    age_band: str | None = Field(default=None, max_length=20)
    lat: float | None = Field(default=None, ge=-90, le=90)
    lon: float | None = Field(default=None, ge=-180, le=180)
    death_reported: bool = False


class CasePatch(BaseModel):
    lat: float | None = Field(default=None, ge=-90, le=90)
    lon: float | None = Field(default=None, ge=-180, le=180)
    status: Literal["closed", "rejected"] | None = None


@router.get("/cases")
def list_cases(status: str | None = None, pg=Depends(page), db=Depends(get_db), user=Depends(current_user)):
    sql, params = "SELECT * FROM cases WHERE district_id=? AND deleted_at IS NULL", [user["district_id"]]
    if status:
        sql += " AND status=?"
        params.append(status)
    return paged(db, sql, params, pg, "created_at DESC")


@router.post("/cases", status_code=201)
def create_case(body: CaseIn, db=Depends(get_db), user=Depends(current_user)):
    if (body.lat is None) != (body.lon is None):
        raise api_error(422, "bad_location", "give both lat and lon, or neither")
    c = services.create_case(
        db,
        user["district_id"],
        description=body.description,
        location_text=body.location_text,
        lat=body.lat,
        lon=body.lon,
        age_band=body.age_band,
        event_id=None,
        death_reported=body.death_reported,
    )
    return c


@router.get("/cases/{case_id}")
def get_case(case_id: str, db=Depends(get_db), user=Depends(current_user)):
    c = one(
        db,
        "SELECT * FROM cases WHERE id=? AND district_id=? AND deleted_at IS NULL",
        (case_id, user["district_id"]),
    )
    if c is None:  # also hides other districts' cases
        raise api_error(404, "not_found", "case not found")
    return c


@router.patch("/cases/{case_id}")
def patch_case(case_id: str, body: CasePatch, db=Depends(get_db), user=Depends(current_user)):
    get_case(case_id, db, user)
    if body.lat is not None or body.lon is not None:
        if body.lat is None or body.lon is None:
            raise api_error(422, "bad_location", "give both lat and lon")
        try:
            services.set_pin(db, case_id, body.lat, body.lon)
        except ValueError as e:
            raise api_error(422, "bad_location", str(e)) from e
    if body.status:
        db.execute("UPDATE cases SET status=?, updated_at=? WHERE id=?", (body.status, now(), case_id))
    return get_case(case_id, db, user)


@router.delete("/cases/{case_id}", status_code=204)
def delete_case(case_id: str, db=Depends(get_db), user=Depends(current_user)):
    get_case(case_id, db, user)
    if one(db, "SELECT id FROM rings WHERE case_id=?", (case_id,)):
        raise api_error(409, "has_ring", "case already has a ring; close it instead")
    db.execute("UPDATE cases SET deleted_at=? WHERE id=?", (now(), case_id))
    return Response(status_code=204)


class DuplicateDecision(BaseModel):
    decision: Literal["different_person", "same_person"]


OFFICER_DIFFERENT = "officer: different person"  # kept so a later re-pin does not re-flag the case


@router.post("/cases/{case_id}/duplicate")
def decide_duplicate(case_id: str, body: DuplicateDecision, db=Depends(get_db), user=Depends(current_user)):
    """The officer settles a 'possible duplicate' flag. Both outcomes are logged."""
    c = get_case(case_id, db, user)
    if not c.get("duplicate_of") or c["status"] in ("closed", "rejected"):
        raise api_error(409, "not_flagged", "this case is not flagged as a possible duplicate")
    if body.decision == "different_person":
        db.execute(
            "UPDATE cases SET duplicate_of=NULL, duplicate_reason=?, updated_at=? WHERE id=?",
            (OFFICER_DIFFERENT, now(), case_id),
        )
    else:
        db.execute("UPDATE cases SET status='closed', updated_at=? WHERE id=?", (now(), case_id))
    db.execute(
        "INSERT INTO guardrail_events(district_id, rule, action, detail) VALUES (?,?,?,?)",
        (user["district_id"], "possible_duplicate_resolved", "flagged",
         f"officer: {body.decision.replace('_', ' ')} · {c['label']} vs {c['duplicate_of']} · {c.get('duplicate_reason') or ''}"[:300]),
    )  # fmt: skip
    return get_case(case_id, db, user)


@router.post("/cases/{case_id}/ring", status_code=201)
def make_ring(case_id: str, db=Depends(get_db), user=Depends(current_user)):
    c = get_case(case_id, db, user)
    if c.get("duplicate_of"):
        first = one(db, "SELECT label FROM cases WHERE id=?", (c["duplicate_of"],))
        raise api_error(409, "possible_duplicate",
                        f"{c['label']} may be the same person as {first['label'] if first else '?'} "
                        f"({c.get('duplicate_reason')}). Mark it as a different person first.")  # fmt: skip
    try:
        return geo.build_ring(db, case_id)
    except ValueError as e:
        raise api_error(409, "not_located", str(e)) from e
