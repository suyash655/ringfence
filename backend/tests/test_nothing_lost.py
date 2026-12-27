"""What a team leader texts must never be lost: a sick person becomes a case, doors become visits, and
"applied" is said only when something was applied. (Found by using the app as a customer, 2026-12-26:
"child 5 years watery diarrhoea near school" opened no case and was answered "0 buildings updated".)"""

import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
from tests.test_field import _dispatched, _phone

from ringfence import services, visits
from ringfence.db import one, rows


def _leader(client) -> str:
    return next(p["id"] for p in client.get("/api/people").json()["items"] if p["role"] == "chw")


def _send(client, text: str) -> dict:
    r = client.post("/api/inbound/judge", json={"sender_id": _leader(client), "text": text})
    assert r.status_code == 202, r.text
    return r.json()


def _cases(client) -> int:
    return len(client.get("/api/cases?limit=200").json()["items"])


def _last_reply(client) -> str:
    return next(
        m["body"] for m in client.get("/api/messages?limit=5").json()["items"] if m["direction"] == "out"
    )


@pytest.mark.parametrize(
    "text",
    [
        "child 5 years watery diarrhoea near school",
        "Criança de 5 anos com diarreia aquosa perto da escola",
        "sick child with watery diarrhoea near the market",  # SICK is also a door keyword
    ],
)
def test_leader_text_about_a_sick_person_opens_a_case(client, text):
    before = _cases(client)
    r = _send(client, text)
    assert r["kind"] == "case_report" and r["status"] == "case_created", r
    assert _cases(client) == before + 1


def test_leader_text_with_doors_and_a_sick_person_does_both(client):
    before = _cases(client)
    r = _send(client, "STOCK 4, child 5 years watery diarrhoea, near school")
    assert r["kind"] == "visit_report" and r["status"] == "applied"
    assert r["case"]["status"] == "case_created"
    assert _cases(client) == before + 1


@pytest.mark.parametrize("text", ["aaaaaaaaaa", "ok thanks", "DONE", "done 999999999"])
def test_text_that_changes_nothing_is_not_called_applied(client, text):
    before = _cases(client)
    r = _send(client, text)
    assert r["status"] == "nothing_applied" and _cases(client) == before
    assert "DONE 14 15" in _last_reply(client)  # the reply shows how to write it


def test_help_and_stock_alone_still_count(client):
    assert _send(client, "HELP")["status"] == "applied"
    assert _send(client, "STOCK 12")["status"] == "applied"


def test_case_words_keeps_the_place_and_drops_the_doors():
    assert visits.case_words("DONE 184 185, child 5 watery diarrhoea, near school, LOCKED 186") == (
        "child 5 watery diarrhoea, near school"
    )
    assert visits.case_words("DONE 14, SICK 17") == ""


# ---- found by the independent tester on 2026-12-26 --------------------------------------------------


def _clinic(client) -> str:
    return next(p["id"] for p in client.get("/api/people").json()["items"] if p["role"] == "clinic")


def test_reports_sent_while_the_kill_switch_is_on_are_read_afterwards(client, conn):
    before = _cases(client)
    assert client.post("/api/ops/kill-switch", json={"on": True}).json() == {"on": True, "held": 0}
    sent = []
    for sender, text in [
        (_clinic(client), "Boy 7 with watery diarrhoea and vomiting since last night, near the market"),
        (_leader(client), "STOCK 5, child 3 years watery diarrhoea, near school"),
    ]:
        sent.append(client.post("/api/inbound/judge", json={"sender_id": sender, "text": text}).json())
    assert sent[0]["status"] == "held" and sent[1]["case"]["status"] == "held"
    assert _cases(client) == before  # paused means paused
    assert "saved" in _last_reply(client)  # the sender is told
    assert client.post("/api/ops/kill-switch", json={"on": False}).json() == {"on": False, "held": 2}
    assert _cases(client) == before + 2
    assert client.post("/api/ops/kill-switch", json={"on": False}).json()["held"] == 0
    assert _cases(client) == before + 2  # and only once


