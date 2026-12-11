"""DHIS2-style export (GET /api/export/dhis2): shape, no free text, auth. Export format only."""

import json
from pathlib import Path

from fastapi.testclient import TestClient

from ringfence import dhis2

SAMPLE = Path(__file__).resolve().parents[2] / "data" / "samples" / "linelist_synthetic_50.csv"


def _visit_one(conn, client, case_id):
    ring = client.post(f"/api/cases/{case_id}/ring")
    assert ring.status_code == 201, ring.text
    t = conn.execute("SELECT t.id FROM targets t JOIN rings r ON r.id=t.ring_id LIMIT 1").fetchone()[0]
    conn.execute("UPDATE targets SET status='done', visited_at='2026-11-02T10:00:00Z' WHERE id=?", (t,))


def test_export_shape(client, conn):
    secret = "Maria Joao lives at Rua Secreta 9"
    r = client.post("/api/cases", json={"description": secret, "location_text": "Rua Secreta 9",
                                        "lat": -19.809, "lon": 34.855})  # fmt: skip
    assert r.status_code == 201
    _visit_one(conn, client, r.json()["id"])
    client.post("/api/cases", json={"description": "vague report, needs pin", "location_text": "somewhere"})
    out = client.get("/api/export/dhis2").json()
    assert "not tested against a real dhis2 server" in out["note"].lower()
    assert out["counts"]["cases"] == 2 and out["counts"]["visits"] == 1
    for ev in out["events"]:
        assert ev["program"] == dhis2.DHIS2_MAPPING["program"] == "PROGRAM_UID_TO_CONFIGURE"
        assert ev["orgUnit"].endswith("_TO_CONFIGURE") and ev["programStage"].endswith("_TO_CONFIGURE")
        assert ev["occurredAt"] and ev["status"] in ("ACTIVE", "COMPLETED")
        assert all(
            dv["dataElement"].endswith("_TO_CONFIGURE") and isinstance(dv["value"], str)
            for dv in ev["dataValues"]
        )
    located = [
        e for e in out["events"] if e["programStage"] == dhis2.DHIS2_MAPPING["stage_case"] and "geometry" in e
    ]
    assert located[0]["geometry"] == {"type": "Point", "coordinates": [34.855, -19.809]}
    visit = next(e for e in out["events"] if e["programStage"] == dhis2.DHIS2_MAPPING["stage_visit"])
    vals = {dv["dataElement"]: dv["value"] for dv in visit["dataValues"]}
    assert vals[dhis2.DHIS2_MAPPING["data_elements"]["visit_status"]] == "done"
    assert int(vals[dhis2.DHIS2_MAPPING["data_elements"]["kits"]]) >= 1
    assert visit["geometry"]["type"] == "Point"


def test_export_has_no_free_text(client, conn):
    client.post("/api/cases/import", json={"csv": SAMPLE.read_text(encoding="utf-8")})
    client.post(
        "/api/cases", json={"description": "Maria Joao, phone +258000000", "location_text": "Rua Secreta 9"}
    )
    blob = json.dumps(client.get("/api/export/dhis2").json()["events"])
    for leak in (
        "Maria",
        "+258",
        "Rua Secreta",
        "SYNTHETIC test row",
        "Mercado",
        "Line-list import",
        "description",
    ):
        assert leak not in blob
    names = [r[0] for r in conn.execute("SELECT name FROM people").fetchall()]
    assert not any(n and n in blob for n in names)


def test_export_download_and_auth(client, dbpath):
    r = client.get("/api/export/dhis2?download=true")
    assert r.status_code == 200 and "attachment" in r.headers["content-disposition"]
    from ringfence.app import app

    assert TestClient(app).get("/api/export/dhis2").status_code == 401
