"""Following the README (setup, run, open the console) must give a working demo, not an empty app."""

from ringfence.db import connect, migrate
from ringfence.seed import seed_if_empty


def test_empty_database_gets_the_demo_state_once(tmp_path):
    c = connect(tmp_path / "fresh.db")
    migrate(c)
    first = seed_if_empty(c)
    assert first and first["staged"] == ["R1", "R2"]
    assert c.execute("SELECT count(*) FROM people WHERE id='p_officer'").fetchone()[0] == 1  # log-in works
    assert c.execute("SELECT count(*) FROM cases").fetchone()[0] == 2
    assert seed_if_empty(c) is None  # never touches a database that already has a district
    assert c.execute("SELECT count(*) FROM cases").fetchone()[0] == 2
