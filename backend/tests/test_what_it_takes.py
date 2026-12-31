"""The least help that makes an impossible goal possible: proven, tested with a real plan, and never acted on."""

import copy

from tests.test_api import _case

from ringfence import checker, planner, services

D = "munhava"


def _impossible(client, conn):
    _case(client)
    _case(client, 0.0018, 0.0012)
    _case(client, -0.0018, 0.0015)
    snap = services.snapshot(conn, D, {"floor_pct_by_day2": 0.5})
    assert planner.plan_cpsat(snap, 5)["solver_status"] == "INFEASIBLE"
    return snap


def test_answer_works_and_fewer_teams_are_proven_not_enough(client, conn):
    snap = _impossible(client, conn)
    was = copy.deepcopy(snap)
    r = planner.what_it_takes(snap, 40)
    assert r["status"] == "answered" and r["tested"] and r["extra_teams"] >= r["teams_at_least"] >= 1
    # the answer really works: solved again from scratch and verified by the independent checker
    trial = planner._with_extra(snap, r["extra_teams"], r["extra_kits"])
    plan = planner.plan_cpsat(trial, 8, hint=planner.plan_greedy(trial))
    assert checker.check_plan(trial, plan)["ok"]
    # one team fewer than the proven minimum fails in the ORDINARY planner too, however many kits there are
    fewer = planner._with_extra(snap, r["teams_at_least"] - 1, 100_000)
    assert planner.plan_cpsat(fewer, 8)["solver_status"] == "INFEASIBLE"
    assert snap == was  # a question, not a change


def test_kits_only_shortage_asks_for_kits_not_teams(client, conn):
    _case(client)
    snap = services.snapshot(conn, D, {"floor_pct_by_day2": 0.1})
    snap["kits"] = 5
    r = planner.what_it_takes(snap, 20)
    assert r["extra_teams"] == 0 and r["teams_at_least"] == 0 and r["extra_kits"] > 0
    snap["kits"] = 5 + r["extra_kits"]
    assert planner.what_it_takes(snap, 20)["extra_kits"] == 0


def test_reachable_goal_needs_nothing(client, conn):
    _case(client)
    r = planner.what_it_takes(services.snapshot(conn, D, {"floor_pct_by_day2": 0.05}), 20)
    assert (r["extra_teams"], r["extra_kits"], r["teams_proven"], r["kits_proven"]) == (0, 0, True, True)


def test_goal_out_of_reach_says_so_and_does_not_invent_a_number(client, conn, monkeypatch):
    monkeypatch.setattr(planner, "MAX_EXTRA_TEAMS", 0)
    r = planner.what_it_takes(_impossible(client, conn), 20)
    assert r["status"] == "more_than_limit" and r["extra_teams"] is None and r["teams_at_least"] == 1


def test_api_saves_nothing_and_coordinator_uses_it(client, conn):
    assert client.post("/api/what-it-takes", json={}).status_code == 409  # no rings yet
    _case(client)
    _case(client, 0.0018, 0.0012)
    n = lambda t: conn.execute(f"SELECT count(*) FROM {t}").fetchone()[0]  # noqa: E731, S608
    before = (n("plans"), n("teams"), n("messages"))
    r = client.post("/api/what-it-takes", json={"goal_pct": 40})
    assert r.status_code == 200 and r.json()["goal_pct"] == 40, r.text
    assert client.post("/api/what-it-takes", json={"goal_pct": 0}).status_code == 422
    out = client.post(
        "/api/agents/coordinator", json={"text": "How many extra teams would we need to reach the goal?"}
    ).json()
    assert "what_it_takes" in out["steps"] and "extra teams" in out["answer"], out
    assert before == (n("plans"), n("teams"), n("messages"))
