"""Line-list import (POST /api/cases/import) with the SYNTHETIC sample file data/samples/linelist_synthetic_50.csv."""

import json
from pathlib import Path

from fastapi.testclient import TestClient

from ringfence import linelist
from ringfence.agents import intake
from ringfence.db import one
from ringfence.seed import BBOX

SAMPLE = Path(__file__).resolve().parents[2] / "data" / "samples" / "linelist_synthetic_50.csv"


def _import(client, text):
    return client.post("/api/cases/import", json={"csv": text})


def test_sample_file_counts_per_status(client):
    r = _import(client, SAMPLE.read_text(encoding="utf-8"))
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["rows"] == 50
    # offline replay mode: no recording places any landmark precisely, so text-only rows wait for a pin
    assert out["totals"] == {"created": 30, "needs_pin": 15, "duplicate": 3, "rejected": 2}
    listed = client.get("/api/cases?limit=500").json()
    assert listed["total"] == 48  # rejected rows never become cases


def test_nothing_outside_the_district_gets_coordinates(client, conn):
    out = _import(client, SAMPLE.read_text(encoding="utf-8")).json()
    rejected = [r for r in out["report"] if r["status"] == "rejected"]
    assert len(rejected) == 2 and all(
        "outside the district" in r["reason"] and r["case_id"] is None for r in rejected
    )
    s, w, n, e = BBOX
    for c in conn.execute("SELECT lat, lon FROM cases WHERE lat IS NOT NULL").fetchall():
        assert s <= c[0] <= n and w <= c[1] <= e


def test_vague_and_missing_locations_need_a_pin(client, conn):
    out = _import(client, SAMPLE.read_text(encoding="utf-8")).json()
    pins = [r for r in out["report"] if r["status"] == "needs_pin"]
    for r in pins:
        c = one(conn, "SELECT status, lat FROM cases WHERE id=?", (r["case_id"],))
        assert c["status"] == "needs_pin" and c["lat"] is None
    assert sum("no location given" in r["reason"] for r in pins) == 2


def test_duplicates_flagged_like_typed_cases(client, conn):
    out = _import(client, SAMPLE.read_text(encoding="utf-8")).json()
    dups = [r for r in out["report"] if r["status"] == "duplicate"]
    assert len(dups) == 3
    for r in dups:
        c = one(conn, "SELECT duplicate_of FROM cases WHERE id=?", (r["case_id"],))
        assert c["duplicate_of"]
        # a flagged duplicate cannot get a ring until the officer decides, exactly as for a typed case
        assert client.post(f"/api/cases/{r['case_id']}/ring").status_code == 409
    # importing the same file again flags the located rows against the first import
    again = _import(client, SAMPLE.read_text(encoding="utf-8")).json()
    assert again["totals"]["created"] == 0 and again["totals"]["duplicate"] >= 30


def test_import_does_not_build_rings(client, conn):
    _import(client, SAMPLE.read_text(encoding="utf-8"))
    assert conn.execute("SELECT count(*) FROM rings").fetchone()[0] == 0


def test_precise_geocode_locates_text_row_and_model_is_never_called(client, conn, monkeypatch):
    from ringfence.agents import llm

    def no_model(*a, **k):
        raise AssertionError("line-list text must never reach a model")

    monkeypatch.setattr(llm, "complete_json", no_model)
    monkeypatch.setattr(intake.osm, "search", lambda q, **k: [
        {"name": "x", "lat": -19.809, "lon": 34.855, "bbox": [-19.8091, -19.8089, 34.8549, 34.8551]}])  # fmt: skip
    text = "reported_date,location_text\n2026-11-01,Rua 1 de Maio casa 24\n"
    out = _import(client, text).json()
    assert out["totals"]["created"] == 1
    c = one(conn, "SELECT status, lat FROM cases WHERE id=?", (out["report"][0]["case_id"],))
    assert c["status"] == "located" and c["lat"] == -19.809
    # an area-sized result is not precise enough: needs a pin
    monkeypatch.setattr(intake.osm, "search", lambda q, **k: [
        {"name": "x", "lat": -19.809, "lon": 34.855, "bbox": [-19.829, -19.789, 34.835, 34.875]}])  # fmt: skip
    out = _import(client, "location_text,age\nsomewhere big,40\n").json()
    assert out["report"][0]["status"] == "needs_pin" and "not precise" in out["report"][0]["reason"]


def test_bad_rows_rejected_with_reason(client):
    text = "LAT,Lon,Reported_Date,extra\n-19.809,,2026-11-01,x\nabc,34.85,2026-11-01,x\n-19.809,34.855,01/11/2026,x\n"
    out = _import(client, text).json()
    reasons = [r["reason"] for r in out["report"]]
    assert out["totals"]["rejected"] == 3
    assert "both lat and lon" in reasons[0] and "not numbers" in reasons[1] and "YYYY-MM-DD" in reasons[2]


def test_oversize_too_many_rows_and_non_csv_rejected(client, conn):
    big = "location_text,notes\n" + ("x," + "y" * 600 + "\n") * 1000
    r = _import(client, big)
    assert r.status_code == 413 and r.json()["error"]["code"] == "too_large"
    many = "lat,lon\n" + "-19.809,34.855\n" * (linelist.MAX_ROWS + 1)
    r = _import(client, many)
    assert r.status_code == 422 and r.json()["error"]["code"] == "too_many_rows"
    r = _import(client, json.dumps({"not": "a csv"}))
    assert r.status_code == 422 and r.json()["error"]["code"] == "not_csv"
    r = _import(client, "")
    assert r.status_code == 422
    assert conn.execute("SELECT count(*) FROM cases").fetchone()[0] == 0  # a refused file imports nothing


def test_import_needs_officer_session(dbpath):
    from ringfence.app import app

    r = TestClient(app).post("/api/cases/import", json={"csv": SAMPLE.read_text(encoding="utf-8")})
    assert r.status_code == 401
