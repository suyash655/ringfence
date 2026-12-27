"""Follow-up agent ("Next day"): advance the SIMULATED clock, run the read-only field watch, remind teams about open
buildings, move ring states (covered -> watching -> closed after the watch period, sick ->
reopened), re-plan if anything is open, and send the officer a number-checked summary."""

from __future__ import annotations

import json
import sqlite3

from ringfence import guardrails, i18n, inbound, services, visits
from ringfence.agents.planner_agent import run_planner
from ringfence.agents.runtime import AgentStop, Run, busy, prompt, start_alone, ungrounded_numbers
from ringfence.db import get_setting, new_id, now, one, rows, set_setting
from ringfence.geo import sop as load_sop

TOOLS = {
    "advance_clock",
    "open_targets",
    "send_reminder",
    "ring_states",
    "replan",
    "summary",
    "notify_officer",
    "field_watch",
}
SUMMARY_SCHEMA = {
    "type": "object",
    "properties": {"text": {"type": "string", "maxLength": 500}},
    "required": ["text"],
}


def run_next_day(
    conn: sqlite3.Connection,
    district_id: str,
    *,
    trigger: str = "officer",
    time_limit_s: float = 20.0,
    from_day: int | None = None,
) -> dict:
    if busy(conn, district_id, "planner"):
        # the day would move on without a new plan
        return {"run_id": None, "status": "blocked", "llm_mode": None,
                "error": "a plan is being made right now; try again when it is ready"}  # fmt: skip
    _, pv = prompt("summary")
    other, run = start_alone(conn, district_id, "followup", lambda: Run(
        conn, district_id, "followup", trigger, {}, tools=TOOLS, prompt_version=pv))  # fmt: skip
    if run is None:
        return {
            "run_id": other,
            "status": "blocked",
            "llm_mode": None,
            "error": "the next day is already being prepared; wait a moment",
        }
    try:
        today = int(get_setting(conn, "clock_day", "0"))
        if from_day is not None and from_day != today:
            run.step("decide", f"Asked to leave day {from_day}, but it is already day {today}: nothing done")
            return run.finish({"action": "already_done", "day_index": today,
                               "summary": f"It is already day {today}. Nothing was changed."})  # fmt: skip
        run.step("plan", "Advance clock -> remind teams -> update rings -> re-plan if needed -> summary")
        day = run.tool("advance_clock", {}, lambda: _advance(conn))
        watch = run.tool("field_watch", {"day": day}, lambda: _field_watch(conn, district_id, run.id))
        open_by_team = run.tool("open_targets", {}, lambda: _open_assigned(conn, district_id))
        sent = 0
        lang = i18n.district_lang(conn, district_id)
        for team in open_by_team:
            ids = " ".join(str(b) for b in team["buildings"][:20])
            body = i18n.t(lang, "reminder", day=day, n=len(team["buildings"]), ids=ids)
            run.tool("send_reminder", {"team": team["name"], "open": len(team["buildings"])},
                     lambda t=team, b=body: _remind(conn, district_id, t, b))  # fmt: skip
            sent += 1
        states = run.tool("ring_states", {"day": day}, lambda: _ring_states(conn, district_id, day))
        replan = None
        if states["open_targets"]:
            run.step(
                "decide", f"{states['open_targets']} buildings still open: re-plan (needs a new approval)"
            )
            replan = run.tool("replan", {"time_limit_s": time_limit_s},
                              lambda: run_planner(conn, district_id, trigger=f"next_day:{run.id}", time_limit_s=time_limit_s))  # fmt: skip
        else:
            run.step("decide", "Nothing open: no re-plan")
        dash = services.dashboard(conn, district_id)
        facts = {"day_index": day, "coverage_pct": dash["coverage_pct"], "households_est": dash["households_est"],
                 "rings": dash["rings"], "reminders_sent": sent, "rings_reopened": states["reopened"],
                 "rings_closed": states["closed"], "kits_left": dash["kits_left"]}  # fmt: skip
        system, _ = prompt("summary")

        def check(out):
            bad = ungrounded_numbers(out.get("text", ""), facts)
            return [f"numbers not in FACTS: {bad}"] if bad else []

        summ = run.llm_json(
            "summary", system, "FACTS: " + json.dumps(facts), SUMMARY_SCHEMA, {"facts": facts}, check=check
        )
        officer = one(
            conn,
            "SELECT * FROM people WHERE district_id=? AND role='officer' AND deleted_at IS NULL LIMIT 1",
            (district_id,),
        )
        run.tool(
            "notify_officer",
            {"chars": len(summ["text"])},
            lambda: inbound.reply(conn, district_id, officer, guardrails.guard_output(summ["text"])),
        )
        return run.finish({"action": "next_day", "day_index": day, "reminders_sent": sent, "ring_states": states,
                           "replan": {k: replan.get(k) for k in ("run_id", "status", "action", "plan_id")} if replan else None,
                           "summary": summ["text"], "field_watch": watch})  # fmt: skip
    except AgentStop as e:
        return run.fail(e)
    except Exception as e:
        run.fail(e)
        raise


