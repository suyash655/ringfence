import json
import sqlite3

import pytest

from ringfence import db as dbm
from ringfence.db import connect, ledger_append, ledger_verify, migrate, one
from ringfence.seed import DISTRICT_ID, polygon_area_centroid, seed

DIGEST = "a" * 64


@pytest.fixture
def conn(tmp_path):
    c = connect(tmp_path / "t.db")
    migrate(c)
    seed(c, buildings_path=None)
    return c


def test_migrate_is_idempotent(tmp_path):
    c = connect(tmp_path / "m.db")
    assert migrate(c) == [
        "001_init",
        "002_field_access",
        "003_a2a",
        "004_locations",
        "005_telegram",
        "006_duplicates",
        "007_response_days",
        "008_death_flag",
        "009_treatment_points",
        "010_outbox",
        "011_field_drill",
    ]
    assert migrate(c) == []


def test_edited_migration_is_refused(tmp_path, monkeypatch):
    c = connect(tmp_path / "m.db")
    migrate(c)
    c.execute("UPDATE schema_migrations SET checksum = 'x'")
    with pytest.raises(RuntimeError, match="edited"):
        migrate(c)


def test_seed_counts_and_idempotent(conn):
    again = seed(conn, buildings_path=None)
    assert again["districts"] == 1 and again["teams"] == 4 and again["people"] == 8
    sop = json.loads(one(conn, "SELECT sop_json FROM districts")["sop_json"])
    assert sop["ring_radius_m"] == 150


def test_case_create_read_update_softdelete(conn):
    conn.execute(
        "INSERT INTO cases(id, district_id, label, reported_at, description, status) VALUES (?,?,?,?,?,?)",
        ("c1", DISTRICT_ID, "C1", dbm.now(), "suspected cholera", "needs_pin"),
    )
    assert one(conn, "SELECT status FROM cases WHERE id='c1'")["status"] == "needs_pin"
    conn.execute("UPDATE cases SET lat=-19.81, lon=34.85, status='located' WHERE id='c1'")
    assert one(conn, "SELECT status FROM cases WHERE id='c1'")["status"] == "located"
    conn.execute("UPDATE cases SET deleted_at=? WHERE id='c1'", (dbm.now(),))
    assert one(conn, "SELECT * FROM cases WHERE id='c1' AND deleted_at IS NULL") is None


@pytest.mark.parametrize(
    "sql,params",
    [
        # located case without coordinates
        (
            "INSERT INTO cases(id, district_id, label, reported_at, description, status) VALUES (?,?,?,?,?,?)",
            ("c9", DISTRICT_ID, "C9", "t", "x", "located"),
        ),
        # unknown role
        (
            "INSERT INTO people(id, district_id, name, role, channel) VALUES (?,?,?,?,?)",
            ("p9", DISTRICT_ID, "x", "boss", "web"),
        ),
        # negative stock
        ("UPDATE stock SET qty = ? WHERE item = 'hygiene_kit'", (-1,)),
        # foreign key: team in unknown district
        (
            "INSERT INTO teams(id, district_id, name, base_lat, base_lon, homes_per_day) VALUES (?,?,?,?,?,?)",
            ("t9", "nowhere", "X", 0, 0, 10),
        ),
        # invalid JSON payload
        (
            "INSERT INTO events(id, district_id, channel, external_id, sender_hash, role, kind, payload_json, synthetic)"
            " VALUES (?,?,?,?,?,?,?,?,?)",
            ("e9", DISTRICT_ID, "judge", "m1", "h", "clinic", "case_report", "{not json", 1),
        ),
        # digest must be a SHA-256 hex
        (
            "INSERT INTO plans(id, district_id, status, digest, plan_json, solver_status, checks_json)"
            " VALUES (?,?,?,?,?,?,?)",
            ("pl9", DISTRICT_ID, "draft", "short", "{}", "OPTIMAL", "{}"),
        ),
    ],
)
def test_constraint_violations(conn, sql, params):
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(sql, params)


def test_event_dedupe_per_channel(conn):
    ins = (
        "INSERT INTO events(id, district_id, channel, external_id, sender_hash, role, kind, payload_json, synthetic)"
        " VALUES (?,?,?,?,?,?,?,?,?)"
    )
    conn.execute(ins, ("e1", DISTRICT_ID, "judge", "msg-1", "h", "clinic", "case_report", "{}", 1))
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(ins, ("e2", DISTRICT_ID, "judge", "msg-1", "h", "clinic", "case_report", "{}", 1))
    conn.execute(ins, ("e3", DISTRICT_ID, "whatsapp", "msg-1", "h", "clinic", "case_report", "{}", 1))


def _plan(conn, pid="pl1"):
    conn.execute(
        "INSERT INTO plans(id, district_id, status, digest, plan_json, solver_status, checks_json) VALUES (?,?,?,?,?,?,?)",
        (pid, DISTRICT_ID, "draft", DIGEST, "{}", "OPTIMAL", "{}"),
    )


def test_ledger_chain_verifies_and_is_append_only(conn):
    _plan(conn)
    for kind in ("approval_requested", "approved", "dispatch"):
        ledger_append(
            conn, district_id=DISTRICT_ID, kind=kind, plan_id="pl1", plan_digest=DIGEST,
            actor_id="p_officer", channel="web", strength="strong", detail={"k": kind},
        )  # fmt: skip
    assert ledger_verify(conn) == (True, 3, "ok")
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        conn.execute("UPDATE ledger SET channel='sms' WHERE seq=2")
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        conn.execute("DELETE FROM ledger WHERE seq=1")


def test_ledger_detects_tampering_even_if_trigger_removed(conn):
    _plan(conn)
    for kind in ("approval_requested", "approved"):
        ledger_append(
            conn, district_id=DISTRICT_ID, kind=kind, plan_id="pl1", plan_digest=DIGEST,
            actor_id="p_officer", channel="web", strength="strong", detail={},
        )  # fmt: skip
    conn.execute("DROP TRIGGER ledger_no_update")
    conn.execute("UPDATE ledger SET strength='weak' WHERE seq=2")
    ok, _, msg = ledger_verify(conn)
    assert not ok and "seq 2" in msg


def test_polygon_area_centroid_square():
    # ~10 m x 10 m square near Beira
    d = 10 / 111_320
    sq = [[34.85, -19.81], [34.85 + d, -19.81], [34.85 + d, -19.81 + d * 1.007], [34.85, -19.81 + d * 1.007]]
    area, lat, lon = polygon_area_centroid(sq)
    assert 90 < area < 110
    assert abs(lon - (34.85 + d / 2)) < 1e-6
