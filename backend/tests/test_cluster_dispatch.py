"""A cluster plan goes the whole way: plan -> approve -> dispatch. Close rings become one work area;
the doors are the same targets, so teams get real door lists and every member ring is in progress."""

from test_strategy import _case

from ringfence import approvals
from ringfence.db import rows


def _cluster_plan(client):
    _case(client)
    _case(client, 0.0015, 0.0)  # about 165 m apart: one cluster
    _case(client, 0.006, 0.006)  # about 900 m away: its own ring
    r = client.post("/api/plans", json={"time_limit_s": 3, "floor_pct_by_day2": 0, "shape": "cluster"})
    assert r.status_code == 201, r.text
    return r.json()


def test_cluster_plan_names_its_zones_and_passes_the_checker(client):
    plan = _cluster_plan(client)
    p = plan["plan"]
    assert plan["status"] == "draft", plan
    assert p["shape"] == "cluster"
    members = sorted(len(z["ring_ids"]) for z in p["zones"].values())
    assert members == [1, 2], p["zones"]  # one cluster of two rings, one ring on its own
    assert plan["checks"]["checker"]["ok"], plan["checks"]["checker"]
    assert {a["ring_id"] for a in p["assignments"]} <= set(p["zones"])


def test_cluster_plan_is_approved_and_dispatched_to_teams(client, conn):
    plan = _cluster_plan(client)
    assert client.post(f"/api/plans/{plan['id']}/request-approval").status_code == 200
    code = approvals.approval_code(plan["digest"])
    r = client.post("/api/inbound/judge", json={"sender_id": "p_officer", "text": f"APPROVE {code}"})
    assert r.json()["status"] == "approved", r.json()

    r = client.post(f"/api/plans/{plan['id']}/dispatch")
    assert r.status_code == 200, r.text
    msgs = [
        m["body"]
        for m in rows(conn, "SELECT body FROM messages WHERE plan_id=? AND direction='out'", (plan["id"],))
    ]
    assert msgs and any("cluster" in b for b in msgs), msgs

    zones = plan["plan"]["zones"]
    day1 = {a["ring_id"] for a in plan["plan"]["assignments"] if a["day"] == 0}
    worked = {rid for z in day1 for rid in zones[z]["ring_ids"]}
    states = {r["id"]: r["state"] for r in rows(conn, "SELECT id, state FROM rings")}
    assert worked and all(states[rid] == "in_progress" for rid in worked), states
    sent = {t for a in plan["plan"]["assignments"] for t in a["targets"]}
    assigned = {r["id"] for r in rows(conn, "SELECT id FROM targets WHERE status='assigned'")}
    assert sent <= assigned


def test_changing_the_cluster_map_breaks_the_approval(client, conn):
    plan = _cluster_plan(client)
    p = dict(plan["plan"])
    assert approvals.digest_of(conn, p) == plan["digest"]
    z = next(iter(p["zones"]))
    p["zones"] = {**p["zones"], z: {**p["zones"][z], "ring_ids": []}}
    assert approvals.digest_of(conn, p) != plan["digest"]


def test_ring_plans_are_unchanged(client):
    _case(client)
    plan = client.post("/api/plans", json={"time_limit_s": 3, "floor_pct_by_day2": 0}).json()
    assert "zones" not in plan["plan"] and "shape" not in plan["plan"]


def test_planner_agent_can_plan_clusters(client):
    _case(client)
    _case(client, 0.0015, 0.0)
    r = client.post("/api/agents/planner", json={"time_limit_s": 3, "shape": "cluster"})
    assert r.status_code == 201, r.text
    plan_id = r.json().get("plan_id")
    assert plan_id, r.json()
    assert client.get(f"/api/plans/{plan_id}").json()["plan"]["shape"] == "cluster"
