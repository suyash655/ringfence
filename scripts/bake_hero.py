"""Bake the two small JSON files the home page story uses. Stdlib only, deterministic.

Usage:  uv run --offline python scripts/bake_hero.py

Input:  data/cache/munhava_osm_buildings.json (REAL OpenStreetMap footprints, ODbL).
Output: frontend/data/hero_munhava.json  REAL footprints within RADIUS_M of CENTRE, as GeoJSON,
                                         simplified (Douglas-Peucker, SIMPLIFY_M) and rounded to 6 dp.
        frontend/data/hero_story.json    a SYNTHETIC demo replay on those footprints: two made-up
                                         cases, their 150 m rings, a day-1 door list for three teams,
                                         a kit count and made-up visit results. It is NOT output of
                                         RingFence's planner; it only illustrates the steps. The page
                                         labels it DEMO.
"""

from __future__ import annotations

import base64
import hashlib
import json
import math
import random
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "data" / "cache" / "munhava_osm_buildings.json"
OUT_DIR = ROOT / "frontend" / "data"

CENTRE = (34.85695, -19.8100)  # lon, lat: between the two demo cases, Munhava, Beira
RADIUS_M = 400  # footprints kept around CENTRE
SIMPLIFY_M = 0.5  # Douglas-Peucker tolerance in metres (keeps the file small)

# ---- SYNTHETIC scenario (DEMO) ----
CASE_POINTS = [("DEMO-C1", 34.8563, -19.8106), ("DEMO-C2", 34.8576, -19.8094)]
RING_M = 150  # RingFence's default ring radius (not an official rule)
TEAMS = ["Team A", "Team B", "Team C"]
DOORS_PER_TEAM_DAY1 = 24  # DEMO assumption
KITS_PER_DOOR = 1  # DEMO assumption: one household kit per building
KITS_IN_STOCK = 60  # DEMO assumption
OUTCOME_WEIGHTS = [("done", 76), ("locked", 14), ("refused", 8), ("sick", 2)]  # DEMO, made up
SEED = 20261217

KX = 111_320 * math.cos(math.radians(CENTRE[1]))
KY = 110_540


def to_m(lon: float, lat: float) -> tuple[float, float]:
    """Local metres east/north of CENTRE (same equirectangular rule as ringfence.geo.metres)."""
    return ((lon - CENTRE[0]) * KX, (lat - CENTRE[1]) * KY)


def dist(a: tuple[float, float], b: tuple[float, float]) -> float:
    return math.hypot(a[0] - b[0], a[1] - b[1])


def centroid(ring: list[list[float]]) -> tuple[float, float]:
    pts = ring[:-1] if ring[0] == ring[-1] else ring
    return (sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts))


def _seg_dist(p, a, b) -> float:
    (px, py), (ax, ay), (bx, by) = p, a, b
    dx, dy = bx - ax, by - ay
    if dx == dy == 0:
        return math.hypot(px - ax, py - ay)
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / (dx * dx + dy * dy)))
    return math.hypot(px - ax - t * dx, py - ay - t * dy)


def simplify(ring: list[list[float]]) -> list[list[float]]:
    """Douglas-Peucker on a closed ring (in metres), never fewer than 3 distinct corners."""
    pts = [to_m(*p) for p in ring]

    def dp(lo: int, hi: int, keep: set[int]) -> None:
        best, idx = 0.0, -1
        for i in range(lo + 1, hi):
            d = _seg_dist(pts[i], pts[lo], pts[hi])
            if d > best:
                best, idx = d, i
        if best > SIMPLIFY_M and idx > 0:
            keep.add(idx)
            dp(lo, idx, keep)
            dp(idx, hi, keep)

    n = len(pts) - 1  # last point repeats the first
    if n < 4:
        return ring
    far = max(range(1, n), key=lambda i: dist(pts[0], pts[i]))
    keep = {0, far, n}
    dp(0, far, keep)
    dp(far, n, keep)
    out = [ring[i] for i in sorted(keep)]
    return out if len(out) >= 4 else ring


def bake_buildings() -> tuple[dict, list[tuple[float, float]]]:
    raw = json.loads(SRC.read_text(encoding="utf-8"))
    feats, cents = [], []
    for b in raw["buildings"]:
        c = centroid(b["coords"])
        if dist(to_m(*c), (0.0, 0.0)) > RADIUS_M:
            continue
        ring = [[round(x, 6), round(y, 6)] for x, y in simplify(b["coords"])]
        feats.append(
            {
                "type": "Feature",
                "id": b["id"],
                "properties": None,
                "geometry": {"type": "Polygon", "coordinates": [ring]},
            }
        )
        cents.append(to_m(*c))
    return {
        "type": "FeatureCollection",
        "attribution": "Buildings (c) OpenStreetMap contributors (ODbL)",
        "license": "ODbL 1.0, https://www.openstreetmap.org/copyright",
        "source": f"{raw['source']} fetched {raw['fetched_at']}; via data/cache/munhava_osm_buildings.json",
        "note": f"REAL footprints whose centre is within {RADIUS_M} m of the centre; simplified to {SIMPLIFY_M} m, 6 decimals. Baked by scripts/bake_hero.py.",
        "centre": list(CENTRE),
        "radius_m": RADIUS_M,
        "features": feats,
    }, cents


