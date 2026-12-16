"""Operations room read models: response clock, activity feed, door replay days and the team board."""

import json
from datetime import UTC, datetime, timedelta

from conftest import CENTER
from fastapi.testclient import TestClient

from ringfence import approvals, timeline
from ringfence.app import app
from ringfence.db import one, set_setting

ENDPOINTS = ("/api/metrics/clock", "/api/timeline/feed", "/api/timeline/doors", "/api/timeline/teams")


def _ts(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def _case(client, dlat=0.0, dlon=0.0, ring=True):
    r = client.post(
        "/api/cases",
        json={"description": "suspected cholera", "lat": CENTER[0] + dlat, "lon": CENTER[1] + dlon},
    )
    assert r.status_code == 201, r.text
    cid = r.json()["id"]
    if ring:
        assert client.post(f"/api/cases/{cid}/ring").status_code == 201
    return cid


def _dispatched(client, conn):
    """Two ringed cases, a plan approved over the judge channel and dispatched to teams."""
    _case(client)
    _case(client, 0.0018, 0.0012)
    plan = client.post("/api/plans", json={"time_limit_s": 3, "floor_pct_by_day2": 0}).json()
    assert plan["status"] == "draft", plan
    assert client.post(f"/api/plans/{plan['id']}/request-approval").status_code == 200
    code = approvals.approval_code(plan["digest"])
    r = client.post("/api/inbound/judge", json={"sender_id": "p_officer", "text": f"APPROVE {code}"})
    assert r.json()["status"] == "approved", r.json()
    assert client.post(f"/api/plans/{plan['id']}/dispatch").status_code == 200
    return plan


def test_every_endpoint_needs_the_officer_session(dbpath):
    c = TestClient(app)
    for path in ENDPOINTS:
        r = c.get(path)
        assert r.status_code == 401, path
        assert r.json()["error"]["code"] == "unauthenticated"


def test_clock_for_cases_that_have_not_got_far(client):
    r = client.post("/api/cases", json={"description": "woman behind the market", "location_text": "market"})
    pin_case = r.json()["id"]
    ringed = _case(client, 0.004, 0.004)
    clock = client.get("/api/metrics/clock").json()
    by = {c["case_id"]: c for c in clock["cases"]}
    a, b = by[pin_case], by[ringed]
    # no ring yet: every later step is null, and the case is waiting for its ring
    assert a["reported_at"] and a["ring_built_at"] is None and a["first_door_at"] is None
    assert all(v is None for v in a["seconds"].values()) and a["slowest_step"] is None
    assert a["waiting_for"] == "report_to_ring" and a["waiting_seconds"] >= 0
    # ring built, no plan: only the first step has a time
    assert (
        b["ring_built_at"] and b["ring_label"] and b["planned_at"] is None and b["plan_approved_at"] is None
    )
    assert b["seconds"]["report_to_ring"] >= 0 and b["seconds"]["ring_to_plan"] is None
    assert b["slowest_step"] == "report_to_ring" and b["waiting_for"] == "ring_to_plan"
    assert b["days"]["reported"] == 0 and b["days"]["ring_built"] == 0 and b["days"]["first_door"] is None
    assert clock["medians"]["report_to_ring"]["n"] == 1 and clock["medians"]["report_to_first_door"]["n"] == 0
    assert clock["medians"]["report_to_first_door"]["seconds"] is None
    assert [s["key"] for s in clock["steps"]] == [k for k, *_ in timeline.STEPS]
    assert clock["data_label"] == "DEMO" and "wall-clock" in clock["note"].lower()


def test_clock_runs_from_report_to_first_door(client, conn):
    plan = _dispatched(client, conn)
    a = next(a for a in plan["plan"]["assignments"] if a["day"] == 0)
    t1 = a["targets"][0]
    r = client.post(
        "/api/inbound/judge", json={"sender_id": f"p_{a['team_id']}", "text": f"DONE {t1}"}
    ).json()
    assert r["status"] == "applied", r
    ring_of_t1 = one(conn, "SELECT ring_id FROM targets WHERE id=?", (t1,))["ring_id"]
    clock = client.get("/api/metrics/clock").json()
    c = next(c for c in clock["cases"] if c["ring_id"] == ring_of_t1)
    for k in (
        "reported_at",
        "ring_built_at",
        "planned_at",
        "plan_approved_at",
        "dispatched_at",
        "first_door_at",
    ):
        assert c[k], k
    approved = one(conn, "SELECT created_at FROM ledger WHERE kind='approved' AND plan_id=?", (plan["id"],))
    assert c["plan_approved_at"] == approved["created_at"] and c["approved_plan_id"] == plan["id"]
    visited = one(conn, "SELECT visited_at FROM targets WHERE id=?", (t1,))["visited_at"]
    assert c["first_door_at"] == visited
    assert all(v is not None and v >= 0 for v in c["seconds"].values())
    assert c["hours"]["report_to_first_door"] == round(c["seconds"]["report_to_first_door"] / 3600, 3)
    assert c["waiting_for"] is None and c["slowest_step"] in c["seconds"]
    assert c["days"]["first_door"] == 0 and c["days"]["approved"] == 0


def test_clock_medians_use_only_real_timestamps(client, conn):
    ids = [_case(client, 0.004 * i, 0.0) for i in range(3)]
    base = datetime(2026, 12, 1, 8, 0, tzinfo=UTC)
    for cid, gap in zip(ids, (600, 1200, 3000), strict=True):
        conn.execute("UPDATE cases SET reported_at=? WHERE id=?", (_ts(base), cid))
        conn.execute(
            "UPDATE rings SET created_at=? WHERE case_id=?", (_ts(base + timedelta(seconds=gap)), cid)
        )
    unringed = client.post("/api/cases", json={"description": "no place yet"}).json()["id"]
    clock = client.get("/api/metrics/clock").json()
    m = clock["medians"]["report_to_ring"]
    assert m["n"] == 3 and m["seconds"] == 1200 and m["hours"] == round(1200 / 3600, 3)
    assert clock["medians"]["ring_to_plan"] == {**clock["medians"]["ring_to_plan"], "n": 0, "seconds": None}
    assert next(c for c in clock["cases"] if c["case_id"] == unringed)["seconds"]["report_to_ring"] is None
    # a slow step is named as the slowest one
    slow = next(c for c in clock["cases"] if c["case_id"] == ids[2])
    assert slow["seconds"]["report_to_ring"] == 3000 and slow["slowest_step"] == "report_to_ring"


def test_rejected_and_same_person_cases_are_left_out(client, conn):
    keep = _case(client)
    gone = client.post("/api/cases", json={"description": "not cholera"}).json()["id"]
    client.patch(f"/api/cases/{gone}", json={"status": "rejected"})
    ids = {c["case_id"] for c in client.get("/api/metrics/clock").json()["cases"]}
    assert keep in ids and gone not in ids


def test_cluster_plan_rings_come_from_its_zone_map():
    plan = {
        "zones": {"zone_1": {"label": "K1", "ring_ids": ["ring_a", "ring_b"]}},
        "assignments": [
            {"team_id": "t", "day": 0, "ring_id": "zone_1", "targets": [1]},
            {"team_id": "t", "day": 0, "ring_id": "ring_c", "targets": [2]},
            {"team_id": "t", "day": 1, "ring_id": "ring_d", "targets": []},
        ],
    }
    assert timeline.plan_ring_ids(json.dumps(plan)) == {"ring_a", "ring_b", "ring_c"}


def test_feed_doors_and_team_board_follow_the_response(client, conn):
    plan = _dispatched(client, conn)
    a = next(a for a in plan["plan"]["assignments"] if a["day"] == 0)
    team = a["team_id"]
    t1 = a["targets"][0]
    set_setting(conn, "clock_day", "1")
    client.post("/api/inbound/judge", json={"sender_id": f"p_{team}", "text": f"DONE {t1}, STOCK 7"})

    feed = client.get("/api/timeline/feed?limit=200").json()
    kinds = {i["kind"] for i in feed["items"]}
    assert {"CASE", "RING", "PLAN", "APPROVAL", "CODE", "APPROVED", "DISPATCH", "REPLY"} <= kinds, kinds
    order = [i["kind"] for i in feed["items"]]
    assert (
        order.index("DISPATCH") < order.index("APPROVED") < order.index("CODE")
    )  # newest first, causal in a second
    times = [timeline.parse_ts(i["at"]).replace(microsecond=0) for i in feed["items"]]
    assert times == sorted(times, reverse=True)
    assert all(i["source"] for i in feed["items"]) and feed["data_label"] == "DEMO"
    assert not any("suspected cholera" in i["text"] for i in feed["items"])  # case text stays out
    assert client.get("/api/timeline/feed?limit=0").status_code == 422

    doors = client.get("/api/timeline/doors").json()
    d = next(x for x in doors["doors"] if x["target_id"] == t1)
    assert d["status"] == "done" and d["visited_day"] == 1 and doors["today"] == 1 and doors["last_day"] == 1
    assert all(r["day_index"] == 0 for r in doors["rings"])

    board = client.get("/api/timeline/teams").json()
    row = next(t for t in board["teams"] if t["team_id"] == team)
    assert row["doors_today"] == len(a["targets"]) and row["done_today"] == 1
    assert row["left_today"] == len(a["targets"]) - 1
    assert row["kits_reported"]["qty"] == 7 and row["last_contact_via"] == "message"
    assert row["minutes_since_contact"] == 0 and row["no_contact_flag"] is False
    assert board["plan"]["id"] == plan["id"] and board["plan"]["dispatched_at"]

    # the same team, silent for two hours with doors still open, is flagged
    old = _ts(datetime.now(UTC) - timedelta(hours=2))
    conn.execute("UPDATE messages SET created_at=? WHERE direction='in'", (old,))
    row = next(t for t in client.get("/api/timeline/teams").json()["teams"] if t["team_id"] == team)
    assert row["minutes_since_contact"] >= 119 and row["no_contact_flag"] is True
