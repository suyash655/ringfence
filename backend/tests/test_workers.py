"""Solver worker count comes from one setting (RINGFENCE_SOLVER_WORKERS, default min(8, CPUs))."""

import os

from fastapi.testclient import TestClient

from ringfence import planner
from ringfence.config import solver_workers, usable_cpus


def test_default_is_min_8_cpu(monkeypatch):
    monkeypatch.delenv("RINGFENCE_SOLVER_WORKERS", raising=False)
    assert solver_workers() == max(1, min(8, int(usable_cpus())))


def test_env_override_and_bad_values(monkeypatch):
    monkeypatch.setenv("RINGFENCE_SOLVER_WORKERS", "1")
    assert solver_workers() == 1
    monkeypatch.setenv("RINGFENCE_SOLVER_WORKERS", "3")
    assert solver_workers() == 3
    monkeypatch.setenv("RINGFENCE_SOLVER_WORKERS", "0")
    assert solver_workers() == 1  # never zero threads
    monkeypatch.setenv("RINGFENCE_SOLVER_WORKERS", "lots")
    assert solver_workers() == max(1, min(8, int(usable_cpus())))


def test_planner_uses_the_setting(monkeypatch):
    """plan_cpsat with no explicit workers passes the configured count to CP-SAT."""
    seen = []
    real = planner._stage1

    def spy(snap, time_limit_s, workers, hint, slack):
        seen.append(workers)
        return real(snap, time_limit_s, workers, hint, slack)

    monkeypatch.setenv("RINGFENCE_SOLVER_WORKERS", "2")
    monkeypatch.setattr(planner, "_stage1", spy)
    snap = {
        "district_id": "d",
        "day_index": 0,
        "sop": {},
        "kits": 0,
        "rings": [],
        "teams": [],
        "targets": [],
        "rules": {"index_day1": True, "floor_pct_by_day2": 0},
    }
    try:
        planner.plan_cpsat(snap, time_limit_s=1.0)
    except Exception:  # noqa: S110 (an empty snapshot may not plan; we only check the worker count)
        pass
    assert seen and seen[0] == 2


def test_health_shows_workers(monkeypatch):
    from ringfence.app import app

    monkeypatch.setenv("RINGFENCE_SOLVER_WORKERS", "1")
    body = TestClient(app).get("/health").json()
    assert body["solver_workers"] == 1
    assert body["cpu_count"] == os.cpu_count()
