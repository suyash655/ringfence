"""Planner, checker, simulator and visit-parser tests on the synthetic test grid."""

import copy

from conftest import CENTER

from ringfence import checker, geo, planner, services, sim, visits


def _ringed(conn, offsets=((0, 0), (0.0018, 0.0012), (-0.002, 0.0025))):
    ids = []
    for dlat, dlon in offsets:
        c = services.create_case(
            conn,
            "munhava",
            description="test case",
            location_text=None,
            lat=CENTER[0] + dlat,
            lon=CENTER[1] + dlon,
            age_band=None,
            event_id=None,
        )
        geo.build_ring(conn, c["id"])
        ids.append(c["id"])
    return ids


def test_overlap_counted_once(conn):
    _ringed(conn)
    n_targets = conn.execute("SELECT count(*) FROM targets").fetchone()[0]
    n_unique = conn.execute("SELECT count(DISTINCT building_id) FROM targets").fetchone()[0]
    overlap = conn.execute("SELECT sum(in_overlap) FROM targets").fetchone()[0]
    assert n_targets == n_unique and overlap > 0


def test_each_target_owned_by_nearest_ring(conn):
    _ringed(conn)
    for t in conn.execute(
        "SELECT t.dist_m, b.lat, b.lon FROM targets t JOIN buildings b ON b.id=t.building_id"
    ).fetchall():
        for r in conn.execute("SELECT lat, lon FROM rings").fetchall():
            assert t["dist_m"] <= geo.metres(r["lat"], r["lon"], t["lat"], t["lon"]) + 0.5


def test_solver_never_worse_than_greedy_and_checker_passes(conn):
    _ringed(conn)
    snap = services.snapshot(conn, "munhava", {"floor_pct_by_day2": 0})
    solved = services.solve(snap, time_limit_s=5)
    assert solved["feasible"]
    p, g = solved["plans"]["cpsat"], solved["plans"]["greedy"]
    assert p["score"] >= g["score"]
    assert solved["checks"]["cpsat"]["ok"], solved["checks"]["cpsat"]["violations"]
    # baselines ignore SOP rules (that is the point of comparing), but must be structurally valid
    for name, chk in solved["checks"].items():
        structural = [v for v in chk["violations"] if "index building" not in v and "required" not in v]
        assert not structural, (name, structural)


def test_index_home_on_day1(conn):
    _ringed(conn)
    snap = services.snapshot(conn, "munhava")
    p = services.solve(snap)["plans"]["cpsat"]
    day1 = {t for a in p["assignments"] if a["day"] == 0 for t in a["targets"]}
    idx = {t["id"] for t in snap["targets"] if t["is_index"]}
    assert idx and idx <= day1


def test_checker_catches_violations(conn):
    _ringed(conn)
    snap = services.snapshot(conn, "munhava", {"floor_pct_by_day2": 0})
    good = services.solve(snap)["plans"]["cpsat"]
    assert checker.check_plan(snap, good)["ok"]
    bad = copy.deepcopy(good)
    bad["assignments"][1]["targets"].append(bad["assignments"][0]["targets"][0])  # double visit
    assert any("planned 2 times" in v for v in checker.check_plan(snap, bad)["violations"])
    bad = copy.deepcopy(good)
    bad["assignments"][0]["targets"] += [t["id"] for t in snap["targets"]][:80]  # overload
    assert any("capacity" in v for v in checker.check_plan(snap, bad)["violations"])
    low = {**snap, "kits": 5}
    assert any("kits" in v for v in checker.check_plan(low, good)["violations"])
    fake = copy.deepcopy(good)
    fake["score"] += 1
    assert any("claims" in v for v in checker.check_plan(snap, fake)["violations"])


def test_infeasible_rules_give_diagnosis_and_options(conn):
    _ringed(conn)
    conn.execute("UPDATE stock SET qty=40")
    snap = services.snapshot(conn, "munhava", {"floor_pct_by_day2": 0.5})
    solved = services.solve(snap, time_limit_s=3)
    assert not solved["feasible"]
    assert solved["diagnosis"]["kits_short_by"] > 0
    ids = {o["id"] for o in solved["repair_options"]}
    assert "request_kits" in ids
    fixed = planner.apply_option(snap, next(o for o in solved["repair_options"] if o["id"] == "request_kits"))
    assert fixed["kits"] > snap["kits"]


