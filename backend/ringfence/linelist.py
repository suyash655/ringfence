"""Line-list import: many cases at once from a CSV, through the same checks as a typed case.

Columns (header names case-insensitive, extra columns ignored):
    reported_date, location_text, lat, lon, age, sex, notes

Each row is decided by rules only. No model reads any of it: CSV text is untrusted.
- lat and lon given and inside the district            -> located case
- lat and lon given but outside the district            -> rejected (no case, coordinates never stored)
- only location_text: the same geocoder gate as the intake agent (agents.intake.geocode): a result
  inside the district and precise enough (box <= 250 m) gives a location, anything else -> needs_pin
- no location at all                                     -> needs_pin
Every case is created with services.create_case, so the "possible duplicate" check is exactly the
one used for typed and messaged cases (rows earlier in the same file count too). Like POST /cases,
the import never builds rings: the officer does that per case.
"""

from __future__ import annotations

import csv
import io
import json
import re
import sqlite3
from datetime import UTC, date, datetime

from ringfence import services
from ringfence.agents import intake

MAX_ROWS = 500
MAX_BYTES = 512 * 1024
MAX_GEOCODES = 25  # Nominatim allows ~1 request/second; more text-only rows than this wait for a pin
COLUMNS = ("reported_date", "location_text", "lat", "lon", "age", "sex", "notes")
_CTRL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")


