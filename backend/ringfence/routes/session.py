"""Sign-in, sign-out, session check, and the public (no login) building map for the landing page."""

from __future__ import annotations

import json
import os
import sqlite3

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field

from ringfence.config import DEMO_DEFAULTS
from ringfence.db import one, rows
from ringfence.web import (
    COOKIE,
    api_error,
    check_password,
    current_user,
    get_db,
    login_allowed,
    login_failed,
    make_session,
    officer_logout,
)

router = APIRouter(prefix="/api")


# ---- session -----------------------------------------------------------------------------------


class Login(BaseModel):
    password: str = Field(min_length=1, max_length=200)


@router.post("/login")
def login(body: Login, request: Request, response: Response):
    ip = request.client.host if request.client else "?"
    if not login_allowed(ip):
        raise api_error(429, "too_many_attempts", "too many wrong passwords; wait 10 minutes")
    if not check_password(body.password):
        login_failed(ip)
        raise api_error(401, "bad_password", "wrong password")
    response.set_cookie(
        COOKIE, make_session("p_officer"), httponly=True, samesite="strict", max_age=12 * 3600
    )
    return {"user": "p_officer"}


@router.post("/logout")
def logout(response: Response, db: sqlite3.Connection = Depends(get_db)):
    officer_logout(db)  # the old cookie value stops working even if someone copied it
    response.delete_cookie(COOKIE)
    return {"ok": True}


@router.get("/me")
def me(user: dict = Depends(current_user)):
    return user


@router.get("/session")
def session(request: Request, db: sqlite3.Connection = Depends(get_db)):
    """Always 200: lets the console show its log-in form without first failing a protected call."""
    # Lets the log-in form show the demo password hint only while that default is really in use.
    default_pw = os.getenv("RINGFENCE_DEMO_PASSWORD", "") in ("", DEMO_DEFAULTS["RINGFENCE_DEMO_PASSWORD"])
    try:
        current_user(request, db)
    except HTTPException:
        return {"signed_in": False, "default_password": default_pw}
    return {"signed_in": True, "default_password": default_pw}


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
