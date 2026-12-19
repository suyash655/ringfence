"""Field watch agent: each detector on seeded data (positive and negative), the run in MOCK mode,
the number-grounding check, the routes (auth, kill switch, one run at a time).

The dispatched plan here is written straight into the database (no solver), so every number is
known: ring R1 on the synthetic test grid, Team A and Team B with 4 doors each on plan day 0 and
Team A with 2 more on plan day 1. Times are fixed and passed in as `at`."""

import json
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from test_core import _ringed

from ringfence import services
from ringfence.agents import fieldwatch as fw
from ringfence.agents import llm
from ringfence.agents.runtime import Run
from ringfence.db import new_id, one, rows, set_setting

T0 = datetime(2026, 12, 17, 8, 0, tzinfo=UTC)


def iso(d: datetime) -> str:
    return d.strftime("%Y-%m-%dT%H:%M:%SZ")


@pytest.fixture(autouse=True)
def mock_llm(monkeypatch):
    monkeypatch.setenv("RINGFENCE_LLM", "mock")


@pytest.fixture
def field(conn):
    """A dispatched plan at T0. Returns {'a': [day-0 ids], 'b': [...], 'a1': [day-1 ids], 'plan_id'}."""
    _ringed(conn, offsets=((0, 0),))
    ids = [r["id"] for r in rows(conn, "SELECT id FROM targets ORDER BY is_index DESC, dist_m, id")]
    assert len(ids) >= 10
    a, b, a1 = ids[:4], ids[4:8], ids[8:10]
    ring = one(conn, "SELECT id FROM rings")["id"]
    plan = {"assignments": [{"team_id": "team_a", "day": 0, "ring_id": ring, "targets": a},
                            {"team_id": "team_b", "day": 0, "ring_id": ring, "targets": b},
                            {"team_id": "team_a", "day": 1, "ring_id": ring, "targets": a1}],
            "rules": {"floor_pct_by_day2": 0.3, "index_day1": True}}  # fmt: skip
    pid = new_id("plan")
    conn.execute(
        "INSERT INTO plans(id, district_id, day_index, status, digest, plan_json, solver_status, checks_json, updated_at)"
        " VALUES (?,?,?,?,?,?,?,?,?)",
        (pid, "munhava", 0, "dispatched", "a" * 64, json.dumps(plan), "TEST", "{}", iso(T0)),
    )
    q = ",".join("?" * len(ids[:10]))
    conn.execute(f"UPDATE targets SET status='assigned' WHERE id IN ({q})", ids[:10])  # noqa: S608
    conn.execute("UPDATE rings SET state='in_progress'")
    conn.execute("UPDATE stock SET qty=1000 WHERE item='hygiene_kit'")
    return {"a": a, "b": b, "a1": a1, "plan_id": pid, "ring": ring}


def visit(conn, tid, status, at):
    conn.execute("UPDATE targets SET status=?, visited_at=? WHERE id=?", (status, iso(at), tid))


def snap(conn, at):
    return fw.snapshot(conn, "munhava", at)


# ---- team_idle ---------------------------------------------------------------------------------------


def test_team_idle_counts_from_dispatch_and_last_visit(conn, field):
    assert fw.detect_team_idle(snap(conn, T0 + timedelta(minutes=30))) == []  # under 45 min
    found = fw.detect_team_idle(snap(conn, T0 + timedelta(minutes=60)))
    assert {a["team_id"] for a in found} == {"team_a", "team_b"}
    a = next(x for x in found if x["team_id"] == "team_a")
    assert a["level"] == "warn" and a["evidence"]["minutes_idle"] == 60
    assert a["evidence"]["doors_left_today"] == 4 and a["evidence"]["threshold_min"] == 45
    # a visit 50 min after dispatch resets Team A's clock; Team B is still idle
    visit(conn, field["a"][0], "done", T0 + timedelta(minutes=50))
    found = fw.detect_team_idle(snap(conn, T0 + timedelta(minutes=60)))
    assert [x["team_id"] for x in found] == ["team_b"]
    # twice the threshold is urgent
    assert fw.detect_team_idle(snap(conn, T0 + timedelta(minutes=95)))[-1]["level"] == "urgent"