class LineListError(ValueError):
    """The file as a whole is refused (nothing is imported)."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def _clean(s: str | None, n: int) -> str:
    return " ".join(_CTRL.sub(" ", s or "").split())[:n]


def _age_band(raw: str) -> str:
    raw = raw.strip().lower()
    if raw in ("under5", "5to14", "15plus", "unknown"):
        return raw
    try:
        a = float(raw)
    except ValueError:
        return "unknown"
    if not 0 <= a <= 120:
        return "unknown"
    return "under5" if a < 5 else "5to14" if a < 15 else "15plus"


def _sex(raw: str) -> str:
    r = raw.strip().lower()
    return {"m": "M", "male": "M", "f": "F", "female": "F"}.get(r, "unknown")


def parse(text: str) -> list[dict]:
    """CSV text -> list of {row, fields}. Raises LineListError for a file that is not a usable line list."""
    if not isinstance(text, str) or not text.strip():
        raise LineListError("empty", "the file is empty")
    if len(text.encode("utf-8", "replace")) > MAX_BYTES:
        raise LineListError("too_large", f"the file is larger than {MAX_BYTES // 1024} KB; split it")
    if "\x00" in text:
        raise LineListError("not_csv", "this does not look like a CSV text file")
    text = text.lstrip("﻿")
    # comment lines (e.g. "# SYNTHETIC ...") before the header are skipped
    lines = text.splitlines()
    start = 0
    while start < len(lines) and (not lines[start].strip() or lines[start].lstrip().startswith("#")):
        start += 1
    body = "\n".join(lines[start:])
    try:
        reader = csv.reader(io.StringIO(body))
        header = next(reader, None)
        if not header:
            raise LineListError("not_csv", "no header line found")
        cols = [h.strip().lower() for h in header]
        if not {"lat", "lon", "location_text"} & set(cols):
            raise LineListError(
                "not_csv", "header must include location_text and/or lat, lon (see docs/INTEGRATION.md)"
            )
        out = []
        for n, values in enumerate(reader, start=start + 2):  # file line number (1-based, after the header)
            if not any(v.strip() for v in values):
                continue
            if len(out) >= MAX_ROWS:
                raise LineListError("too_many_rows", f"at most {MAX_ROWS} rows per import; split the file")
            f = {c: (values[i] if i < len(values) else "") for i, c in enumerate(cols) if c in COLUMNS}
            out.append({"row": n, "fields": {c: f.get(c, "") or "" for c in COLUMNS}})
    except csv.Error as e:
        raise LineListError("not_csv", f"could not read the CSV: {e}") from e
    if not out:
        raise LineListError("empty", "the file has a header but no rows")
    return out


def _decide(f: dict, bbox: list[float], geo_ctx: str, data_mode: str, budget: list[int]) -> dict:
    """One row -> {action: 'create'|'reject', lat, lon, reason} using rules only."""
    s, w, n, e = bbox
    rd = f["reported_date"].strip()
    if rd:
        try:
            d = date.fromisoformat(rd[:10])
        except ValueError:
            return {"action": "reject", "reason": "reported_date must be YYYY-MM-DD"}
        if d > datetime.now(UTC).date():
            return {"action": "reject", "reason": "reported_date is in the future"}
    lat_s, lon_s = f["lat"].strip(), f["lon"].strip()
    if lat_s or lon_s:
        if not (lat_s and lon_s):
            return {"action": "reject", "reason": "give both lat and lon, or neither"}
        try:
            lat, lon = float(lat_s), float(lon_s)
        except ValueError:
            return {"action": "reject", "reason": "lat/lon are not numbers"}
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            return {"action": "reject", "reason": "lat/lon out of range"}
        if not (s <= lat <= n and w <= lon <= e):
            return {"action": "reject", "reason": "lat/lon is outside the district's mapped area"}
        return {"action": "create", "lat": lat, "lon": lon, "reason": None}
    place = _clean(f["location_text"], 120)
    if not place:
        return {
            "action": "create",
            "lat": None,
            "lon": None,
            "reason": "no location given: needs an exact pin",
        }
    if budget[0] <= 0:
        return {"action": "create", "lat": None, "lon": None,
                "reason": f"geocoder limit ({MAX_GEOCODES} per import) reached: needs an exact pin"}  # fmt: skip
    budget[0] -= 1
    loc = intake.geocode(place, bbox, geo_ctx, data_mode)
    if loc.get("found") and loc.get("precise"):
        return {"action": "create", "lat": loc["lat"], "lon": loc["lon"], "reason": None,
                "geocoded": f"geocoder ({loc.get('mode')}): box {loc.get('box_m')} m"}  # fmt: skip
    why = (f"place found but not precise (box {loc.get('box_m')} m)" if loc.get("found")
           else (loc.get("reason") or "place not found"))  # fmt: skip
    return {"action": "create", "lat": None, "lon": None, "reason": f"{why}: needs an exact pin"[:200]}


def import_csv(conn: sqlite3.Connection, district_id: str, text: str) -> dict:
    parsed = parse(text)
    d = conn.execute(
        "SELECT bbox_json, geo_context, data_mode FROM districts WHERE id=?", (district_id,)
    ).fetchone()
    bbox = json.loads(d[0])
    budget = [MAX_GEOCODES]
    # Decide every row first (the geocoder may be slow), then write all cases in one transaction.
    decided = [(p, _decide(p["fields"], bbox, d[1] or "", d[2] or "replay", budget)) for p in parsed]
    report: list[dict] = []
    conn.execute("BEGIN IMMEDIATE")
    try:
        for p, dec in decided:
            f = p["fields"]
            if dec["action"] == "reject":
                report.append({"row": p["row"], "status": "rejected", "case_id": None, "label": None,
                               "reason": dec["reason"]})  # fmt: skip
                continue
            notes = _clean(f["notes"], 200)
            desc = (f"Line-list import (row {p['row']}; reported {_clean(f['reported_date'], 10) or 'date not given'};"
                    f" sex {_sex(f['sex'])})" + (f": {notes}" if notes else ""))  # fmt: skip
            c = services.create_case(
                conn, district_id, description=desc, location_text=_clean(f["location_text"], 200) or None,
                lat=dec["lat"], lon=dec["lon"], age_band=_age_band(f["age"]), event_id=None,
            )  # fmt: skip
            if c.get("duplicate_of"):
                status, reason = "duplicate", f"possible duplicate: {c['duplicate_reason']}"
            else:
                status, reason = c["status"], dec.get("reason") or dec.get("geocoded")
            report.append({"row": p["row"], "status": "created" if status == "located" else status,
                           "case_id": c["id"], "label": c["label"], "reason": reason})  # fmt: skip
        totals = {
            k: sum(r["status"] == k for r in report)
            for k in ("created", "needs_pin", "duplicate", "rejected")
        }
        conn.execute(
            "INSERT INTO guardrail_events(district_id, rule, action, detail) VALUES (?,?,?,?)",
            (district_id, "linelist_import", "flagged",
             f"line list: {len(report)} rows; " + ", ".join(f"{k} {v}" for k, v in totals.items())),
        )  # fmt: skip
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    return {"rows": len(report), "totals": totals, "report": report, "max_rows": MAX_ROWS}
