"""Helpers shared by the route modules."""

from __future__ import annotations

import sqlite3

from ringfence.db import rows


def paged(db: sqlite3.Connection, base_sql: str, params: list, pg: dict, order: str) -> dict:
    total = db.execute(f"SELECT count(*) FROM ({base_sql})", params).fetchone()[0]  # noqa: S608 (internal SQL)
    items = rows(db, f"{base_sql} ORDER BY {order} LIMIT ? OFFSET ?", [*params, pg["limit"], pg["offset"]])  # noqa: S608
    return {"items": items, "total": total, **pg}
