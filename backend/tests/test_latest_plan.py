from tests.test_api import _approved_plan

from ringfence import services
from ringfence.agents import coordinator  # noqa: F401  (imported so a rename shows up here)


def _second_plan_same_second(conn, plan_id):
    """A new draft saved in the same second as the dispatched plan (fast machines, scripted replays)."""
    conn.execute(
        "INSERT INTO plans(id, district_id, run_id, day_index, status, digest, plan_json, solver_status, score, bound,"
        " checks_json, created_at) SELECT 'plan_new', district_id, run_id, day_index, 'draft', substr('f' || digest, 1, 64), plan_json,"
        " solver_status, score, bound, checks_json, created_at FROM plans WHERE id=?",
        (plan_id,),
    )


def test_latest_plan_is_the_newest_even_within_one_second(client, conn):
    plan = _approved_plan(client, conn)
    _second_plan_same_second(conn, plan["id"])
    did = conn.execute("SELECT district_id FROM plans WHERE id='plan_new'").fetchone()[0]
    assert services.latest_plan(conn, did)["id"] == "plan_new"
    assert services.latest_plan(conn, did, "status")["status"] == "draft"
