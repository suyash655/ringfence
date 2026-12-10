"""The simulator is an uncalibrated toy model: a bad simulator score is a WARNING, never a veto.
The plan stays an approvable draft, carries the warning, and the warning is logged."""

import logging

from test_core import _ringed

from ringfence import approvals, services


def _vetoed_evaluation(snap, solved):
    ev = services.evaluate(snap, solved)
    ev["veto"] = {
        **ev["veto"],
        "vetoed": True,
        "chosen": 2.3,
        "reference": 1.84,
        "difference": 0.46,
        "threshold": 0.04,
    }
    return ev


class _Grab(logging.Handler):
    def __init__(self):
        super().__init__(logging.WARNING)
        self.records = []

    def emit(self, record):
        self.records.append(record)


def test_sim_veto_keeps_plan_draft_with_warning(conn):
    _ringed(conn)
    snap = services.snapshot(conn, "munhava", {"floor_pct_by_day2": 0})
    solved = services.solve(snap)
    assert solved["feasible"]
    grab = _Grab()
    logging.getLogger("ringfence").addHandler(grab)
    try:
        p = services.save_plan(conn, snap, solved, _vetoed_evaluation(snap, solved), run_id=None)
    finally:
        logging.getLogger("ringfence").removeHandler(grab)
    assert p["status"] == "draft"  # not 'rejected'
    w = p["plan"]["sim_warning"]
    assert w["vetoed"] is True and w["difference"] == 0.46
    assert "not calibrated" in w["message"] and "check the plan before approving" in w["message"]
    assert any("simulator warning" in r.getMessage() and p["id"] in r.getMessage() for r in grab.records)
    # still approvable: the approval code can be requested and used
    req = approvals.request_approval(conn, p["id"])
    out = approvals.approve(conn, p["id"], actor_id="p_officer", channel="web", code=req["code"])
    assert conn.execute("SELECT status FROM plans WHERE id=?", (p["id"],)).fetchone()[0] == "approved"
    assert out


def test_no_warning_when_not_vetoed(conn):
    _ringed(conn)
    snap = services.snapshot(conn, "munhava", {"floor_pct_by_day2": 0})
    solved = services.solve(snap)
    ev = services.evaluate(snap, solved)
    ev["veto"] = {**ev["veto"], "vetoed": False}
    p = services.save_plan(conn, snap, solved, ev, run_id=None)
    assert p["status"] == "draft"
    assert "sim_warning" not in p["plan"]