def test_refused_retries_do_not_extend_the_rate_limit(client, conn, monkeypatch):
    monkeypatch.setenv("RINGFENCE_RATE_CHW", "3")
    assert [_send(client, "STOCK 1")["status"] for _ in range(5)] == ["applied"] * 3 + ["blocked"] * 2
    # ten minutes later the three accepted ones are old; the refused ones are recent and must not count
    conn.execute("UPDATE events SET received_at='2020-01-01T00:00:00Z' WHERE status='processed'")
    assert _send(client, "STOCK 1")["status"] == "applied"


def test_visits_recorded_offline_survive_a_new_plan(client, conn):
    plan, a = _dispatched(client, conn)
    phone, _ = _phone(client, a["team_id"])
    door, taken = a["targets"][0], a["targets"][1]
    # the officer sends a new plan that no longer lists this team's doors
    conn.execute("UPDATE plans SET status='superseded' WHERE id=?", (plan["id"],))
    conn.execute(
        "INSERT INTO plans(id, district_id, day_index, status, digest, plan_json, solver_status, checks_json)"
        " SELECT 'plan_newer', district_id, 1, 'dispatched', digest, json_set(plan_json, '$.assignments', json('[]')),"
        " solver_status, checks_json FROM plans WHERE id=?",
        (plan["id"],),
    )
    conn.execute("UPDATE targets SET status='done' WHERE id=?", (taken,))
    r = phone.post(
        "/api/field/report",
        json={"key": "late-0001-abcd", "visits": [{"building": door, "status": "done"}, {"building": taken, "status": "locked"}]},
    ).json()  # fmt: skip
    assert [x["building"] for x in r["applied"]] == [door]
    assert r["rejected"] == [{"building": taken, "reason": "already done under a newer plan"}]
    assert one(conn, "SELECT status FROM targets WHERE id=?", (taken,))["status"] == "done"
    # a door this team was never sent is still refused
    listed = {t for x in plan["plan"]["assignments"] if x["team_id"] == a["team_id"] for t in x["targets"]}
    other = next(t["id"] for t in rows(conn, "SELECT id FROM targets") if t["id"] not in listed)
    r = phone.post("/api/field/report", json={"key": "late-0002-abcd", "visits": [{"building": other, "status": "done"}]}).json()  # fmt: skip
    assert not r["applied"]


def test_case_from_a_team_without_a_leader_reaches_the_officer(client, conn):
    phone, _ = _phone(client, "team_a")
    conn.execute("UPDATE teams SET leader_id=NULL WHERE id='team_a'")
    r = phone.post(
        "/api/field/case", json={"key": "case-0009-abcd", "description": "child with watery diarrhoea"}
    )
    assert r.status_code == 201, r.text
    assert any("NEW CASE" in m["body"] for m in client.get("/api/messages?limit=20").json()["items"])


@pytest.mark.parametrize("path", ["cases", "messages", "runs", "ledger"])
def test_absurd_page_offset_is_refused_not_a_crash(client, path):
    assert client.get(f"/api/{path}?offset=99999999999999999999999").status_code == 422


# ---- round 2 of the independent tester, 2026-12-27 ---------------------------------------------------


@pytest.mark.parametrize(
    ("text", "want"),
    [
        ("DONE 4 child 6 years watery diarrhoea at the same house", {"done": [4]}),
        ("DONE 1. Boy 8 years watery diarrhoea near the port", {"done": [1]}),
        ("SICK 7 child 9 years watery diarrhoea", {"sick": [7]}),
        ("SICK 189 child vomiting and diarrhoea", {"sick": [189]}),
        ("7 sick, girl aged 3", {"sick": [7]}),
        ("mtoto miaka 5 anaharisha", {}),
        ("child 7 sick", {"sick": [7]}),
        # the documented grammar is unchanged
        ("DONE 14 15, 16 locked, SICK 17", {"done": [14, 15], "locked": [16], "sick": [17]}),
        ("HECHO 14 y 15", {"done": [14, 15]}),
        ("done 14 and 15 today", {"done": [14, 15]}),
        # two words in one clause: each number belongs to its own word
        ("DONE 14 SICK 16", {"done": [14], "sick": [16]}),
        ("14 done 15 locked", {"done": [14], "locked": [15]}),
        ("not done 14", {}),
    ],
)
def test_only_door_numbers_are_read_as_doors(text, want):
    assert {k: v for k, v in visits.parse(text)["actions"].items() if v} == want


