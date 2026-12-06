"""Districts anywhere in the world.

The officer searches a place (OpenStreetMap Nominatim), picks a result, and RingFence:
1. fetches the real building footprints in a 1.2 km x 1.2 km window around it (Overpass);
2. picks the language and the country profile (policy.py): SOP values, data-protection pointer;
3. creates SYNTHETIC teams (local team names), a SYNTHETIC clinic contact and stock, and, in demo
   mode, 3 SYNTHETIC cases placed on real buildings so there is something to plan;
4. makes it the officer's active district. Every route then works on that district.

Real: the place, the coordinates, the building footprints. Synthetic and labelled: teams,
people, stock, demo cases. The SOP is RingFence's default unless the country row names a source.
"""

from __future__ import annotations

import json
import math
import os
import random
import re
import secrets
import sqlite3

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from ringfence import i18n, policy, services, treatment
from ringfence.clients import osm
from ringfence.clients.http import ExternalAPIError
from ringfence.db import dumps, get_setting, now, one, rows, set_setting
from ringfence.seed import insert_buildings, polygon_area_centroid
from ringfence.web import api_error, current_user, get_db

WINDOW_M = 1200  # side of the square fetched around the chosen point (same size as the Munhava demo)
MIN_BUILDINGS = 30  # fewer mapped buildings than this: too thin to plan rings honestly
MAX_BUILDINGS = 12000  # very dense cities: keep the ones nearest the centre
TEAM_OFFSETS_M = [(-300, -300), (300, -300), (300, 300), (-300, 300)]  # team bases around the centre
TEAM_CAPACITY = [25, 25, 22, 20]
STOCK_KITS = 260
DEMO_CASES = 3
SAME_PLACE_M = 300  # a search result this close to an existing district re-opens it


class Place(BaseModel):
    name: str = Field(min_length=2, max_length=300)
    lat: float = Field(ge=-85, le=85)
    lon: float = Field(ge=-180, le=180)
    country_code: str | None = Field(default=None, pattern=r"^[A-Za-z]{2}$")
    country: str | None = Field(default=None, max_length=80)
    context: str | None = Field(default=None, max_length=160)


class SopChange(BaseModel):
    source: str = Field(min_length=5, max_length=200)
    ring_radius_m: int | None = None
    kits_per_household: int | None = None
    kits_index_household: int | None = None
    watch_days: int | None = None
    m2_per_household: int | None = None


class LanguageIn(BaseModel):
    language: str = Field(pattern=r"^(en|pt|fr|es|sw)$")


def bbox_around(lat: float, lon: float, side_m: float = WINDOW_M) -> list[float]:
    half = side_m / 2
    dlat = half / 110_540
    dlon = half / (111_320 * max(math.cos(math.radians(lat)), 0.05))
    return [round(lat - dlat, 6), round(lon - dlon, 6), round(lat + dlat, 6), round(lon + dlon, 6)]


def _dist_m(lat1, lon1, lat2, lon2) -> float:
    kx = 111_320 * math.cos(math.radians((lat1 + lat2) / 2))
    return math.hypot((lon2 - lon1) * kx, (lat2 - lat1) * 110_540)


def fetch_buildings(lat: float, lon: float) -> list[dict]:
    """Real OSM footprints around the point. Live call (Overpass, with a mirror fallback)."""
    return osm.buildings(bbox_around(lat, lon), mode="live", tiles=2)


def _slug(name: str) -> str:
    first = name.split(",")[0]
    s = re.sub(r"[^a-z0-9]+", "-", first.lower()).strip("-")[:24] or "place"
    return f"{s}-{secrets.token_hex(2)}"


def find_near(conn: sqlite3.Connection, lat: float, lon: float) -> dict | None:
    for d in rows(
        conn,
        "SELECT id, centre_lat, centre_lon FROM districts WHERE deleted_at IS NULL AND centre_lat IS NOT NULL",
    ):
        if _dist_m(lat, lon, d["centre_lat"], d["centre_lon"]) <= SAME_PLACE_M:
            return d
    return None


