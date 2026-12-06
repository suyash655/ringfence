"""Nearest treatment point: OSM parsing, officer edits that survive a reload, and the SICK reply."""

from conftest import CENTER
from test_api import _approved_plan

from ringfence import treatment
from ringfence.clients import osm


class FakeOverpass:
    def __init__(self, body):
        self.body, self.calls = body, 0

    def request(self, *a, **kw):
        self.calls += 1
        kw["validate"](self.body)
        return self.body


OSM_BODY = {
    "elements": [
        {
            "type": "node",
            "id": 1,
            "lat": -19.80,
            "lon": 34.85,
            "tags": {"amenity": "hospital", "name": "Hospital A"},
        },
        {"type": "way", "id": 2, "center": {"lat": -19.81, "lon": 34.86}, "tags": {"healthcare": "clinic"}},
        {"type": "way", "id": 3, "tags": {"amenity": "clinic", "name": "no position"}},
        {
            "type": "node",
            "id": 1,
            "lat": -19.80,
            "lon": 34.85,
            "tags": {"amenity": "hospital", "name": "dup"},
        },
    ]
}


def test_osm_health_facilities_parsing():
    pts = osm.health_facilities([-19.85, 34.80, -19.75, 34.90], client=FakeOverpass(OSM_BODY))
    assert [p["osm_ref"] for p in pts] == ["node/1", "way/2"]
    assert (
        pts[0]["name"] == "Hospital A"
        and pts[1]["name"] == "Unnamed clinic (OSM)"
        and pts[1]["kind"] == "clinic"
    )


def test_seeded_demo_district_has_real_osm_points(client):
    s = client.get("/api/treatment-points").json()
    assert (
        s["items"] and all(p["source"] == "osm" for p in s["items"]) and "OpenStreetMap" in s["attribution"]
    )


def test_officer_switch_off_survives_a_reload(client, conn, monkeypatch):
    monkeypatch.setattr(osm, "health_facilities", lambda bbox, **kw: [
        {"osm_ref": "node/1", "name": "Hospital A", "kind": "hospital", "lat": -19.80, "lon": 34.85}])  # fmt: skip
    assert client.post("/api/treatment-points/refresh").json()["added"] == 1
    pid = conn.execute("SELECT id FROM treatment_points WHERE osm_ref='node/1'").fetchone()[0]
    assert client.patch(f"/api/treatment-points/{pid}", json={"active": False}).json()["active"] == 0
    r = client.post("/api/treatment-points/refresh").json()
    assert r["added"] == 0 and r["updated"] == 1
    assert conn.execute("SELECT active FROM treatment_points WHERE id=?", (pid,)).fetchone()[0] == 0
    assert (
        client.post("/api/treatment-points", json={"name": "Far away", "lat": 0, "lon": 0}).status_code == 422
    )
    assert client.patch("/api/treatment-points/tp_nope", json={"active": True}).status_code == 404


def _sick_reply(client, conn):
    plan = _approved_plan(client, conn)
    assert client.post(f"/api/plans/{plan['id']}/dispatch").status_code == 200
    a = next(a for a in plan["plan"]["assignments"] if a["day"] == 0)
    client.post(
        "/api/inbound/judge", json={"sender_id": f"p_{a['team_id']}", "text": f"SICK {a['targets'][0]}"}
    )
    return conn.execute(
        "SELECT body FROM messages WHERE direction='out' ORDER BY rowid DESC LIMIT 1"
    ).fetchone()[0]


def test_sick_reply_names_nearest_active_point_and_danger_signs(client, conn):
    conn.execute("UPDATE treatment_points SET active=0")
    r = client.post(
        "/api/treatment-points", json={"name": "Munhava CTC", "lat": CENTER[0] + 0.001, "lon": CENTER[1]}
    )
    assert r.status_code == 201 and r.json()["source"] == "officer"
    body = _sick_reply(client, conn)  # English by default
    assert (
        "Munhava CTC" in body
        and "km away in a straight line" in body
        and "WHO signs of severe dehydration" in body
    )
    near = treatment.nearest(conn, "munhava", CENTER[0], CENTER[1])
    assert near["name"] == "Munhava CTC" and 100 <= near["distance_m"] <= 120


def test_sick_reply_without_any_point_says_call_the_officer(client, conn):
    conn.execute("UPDATE treatment_points SET active=0")
    # the officer switched the district to Portuguese: the team's reply follows
    assert client.patch("/api/district/language", json={"language": "pt"}).status_code == 200
    assert "Não há posto de tratamento" in _sick_reply(client, conn)


def test_osm_duplicates_are_merged_into_one_facility():
    # Real case from Beira's OSM data: one hospital mapped as a point, as a building outline 111 m away,
    # and again as a point named in another script 60 m away. A team must hear of it once, by one name.
    pts = [
        {"osm_ref": "node/567924679", "name": "Beira Central Hospital", "kind": "hospital", "lat": -19.850819, "lon": 34.8740247},
        {"osm_ref": "node/9171328017", "name": "Bệnh viện", "kind": "hospital", "lat": -19.851251, "lon": 34.8736764},
        {"osm_ref": "way/407458652", "name": "Hospital Central da Beira", "kind": "hospital", "lat": -19.84982, "lon": 34.8739091},
        {"osm_ref": "node/6360091920", "name": "Hospital Pediatrico", "kind": "hospital", "lat": -19.8490297, "lon": 34.8752097},
    ]  # fmt: skip
    out = treatment.merge_duplicates(pts)
    assert [p["name"] for p in out] == [
        "Hospital Pediatrico",
        "Hospital Central da Beira",
    ]  # 162 m apart: kept apart