@pytest.mark.parametrize(
    "text", ["No diarrhoea here today", "Nobody has diarrhoea", "sem diarreia", "hakuna kuhara"]
)
def test_no_diarrhoea_is_not_a_report(client, text):
    before = _cases(client)
    assert not visits.ill(text)
    _send(client, text)
    client.post("/api/inbound/judge", json={"sender_id": _clinic(client), "text": text})
    assert _cases(client) == before


@pytest.mark.parametrize(
    "text", ["no water, diarrhoea", "child cannot drink, watery diarrhoea", "no diarrhoea but vomiting"]
)
def test_when_unsure_it_is_a_report(text):
    assert visits.ill(text)


def _sick_cases(conn, door):
    return rows(
        conn, "SELECT label, status, description FROM cases WHERE location_text=?", (f"building {door}",)
    )


def test_one_sick_child_is_one_case_and_undo_is_told_to_the_officer(client, conn):
    _, a = _dispatched(client, conn)
    phone, _ = _phone(client, a["team_id"])
    leader = one(conn, "SELECT leader_id FROM teams WHERE id=?", (a["team_id"],))["leader_id"]
    door, before = a["targets"][0], _cases(client)

    def text(t):
        return client.post("/api/inbound/judge", json={"sender_id": leader, "text": t}).json()

    text(f"SICK {door} child 9 years watery diarrhoea")
    assert _cases(client) == before + 1
    assert "9 years watery diarrhoea" in _sick_cases(conn, door)[0]["description"]  # nothing written is lost
    text(f"UNDO {door}")
    assert "closes it" in _last_reply(client)
    c = _sick_cases(conn, door)
    assert len(c) == 1 and c[0]["status"] == "located" and "UNDO by the team" in c[0]["description"]
    text(f"SICK {door}")
    assert "same case" in _last_reply(client) and "new case" not in _last_reply(client)
    c = _sick_cases(conn, door)
    assert len(c) == 1 and "UNDO" not in c[0]["description"]


def test_only_one_planner_runs_at_a_time(dbpath):
    """Three requests in the same instant: exactly one may start."""
    from ringfence.agents.runtime import Run, start_alone
    from ringfence.db import connect

    gate = threading.Barrier(6)

    def go(_):
        c = connect(dbpath)
        gate.wait()
        try:
            return start_alone(
                c, "munhava", "planner", lambda: Run(c, "munhava", "planner", "t", {}, tools=set())
            )
        finally:
            c.close()

    with ThreadPoolExecutor(6) as ex:
        got = list(ex.map(go, range(6)))
    started = [run.id for _, run in got if run]
    assert len(started) == 1 and all(other == started[0] for other, run in got if not run)


# ---- round 3 of the independent tester, 2026-12-27 ---------------------------------------------------


def test_two_next_day_requests_move_one_day(client, conn):
    r = [
        client.post("/api/agents/next-day", json={"time_limit_s": 1, "from_day": 0}).json() for _ in range(2)
    ]
    assert [x["action"] for x in r] == ["next_day", "already_done"] and "already day 1" in r[1]["summary"]
    assert one(conn, "SELECT value FROM ops_settings WHERE key='clock_day'")["value"] == "1"


def test_next_day_waits_for_a_plan_being_made(client, conn):
    from ringfence.agents.runtime import Run

    Run(conn, "munhava", "planner", "t", {}, tools=set())
    r = client.post("/api/agents/next-day", json={"time_limit_s": 1}).json()
    assert r["status"] == "blocked" and "plan is being made" in r["error"]
    assert (one(conn, "SELECT value FROM ops_settings WHERE key='clock_day'") or {"value": "0"})[
        "value"
    ] == "0"