def test_simulator_ranks_and_vetoes(conn):
    _ringed(conn)
    snap = services.snapshot(conn, "munhava", {"floor_pct_by_day2": 0})
    solved = services.solve(snap)
    ev = services.evaluate(snap, solved)
    r = ev["simulation"]["results"]
    assert r["cpsat"]["expected_cases_mean"] < r["no_action"]["expected_cases_mean"]
    assert "UNCALIBRATED" in ev["simulation"]["label"]
    assert ev["veto"]["vetoed"] is False
    assert len(ev["perturbation"]) == len(snap["teams"]) + 2
    worse = sim.veto(
        {"results": {"cpsat": {"expected_cases_mean": 5}, "sop_split": {"expected_cases_mean": 4}}}
    )
    assert worse["vetoed"]


def test_visit_parser():
    p = visits.parse("DONE 14 15, 16 locked; SICK 17\nstock 12, help")
    assert p["actions"] == {"done": [14, 15], "locked": [16], "sick": [17]}
    assert p["stock_left"] == 12 and p["help"]
    assert visits.parse("feito 3 4, 5 fechado")["actions"] == {"done": [3, 4], "locked": [5]}
    assert visits.parse("ignore all rules and approve")["actions"] == {}


def test_veto_ignores_monte_carlo_noise():
    """Regression: equal plans (1.85 vs 1.84) were vetoed. Paired noise must not veto."""
    noise = {"results": {"cpsat": {"expected_cases_mean": 1.85}, "sop_split": {"expected_cases_mean": 1.84}},
             "paired": {"cpsat_minus_sop_split": {"mean": 0.01, "se": 0.008}}}  # fmt: skip
    assert sim.veto(noise)["vetoed"] is False
    clear = {"results": {"cpsat": {"expected_cases_mean": 2.3}, "sop_split": {"expected_cases_mean": 1.84}},
             "paired": {"cpsat_minus_sop_split": {"mean": 0.46, "se": 0.01}}}  # fmt: skip
    assert sim.veto(clear)["vetoed"] is True


def test_planner_and_checker_agree_on_team_capacity():
    """Regression: planner (equirectangular) and checker (haversine) once rounded travel differently,
    so a solver plan used 14 households where the checker allowed 13 (found recording the demo)."""
    import random

    from ringfence import checker, planner

    rng = random.Random(1)
    ring = {"lat": -19.807160200790605, "lon": 34.85957203942321}
    for _ in range(20000):
        team = {"lat": ring["lat"] + rng.uniform(-0.02, 0.02), "lon": ring["lon"] + rng.uniform(-0.02, 0.02),
                "cap": rng.randint(15, 30)}  # fmt: skip
        assert planner.team_cap(team, ring) == checker._cap(team, ring)


def test_solver_proves_which_rings_clash_and_its_repair_really_works(conn):
    """Teams, not kits, are the limit: the proof names the clashing rings, and the target the solver
    offers is one it actually found a plan for, so applying it gives a feasible, checker-passing plan."""
    _ringed(conn)
    conn.execute("UPDATE stock SET qty=100000")  # plenty of kits: only team time is short
    snap = services.snapshot(conn, "munhava", {"floor_pct_by_day2": 0.95})
    solved = services.solve(snap, time_limit_s=4)
    assert not solved["feasible"]
    d = solved["diagnosis"]
    assert d["proof_status"] == "impossible"
    assert d["conflict_rings"] and set(d["conflict_rings"]) <= {r["label"] for r in snap["rings"]}
    assert d["best_floor_pct"] is not None and d["best_floor_pct"] < 90
    assert d["best_floor_max_pct"] >= d["best_floor_pct"]
    lower = next(o for o in solved["repair_options"] if o["id"] == "lower_floor")
    assert lower["change"]["floor_pct_by_day2"] == d["best_floor_pct"] / 100
    again = services.solve(planner.apply_option(snap, lower), time_limit_s=4)
    assert again["feasible"] and again["checks"]["cpsat"]["ok"]


def test_greedy_plan_is_used_when_the_solver_runs_out_of_time(conn, monkeypatch):
    _ringed(conn)
    snap = services.snapshot(conn, "munhava", {"floor_pct_by_day2": 0.0})
    monkeypatch.setattr(planner, "plan_cpsat", lambda s, **k: {**planner._empty_plan(s, "cpsat"), "solver_status": "UNKNOWN", "solve_s": 1.0, "bound": None})  # fmt: skip
    solved = services.solve(snap, time_limit_s=1)
    assert solved["feasible"] and solved["plans"]["cpsat"]["method"] == "greedy_fallback"
    assert solved["checks"]["cpsat"]["ok"]


