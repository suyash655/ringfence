"""Line-list import (many cases from a CSV) and the DHIS2-style export."""

from __future__ import annotations

import json

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel, Field

from ringfence import dhis2, linelist
from ringfence.web import api_error, current_user, get_db

router = APIRouter(prefix="/api")


class LineListIn(BaseModel):
    csv: str = Field(max_length=4 * linelist.MAX_BYTES)  # hard stop; the clear size check is below


@router.post("/cases/import")
def import_cases(body: LineListIn, db=Depends(get_db), user=Depends(current_user)):
    """CSV line list -> cases, each through the same checks as a typed case. Never read by a model."""
    try:
        return linelist.import_csv(db, user["district_id"], body.csv)
    except linelist.LineListError as e:
        raise api_error(413 if e.code == "too_large" else 422, e.code, str(e)) from e


@router.get("/export/dhis2")
def export_dhis2(download: bool = False, db=Depends(get_db), user=Depends(current_user)):
    out = dhis2.export(db, user["district_id"])
    if download:
        return Response(
            content=json.dumps(out, indent=1),
            media_type="application/json",
            headers={"Content-Disposition": 'attachment; filename="ringfence_dhis2_events.json"'},
        )
    return out