def test_team_idle_not_raised_when_no_doors_left(conn, field):
    for t in field["b"]:
        visit(conn, t, "done", T0 + timedelta(minutes=5))
    found = fw.detect_team_idle(snap(conn, T0 + timedelta(minutes=120)))
    assert [x["team_id"] for x in found] == ["team_a"]


def test_team_idle_threshold_from_sop(conn, field):
    s = json.loads(one(conn, "SELECT sop_json FROM districts WHERE id='munhava'")["sop_json"])
    s["field_watch"] = {"idle_min": 90}
    conn.execute("UPDATE districts SET sop_json=? WHERE id='munhava'", (json.dumps(s),))
    assert fw.detect_team_idle(snap(conn, T0 + timedelta(minutes=60))) == []


# ---- gps_mismatch ------------------------------------------------------------------------------------


def test_gps_mismatch_skipped_while_visits_have_no_gps(conn, field):
    _no_field_visits_table(conn)
    s = snap(conn, T0 + timedelta(minutes=60))
    assert s["gps_stored"] is False and fw.detect_gps_mismatch(s) == []


def _no_field_visits_table(conn):
    """Migration 011 (field drill) creates field_visits; drop it to test a database without visit GPS."""
    conn.execute("DROP TABLE IF EXISTS field_visits")


def _field_visits_table(conn):
    """field_visits comes from migration 011; start each test from an empty table."""
    assert fw.has_field_visits(conn)
    conn.execute("DELETE FROM field_visits")


def _fv(conn, team, target, dist, acc, at, offline=0):
    """One phone visit as field.py stores it: an event row, then the field_visits row that points to it."""
    eid = new_id("evt")
    conn.execute(
        "INSERT INTO events(id, district_id, channel, external_id, sender_hash, role, kind, payload_json, synthetic, received_at)"
        " VALUES (?,?,?,?,?,?,?,?,?,?)",
        (eid, "munhava", "web", f"field-{eid}", "h", "chw", "visit_report", "{}", 1, iso(at)),
    )  # fmt: skip
    conn.execute(
        "INSERT INTO field_visits(event_id, team_id, target_id, status, dist_m, accuracy_m, offline, received_at)"
        " VALUES (?,?,?,?,?,?,?,?)",
        (eid, team, target, "done", dist, acc, offline, iso(at)),
    )


def test_gps_mismatch_reads_field_visits_when_the_table_exists(conn, field):
    _field_visits_table(conn)
    far, near = field["a"][0], field["a"][1]
    _fv(conn, "team_a", far, 200, 10, T0 + timedelta(minutes=20), offline=1)
    _fv(conn, "team_a", near, 30, 10, T0 + timedelta(minutes=25))
    _fv(conn, "team_b", field["b"][0], 500, 5, T0 - timedelta(days=1))  # before this dispatch: ignored
    s = snap(conn, T0 + timedelta(minutes=60))
    assert s["gps_stored"] is True
    found = fw.detect_gps_mismatch(s)
    assert len(found) == 1 and found[0]["team_id"] == "team_a"
    e = found[0]["evidence"]
    assert e["visits_far"] == 1 and e["building"] == far and e["farthest_m"] == 200 and e["limit_m"] == 100
    assert e["accuracy_m"] == 10 and e["recorded_offline"] == 1
    assert fw.template({"id": "fw-1", **found[0]})["message"] == (
        f"Team A recorded 1 visit(s) far from the door: building {far} was recorded 200 m away (limit 100 m)."
    )
    # a poor fix (accuracy 150 m) is not called a mismatch
    conn.execute("UPDATE field_visits SET accuracy_m=150 WHERE target_id=?", (far,))
    assert fw.detect_gps_mismatch(snap(conn, T0 + timedelta(minutes=60))) == []


# ---- behind_plan -------------------------------------------------------------------------------------


def _scope(found, scope):
    return [a for a in found if a["evidence"]["scope"] == scope]


