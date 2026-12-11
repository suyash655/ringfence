"""Response shape (Ring / Cluster / Grid) and the supply check. Test buildings are synthetic squares
on a 25 m grid (conftest), so density there is about 1,600 buildings per km2."""

import json

from conftest import CENTER
from fastapi.testclient import TestClient

from ringfence import strategy
from ringfence.app import app


def _case(client, dlat=0.0, dlon=0.0):
    r = client.post(
        "/api/cases",
        json={"description": "suspected cholera", "lat": CENTER[0] + dlat, "lon": CENTER[1] + dlon},
    )
    assert r.status_code == 201, r.text
    cid = r.json()["id"]
    assert client.post(f"/api/cases/{cid}/ring").status_code == 201
    return cid


def _set_sop(conn, **strategy_overrides):
    row = conn.execute("SELECT id, sop_json FROM districts LIMIT 1").fetchone()
    sop = json.loads(row[1])
    sop["strategy"] = {**sop.get("strategy", {}), **strategy_overrides}
    conn.execute("UPDATE districts SET sop_json=? WHERE id=?", (json.dumps(sop), row[0]))
    conn.commit()


def test_auth_required(dbpath):
    c = TestClient(app)
    assert c.get("/api/strategy").status_code == 401
    assert c.post("/api/strategy/compare").status_code == 401


def test_no_cases_is_ring_mode(client):
    r = client.get("/api/strategy")
    assert r.status_code == 200
    a = r.json()
    assert a["mode"] == "ring"
    assert [lt["key"] for lt in a["lights"]] == ["density", "caseload", "capacity"]
    assert a["red_lights"] == 0
    assert "not official" in a["note"]


def test_scattered_cases_stay_rings(client):
    _case(client)
    _case(client, 0.006, 0.006)  # about 900 m apart
    a = client.get("/api/strategy").json()
    assert a["mode"] == "ring"
    assert a["clusters"] == []
    assert a["lights"][1]["value"] == 2


def test_close_cases_become_a_cluster(client):
    _case(client)
    _case(client, 0.0015, 0.0)  # about 165 m apart: within 2 ring radii
    a = client.get("/api/strategy").json()
    assert a["mode"] == "cluster"
    assert len(a["clusters"]) == 1 and len(a["clusters"][0]["cases"]) == 2


def test_three_red_lights_recommend_grid_and_every_shape_is_checked(client, conn):
    for k in range(3):
        _case(client, 0.0004 * k, 0.0005 * k)
    _set_sop(conn, density_red_per_km2=100, caseload_red=3)
    conn.execute("UPDATE stock SET qty=5 WHERE item='hygiene_kit'")
    conn.commit()
    a = client.get("/api/strategy").json()
    assert [lt["red"] for lt in a["lights"]] == [True, True, True]
    assert a["mode"] == "grid"
    assert a["grid_cells"] and a["grid_cells"][0]["polygon"][0] == a["grid_cells"][0]["polygon"][-1]
    c = client.post("/api/strategy/compare", json={"time_limit_s": 2}).json()
    assert c["recommended"] == "grid"
    for name in ("ring", "cluster", "grid"):
        shape = c["shapes"][name]
        assert shape is not None, name
        assert shape["checker_ok"], (name, shape["checker_violations"])
        assert shape["kits_used"] <= 5


def test_supply_truth_shows_homes_without_kits(client, conn):
    _case(client)
    conn.execute("UPDATE stock SET qty=4 WHERE item='hygiene_kit'")
    conn.commit()
    s = client.get("/api/strategy").json()["supply"]
    assert s["kits_in_stock"] == 4
    assert s["homes_with_full_package"] < s["homes_teams_can_visit"]
    assert s["homes_without_kits"] == s["homes_teams_can_visit"] - s["homes_with_full_package"]
    assert s["resupply_request"]["kits_short_for_all_open_homes"] > 0


def test_clusters_link_by_distance():
    cs = [{"label": "A", "lat": -19.80, "lon": 34.85}, {"label": "B", "lat": -19.8020, "lon": 34.85},
          {"label": "C", "lat": -19.83, "lon": 34.85}]  # fmt: skip
    groups = strategy.clusters(cs, 300)
    assert [len(g) for g in groups] == [2, 1]


def test_caseload_counts_cases_still_waiting_for_a_pin(client):
    _case(client)
    r = client.post(
        "/api/cases", json={"description": "suspected cholera", "location_text": "somewhere near the river"}
    )
    assert r.status_code == 201
    light = client.get("/api/strategy").json()["lights"][1]
    assert light["value"] == 2
    assert "waiting for a pin" in light["detail"]
