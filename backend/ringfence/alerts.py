"""Response warnings: simple, explainable rules over recorded data. The limits live in an editable
file (config/response_limits.json, or RINGFENCE_LIMITS_PATH) that is read on every call. The
numbers there are DEMO DEFAULTS, not official thresholds; every warning says which limit fired."""

from __future__ import annotations

import json
import os
import sqlite3
from pathlib import Path

from ringfence import outbox
from ringfence.config import REPO_ROOT
from ringfence.db import get_setting, one, rows
from ringfence.planner import target_kits

DEFAULTS = {
    "death_reported": {"enabled": True, "action": "Tell the district surveillance focal point today (verify against your SOP)."},
    "ring_overload": {"enabled": True, "window_days": 3, "max_new_cases": 10, "max_open_rings": 10,
                      "action": "Ask the district whether a wider-area response is needed (verify)."},
    "kits_short": {"enabled": True, "action": "Order hygiene kits now or lower kits per home in the SOP."},
}  # fmt: skip


def limits_path() -> Path:
    p = Path(os.getenv("RINGFENCE_LIMITS_PATH", "config/response_limits.json"))
    return p if p.is_absolute() else REPO_ROOT / p


def load_limits() -> tuple[dict, str | None]:
    """(limits, problem). A missing or broken file falls back to DEFAULTS and says so."""
    path = limits_path()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return DEFAULTS, f"{path.name} not found: using built-in defaults"
    except (OSError, ValueError) as e:
        return DEFAULTS, f"{path.name} could not be read ({type(e).__name__}): using built-in defaults"
    if not isinstance(raw, dict):
        return DEFAULTS, f"{path.name} is not a JSON object: using built-in defaults"
    out = {}
    bad = []
    for key, base in DEFAULTS.items():
        section = raw.get(key)
        if section is not None and not isinstance(section, dict):
            bad.append(key)
            section = None
        merged = {**base, **(section or {})}
        for k, v in base.items():  # wrong types fall back, they never crash the console
            if type(merged[k]) is not type(v) or (
                isinstance(v, int) and not isinstance(v, bool) and merged[k] < 1
            ):
                merged[k] = v
        out[key] = merged
    if bad:
        return (
            out,
            f"{path.name}: section(s) {', '.join(bad)} are not objects: using built-in defaults for them",
        )
    return out, None


def response_warnings(conn: sqlite3.Connection, district_id: str) -> dict:
    lim, problem = load_limits()
    today = int(get_setting(conn, "clock_day", "0"))
    items: list[dict] = []

    if lim["death_reported"]["enabled"]:
        dead = rows(
            conn,
            "SELECT label, day_index FROM cases WHERE district_id=? AND death_reported=1 AND deleted_at IS NULL"
            " AND status != 'rejected' ORDER BY reported_at",
            (district_id,),
        )
        if dead:
            labels = ", ".join(
                d["label"] + ("" if d["day_index"] is None else f" (day {d['day_index']})") for d in dead
            )
            items.append({"id": "death_reported", "level": "urgent", "title": f"Death reported: {labels}",
                          "detail": "A report said someone died.", "action": lim["death_reported"]["action"],
                          "limit": "any death"})  # fmt: skip

    ov = lim["ring_overload"]
    if ov["enabled"]:
        since = today - ov["window_days"] + 1
        new = one(
            conn,
            "SELECT count(*) AS n FROM cases WHERE district_id=? AND deleted_at IS NULL AND status != 'rejected'"
            " AND NOT (duplicate_of IS NOT NULL AND status='closed') AND day_index >= ?",
            (district_id, since),
        )["n"]
        open_rings = one(
            conn,
            "SELECT count(*) AS n FROM rings WHERE district_id=? AND deleted_at IS NULL AND state != 'closed'",
            (district_id,),
        )["n"]
        why = []
        if new > ov["max_new_cases"]:
            why.append(
                f"{new} new cases in the last {ov['window_days']} day(s) (limit {ov['max_new_cases']})"
            )
        if open_rings > ov["max_open_rings"]:
            why.append(f"{open_rings} open rings (limit {ov['max_open_rings']})")
        if why:
            items.append({"id": "ring_overload", "level": "warn",
                          "title": "Cases are outnumbering what ring response can handle",
                          "detail": "; ".join(why) + ".", "action": ov["action"],
                          "limit": f"max_new_cases={ov['max_new_cases']}, max_open_rings={ov['max_open_rings']}"})  # fmt: skip

    if lim["kits_short"]["enabled"]:
        sop = json.loads(one(conn, "SELECT sop_json FROM districts WHERE id=?", (district_id,))["sop_json"])
        todo = rows(
            conn,
            "SELECT t.households, t.is_index FROM targets t JOIN rings r ON r.id=t.ring_id WHERE r.district_id=?"
            " AND r.deleted_at IS NULL AND t.status IN ('pending','assigned','locked','refused')",
            (district_id,),
        )
        need = sum(target_kits(t, sop) for t in todo)
        stock = one(conn, "SELECT qty FROM stock WHERE district_id=? AND item='hygiene_kit'", (district_id,))
        have = stock["qty"] if stock else 0
        if need > have:
            items.append({"id": "kits_short", "level": "warn", "title": "Hygiene kits will run short",
                          "detail": f"About {need} kits are needed for homes not yet reached (estimate); {have} in store.",
                          "action": lim["kits_short"]["action"], "limit": "kits needed > kits in store"})  # fmt: skip

    obx = outbox.summary(conn)
    if obx["dead"]:
        names = ", ".join(sorted({d["party"] for d in obx["dead"]}))
        items.append({"id": "messages_dead", "level": "urgent",
                      "title": f"Telegram messages could not be delivered: {names}",
                      "detail": f"{len(obx['dead'])} message(s) failed {outbox.MAX_ATTEMPTS} times and were given up. "
                                f"Last error: {obx['dead'][0]['last_error']}",
                      "action": "Phone or visit these teams and read them their orders; check the Telegram bot.",
                      "limit": f"{outbox.MAX_ATTEMPTS} tries"})  # fmt: skip
    if obx["pending"]:
        names = ", ".join(sorted({d["party"] for d in obx["pending"]}))
        items.append({"id": "messages_retrying", "level": "warn",
                      "title": f"Telegram messages waiting to be resent: {names}",
                      "detail": f"{len(obx['pending'])} message(s) failed to send and are retried automatically, "
                                "waiting longer each time.",
                      "action": "Nothing yet. If this stays, check the bot and the teams' phones.",
                      "limit": f"retried up to {outbox.MAX_ATTEMPTS} times"})  # fmt: skip

    return {
        "items": items,
        "limits_file": f"config/{limits_path().name}",
        "limits_problem": problem,
        "note": "Limits are DEMO DEFAULTS from an editable file, not official thresholds (verify against GTFCC guidance and your SOP).",
    }