def test_behind_plan_pace_on_dispatch_day(conn, field):
    at = T0 + timedelta(hours=4)  # half an 8 h day: about 2 of 4 doors expected
    found = _scope(fw.detect_behind_plan(snap(conn, at)), "team_pace")
    a = next(x for x in found if x["team_id"] == "team_a")
    assert a["evidence"]["doors_visited_today"] == 0 and a["evidence"]["doors_expected_by_now"] == 2
    visit(conn, field["a"][0], "done", T0 + timedelta(hours=1))
    visit(conn, field["a"][1], "locked", T0 + timedelta(hours=2))  # a locked door was still visited
    found = _scope(fw.detect_behind_plan(snap(conn, at)), "team_pace")
    assert [x["team_id"] for x in found] == ["team_b"]
    # no pace check in the first hour
    assert _scope(fw.detect_behind_plan(snap(conn, T0 + timedelta(minutes=30))), "team_pace") == []


def test_behind_plan_carryover_and_day2_floor(conn, field):
    s0 = snap(conn, T0 + timedelta(minutes=10))
    assert _scope(fw.detect_behind_plan(s0), "team_carryover") == []
    assert _scope(fw.detect_behind_plan(s0), "ring_day2_floor") == []  # ring day 1: no floor yet
    set_setting(conn, "clock_day", "1")  # next response day: plan day 1 is today
    found = fw.detect_behind_plan(snap(conn, T0 + timedelta(minutes=10)))
    carry = _scope(found, "team_carryover")
    assert {a["team_id"]: a["evidence"]["doors_open_from_earlier_days"] for a in carry} == {
        "team_a": 4,
        "team_b": 4,
    }
    ring = _scope(found, "ring_day2_floor")
    assert len(ring) == 1 and ring[0]["level"] == "warn"
    e = ring[0]["evidence"]
    assert e["ring_day"] == 2 and e["floor_pct"] == 30 and e["households_done"] == 0
    assert e["households_needed"] > 0
    # past the deadline it is urgent
    set_setting(conn, "clock_day", "2")
    assert _scope(fw.detect_behind_plan(snap(conn, T0)), "ring_day2_floor")[0]["level"] == "urgent"
    # floor met: no ring alert
    conn.execute("UPDATE targets SET status='done', visited_at=?", (iso(T0),))
    assert _scope(fw.detect_behind_plan(snap(conn, T0)), "ring_day2_floor") == []


# ---- kits_low ----------------------------------------------------------------------------------------


def test_kits_low_levels(conn, field):
    s = snap(conn, T0)
    assert fw.detect_kits_low(s) == []  # 1000 kits
    need_today = sum(fw._kits(t, s) for t in s["targets"] if t["id"] in field["a"] + field["b"])
    need_plan = sum(fw._kits(t, s) for t in s["targets"])
    assert need_today < need_plan
    conn.execute("UPDATE stock SET qty=? WHERE item='hygiene_kit'", (need_today,))
    (a,) = fw.detect_kits_low(snap(conn, T0))
    assert a["level"] == "warn" and a["evidence"]["kits_needed_plan"] == need_plan
    assert a["evidence"]["kits_short_plan"] == need_plan - need_today
    conn.execute("UPDATE stock SET qty=0 WHERE item='hygiene_kit'")
    (a,) = fw.detect_kits_low(snap(conn, T0))
    assert a["level"] == "urgent" and a["evidence"]["kits_in_store"] == 0
    assert a["evidence"]["kits_needed_today"] == need_today and a["evidence"]["doors_left_today"] == 8


# ---- sick_unhandled ----------------------------------------------------------------------------------