def _audit(conn, district_id, actor_id, kind, detail):
    conn.execute(
        "INSERT INTO district_changes(district_id, actor_id, kind, detail_json) VALUES (?,?,?,?)",
        (district_id, actor_id, kind, dumps(detail)),
    )


def create_district(conn: sqlite3.Connection, place: dict, buildings: list[dict], *, actor_id: str | None,
                    demo_cases: bool = True) -> dict:  # fmt: skip
    """Pure DB work: no network. `buildings` = OSM footprints [{id, coords}]."""
    lat, lon = place["lat"], place["lon"]
    kept = []
    for b in buildings:
        if len(b.get("coords") or []) < 3:
            continue
        area, blat, blon = polygon_area_centroid(b["coords"])
        if area >= 4:
            kept.append((_dist_m(lat, lon, blat, blon), b, blat, blon))
    if len(kept) < MIN_BUILDINGS:
        raise ValueError(
            f"OpenStreetMap has only {len(kept)} mapped buildings within {WINDOW_M // 2} m of this point: too few "
            f"to plan rings. Pick a more central point, or a place where buildings are mapped."
        )
    kept.sort(key=lambda x: x[0])
    trimmed = len(kept) > MAX_BUILDINGS
    kept = kept[:MAX_BUILDINGS]
    cc = (place.get("country_code") or "").upper() or None
    prof = policy.profile(cc, place.get("country"))
    lang = prof["language"]
    did = _slug(place["name"])
    name = ", ".join(p.strip() for p in place["name"].split(",")[:2])[:80]
    bbox = bbox_around(lat, lon)
    conn.execute("BEGIN")
    try:
        conn.execute(
            "INSERT INTO districts(id, name, country, sop_json, bbox_json, country_name, language, policy_json,"
            " geo_context, data_mode, source, centre_lat, centre_lon) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (did, name, cc or "??", dumps(prof["sop"]), dumps(bbox), place.get("country"), lang, dumps(prof),
             place.get("context") or "", "live", "search", lat, lon),
        )  # fmt: skip
        conn.execute(
            "INSERT INTO people(id, district_id, name, role, phone_hash, channel) VALUES (?,?,?,?,?,?)",
            (f"{did}:clinic", did, "Clinic nurse (SYNTHETIC)", "clinic", None, "judge"),
        )
        for i, ((dx, dy), cap) in enumerate(zip(TEAM_OFFSETS_M, TEAM_CAPACITY, strict=True)):
            letter = "ABCD"[i]
            tname = i18n.t(lang, "team_name", x=letter)
            # base = the real building nearest to the offset point
            tlat = lat + dy / 110_540
            tlon = lon + dx / (111_320 * max(math.cos(math.radians(lat)), 0.05))
            _, _, blat, blon = min(kept, key=lambda k: _dist_m(tlat, tlon, k[2], k[3]))
            leader = f"{did}:team_{letter.lower()}"
            conn.execute(
                "INSERT INTO people(id, district_id, name, role, phone_hash, channel) VALUES (?,?,?,?,?,?)",
                (leader, did, f"{tname} leader (SYNTHETIC)", "chw", None, "judge"),
            )
            conn.execute(
                "INSERT INTO teams(id, district_id, name, leader_id, base_lat, base_lon, homes_per_day, language, synthetic)"
                " VALUES (?,?,?,?,?,?,?,?,1)",
                (f"{did}:team_{letter.lower()}", did, tname, leader, blat, blon, cap, lang),
            )
        conn.execute(
            "INSERT INTO stock(district_id, item, qty) VALUES (?, 'hygiene_kit', ?)", (did, STOCK_KITS)
        )
        _audit(conn, did, actor_id, "created", {"place": place["name"][:200], "lat": lat, "lon": lon,
               "country_code": cc, "language": lang, "buildings": len(kept), "trimmed": trimmed})  # fmt: skip
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    n = insert_buildings(conn, did, [k[1] for k in kept])
    cases = []
    if demo_cases:
        rng = random.Random(did)  # noqa: S311 (demo case placement, not security)
        near = [k for k in kept if k[0] <= 450] or kept
        for k in rng.sample(near, min(DEMO_CASES, len(near))):
            c = services.create_case(conn, did, description="SYNTHETIC demo case (not a real patient): acute watery diarrhoea",
                                     location_text=f"OSM building {k[1]['id']}", lat=k[2], lon=k[3], age_band="unknown",
                                     event_id=None)  # fmt: skip
            cases.append(c["label"])
    return {"id": did, "name": name, "buildings": n, "trimmed": trimmed, "language": lang, "demo_cases": cases,
            "policy": prof}  # fmt: skip


