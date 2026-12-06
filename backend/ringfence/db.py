"""SQLite access: connections, migrations, small query helpers and the hash-chained ledger.

Why SQLite: it ships with Python (zero setup, $0), a single file is easy to back up and reset
for the demo, and one district with a handful of writers is far below its limits. The SQL is
kept portable so a Postgres move is a driver change, not a rewrite.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import uuid
from collections.abc import Iterable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

MIGRATIONS_DIR = Path(__file__).parent / "migrations"
GENESIS = "0" * 64


def now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


def connect(path: Path | str) -> sqlite3.Connection:
    if str(path) != ":memory:":
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=10, check_same_thread=False, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 5000")
    if str(path) != ":memory:":
        conn.execute("PRAGMA journal_mode = WAL")
    return conn


def migrate(conn: sqlite3.Connection) -> list[str]:
    """Apply pending migrations in order, each in its own transaction. Refuses edited migrations."""
    conn.execute(
        "CREATE TABLE IF NOT EXISTS schema_migrations (version TEXT PRIMARY KEY, checksum TEXT NOT NULL,"
        " applied_at TEXT NOT NULL)"
    )
    done = {r["version"]: r["checksum"] for r in conn.execute("SELECT * FROM schema_migrations")}
    applied = []
    for f in sorted(MIGRATIONS_DIR.glob("*.sql")):
        sql = f.read_text(encoding="utf-8")
        checksum = hashlib.sha256(sql.encode()).hexdigest()
        if f.stem in done:
            if done[f.stem] != checksum:
                raise RuntimeError(
                    f"migration {f.name} was edited after it was applied; add a new one instead"
                )
            continue
        # A migration that rebuilds a table (SQLite cannot change a CHECK in place) declares
        # "-- migrate: foreign_keys=off". Foreign keys are switched off around it (the pragma is
        # ignored inside a transaction) and fully re-checked before the commit.
        fk_off = "-- migrate: foreign_keys=off" in sql
        if fk_off:
            conn.execute("PRAGMA foreign_keys = OFF")
        conn.execute("BEGIN")
        try:
            for stmt in _split_sql(sql):
                conn.execute(stmt)
            if fk_off:
                bad = conn.execute("PRAGMA foreign_key_check").fetchall()
                if bad:
                    raise RuntimeError(f"migration {f.name} broke {len(bad)} foreign key(s)")
            conn.execute("INSERT INTO schema_migrations VALUES (?,?,?)", (f.stem, checksum, now()))
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise
        finally:
            if fk_off:
                conn.execute("PRAGMA foreign_keys = ON")
        applied.append(f.stem)
    return applied


def _split_sql(sql: str) -> Iterable[str]:
    """Split on ';' at statement end, keeping CREATE TRIGGER ... END; blocks whole."""
    buf: list[str] = []
    for line in sql.splitlines():
        if line.strip().startswith("--") and not buf:
            continue
        buf.append(line)
        joined = "\n".join(buf).strip()
        if sqlite3.complete_statement(joined):
            yield joined
            buf = []
    if "\n".join(buf).strip():
        yield "\n".join(buf).strip()


def rows(conn: sqlite3.Connection, sql: str, params: Iterable[Any] = ()) -> list[dict]:
    return [dict(r) for r in conn.execute(sql, tuple(params))]


def one(conn: sqlite3.Connection, sql: str, params: Iterable[Any] = ()) -> dict | None:
    r = conn.execute(sql, tuple(params)).fetchone()
    return dict(r) if r else None


def dumps(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), default=str)


def get_setting(conn: sqlite3.Connection, key: str, default: str | None = None) -> str | None:
    r = one(conn, "SELECT value FROM ops_settings WHERE key = ?", (key,))
    return r["value"] if r else default


def set_setting(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute(
        "INSERT INTO ops_settings(key, value, updated_at) VALUES (?,?,?)"
        " ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at",
        (key, value, now()),
    )


# ---- ledger: append-only, each row commits to the previous one ------------------------------


def _row_hash(prev_hash: str, fields: dict) -> str:
    return hashlib.sha256((prev_hash + dumps(fields)).encode()).hexdigest()


def ledger_append(
    conn: sqlite3.Connection,
    *,
    district_id: str,
    kind: str,
    plan_id: str,
    plan_digest: str,
    actor_id: str | None,
    channel: str,
    strength: str,
    detail: dict,
) -> dict:
    conn.execute("BEGIN IMMEDIATE")
    try:
        last = one(conn, "SELECT hash FROM ledger ORDER BY seq DESC LIMIT 1")
        prev = last["hash"] if last else GENESIS
        created = now()
        fields = {
            "district_id": district_id,
            "kind": kind,
            "plan_id": plan_id,
            "plan_digest": plan_digest,
            "actor_id": actor_id,
            "channel": channel,
            "strength": strength,
            "detail": detail,
            "created_at": created,
        }
        h = _row_hash(prev, fields)
        conn.execute(
            "INSERT INTO ledger(district_id, kind, plan_id, plan_digest, actor_id, channel, strength,"
            " detail_json, prev_hash, hash, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (
                district_id,
                kind,
                plan_id,
                plan_digest,
                actor_id,
                channel,
                strength,
                dumps(detail),
                prev,
                h,
                created,
            ),
        )
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    return {**fields, "prev_hash": prev, "hash": h}


def ledger_verify(conn: sqlite3.Connection) -> tuple[bool, int, str]:
    """Recompute the whole chain. Returns (ok, rows checked, message)."""
    prev = GENESIS
    n = 0
    for r in conn.execute("SELECT * FROM ledger ORDER BY seq"):
        fields = {
            "district_id": r["district_id"],
            "kind": r["kind"],
            "plan_id": r["plan_id"],
            "plan_digest": r["plan_digest"],
            "actor_id": r["actor_id"],
            "channel": r["channel"],
            "strength": r["strength"],
            "detail": json.loads(r["detail_json"]),
            "created_at": r["created_at"],
        }
        if r["prev_hash"] != prev or _row_hash(prev, fields) != r["hash"]:
            return False, n, f"chain broken at seq {r['seq']}"
        prev = r["hash"]
        n += 1
    return True, n, "ok"