def test_sick_unhandled_states(conn, field):
    tid = field["b"][2]
    visit(conn, tid, "sick", T0)
    assert fw.detect_sick_unhandled(snap(conn, T0 + timedelta(minutes=10))) == []  # too fresh
    later = T0 + timedelta(minutes=40)
    (a,) = fw.detect_sick_unhandled(snap(conn, later))
    assert a["level"] == "urgent" and a["evidence"]["state"] == "no_case" and a["evidence"]["building"] == tid
    assert fw.template(a | {"id": "fw-1"})["action"] == "place_pin"
    assert a["evidence"]["minutes_since_report"] == 40
    # the case exists but has no pin
    c = services.create_case(conn, "munhava", description=f"SICK reported by Team B at building {tid}",
                             location_text=f"building {tid}", lat=None, lon=None, age_band=None, event_id=None)  # fmt: skip
    assert fw.detect_sick_unhandled(snap(conn, later))[0]["evidence"]["state"] == "needs_pin"
    # pinned, not a duplicate, no ring yet
    b = one(
        conn, "SELECT b.lat, b.lon FROM targets t JOIN buildings b ON b.id=t.building_id WHERE t.id=?", (tid,)
    )
    conn.execute(
        "UPDATE cases SET status='located', lat=?, lon=?, duplicate_of=NULL WHERE id=?",
        (b["lat"], b["lon"], c["id"]),
    )
    (a,) = fw.detect_sick_unhandled(snap(conn, later))
    assert a["evidence"]["state"] == "no_ring" and a["evidence"]["case"] == c["label"]
    assert fw.template(a | {"id": "fw-1"})["action"] == "replan"  # the action matches the suggestion
    # held as a possible duplicate: warn
    first = one(conn, "SELECT id FROM cases WHERE id != ?", (c["id"],))["id"]
    conn.execute("UPDATE cases SET duplicate_of=? WHERE id=?", (first, c["id"]))
    (a,) = fw.detect_sick_unhandled(snap(conn, later))
    assert a["evidence"]["state"] == "possible_duplicate" and a["level"] == "warn"
    conn.execute("UPDATE cases SET duplicate_of=NULL WHERE id=?", (c["id"],))
    # ringed but no plan covers the new ring yet
    from ringfence import geo

    ring = geo.build_ring(conn, c["id"])
    (a,) = fw.detect_sick_unhandled(snap(conn, later))
    assert a["evidence"]["state"] == "ring_not_planned" and a["evidence"]["ring"] == ring["label"]
    # the officer closed it: handled
    conn.execute("UPDATE cases SET status='closed' WHERE id=?", (c["id"],))
    assert fw.detect_sick_unhandled(snap(conn, later)) == []


# ---- phone_offline -----------------------------------------------------------------------------------


def _code(conn, team_id, created, last_used=None):
    conn.execute(
        "INSERT INTO field_access(id, team_id, code_hash, created_at, expires_at, last_used_at) VALUES (?,?,?,?,?,?)",
        (new_id("fa"), team_id, new_id("h"), iso(created), "2099-01-01T00:00:00Z", iso(last_used) if last_used else None),
    )  # fmt: skip


def test_phone_offline(conn, field):
    at = T0 + timedelta(minutes=70)
    assert fw.detect_phone_offline(snap(conn, at)) == []  # no team uses the field app
    _code(conn, "team_a", T0, T0)
    (a,) = fw.detect_phone_offline(snap(conn, at))
    assert (
        a["team_id"] == "team_a"
        and a["evidence"]["minutes_since_seen"] == 70
        and not a["evidence"]["never_seen"]
    )
    # a field-app report 30 min after sign-in counts as seen
    lead = one(
        conn,
        "SELECT p.phone_hash, t.leader_id FROM teams t JOIN people p ON p.id=t.leader_id WHERE t.id='team_a'",
    )
    conn.execute(
        "INSERT INTO events(id, district_id, channel, external_id, sender_hash, role, kind, payload_json, synthetic, received_at)"
        " VALUES (?,?,?,?,?,?,?,?,?,?)",
        (new_id("evt"), "munhava", "web", "field-abcdefgh1", lead["phone_hash"] or fw.phone_hash(lead["leader_id"]),
         "chw", "visit_report", "{}", 1, iso(T0 + timedelta(minutes=30))),
    )  # fmt: skip
    assert fw.detect_phone_offline(snap(conn, at)) == []
    # a visit in field_visits (field-drill table) also counts as seen
    _field_visits_table(conn)
    _code(conn, "team_b", T0, T0)
    assert [a["team_id"] for a in fw.detect_phone_offline(snap(conn, at))] == ["team_b"]
    _fv(conn, "team_b", field["b"][0], 5, 5, T0 + timedelta(minutes=40))
    assert fw.detect_phone_offline(snap(conn, at)) == []
    conn.execute("UPDATE field_access SET revoked_at=? WHERE team_id='team_b'", (iso(T0),))
    conn.execute("DELETE FROM field_visits")
    # a code never used: counted from when it was made
    _code(conn, "team_b", T0)
    (b,) = fw.detect_phone_offline(snap(conn, at))
    assert b["team_id"] == "team_b" and b["evidence"]["never_seen"] is True


# ---- the run (MOCK) ----------------------------------------------------------------------------------


