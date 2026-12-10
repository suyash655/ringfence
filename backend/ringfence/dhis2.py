"""DHIS2 export: the district's cases and household visits as a DHIS2 Tracker-style events payload.

EXPORT FORMAT ONLY. It follows the shape of the DHIS2 Tracker API (POST /api/tracker, "events"),
but every UID below is a placeholder the district's DHIS2 administrator must replace, and the
payload has NOT been posted to or tested against any real DHIS2 server. RingFence never sends it
anywhere: the officer downloads it.

Privacy: only ids, dates, statuses, coordinates, household counts and kit counts are exported.
No names, phone numbers, free-text descriptions, place descriptions or notes.
"""

from __future__ import annotations

import json
import sqlite3

from ringfence.db import now, rows
from ringfence.planner import target_kits

# Placeholders. Replace with the UIDs of your DHIS2 instance (program, stages, org unit, data elements).
DHIS2_MAPPING = {
    "program": "PROGRAM_UID_TO_CONFIGURE",
    "stage_case": "CASE_STAGE_UID_TO_CONFIGURE",
    "stage_visit": "VISIT_STAGE_UID_TO_CONFIGURE",
    "org_unit": "ORG_UNIT_UID_TO_CONFIGURE",
    "data_elements": {
        "case_label": "DE_CASE_LABEL_UID_TO_CONFIGURE",
        "case_status": "DE_CASE_STATUS_UID_TO_CONFIGURE",
        "age_band": "DE_AGE_BAND_UID_TO_CONFIGURE",
        "death_reported": "DE_DEATH_REPORTED_UID_TO_CONFIGURE",
        "possible_duplicate_of": "DE_DUPLICATE_OF_UID_TO_CONFIGURE",
        "ring_label": "DE_RING_LABEL_UID_TO_CONFIGURE",
        "visit_status": "DE_VISIT_STATUS_UID_TO_CONFIGURE",
        "households": "DE_HOUSEHOLDS_UID_TO_CONFIGURE",
        "kits": "DE_KITS_UID_TO_CONFIGURE",
        "index_household": "DE_INDEX_HOUSEHOLD_UID_TO_CONFIGURE",
    },
}
NOTE = (
    "Export format only. Shaped like the DHIS2 Tracker API events payload, with placeholder UIDs "
    "(*_UID_TO_CONFIGURE) to be mapped by your DHIS2 administrator. Not tested against a real DHIS2 "
    "server and never posted to one by RingFence. Contains no names or free text."
)
# Case status in RingFence -> DHIS2 event status
_CASE_STATUS = {"needs_pin": "ACTIVE", "located": "ACTIVE", "ringed": "ACTIVE", "closed": "COMPLETED"}
_VISITED = ("done", "partial", "locked", "refused", "sick")


def _point(lat, lon) -> dict | None:
    if lat is None or lon is None:
        return None
    return {"type": "Point", "coordinates": [round(lon, 6), round(lat, 6)]}


def _dv(key: str, value) -> dict:
    return {"dataElement": DHIS2_MAPPING["data_elements"][key], "value": str(value)}


def export(conn: sqlite3.Connection, district_id: str) -> dict:
    sop = json.loads(conn.execute("SELECT sop_json FROM districts WHERE id=?", (district_id,)).fetchone()[0])
    m = DHIS2_MAPPING
    events = []
    cases = rows(
        conn,
        "SELECT id, label, reported_at, updated_at, age_band, lat, lon, status, death_reported, duplicate_of"
        " FROM cases WHERE district_id=? AND deleted_at IS NULL AND status != 'rejected' ORDER BY reported_at",
        (district_id,),
    )
    for c in cases:
        dvs = [_dv("case_label", c["label"]), _dv("case_status", c["status"]),
               _dv("age_band", c["age_band"] or "unknown"), _dv("death_reported", "true" if c["death_reported"] else "false")]  # fmt: skip
        if c["duplicate_of"]:
            dvs.append(_dv("possible_duplicate_of", c["duplicate_of"]))
        ev = {"ringfenceId": c["id"], "program": m["program"], "programStage": m["stage_case"],
              "orgUnit": m["org_unit"], "occurredAt": c["reported_at"], "status": _CASE_STATUS.get(c["status"], "ACTIVE"),
              "dataValues": dvs}  # fmt: skip
        g = _point(c["lat"], c["lon"])
        if g:
            ev["geometry"] = g
        events.append(ev)
    visits = rows(
        conn,
        "SELECT t.id, t.status, t.households, t.is_index, t.visited_at, r.label AS ring, b.lat, b.lon"  # noqa: S608 (constants only)
        " FROM targets t JOIN rings r ON r.id=t.ring_id JOIN buildings b ON b.id=t.building_id"
        f" WHERE r.district_id=? AND r.deleted_at IS NULL AND t.status IN ({','.join('?' * len(_VISITED))})"
        " ORDER BY t.visited_at, t.id",
        (district_id, *_VISITED),
    )
    for v in visits:
        kits = target_kits(v, sop) if v["status"] in ("done", "partial") else 0
        events.append({
            "ringfenceId": f"visit_{v['id']}", "program": m["program"], "programStage": m["stage_visit"],
            "orgUnit": m["org_unit"], "occurredAt": v["visited_at"], "status": "COMPLETED",
            "geometry": _point(v["lat"], v["lon"]),
            "dataValues": [_dv("ring_label", v["ring"]), _dv("visit_status", v["status"]),
                           _dv("households", v["households"]), _dv("kits", kits),
                           _dv("index_household", "true" if v["is_index"] else "false")],
        })  # fmt: skip
    return {
        "note": NOTE,
        "generatedAt": now(),
        "format": "DHIS2 Tracker API events (POST /api/tracker), placeholder UIDs",
        "kitsNote": "kits = SOP kits per household x estimated households (index household per SOP); "
        "counted for 'done' and 'partial' visits only. Households are estimates from building footprints.",
        "mapping": m,
        "counts": {"cases": len(cases), "visits": len(visits)},
        "events": events,
    }
