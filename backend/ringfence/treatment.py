"""Nearest treatment point. Hospitals, clinics and health posts come from OpenStreetMap for any
district; the officer switches wrong ones off and adds cholera treatment centres by hand.

When a team reports SICK, the reply names the nearest ACTIVE point and its straight-line distance,
plus the WHO signs of severe dehydration that mean "go now". RingFence does no clinical triage.
"""

from __future__ import annotations

import json
import math
import sqlite3
from pathlib import Path

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from ringfence.clients import osm
from ringfence.clients.http import ExternalAPIError
from ringfence.db import new_id, now, one, rows
from ringfence.web import api_error, current_user, get_db, log

router = APIRouter(prefix="/api/treatment-points")
SEARCH_M = 10_000  # side of the square searched around the district centre
CACHE = Path(__file__).resolve().parents[2] / "data" / "cache"


def dist_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    kx = 111_320 * math.cos(math.radians((lat1 + lat2) / 2))
    return math.hypot((lon2 - lon1) * kx, (lat2 - lat1) * 110_540)


def centre(conn: sqlite3.Connection, district_id: str) -> tuple[float, float]:
    d = one(conn, "SELECT centre_lat, centre_lon, bbox_json FROM districts WHERE id=?", (district_id,))
    if d["centre_lat"] is not None:
        return d["centre_lat"], d["centre_lon"]
    s, w, n, e = json.loads(d["bbox_json"])
    return (s + n) / 2, (w + e) / 2


MERGE_M = 120  # OSM often maps one facility twice (a point and a building outline) a few metres apart


def _latin(name: str) -> bool:
    return all(ord(ch) < 0x250 for ch in name)  # Latin letters (with accents), digits, punctuation


def merge_duplicates(found: list[dict], within_m: float = MERGE_M) -> list[dict]:
    """One entry per facility: points closer than `within_m` (chained) are the same place.

    Keeps the building outline (OSM way) over a single point, and a name in Latin letters over one
    in another script, so a team is never told about the same hospital twice under two names.
    """
    groups: list[list[dict]] = []
    for f in found:
        near = [
            g for g in groups if any(dist_m(f["lat"], f["lon"], x["lat"], x["lon"]) <= within_m for x in g)
        ]
        merged = [f] + [x for g in near for x in g]
        groups = [g for g in groups if g not in near] + [merged]
    out = []
    for g in groups:
        g.sort(key=lambda x: (not str(x.get("osm_ref", "")).startswith("way/"), not _latin(x["name"])))
        keep = dict(g[0])
        if not _latin(keep["name"]):
            keep["name"] = next((x["name"] for x in g if _latin(x["name"])), keep["name"])
        out.append(keep)
    return sorted(out, key=lambda x: x["osm_ref"])


def save_osm(conn: sqlite3.Connection, district_id: str, found: list[dict]) -> dict:
    """Upsert OSM points by reference. The officer's on/off choice, names and their own points are kept."""
    found = merge_duplicates(found)
    added = updated = 0
    for f in found:
        old = one(
            conn,
            "SELECT id FROM treatment_points WHERE district_id=? AND osm_ref=?",
            (district_id, f["osm_ref"]),
        )
        if old:
            conn.execute(
                "UPDATE treatment_points SET kind=?, lat=?, lon=?, updated_at=? WHERE id=?",
                (
                    f["kind"],
                    f["lat"],
                    f["lon"],
                    now(),
                    old["id"],
                ),  # name kept: the officer may have corrected it
            )
            updated += 1
        else:
            conn.execute(
                "INSERT INTO treatment_points(id, district_id, name, kind, lat, lon, source, osm_ref) VALUES (?,?,?,?,?,?,'osm',?)",
                (new_id("tp"), district_id, f["name"], f["kind"], f["lat"], f["lon"], f["osm_ref"]),
            )
            added += 1
    return {"found": len(found), "added": added, "updated": updated}


def refresh_from_osm(conn: sqlite3.Connection, district_id: str, *, mode: str = "live", client=None) -> dict:
    from ringfence.districts import bbox_around  # local import: districts imports services, not us

    lat, lon = centre(conn, district_id)
    found = osm.health_facilities(bbox_around(lat, lon, SEARCH_M), mode=mode, client=client)
    return save_osm(conn, district_id, found)