def test_run_mock_returns_contract_shape_with_grounded_words(conn, field):
    _no_field_visits_table(conn)  # so the run also shows how it reports a skipped detector
    conn.execute("UPDATE stock SET qty=0 WHERE item='hygiene_kit'")
    res = fw.run_fieldwatch(conn, "munhava", at=T0 + timedelta(minutes=60))
    assert res["status"] == "succeeded" and res["llm_mode"] == "mock" and res["run_id"].startswith("run_")
    assert res["at"] == "2026-12-17T09:00:00Z" and res["summary"]
    kinds = [a["kind"] for a in res["alerts"]]
    assert kinds[0] == "kits_low" and kinds.count("team_idle") == 2  # urgent first
    for a in res["alerts"]:
        assert set(a) >= {"id", "level", "kind", "team_id", "team", "message", "suggestion", "evidence"}
        assert a["level"] in ("urgent", "warn", "info") and a["action"] in fw.ALLOWED[a["kind"]]
        assert (
            fw.ungrounded_numbers(a["message"] + " " + a["suggestion"], {"t": a["team"], "e": a["evidence"]})
            == []
        )
    idle = next(a for a in res["alerts"] if a["team_id"] == "team_a")
    assert idle["message"] == "Team A has recorded no visit for 60 min and has 4 doors left today."
    assert res["skipped"] and "gps_mismatch" in res["skipped"][0]
    # it is in the agent trace like the other agents, read-only
    run = one(conn, "SELECT agent, status, llm_mode, model FROM agent_runs WHERE id=?", (res["run_id"],))
    assert (
        run["agent"] == "fieldwatch" and run["status"] == "succeeded" and run["model"].startswith("MOCK-LLM")
    )
    tools = [r["tool"] for r in rows(conn, "SELECT tool FROM tool_calls WHERE run_id=?", (res["run_id"],))]
    assert tools[0] == "snapshot" and set(tools) <= fw.TOOLS
    assert not {"dispatch", "approve", "save_plan", "send_reminder", "notify_officer"} & fw.TOOLS
    # nothing changed: the plan is still dispatched, no message was sent
    assert one(conn, "SELECT status FROM plans WHERE id=?", (field["plan_id"],))["status"] == "dispatched"
    assert conn.execute("SELECT count(*) FROM messages").fetchone()[0] == 0
    assert fw.latest(conn, "munhava")["run_id"] == res["run_id"]


def test_run_without_a_plan_has_no_alerts_and_no_model_call(conn):
    res = fw.run_fieldwatch(conn, "munhava")
    assert res["status"] == "succeeded" and res["alerts"] == [] and "No plan is dispatched" in res["summary"]
    assert (
        one(
            conn,
            "SELECT count(*) AS n FROM agent_steps WHERE run_id=? AND summary LIKE 'model:%'",
            (res["run_id"],),
        )["n"]
        == 0
    )


def test_grounding_check_rejects_invented_numbers(conn, field, monkeypatch):
    at = T0 + timedelta(minutes=60)
    alerts = fw.detect_all(snap(conn, at))
    good = fw.mock_word({"alerts": alerts})
    assert fw.check_words(good, alerts) == []
    bad = json.loads(json.dumps(good))
    bad["alerts"][0]["message"] = "Team A has been idle for 999 min."
    bad["alerts"][1]["action"] = "move_kits"  # not allowed for team_idle
    bad["summary"] = "77 alerts."
    errs = fw.check_words(bad, alerts)
    assert (
        any("999" in e for e in errs) and any("move_kits" in e for e in errs) and any("77" in e for e in errs)
    )
    assert fw.check_words({**good, "alerts": good["alerts"][:1]}, alerts)  # every alert must come back
    # a model that keeps inventing numbers: rejected 3 times, then the fixed template is used
    monkeypatch.setitem(llm.MOCKS, "fieldwatch", lambda p: bad)
    res = fw.run_fieldwatch(conn, "munhava", at=at)
    assert res["status"] == "succeeded" and res["wording"] == "template (model output rejected)"
    assert "999" not in json.dumps(res["alerts"])
    rejected = rows(
        conn,
        "SELECT summary FROM agent_steps WHERE run_id=? AND summary LIKE 'model:fieldwatch%REJECTED'",
        (res["run_id"],),
    )
    assert len(rejected) == 3