def test_the_officer_sees_the_leaders_own_words_about_the_place(client, conn):
    _, a = _dispatched(client, conn)
    phone, _ = _phone(client, a["team_id"])
    door = a["targets"][0]
    phone.post("/api/field/case", json={"key": "case-0010-abcd", "description": "child 4 years watery diarrhoea",
                                        "building": door, "place": "by the well"})  # fmt: skip
    c = one(conn, "SELECT location_text, status FROM cases ORDER BY rowid DESC LIMIT 1")
    assert c == {"location_text": f"building {door} · by the well", "status": "located"}


def test_the_reply_names_the_numbers_it_did_not_use(client, conn):
    _, a = _dispatched(client, conn)
    _phone(client, a["team_id"])
    leader = one(conn, "SELECT leader_id FROM teams WHERE id=?", (a["team_id"],))["leader_id"]
    x, y = a["targets"][:2]
    client.post("/api/inbound/judge", json={"sender_id": leader, "text": f"DONE {x} but not {y}"})
    assert f"NOT used, please check: {y}" in _last_reply(client)
    got = {
        r["id"]: r["status"] for r in rows(conn, "SELECT id, status FROM targets WHERE id IN (?,?)", (x, y))
    }
    assert got[x] == "done" and got[y] != "done"


# ---- round 4 of the independent tester, 2026-12-27 ---------------------------------------------------


def test_reports_of_one_team_are_never_stored_under_another(client, conn):
    _, a = _dispatched(client, conn)
    phone, _ = _phone(client, a["team_id"])
    other = one(conn, "SELECT id FROM teams WHERE id<>? ORDER BY id", (a["team_id"],))["id"]
    n = one(conn, "SELECT count(*) n FROM events")["n"]
    for path, body in (("report", {"key": "help-0001-abcd", "help": True, "note": "car broke down"}),
                       ("case", {"key": "case-0011-abcd", "description": "child watery diarrhoea", "place": "well"})):  # fmt: skip
        r = phone.post(f"/api/field/{path}", json={**body, "team_id": other})
        assert (r.status_code, r.json()["error"]["code"]) == (409, "wrong_team")
        assert one(conn, "SELECT count(*) n FROM events")["n"] == n
        assert phone.post(f"/api/field/{path}", json={**body, "team_id": a["team_id"]}).status_code < 300
        n = one(conn, "SELECT count(*) n FROM events")["n"]


@pytest.mark.parametrize(
    ("proof", "words"), [("not_proven", "more time"), ("impossible", "more teams or kits")]
)
def test_the_planner_never_stops_without_a_next_step(client, conn, monkeypatch, proof, words):
    """A slow computer: no plan, and no rule change the agent may propose."""
    _dispatched(client, conn)
    real = services.solve

    def nothing_found(snap, time_limit_s=20.0):
        out = real(snap, time_limit_s=time_limit_s)
        out["plans"]["cpsat"]["solver_status"] = "UNKNOWN"
        diag = {"proof_status": proof, "kits_short_by": 0, "capacity_short_by": 0, "deadline_day": 3}
        return {**out, "feasible": False, "diagnosis": diag, "repair_options": []}

    monkeypatch.setattr(services, "solve", nothing_found)
    r = client.post("/api/agents/planner", json={"time_limit_s": 1}).json()
    assert r["action"] == "escalated" and words in r["manual_options"][0]["text"]
    plan = client.get(f"/api/plans/{r['plan_id']}").json()
    assert words in plan["checks"]["repair_options"][0]["text"]  # what the officer's screen lists


def test_a_sick_person_at_a_door_not_on_the_list_is_never_lost(client, conn):
    _, a = _dispatched(client, conn)
    leader = one(conn, "SELECT leader_id FROM teams WHERE id=?", (a["team_id"],))["leader_id"]
    for text in ("SICK 9999, aged 42", "SICK 9999 watery diarrhoea child 3 years"):
        n = one(conn, "SELECT count(*) n FROM cases")["n"]
        client.post("/api/inbound/judge", json={"sender_id": leader, "text": text})
        got = rows(conn, "SELECT status, description FROM cases ORDER BY rowid DESC LIMIT 2")
        assert one(conn, "SELECT count(*) n FROM cases")["n"] == n + 1 and got[0]["status"] == "needs_pin"
