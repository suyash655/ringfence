"""Agents: Coordinator, Intake, Planner (with Repair) and Follow-up, on a small audited runtime.
Importing this package registers the inbound handlers, so `inbound` itself stays LLM-free."""

from __future__ import annotations

import re

from ringfence import i18n, inbound, services
from ringfence.agents.coordinator import run_coordinator
from ringfence.agents.followup import run_next_day
from ringfence.agents.intake import run_intake
from ringfence.agents.planner_agent import run_planner

__all__ = ["run_coordinator", "run_intake", "run_next_day", "run_planner"]

# Officer commands are routed by fixed keywords, not by the model: a smaller attack surface for
# the one role that can trigger planning.
COMMANDS = [
    (re.compile(r"^\s*(plan|planear|planeie)\b", re.I), "plan"),
    (re.compile(r"^\s*(next day|dia seguinte|novo dia)\b", re.I), "next_day"),
    (re.compile(r"^\s*(status|estado|resumo)\b", re.I), "status"),
]


def _case_report(conn, district_id, event_id, text, person):
    sender = person or {"name": "Unknown sender", "role": "unknown"}
    res = run_intake(conn, district_id, text, event_id=event_id, sender=sender)
    return {
        "status": res.get("action", res["status"]),
        "run_id": res["run_id"],
        "case_id": res.get("case_id"),
    }


def _command(conn, district_id, event_id, text, person):
    cmd = next((name for rx, name in COMMANDS if rx.match(text)), None)
    if cmd == "plan":
        res = run_planner(conn, district_id, trigger=f"command:{event_id}")
        return {"status": res.get("action", res["status"]), "run_id": res["run_id"]}
    if cmd == "next_day":
        res = run_next_day(conn, district_id, trigger=f"command:{event_id}")
        return {"status": res.get("action", res["status"]), "run_id": res["run_id"]}
    if cmd == "status":
        d = services.dashboard(conn, district_id)
        inbound.reply(conn, district_id, person, i18n.t(i18n.district_lang(conn, district_id), "status", day=d["day_index"], rings=d["rings"],
                      cov=d["coverage_pct"], hh=d["households_est"], kits=d["kits_left"], pins=d["cases_need_pin"]), event_id=event_id)  # fmt: skip
        return {"status": "status_sent"}
    inbound.reply(
        conn, district_id, person, i18n.t(i18n.district_lang(conn, district_id), "help"), event_id=event_id
    )
    return {"status": "help_sent"}


inbound.register_handler("case_report", _case_report)
inbound.register_handler("command", _command)