def test_model_ranks_only_within_a_level(conn, field, monkeypatch):
    conn.execute("UPDATE stock SET qty=0 WHERE item='hygiene_kit'")  # one urgent alert
    at = T0 + timedelta(minutes=60)

    def reversed_rank(p):
        out = fw.mock_word(p)
        return {**out, "alerts": out["alerts"][::-1]}

    monkeypatch.setitem(llm.MOCKS, "fieldwatch", reversed_rank)
    res = fw.run_fieldwatch(conn, "munhava", at=at)
    assert res["alerts"][0]["kind"] == "kits_low"  # the model cannot push an urgent alert down
    assert [a["team"] for a in res["alerts"][1:]] == ["Team B", "Team A"]  # but it ranks the rest


# ---- routes ------------------------------------------------------------------------------------------


def test_routes_need_login(dbpath):
    from ringfence.app import app

    anon = TestClient(app)
    assert anon.get("/api/agents/fieldwatch").status_code == 401
    assert anon.post("/api/agents/fieldwatch").status_code == 401


def test_routes_empty_then_run_then_latest(client, conn):
    r = client.get("/api/agents/fieldwatch")
    assert r.status_code == 200
    assert r.json()["run_id"] is None and r.json()["alerts"] == [] and r.json()["llm_mode"] == "mock"
    r = client.post("/api/agents/fieldwatch")
    assert r.status_code == 200 and r.json()["status"] == "succeeded"
    body = r.json()
    assert set(body) >= {"run_id", "at", "llm_mode", "summary", "alerts"}
    assert client.get("/api/agents/fieldwatch").json()["run_id"] == body["run_id"]
    assert "fieldwatch" in client.get("/api/agents/status").json()["prompts"]
    trace = client.get(f"/api/agents/runs/{body['run_id']}/trace").json()
    assert trace["agent"] == "fieldwatch" and trace["badge"]["kind"] == "mock"


def test_kill_switch_blocks_the_run(client, conn):
    set_setting(conn, "kill_switch", "on")
    body = client.post("/api/agents/fieldwatch").json()
    assert body["status"] == "blocked" and body["alerts"] == [] and "kill switch" in body["summary"]
    assert one(conn, "SELECT status FROM agent_runs WHERE id=?", (body["run_id"],))["status"] == "blocked"
    got = client.get("/api/agents/fieldwatch").json()
    assert got["status"] == "blocked" and got["run_id"] == body["run_id"]
    assert got["summary"] == body["summary"] and got["at"] and body["at"]


def test_one_run_at_a_time(conn):
    stuck = Run(conn, "munhava", "fieldwatch", "test", {}, tools=set())
    res = fw.run_fieldwatch(conn, "munhava")
    assert res["status"] == "blocked" and res["run_id"] == stuck.id and res["alerts"] == []


def test_next_day_runs_the_field_watch_once(conn, field):
    from ringfence import agents

    nd = agents.run_next_day(conn, "munhava", time_limit_s=1)
    assert nd["status"] == "succeeded", nd
    w = nd["field_watch"]
    assert w["status"] == "succeeded" and w["alerts"] >= 1  # yesterday's doors are still open
    run = one(conn, "SELECT agent, trigger FROM agent_runs WHERE id=?", (w["run_id"],))
    assert run["agent"] == "fieldwatch" and run["trigger"] == f"next_day:{nd['run_id']}"
    kinds = {a["kind"] for a in fw.latest(conn, "munhava")["alerts"]}
    assert "behind_plan" in kinds


def test_long_waits_read_in_hours_and_stay_grounded():
    assert fw._dur(47) == "47 min" and fw._dur(119) == "119 min" and fw._dur(1166) == "19 h 26 min"
    ev = {"minutes_idle": 1166, "duration": fw._dur(1166), "doors_left_today": 3, "threshold_min": 45}
    a = {
        "id": "fw-1",
        "kind": "team_idle",
        "level": "urgent",
        "team": "Team A",
        "team_id": "team_a",
        "evidence": ev,
    }
    msg = fw.template(a)["message"]
    assert msg == "Team A has recorded no visit for 19 h 26 min and has 3 doors left today."
    assert fw.ungrounded_numbers(msg, {"t": "Team A", "e": ev}) == []