def activate(conn: sqlite3.Connection, district_id: str, officer_id: str) -> None:
    """The officer works in one district at a time: every console route follows this one."""
    if not one(conn, "SELECT id FROM districts WHERE id=? AND deleted_at IS NULL", (district_id,)):
        raise ValueError("unknown district")
    conn.execute(
        "UPDATE people SET district_id=?, updated_at=? WHERE id=? AND role='officer'",
        (district_id, now(), officer_id),
    )
    set_setting(conn, "active_district", district_id)
    _audit(conn, district_id, officer_id, "switched", {})


def summary(conn: sqlite3.Connection, d: dict) -> dict:
    pol = d.get("policy_json")
    return {
        "id": d["id"], "name": d["name"], "country": d["country"], "country_name": d.get("country_name"),
        "language": d["language"], "language_name": i18n.LANG_NAMES.get(d["language"], d["language"]),
        "source": d["source"], "data_mode": d["data_mode"],
        "buildings": conn.execute("SELECT count(*) FROM buildings WHERE district_id=?", (d["id"],)).fetchone()[0],
        "cases": conn.execute("SELECT count(*) FROM cases WHERE district_id=? AND deleted_at IS NULL", (d["id"],)).fetchone()[0],
        "policy": json.loads(pol) if pol else None,
    }  # fmt: skip


# ---- HTTP ----------------------------------------------------------------------------------------

router = APIRouter(prefix="/api")


@router.get("/places")
def places(q: str, user=Depends(current_user)):
    """Search any place in the world (OpenStreetMap Nominatim, live, 1 request/second)."""
    if len(q.strip()) < 2:
        raise api_error(422, "bad_query", "type at least 2 characters")
    try:
        res = osm.search_places(q, mode="live")
    except ExternalAPIError as e:
        raise api_error(
            502, "geocoder_unavailable", f"OpenStreetMap search did not answer ({e}). Try again."
        ) from e
    for r in res:
        r["language"] = (
            "en"  # every new district starts in English; the local language is offered as a switch
        )
        r["language_name"] = i18n.LANG_NAMES["en"]
        r["local_language"] = policy.languages_for(r["country_code"])[0]
        r["local_language_name"] = i18n.LANG_NAMES[r["local_language"]]
    return {"items": res, "attribution": "Search (c) OpenStreetMap contributors, Nominatim"}


@router.get("/districts")
def list_districts(db=Depends(get_db), user=Depends(current_user)):
    items = [summary(db, d) | {"active": d["id"] == user["district_id"]} for d in rows(
        db, "SELECT * FROM districts WHERE deleted_at IS NULL ORDER BY source DESC, created_at")]  # fmt: skip
    for it in items:
        it.pop("policy")
    return {"items": items, "active": user["district_id"]}


@router.post("/districts", status_code=201)
def create(body: Place, db=Depends(get_db), user=Depends(current_user)):
    """Set up a district at a searched place (fetches real buildings: may take up to a minute)."""
    near = find_near(db, body.lat, body.lon)
    if near:
        activate(db, near["id"], user["id"])
        return {"reused": True, **summary(db, one(db, "SELECT * FROM districts WHERE id=?", (near["id"],)))}
    try:
        blds = fetch_buildings(body.lat, body.lon)
    except ExternalAPIError as e:
        raise api_error(
            502,
            "buildings_unavailable",
            f"OpenStreetMap building service did not answer ({e}). Try again in a minute.",
        ) from e
    try:
        out = create_district(db, body.model_dump(), blds, actor_id=user["id"],
                              demo_cases=os.getenv("RINGFENCE_MODE", "demo") == "demo")  # fmt: skip
    except ValueError as e:
        raise api_error(422, "too_few_buildings", str(e)) from e
    activate(db, out["id"], user["id"])
    try:  # best effort: the officer can press "Load from OpenStreetMap" again later
        out["treatment_points"] = treatment.refresh_from_osm(db, out["id"])["found"]
    except ExternalAPIError:
        out["treatment_points"] = None
    return {"reused": False, "treatment_points": out["treatment_points"], "trimmed": out["trimmed"], "demo_cases": out["demo_cases"],
            **summary(db, one(db, "SELECT * FROM districts WHERE id=?", (out["id"],)))}  # fmt: skip


