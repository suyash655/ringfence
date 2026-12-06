"""Demo seed. People, teams, stock and cases are SYNTHETIC. Buildings are real OpenStreetMap data.

Load order: district -> channel policy -> people -> teams -> stock -> buildings (from the cached
OSM file, if present) -> ops settings. Idempotent: running it twice changes nothing.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import sqlite3
from pathlib import Path

from ringfence import policy
from ringfence.db import dumps, now, set_setting

DISTRICT_ID = "munhava"
# 1.2 km x 1.2 km demo window around the Nominatim point for "Munhava, Beira" (-19.80884, 34.85544).
BBOX = [-19.8143, 34.8496, -19.8033, 34.8612]  # south, west, north, east
SOP = {
    "name": "Demo CATI settings (RingFence defaults, not an official SOP)",
    "ring_radius_m": 150,
    "radius_source": "RingFence default 150 m, as used in a Nigeria CATI study (PLOS Med 2024; from the implementing"
    " organisations' SOP). Published studies used 100-500 m. Verify against your national SOP",
    "kits_per_household": 1,
    "kits_index_household": 2,
    "horizon_days": 3,
    "day_value": [1.0, 0.6, 0.3],
    "watch_days": 5,
    "m2_per_household": 60,
    "index_day1": True,
    "day2_floor_pct": 0.3,
    "assumptions": "kits per household, day values, the 30% day-2 floor, the 5 watch days and m2 per household"
    " are DEMO ASSUMPTIONS chosen by RingFence, not official targets",
}
CHANNEL_POLICY = [
    ("web", 1, 1, "strong"),
    ("whatsapp", 1, 1, "strong"),
    ("telegram", 1, 1, "strong"),  # only chats linked by a one-time officer code; see migration 005
    ("judge", 1, 1, "strong"),  # simulated WhatsApp for judges; labelled SIMULATED in the UI
    ("sms", 1, 1, "weak"),  # officer-only fallback, recorded as weak in the ledger
    ("ussd", 1, 0, "none"),  # basic phones can report, never approve
    ("system", 0, 0, "none"),
]
TEAMS = [  # synthetic teams; bases are points inside the demo window
    ("team_a", "Team A", -19.8125, 34.8515, 25),
    ("team_b", "Team B", -19.8050, 34.8530, 25),
    ("team_c", "Team C", -19.8070, 34.8595, 22),
    ("team_d", "Team D", -19.8130, 34.8590, 20),
]
DEFAULT_BUILDINGS = Path(__file__).resolve().parents[2] / "data" / "cache" / "munhava_osm_buildings.json"
TREATMENT_POINTS = Path(__file__).resolve().parents[2] / "data" / "cache" / "munhava_osm_health.json"


def phone_hash(phone: str) -> str:
    salt = os.getenv("RINGFENCE_HASH_SALT", "demo-salt-change-me")
    return hashlib.sha256((salt + phone).encode()).hexdigest()


def seed(conn: sqlite3.Connection, buildings_path: Path | None = DEFAULT_BUILDINGS) -> dict:
    counts: dict[str, int] = {}
    conn.execute("BEGIN")
    try:
        conn.execute(
            "INSERT OR IGNORE INTO districts(id, name, country, sop_json, bbox_json, country_name, language, policy_json,"
            " geo_context, data_mode, source, centre_lat, centre_lon) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (DISTRICT_ID, "Munhava, Beira", "MZ", dumps(SOP), dumps(BBOX), "Mozambique", "en",
             dumps({**policy.profile("MZ", "Mozambique"), "sop": SOP}), "Beira, Mozambique", "replay", "seed",
             -19.80884, 34.85544),
        )  # fmt: skip
        conn.executemany("INSERT OR IGNORE INTO channel_policy VALUES (?,?,?,?)", CHANNEL_POLICY)
        people = [("p_officer", "District officer (DEMO)", "officer", "+000000001", "web")]
        people += [
            (f"p_{t[0]}", f"{t[1]} leader (DEMO)", "chw", f"+00000001{i}", "judge")
            for i, t in enumerate(TEAMS)
        ]
        people += [("p_clinic", "Munhava clinic nurse (DEMO)", "clinic", "+000000020", "judge")]
        # two more health centres that reported cases in Beira in 2019 (MapAction/WHO map, 3 Apr 2019);
        # the people are DEMO personas. The Beira replay sends from all three, as the real reports came in.
        people += [("p_clinic_chingussura", "Chingussura health centre nurse (DEMO)", "clinic", "+000000021", "judge"),
                   ("p_clinic_macurungo", "Macurungo health centre nurse (DEMO)", "clinic", "+000000022", "judge")]  # fmt: skip
        for pid, name, role, phone, ch in people:
            conn.execute(
                "INSERT OR IGNORE INTO people(id, district_id, name, role, phone_hash, channel) VALUES (?,?,?,?,?,?)",
                (pid, DISTRICT_ID, name, role, phone_hash(phone), ch),
            )
        for tid, name, lat, lon, cap in TEAMS:
            conn.execute(
                "INSERT OR IGNORE INTO teams(id, district_id, name, leader_id, base_lat, base_lon, homes_per_day, language)"
                " VALUES (?,?,?,?,?,?,?,'en')",
                (tid, DISTRICT_ID, name, f"p_{tid}", lat, lon, cap),
            )
        conn.execute(
            "INSERT OR IGNORE INTO stock(district_id, item, qty) VALUES (?, 'hygiene_kit', 260)",
            (DISTRICT_ID,),
        )
        for k, v in {
            "kill_switch": "off",
            "llm_calls_per_day_cap": "300",
            "spend_cap_usd": "0.00",
            "clock_day": "0",
        }.items():
            conn.execute("INSERT OR IGNORE INTO ops_settings(key, value) VALUES (?,?)", (k, v))
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    counts["buildings"] = (
        load_buildings(conn, buildings_path) if buildings_path and buildings_path.exists() else 0
    )
    from ringfence import treatment  # real OSM health facilities, fetched once (see the script)

    counts["treatment_points"] = treatment.load_cached(conn, DISTRICT_ID, TREATMENT_POINTS)
    for t in ("districts", "people", "teams", "stock", "channel_policy", "buildings"):
        counts[t] = conn.execute(f"SELECT count(*) FROM {t}").fetchone()[0]  # noqa: S608 (fixed names)
    set_setting(conn, "seeded_at", now())
    return counts


def polygon_area_centroid(coords: list[list[float]]) -> tuple[float, float, float]:
    """Area (m2) and centroid of a lon/lat ring, using a local equirectangular projection."""
    lat0 = sum(c[1] for c in coords) / len(coords)
    lon0 = sum(c[0] for c in coords) / len(coords)
    kx, ky = 111_320 * math.cos(math.radians(lat0)), 110_540
    pts = [((c[0] - lon0) * kx, (c[1] - lat0) * ky) for c in coords]  # local origin keeps precision
    a = cx = cy = 0.0
    for (x1, y1), (x2, y2) in zip(pts, pts[1:] + pts[:1], strict=True):
        cross = x1 * y2 - x2 * y1
        a += cross
        cx += (x1 + x2) * cross
        cy += (y1 + y2) * cross
    a /= 2
    if abs(a) < 1e-9:
        return 0.0, lat0, lon0
    return abs(a), lat0 + (cy / (6 * a)) / ky, lon0 + (cx / (6 * a)) / kx


def load_buildings(conn: sqlite3.Connection, path: Path) -> int:
    """Load the cached OSM building file (written by scripts/fetch_area.py)."""
    data = json.loads(path.read_text(encoding="utf-8"))
    return insert_buildings(conn, DISTRICT_ID, data["buildings"])


def insert_buildings(conn: sqlite3.Connection, district_id: str, buildings: list[dict]) -> int:
    """OSM footprints ({id, coords: [[lon, lat], ...]}) -> buildings rows with area and centroid."""
    batch = []
    for b in buildings:
        ring = b["coords"]
        area, lat, lon = polygon_area_centroid(ring)
        if area < 4:  # slivers and mapping errors
            continue
        geom = {"type": "Polygon", "coordinates": [ring + [ring[0]] if ring[0] != ring[-1] else ring]}
        # buildings.source_id is unique, and one OSM building can sit in two overlapping districts:
        # districts other than the seeded demo keep their own copy under "<district>:<osm id>".
        sid = b["id"] if district_id == DISTRICT_ID else f"{district_id}:{b['id']}"
        batch.append((district_id, "osm", sid, lat, lon, round(area, 1), dumps(geom)))
    conn.execute("BEGIN")
    conn.executemany(
        "INSERT OR IGNORE INTO buildings(district_id, source, source_id, lat, lon, area_m2, geometry_json)"
        " VALUES (?,?,?,?,?,?,?)",
        batch,
    )
    conn.execute("COMMIT")
    return len(batch)


# Staged DEMO cases, placed on the real building nearest each point. The two points are
# ~270 m apart, so their 150 m rings overlap and shared buildings are counted once.
STAGED = [
    ("DEMO staged: man 40s, acute watery diarrhoea", "Munhava, near the market", -19.8088, 34.8554),
    ("DEMO staged: girl 6, watery diarrhoea and vomiting", "Munhava, east of the market", -19.8100, 34.8577),
]


def stage_demo(conn: sqlite3.Connection) -> list[dict]:
    """Add the 2 staged DEMO cases and their rings, so the demo starts at "a third case arrives"."""
    from ringfence import geo, services  # local: services imports this module's neighbours

    out = []
    for desc, place, lat, lon in STAGED:
        b = conn.execute(
            "SELECT lat, lon FROM buildings WHERE district_id=? ORDER BY (lat-?)*(lat-?) + (lon-?)*(lon-?) LIMIT 1",
            (DISTRICT_ID, lat, lat, lon, lon),
        ).fetchone()
        case = services.create_case(conn, DISTRICT_ID, description=desc, location_text=place,
                                    lat=b[0], lon=b[1], age_band=None, event_id=None)  # fmt: skip
        out.append({"case": case["label"], "ring": geo.build_ring(conn, case["id"])})
    return out


def seed_if_empty(conn: sqlite3.Connection) -> dict | None:
    """First start of a demo build: an empty database gets the labelled DEMO starting state.

    Without this, following the README (setup, run, open the console) gave an empty app whose log-in
    loops: the password is right but there is no officer record yet. Never touches a database that
    already has a district.
    """
    if conn.execute("SELECT 1 FROM districts LIMIT 1").fetchone():
        return None
    counts = seed(conn)
    staged = stage_demo(conn)
    return {"seed": counts, "staged": [s["ring"]["label"] for s in staged]}