def nn_route(doors: list[int], cents: list[tuple[float, float]], start: tuple[float, float]) -> list[int]:
    """Nearest-neighbour door order from a start point (an illustration, not a street route)."""
    left, out, here = set(doors), [], start
    while left:
        nxt = min(left, key=lambda i: (dist(cents[i], here), i))
        out.append(nxt)
        left.remove(nxt)
        here = cents[nxt]
    return out


def bake_story(cents: list[tuple[float, float]]) -> dict:
    cases = []
    for cid, lon, lat in CASE_POINTS:
        p = to_m(lon, lat)
        home = min(range(len(cents)), key=lambda i: dist(cents[i], p))  # the case home is a real footprint
        cases.append(
            {"id": cid, "building": home, "x": round(cents[home][0], 1), "y": round(cents[home][1], 1)}
        )
    cpos = [(c["x"], c["y"]) for c in cases]
    rings = [sorted(i for i, p in enumerate(cents) if dist(p, cp) <= RING_M) for cp in cpos]
    both = sorted(set(rings[0]) & set(rings[1]))
    unique = sorted(set(rings[0]) | set(rings[1]))
    near = {i: min(dist(cents[i], cp) for cp in cpos) for i in unique}

    # Day 1: the doors nearest a case first (as a CATI ring prioritises), split into three sectors.
    n_day1 = DOORS_PER_TEAM_DAY1 * len(TEAMS)
    day1 = sorted(unique, key=lambda i: (near[i], i))[:n_day1]
    mid = ((cpos[0][0] + cpos[1][0]) / 2, (cpos[0][1] + cpos[1][1]) / 2)
    day1.sort(key=lambda i: (math.atan2(cents[i][1] - mid[1], cents[i][0] - mid[0]), i))
    teams = []
    for t, name in enumerate(TEAMS):
        doors = day1[t * DOORS_PER_TEAM_DAY1 : (t + 1) * DOORS_PER_TEAM_DAY1]
        start = min(doors, key=lambda i: (near[i], i))
        teams.append({"id": f"team_{'abc'[t]}", "name": name, "route": nn_route(doors, cents, cents[start])})

    rng = random.Random(SEED)  # noqa: S311 (made-up demo outcomes, not security)
    names, weights = zip(*OUTCOME_WEIGHTS, strict=True)
    visits = []  # results come back interleaved across the teams, in each team's route order
    for step in range(DOORS_PER_TEAM_DAY1):
        for t in teams:
            visits.append(
                {"building": t["route"][step], "team": t["id"], "status": rng.choices(names, weights)[0]}
            )
    tally = {k: sum(1 for v in visits if v["status"] == k) for k in names}

    kits_day1 = n_day1 * KITS_PER_DOOR
    kits_all = len(unique) * KITS_PER_DOOR
    plan = {
        "cases": [c["id"] for c in cases],
        "radius_m": RING_M,
        "teams": [[t["id"], t["route"]] for t in teams],
    }
    digest = hashlib.sha256(json.dumps(plan, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    code = base64.b32encode(bytes.fromhex(digest[:10])).decode()[:6]
    return {
        "label": "DEMO REPLAY: cases, rings, teams, kits, visits and the approval code are SYNTHETIC. Building footprints are real (OpenStreetMap).",
        "baked_by": "scripts/bake_hero.py (an illustration, not output of the RingFence planner)",
        "assumptions": {
            "ring_m": RING_M,
            "doors_per_team_day1": DOORS_PER_TEAM_DAY1,
            "kits_per_door": KITS_PER_DOOR,
            "kits_in_stock": KITS_IN_STOCK,
            "outcome_weights": dict(OUTCOME_WEIGHTS),
        },
        "cases": cases,
        "rings": [{"case": c["id"], "buildings": r} for c, r in zip(cases, rings, strict=True)],
        "totals": {
            "footprints": len(cents),
            "ring1": len(rings[0]),
            "ring2": len(rings[1]),
            "both": len(both),
            "unique": len(unique),
            "day1_doors": n_day1,
            "kits_day1": kits_day1,
            "kits_all": kits_all,
            "kits_in_stock": KITS_IN_STOCK,
            "kits_short_day1": max(0, kits_day1 - KITS_IN_STOCK),
            "kits_short_all": max(0, kits_all - KITS_IN_STOCK),
            "case_gap_m": round(dist(cpos[0], cpos[1])),
            **{f"visits_{k}": v for k, v in tally.items()},
        },
        "both": both,
        "teams": teams,
        "visits": visits,
        "plan_sha256": digest,
        "approval_code": code,
    }


def main() -> None:
    gj, cents = bake_buildings()
    story = bake_story(cents)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    for name, obj in (("hero_munhava.json", gj), ("hero_story.json", story)):
        p = OUT_DIR / name
        p.write_text(json.dumps(obj, separators=(",", ":")), encoding="utf-8")
        print(f"{p.relative_to(ROOT)}: {p.stat().st_size / 1024:.0f} KB")
    print(f"{len(gj['features'])} footprints; totals {story['totals']}; code {story['approval_code']}")


if __name__ == "__main__":
    main()
