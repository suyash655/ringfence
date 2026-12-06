"""Ring geometry on real buildings. Deterministic: no LLM touches this.

A building inside one or more rings becomes ONE target, owned by its nearest ring
(overlaps are counted once). Households per building are an ESTIMATE from footprint area.
"""

from __future__ import annotations

import json
import math
import sqlite3

from ringfence.db import new_id, now, one, rows

MAX_HOUSEHOLDS_PER_BUILDING = 20  # large footprints (warehouses, schools) are capped and flagged


def metres(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Equirectangular distance; error well under 1% at ring scale (< 1 km)."""
    kx = 111_320 * math.cos(math.radians((lat1 + lat2) / 2))
    return math.hypot((lon2 - lon1) * kx, (lat2 - lat1) * 110_540)


def great_circle_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle (haversine) distance. Team TRAVEL, and so team capacity, is defined with this,
    so the planner and the independent checker (its own copy) agree exactly on every boundary."""
    r = 6_371_000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = (
        math.sin((p2 - p1) / 2) ** 2
        + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2
    )
    return 2 * r * math.asin(math.sqrt(a))


def households_estimate(area_m2: float, m2_per_household: float) -> int:
    return max(1, min(MAX_HOUSEHOLDS_PER_BUILDING, round(area_m2 / m2_per_household)))


def buildings_within(
    conn: sqlite3.Connection, district_id: str, lat: float, lon: float, radius_m: float
) -> list[dict]:
    dlat = radius_m / 110_540
    dlon = radius_m / (111_320 * math.cos(math.radians(lat)))
    cands = rows(
        conn,
        "SELECT id, lat, lon, area_m2 FROM buildings WHERE district_id = ? AND lat BETWEEN ? AND ? AND lon BETWEEN ? AND ?",
        (district_id, lat - dlat, lat + dlat, lon - dlon, lon + dlon),
    )
    out = []
    for b in cands:
        d = metres(lat, lon, b["lat"], b["lon"])
        if d <= radius_m:
            out.append({**b, "dist_m": round(d, 1)})
    return sorted(out, key=lambda b: b["dist_m"])


def sop(conn: sqlite3.Connection, district_id: str) -> dict:
    return json.loads(one(conn, "SELECT sop_json FROM districts WHERE id = ?", (district_id,))["sop_json"])


def build_ring(conn: sqlite3.Connection, case_id: str) -> dict:
    """Create the ring for a located case and (re)assign overlapping buildings to their nearest ring."""
    case = one(conn, "SELECT * FROM cases WHERE id = ? AND deleted_at IS NULL", (case_id,))
    if case is None or case["lat"] is None:
        raise ValueError("case must exist and be located before a ring can be built")
    existing = one(conn, "SELECT * FROM rings WHERE case_id = ?", (case_id,))
    if existing:
        return ring_summary(conn, existing["id"])
    s = sop(conn, case["district_id"])
    radius = float(s["ring_radius_m"])
    n = conn.execute("SELECT count(*) FROM rings WHERE district_id = ?", (case["district_id"],)).fetchone()[0]
    ring_id = new_id("ring")
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute(
            "INSERT INTO rings(id, district_id, case_id, label, lat, lon, radius_m, state) VALUES (?,?,?,?,?,?,?,?)",
            (ring_id, case["district_id"], case_id, f"R{n + 1}", case["lat"], case["lon"], radius, "planned"),
        )
        inside = buildings_within(conn, case["district_id"], case["lat"], case["lon"], radius)
        index_bid = inside[0]["id"] if inside and inside[0]["dist_m"] <= 25 else None
        for b in inside:
            t = one(
                conn,
                "SELECT t.id, t.dist_m, t.status, t.is_index FROM targets t WHERE t.building_id = ?",
                (b["id"],),
            )
            hh = households_estimate(b["area_m2"], s["m2_per_household"])
            is_index = 1 if b["id"] == index_bid else 0
            if t is None:
                conn.execute(
                    "INSERT INTO targets(ring_id, building_id, dist_m, households, is_index) VALUES (?,?,?,?,?)",
                    (ring_id, b["id"], b["dist_m"], hh, is_index),
                )
            elif (b["dist_m"] < t["dist_m"] or is_index) and t["status"] == "pending" and not t["is_index"]:
                # nearer to the new case: move it, still counted once
                conn.execute(
                    "UPDATE targets SET ring_id=?, dist_m=?, is_index=?, in_overlap=1, updated_at=? WHERE id=?",
                    (ring_id, b["dist_m"], is_index, now(), t["id"]),
                )
            else:
                conn.execute("UPDATE targets SET in_overlap=1, updated_at=? WHERE id=?", (now(), t["id"]))
        conn.execute("UPDATE cases SET status='ringed', updated_at=? WHERE id=?", (now(), case_id))
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    return ring_summary(conn, ring_id)


def ring_summary(conn: sqlite3.Connection, ring_id: str) -> dict:
    r = one(conn, "SELECT * FROM rings WHERE id = ?", (ring_id,))
    agg = one(
        conn,
        "SELECT count(*) AS buildings, coalesce(sum(households),0) AS households,"
        " coalesce(sum(in_overlap),0) AS overlap,"
        " coalesce(sum(CASE WHEN status='done' THEN households ELSE 0 END),0) AS hh_done,"
        " coalesce(sum(CASE WHEN status IN ('locked','refused') THEN 1 ELSE 0 END),0) AS revisit,"
        " coalesce(sum(CASE WHEN status='sick' THEN 1 ELSE 0 END),0) AS sick"
        " FROM targets WHERE ring_id = ?",
        (ring_id,),
    )
    pct = round(100 * agg["hh_done"] / agg["households"], 1) if agg["households"] else 0.0
    return {**r, **agg, "pct_done": pct, "households_note": "ESTIMATE from footprint area"}