def load_cached(conn: sqlite3.Connection, district_id: str, path: Path) -> int:
    """Seeded demo district: points fetched once by scripts/fetch_treatment_points.py (real OSM data)."""
    if not path.exists():
        return 0
    return save_osm(conn, district_id, json.loads(path.read_text(encoding="utf-8"))["points"])["found"]


def nearest(conn: sqlite3.Connection, district_id: str, lat: float, lon: float) -> dict | None:
    pts = rows(conn, "SELECT * FROM treatment_points WHERE district_id=? AND active=1", (district_id,))
    if not pts:
        return None
    best = min(pts, key=lambda p: dist_m(lat, lon, p["lat"], p["lon"]))
    return {**best, "distance_m": round(dist_m(lat, lon, best["lat"], best["lon"]))}


# ---- routes --------------------------------------------------------------------------------------


class PointIn(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    lat: float = Field(ge=-90, le=90)
    lon: float = Field(ge=-180, le=180)
    kind: str = Field(default="cholera_treatment_centre", pattern=r"^[a-z_]{3,40}$")
    note: str | None = Field(default=None, max_length=200)


class PointPatch(BaseModel):
    active: bool | None = None
    name: str | None = Field(default=None, min_length=2, max_length=120)
    note: str | None = Field(default=None, max_length=200)


@router.get("")
def list_points(db=Depends(get_db), user=Depends(current_user)):
    lat, lon = centre(db, user["district_id"])
    items = rows(
        db,
        "SELECT * FROM treatment_points WHERE district_id=? ORDER BY active DESC, name",
        (user["district_id"],),
    )
    for p in items:
        p["distance_from_centre_m"] = round(dist_m(lat, lon, p["lat"], p["lon"]))
    items.sort(key=lambda p: (-p["active"], p["distance_from_centre_m"]))
    return {
        "items": items,
        "attribution": osm.ATTRIBUTION,
        "note": "From OpenStreetMap plus the officer's own entries. OSM may be incomplete or out of date: check "
        "each point and add cholera treatment centres by hand. Distances are straight-line.",
    }


@router.post("/refresh")
def refresh(db=Depends(get_db), user=Depends(current_user)):
    try:
        out = refresh_from_osm(db, user["district_id"])
    except ExternalAPIError as e:
        raise api_error(
            502, "osm_unavailable", f"OpenStreetMap did not answer ({e}). Try again in a minute."
        ) from e
    log.info("treatment points refreshed: %s", out)
    return out


@router.post("", status_code=201)
def add_point(body: PointIn, db=Depends(get_db), user=Depends(current_user)):
    lat, lon = centre(db, user["district_id"])
    if dist_m(lat, lon, body.lat, body.lon) > 50_000:
        raise api_error(422, "too_far", "that point is more than 50 km from the district centre")
    pid = new_id("tp")
    db.execute(
        "INSERT INTO treatment_points(id, district_id, name, kind, lat, lon, source, note) VALUES (?,?,?,?,?,?,'officer',?)",
        (pid, user["district_id"], body.name, body.kind, body.lat, body.lon, body.note),
    )
    return one(db, "SELECT * FROM treatment_points WHERE id=?", (pid,))


@router.patch("/{point_id}")
def patch_point(point_id: str, body: PointPatch, db=Depends(get_db), user=Depends(current_user)):
    p = one(
        db, "SELECT * FROM treatment_points WHERE id=? AND district_id=?", (point_id, user["district_id"])
    )
    if not p:
        raise api_error(404, "not_found", "treatment point not found")
    db.execute(
        "UPDATE treatment_points SET active=?, name=?, note=?, updated_at=? WHERE id=?",
        (p["active"] if body.active is None else int(body.active), body.name or p["name"],
         p["note"] if body.note is None else body.note, now(), point_id),
    )  # fmt: skip
    return one(db, "SELECT * FROM treatment_points WHERE id=?", (point_id,))
