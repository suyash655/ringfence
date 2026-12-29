"""The demo officer session (no log-in) and the public (no login) building map for the landing page."""

from __future__ import annotations

import json
import sqlite3

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response

from ringfence.config import load_settings
from ringfence.db import one, rows
from ringfence.web import COOKIE, OFFICER_SESSION_S, api_error, current_user, get_db, make_session

router = APIRouter(prefix="/api")

DEMO_OFFICER = "p_officer"


# ---- session -----------------------------------------------------------------------------------


@router.get("/me")
def me(user: dict = Depends(current_user)):
    return user


@router.get("/session")
def session(request: Request, response: Response, db: sqlite3.Connection = Depends(get_db)):
    """Opens the officer session with no log-in, in demo mode only. Always 200, so a page can call it first.

    Demo data is synthetic, so any visitor may play the officer. In live mode nobody gets in this way:
    real officer sign-in is not built, and real case data must not be open to every visitor.
    """
    try:
        current_user(request, db)
        return {"signed_in": True}
    except HTTPException:
        pass
    officer = one(db, "SELECT role FROM people WHERE id=? AND deleted_at IS NULL", (DEMO_OFFICER,))
    if load_settings().mode != "demo" or officer is None or officer["role"] != "officer":
        return {"signed_in": False}
    response.set_cookie(
        COOKIE, make_session(DEMO_OFFICER), httponly=True, samesite="strict", max_age=OFFICER_SESSION_S
    )
    return {"signed_in": True}


# ---- public (no login): building footprints for the landing-page map ----------------------------


@router.get("/public/area")
def public_area(response: Response, district: str = Query("munhava", max_length=40), db=Depends(get_db)):
    """Public OpenStreetMap footprints only (ODbL), rounded to ~1 m. No cases, rings or people."""
    d = one(db, "SELECT name, bbox_json FROM districts WHERE id=?", (district,))
    if d is None:
        raise api_error(404, "not_found", "unknown district")
    out = []
    for b in rows(db, "SELECT geometry_json FROM buildings WHERE district_id=?", (district,)):
        ring = json.loads(b["geometry_json"])["coordinates"][0]
        out.append([[round(x, 5), round(y, 5)] for x, y in ring])
    response.headers["Cache-Control"] = "public, max-age=3600"
    return {
        "name": d["name"],
        "bbox": json.loads(d["bbox_json"]),
        "attribution": "Buildings (c) OpenStreetMap contributors (ODbL)",
        "buildings": out,
    }