@router.post("/districts/{district_id}/activate")
def activate_route(district_id: str, db=Depends(get_db), user=Depends(current_user)):
    try:
        activate(db, district_id, user["id"])
    except ValueError as e:
        raise api_error(404, "not_found", str(e)) from e
    return summary(db, one(db, "SELECT * FROM districts WHERE id=?", (district_id,)))


@router.get("/district/policy")
def get_policy(db=Depends(get_db), user=Depends(current_user)):
    d = one(db, "SELECT * FROM districts WHERE id=?", (user["district_id"],))
    return {**summary(db, d), "sop": json.loads(d["sop_json"]), "language_note": i18n.REVIEW_NOTE,
            "changes": rows(db, "SELECT kind, actor_id, detail_json, created_at FROM district_changes WHERE district_id=?"
                            " ORDER BY seq DESC LIMIT 20", (d["id"],))}  # fmt: skip


@router.patch("/district/sop")
def patch_sop(body: SopChange, db=Depends(get_db), user=Depends(current_user)):
    d = one(db, "SELECT sop_json, policy_json FROM districts WHERE id=?", (user["district_id"],))
    changes = {k: v for k, v in body.model_dump().items() if k != "source" and v is not None}
    if not changes:
        raise api_error(422, "no_change", "give at least one value to change")
    try:
        sop = policy.apply_sop_change(json.loads(d["sop_json"]), changes, body.source)
    except ValueError as e:
        raise api_error(422, "bad_sop", str(e)) from e
    pol = json.loads(d["policy_json"]) if d["policy_json"] else {}
    pol.update({"sop": sop, "sop_status": "officer_entered", "verified_by_officer": True,
                "sop_note": f"Values entered by the officer. Source given: {sop['radius_source']}"})  # fmt: skip
    db.execute("BEGIN")
    db.execute("UPDATE districts SET sop_json=?, policy_json=?, updated_at=? WHERE id=?",
               (dumps(sop), dumps(pol), now(), user["district_id"]))  # fmt: skip
    _audit(
        db,
        user["district_id"],
        user["id"],
        "sop_changed",
        {"changes": changes, "source": sop["radius_source"]},
    )
    db.execute("COMMIT")
    return {"sop": sop, "policy": pol}


@router.patch("/district/language")
def patch_language(body: LanguageIn, db=Depends(get_db), user=Depends(current_user)):
    did = user["district_id"]
    db.execute("BEGIN")
    db.execute("UPDATE districts SET language=?, updated_at=? WHERE id=?", (body.language, now(), did))
    db.execute("UPDATE teams SET language=?, updated_at=? WHERE district_id=?", (body.language, now(), did))
    # Demo teams named in the old language ("Team A") follow the switch ("Equipa A"); real names are kept.
    old_names = {
        i18n.t(lang, "team_name", x=x): x for lang in i18n.LANG_NAMES for x in "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
    }
    for tid, name in db.execute("SELECT id, name FROM teams WHERE district_id=?", (did,)).fetchall():
        if name in old_names:
            db.execute(
                "UPDATE teams SET name=?, updated_at=? WHERE id=?",
                (i18n.t(body.language, "team_name", x=old_names[name]), now(), tid),
            )
    _audit(db, did, user["id"], "language_changed", {"language": body.language})
    db.execute("COMMIT")
    return {
        "language": body.language,
        "language_name": i18n.LANG_NAMES[body.language],
        "note": i18n.REVIEW_NOTE,
    }


def active_district(conn: sqlite3.Connection) -> str:
    return get_setting(conn, "active_district", "munhava") or "munhava"