def _field_watch(conn, district_id, run_id) -> dict:
    """Once per response day: the read-only field watch (its own audited run). It only reports; a
    failure there never stops the next day."""
    from ringfence.agents.fieldwatch import run_fieldwatch

    try:
        res = run_fieldwatch(conn, district_id, trigger=f"next_day:{run_id}")
    except Exception as e:  # recorded in the field watch run itself
        return {"run_id": None, "status": "failed", "error": f"{type(e).__name__}: {e}"[:200]}
    return {"run_id": res["run_id"], "status": res["status"], "alerts": len(res["alerts"])}


def _advance(conn) -> int:
    day = int(get_setting(conn, "clock_day", "0")) + 1
    set_setting(conn, "clock_day", str(day))
    return day


def _open_assigned(conn, district_id) -> list[dict]:
    """Open buildings on each team's list in the currently dispatched plan."""
    plan = one(
        conn,
        "SELECT plan_json FROM plans WHERE district_id=? AND status='dispatched' ORDER BY created_at DESC, rowid DESC LIMIT 1",
        (district_id,),
    )
    if plan is None:
        return []
    by_team: dict[str, set[int]] = {}
    for a in json.loads(plan["plan_json"])["assignments"]:
        by_team.setdefault(a["team_id"], set()).update(a["targets"])
    out = []
    for t in rows(
        conn,
        "SELECT id, name, leader_id FROM teams WHERE district_id=? AND deleted_at IS NULL ORDER BY id",
        (district_id,),
    ):
        ids = sorted(by_team.get(t["id"], ()))
        if not ids:
            continue
        q = ",".join("?" * len(ids))
        open_ = [
            r["id"]
            for r in rows(
                conn,
                f"SELECT id FROM targets WHERE id IN ({q}) AND status IN ('assigned','locked') ORDER BY id",  # noqa: S608 (only ? placeholders)
                ids,
            )
        ]
        if open_:
            out.append({**t, "buildings": open_})
    return out


def _remind(conn, district_id, team, body) -> dict:
    res = inbound.send_to_team(team, body, conn=conn)
    conn.execute(
        "INSERT INTO messages(id, district_id, direction, channel, party, body, status) VALUES (?,?,?,?,?,?,?)",
        (new_id("msg"), district_id, "out", res["channel"], team["name"], body, res["status"]),
    )
    return res


def _ring_states(conn, district_id, day) -> dict:
    watch_days = int(load_sop(conn, district_id).get("watch_days", 5))
    reopened = closed = 0
    for r in rows(
        conn,
        "SELECT id, state, watch_until FROM rings WHERE district_id=? AND deleted_at IS NULL",
        (district_id,),
    ):
        st = visits.update_ring_state(conn, r["id"])
        if st == "covered":
            conn.execute(
                "UPDATE rings SET state='watching', watch_until=?, updated_at=? WHERE id=?",
                (f"day:{day + watch_days}", now(), r["id"]),
            )
        elif st == "watching" and r["watch_until"] and day >= int(r["watch_until"].split(":")[1]):
            conn.execute("UPDATE rings SET state='closed', updated_at=? WHERE id=?", (now(), r["id"]))
            closed += 1
        elif st == "reopened":
            reopened += 1
    n_open = one(conn, "SELECT count(*) AS n FROM targets t JOIN rings r ON r.id=t.ring_id WHERE r.district_id=? AND t.status IN ('pending','assigned','locked')"
                 " AND r.state NOT IN ('closed','watching','covered')", (district_id,))["n"]  # fmt: skip
    return {"reopened": reopened, "closed": closed, "open_targets": n_open}