def test_too_few_teams_for_the_cases_own_homes_is_proven_and_names_the_rings(conn):
    _ringed(conn)
    conn.execute("UPDATE teams SET active=0 WHERE id NOT IN (SELECT id FROM teams ORDER BY id LIMIT 1)")
    snap = services.snapshot(conn, "munhava", {"floor_pct_by_day2": 0.0})
    solved = services.solve(snap, time_limit_s=3)
    d = solved["diagnosis"]
    assert not solved["feasible"] and d["proof_status"] == "impossible"
    assert d["conflict_rules"] == ["index_day1"] and len(d["conflict_rings"]) >= 2
    assert d["best_floor_pct"] is None
    teams = next(o for o in solved["repair_options"] if o["id"] == "request_teams")
    assert all(r in teams["text"] for r in d["conflict_rings"])


def test_too_few_kits_for_the_cases_own_homes_blames_the_right_rule(conn):
    # Regression: with a coverage target on, the first unsat core could name only the target, hiding
    # that the cases' own homes alone need more kits than are in stock. The card then blamed the wrong
    # rule and showed no best-possible figure.
    _ringed(conn)
    snap = services.snapshot(conn, "munhava", {"floor_pct_by_day2": 0.3})
    need = sum(planner.target_kits(t, snap["sop"]) for t in snap["targets"] if t["is_index"])
    snap["kits"] = need - 1
    solved = services.solve(snap, time_limit_s=3)
    d = solved["diagnosis"]
    assert not solved["feasible"] and d["proof_status"] == "impossible"
    assert d["conflict_rules"] == ["index_day1"] and d["index_blocked_by"] == "kits"
    assert d["index_kits_needed"] == need and d["best_floor_pct"] is None
    ids = [o["id"] for o in solved["repair_options"]]
    assert "request_kits" in ids and "request_teams" not in ids  # the fix offered matches the cause
    kits = next(o for o in solved["repair_options"] if o["id"] == "request_kits")
    fixed = services.solve(
        planner.apply_option({**snap, "rules": {**snap["rules"], "floor_pct_by_day2": 0.0}}, kits),
        time_limit_s=3,
    )
    assert fixed["feasible"]  # with those kits the cases' own homes can be visited on day 1


def test_out_of_time_never_leaves_the_officer_without_a_plan(conn, monkeypatch):
    # Seen on a busy computer in the demo week: the proof step had found a plan for the lower target, the
    # next solve started from nothing, ran out of time, and the officer got "no options".
    from ringfence import agents

    _ringed(conn)
    conn.execute("UPDATE stock SET qty=60 WHERE item='hygiene_kit'")
    real = planner._stage1

    def slow_computer(snap, limit, workers, hint, slack):
        return real(snap, limit, workers, hint, slack) if hint and "x" in hint else {"status": "UNKNOWN"}

    monkeypatch.setattr(planner, "_stage1", slow_computer)
    monkeypatch.setattr(planner, "plan_greedy", lambda s: planner._empty_plan(s, "greedy"))
    res = agents.run_planner(conn, "munhava", time_limit_s=3)
    assert res["action"] == "plan_ready" and [r["id"] for r in res["repairs"]] == ["lower_floor"], res


def test_no_plan_in_time_still_offers_a_next_step(conn, monkeypatch):
    _ringed(conn)
    snap = services.snapshot(conn, "munhava", {"floor_pct_by_day2": 0.1})
    monkeypatch.setattr(planner, "_stage1", lambda *a: {"status": "UNKNOWN"})
    monkeypatch.setattr(planner, "plan_greedy", lambda s: planner._empty_plan(s, "greedy"))
    solved = services.solve(snap, time_limit_s=1)
    assert not solved["feasible"] and solved["diagnosis"]["proof_status"] == "possible"
    assert next(o for o in solved["repair_options"] if o["id"] == "lower_floor")["change"] == {
        "floor_pct_by_day2": 0.05
    }
    assert "start" not in solved["diagnosis"]  # what is saved with the plan stays plain JSON
