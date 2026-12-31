"""Run scenario (DEMO mode only): a scripted 7-day outbreak of ~14 SYNTHETIC cases, driven through
the same code paths a real week would use, in the officer's active district:

  clinic messages -> intake agent (guardrails, LLM or mock, geocoder) -> case
  officer pins the house -> ring from real OSM buildings -> planner agent -> approval request
  -> officer replies APPROVE <code> (hash-chained ledger) -> dispatch -> team replies DONE / LOCKED / SICK
  -> next-day agent (clock, reminders, re-plan, summary)

What the script decides, and is therefore SCRIPTED rather than real: the message texts, where each
house is, the officer's choices (pin, approve, "same person"), how many doors each team reports,
and one kit delivery. Everything else (extraction, rings, plans, warnings, the curve) is computed.
Each step pauses so the console can be watched; the officer can stop it at any time.

Incident REPLAYS (data/incidents/*.json, format in data/incidents/README.md) use the same engine with
REAL dates and REAL reported case counts from public sources, but SIMULATED homes: no public source
gives patients' addresses (rightly), so each replayed case is placed on a random real building in the
map window (fixed seed). The file states, per day, the real count and how many of those are replayed.
"""

from __future__ import annotations

import json
import math
import os
import random
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException

from ringfence import approvals, channels, districts, geo, inbound, services
from ringfence.config import REPO_ROOT, load_settings
from ringfence.db import connect, now, one, rows
from ringfence.web import api_error, current_user, get_db, log

router = APIRouter(prefix="/api/scenario")
REPORTER = "p_clinic"  # the DEMO clinic nurse persona sends the reports


@dataclass
class Report:
    text: str
    dlat: float  # house position, offset from the district centre (degrees)
    dlon: float
    same_person: bool = False  # the officer later decides this is a repeat report
    sender: str = REPORTER
    text_en: str = ""  # English wording, sent unless the district's language is Portuguese

    def in_language(self, lang: str) -> str:
        return self.text if lang == "pt" or not self.text_en else self.text_en


# One list per response day. Offsets keep houses 150-700 m apart inside the 1.2 km window.
DAYS: list[list[Report]] = [
    [Report("Homem de 35 anos com diarreia aquosa intensa desde ontem, perto do mercado", 0.0, 0.0, text_en="Man 35 years with heavy watery diarrhoea since yesterday, near the market"),
     Report("Criança de 4 anos com diarreia aquosa e vómitos, mora a leste do mercado", -0.0012, 0.0023, text_en="Child 4 years with watery diarrhoea and vomiting, lives east of the market")],
    [Report("Mulher de 28 anos, fezes líquidas tipo água de arroz, junto à escola primária", 0.0024, -0.0016, text_en="Woman 28 years, rice-water stools, next to the primary school"),
     Report("Outra mensagem sobre a criança de 4 anos com diarreia aquosa, casa a leste do mercado", -0.0012, 0.0023, same_person=True, text_en="Another message about the child of 4 years with watery diarrhoea, house east of the market")],
    [Report("Rapaz de 9 anos com diarreia aquosa e muito fraco, junto à bomba de água", -0.0030, -0.0022, text_en="Boy 9 years with watery diarrhoea and very weak, next to the water pump")],
    [Report("Senhor de 60 anos morreu esta manhã depois de diarreia aquosa, perto da igreja", 0.0032, 0.0021, text_en="Man 60 years died this morning after watery diarrhoea, near the church")],
    [Report("Mulher de 40 anos com diarreia aquosa, perto do tanque de água", -0.0036, 0.0006, text_en="Woman 40 years with watery diarrhoea, near the water tank"),
     Report("Bebé com diarreia aquosa e vómitos, perto da mesquita", 0.0010, 0.0036, text_en="Baby with watery diarrhoea and vomiting, near the mosque"),
     Report("Homem de 22 anos com diarreia aquosa, junto ao campo de futebol", 0.0040, -0.0035, text_en="Man 22 years with watery diarrhoea, next to the football field"),
     Report("Menina de 7 anos com diarreia aquosa, atrás do posto de saúde", -0.0020, -0.0040, text_en="Girl 7 years with watery diarrhoea, behind the health post")],
    [Report("Mulher de 55 anos com diarreia aquosa e olhos fundos, perto da padaria", 0.0016, 0.0012, text_en="Woman 55 years with watery diarrhoea and sunken eyes, near the bakery"),
     Report("Homem de 30 anos com diarreia aquosa, junto à paragem de chapa", -0.0042, 0.0030, text_en="Man 30 years with watery diarrhoea, next to the minibus stop"),
     Report("Criança de 3 anos com diarreia aquosa, perto da escola secundária", 0.0045, 0.0005, text_en="Child 3 years with watery diarrhoea, near the secondary school")],
    [Report("Mulher de 19 anos com diarreia aquosa, junto ao mercado do peixe", -0.0006, -0.0032, text_en="Woman 19 years with watery diarrhoea, next to the fish market")],
]  # fmt: skip
PLAN_TIME_S = float(os.getenv("RINGFENCE_SCENARIO_PLAN_S", "20"))  # same as the console's Plan button
DONE_PER_TEAM = 8  # doors each team reports as done per day (SCRIPTED)
KIT_DELIVERY = (3, 300)  # on day 3 a delivery of 300 hygiene kits arrives (SCRIPTED)

INCIDENT_DIR = Path(os.getenv("RINGFENCE_INCIDENT_DIR", str(REPO_ROOT / "data" / "incidents")))
# Replayed clinic messages: the WORDING is made up (no real messages are public); counts and dates are real.
REPLAY_WHO = ["Homem de 34 anos", "Mulher de 27 anos", "Criança de 5 anos", "Senhora de 61 anos", "Rapaz de 12 anos",
              "Mulher de 45 anos", "Bebé de 1 ano", "Homem de 52 anos", "Menina de 8 anos", "Homem de 23 anos"]  # fmt: skip
REPLAY_TEXT = "{who} com diarreia aquosa aguda e vómitos desde ontem, mora {near} em {place}"
REPLAY_WHO_EN = ["Man 34 years", "Woman 27 years", "Child 5 years", "Woman 61 years", "Boy 12 years",
                 "Woman 45 years", "Baby 1 year", "Man 52 years", "Girl 8 years", "Man 23 years"]  # fmt: skip
REPLAY_TEXT_EN = "{who} with acute watery diarrhoea and vomiting since yesterday, lives {near} in {place}"
REPLAY_NEAR_EN = ["near the market", "next to the school", "behind the church", "near the water pump", "next to the road",
                  "near the football field", "behind the health post", "near the mosque", "next to the canal",
                  "near the bakery", "next to the bus stop", "near the water tank"]  # fmt: skip
REPLAY_NEAR = ["perto do mercado", "junto à escola", "atrás da igreja", "perto da bomba de água", "junto à estrada",
               "perto do campo de futebol", "atrás do posto de saúde", "perto da mesquita", "junto ao canal",
               "perto da padaria", "junto à paragem", "perto do tanque"]  # fmt: skip
# Beira cases in 2019 came in through several health centres (Munhava, Chingussura, Macurungo); the replay
# rotates over those DEMO personas. One sender alone would trip the 20-per-10-minutes clinic rate limit,
# because the replay squeezes 8 days into a few minutes.
REPLAY_SENDERS = ["p_clinic", "p_clinic_chingussura", "p_clinic_macurungo"]
MAP_CACHE = REPO_ROOT / "data" / "cache"  # saved OSM buildings, so a replay on another map needs no network

STATE: dict = {"running": False, "stop": False, "day": None, "step": "", "log": [], "started_at": None,
               "finished_at": None, "error": None, "script": "demo", "incident": None, "day_info": None}  # fmt: skip


def list_incidents() -> list[dict]:
    out = []
    for f in sorted(INCIDENT_DIR.glob("*.json")):
        try:
            inc = load_incident(f.stem)
        except (ValueError, OSError, json.JSONDecodeError):
            continue  # a broken file is reported by load_incident when chosen, never half-used
        out.append({"id": inc["id"], "title": inc["title"], "place": inc["place"], "days": len(inc["replay"]["days"]),
                    "cases_replayed": sum(d["replayed"] for d in inc["replay"]["days"])})  # fmt: skip
    return out


def load_incident(incident_id: str) -> dict:
    """Read and check one incident file. Every real number must name a source listed in the file."""
    if not incident_id.replace("-", "").replace("_", "").isalnum():
        raise ValueError("bad incident id")
    inc = json.loads((INCIDENT_DIR / f"{incident_id}.json").read_text(encoding="utf-8"))
    for key in ("id", "title", "place", "map_district", "sources", "timeline", "replay"):
        if key not in inc:
            raise ValueError(f"incident file is missing '{key}'")
    if "map" in inc:
        m = inc["map"]
        if any(k not in m for k in ("name", "lat", "lon", "buildings")):
            raise ValueError("incident 'map' needs name, lat, lon and buildings")
        if Path(m["buildings"]).name != m["buildings"]:
            raise ValueError("incident 'map.buildings' must be a plain file name in data/cache")
    src = inc["sources"]
    for t in inc["timeline"]:
        if t.get("source") not in src:
            raise ValueError(f"timeline entry {t.get('date')} names unknown source {t.get('source')!r}")
    for d in inc["replay"]["days"]:
        if d.get("real_new_cases") is not None and d.get("source") not in src:
            raise ValueError(f"replay day {d.get('date')} has a real count without a known source")
        if not isinstance(d.get("replayed"), int) or d["replayed"] < 0:
            raise ValueError(f"replay day {d.get('date')}: 'replayed' must be a whole number >= 0")
        if d.get("real_new_cases") is not None and d["replayed"] > d["real_new_cases"]:
            raise ValueError(f"replay day {d.get('date')}: more cases replayed than were really reported")
    return inc


def map_of(conn, inc: dict) -> str | None:
    """The district this outbreak is replayed in, or None if its map has not been set up yet."""
    if "map" in inc:
        d = districts.find_near(conn, inc["map"]["lat"], inc["map"]["lon"])
    else:
        d = one(conn, "SELECT id FROM districts WHERE id=? AND deleted_at IS NULL", (inc["map_district"],))
    return d["id"] if d else None


def use_map(conn, inc: dict, officer_id: str) -> str:
    """Move the officer to the outbreak's own map, setting it up from saved OSM buildings the first time."""
    did = map_of(conn, inc)
    if did is None:
        if "map" not in inc:
            raise ValueError(f"unknown map district {inc['map_district']!r}")
        m = inc["map"]
        blds = json.loads((MAP_CACHE / m["buildings"]).read_text(encoding="utf-8"))
        did = districts.create_district(conn, m, blds, actor_id=officer_id, demo_cases=False)["id"]
    if one(conn, "SELECT district_id FROM people WHERE id=?", (officer_id,))["district_id"] != did:
        districts.activate(conn, did, officer_id)
    return did


def _senders(conn, district_id: str) -> list[str]:
    """Three reporting clinics, like Beira has (see REPLAY_SENDERS); added where a district has only one."""
    if district_id == "munhava":
        return REPLAY_SENDERS
    ids = [f"{district_id}:clinic", f"{district_id}:clinic_b", f"{district_id}:clinic_c"]
    for i in ids:
        conn.execute("INSERT OR IGNORE INTO people(id, district_id, name, role, phone_hash, channel) VALUES (?,?,?,?,?,?)",
                     (i, district_id, "Clinic nurse (SYNTHETIC)", "clinic", None, "judge"))  # fmt: skip
    return ids


def _replay_days(conn, inc: dict, district_id: str, centre: tuple[float, float]) -> list[list[Report]]:
    """Turn the file's per-day counts into reports at SIMULATED homes (real buildings, fixed seed)."""
    rng = random.Random(inc["replay"].get("seed", 2019))  # noqa: S311 (repeatable demo placement, not security)
    blds = rows(conn, "SELECT lat, lon FROM buildings WHERE district_id=? ORDER BY id", (district_id,))
    min_gap = float(inc["replay"].get("min_gap_m", 120))
    picked: list[tuple[float, float]] = []
    senders = _senders(conn, district_id)

    def far_enough(lat, lon):
        kx = 111320 * math.cos(math.radians(lat))
        return all(math.hypot((lat - a) * 110540, (lon - b) * kx) >= min_gap for a, b in picked)

    days, n = [], 0
    for d in inc["replay"]["days"]:
        reports = []
        for _ in range(d["replayed"]):
            b = None
            for _try in range(200):
                c = rng.choice(blds)
                if far_enough(c["lat"], c["lon"]):
                    b = c
                    break
            b = b or rng.choice(blds)
            picked.append((b["lat"], b["lon"]))
            place = inc["replay"].get("place_words", "Munhava")
            text = REPLAY_TEXT.format(who=REPLAY_WHO[n % len(REPLAY_WHO)], near=REPLAY_NEAR[n % len(REPLAY_NEAR)],
                                      place=place)  # fmt: skip
            text_en = REPLAY_TEXT_EN.format(who=REPLAY_WHO_EN[n % len(REPLAY_WHO_EN)],
                                            near=REPLAY_NEAR_EN[n % len(REPLAY_NEAR_EN)], place=place)  # fmt: skip
            reports.append(
                Report(
                    text,
                    b["lat"] - centre[0],
                    b["lon"] - centre[1],
                    sender=senders[n % len(senders)],
                    text_en=text_en,
                )
            )
            n += 1
        days.append(reports)
    return days


_lock = threading.Lock()


def _pause() -> float:
    return float(os.getenv("RINGFENCE_SCENARIO_PAUSE", "1.5"))


def _say(msg: str) -> None:
    STATE["step"] = msg
    STATE["log"].append(f"day {STATE['day']}: {msg}")
    STATE["log"] = STATE["log"][-60:]
    log.info("scenario: %s", msg)


class Stopped(Exception):
    pass


def _tick() -> None:
    if STATE["stop"]:
        raise Stopped()
    time.sleep(_pause())


def _nearest_building(conn, district_id: str, lat: float, lon: float) -> dict:
    return one(
        conn,
        "SELECT lat, lon FROM buildings WHERE district_id=? ORDER BY (lat-?)*(lat-?) + (lon-?)*(lon-?) LIMIT 1",
        (district_id, lat, lat, lon, lon),
    )


def _report(conn, user: dict, r: Report, centre: tuple[float, float]) -> None:
    did = user["district_id"]
    before = one(conn, "SELECT count(*) AS n FROM cases WHERE district_id=?", (did,))["n"]
    sender = (
        r.sender if one(conn, "SELECT id FROM people WHERE id=?", (r.sender,)) else REPORTER
    )  # older DBs: one clinic
    lang = one(conn, "SELECT language FROM districts WHERE id=?", (did,))["language"]
    text = r.in_language(lang)
    inbound.receive(conn, did, channel="judge", sender_id=sender, text=text)
    c = one(conn, "SELECT * FROM cases WHERE district_id=? ORDER BY rowid DESC LIMIT 1", (did,))
    if c is None or one(conn, "SELECT count(*) AS n FROM cases WHERE district_id=?", (did,))["n"] == before:
        _say("the intake agent did not create a case from that message (see the agent log)")
        return
    _say(f"{c['label']} reported by the clinic: {text[:60]}…")
    _tick()
    if c["status"] == "needs_pin":
        b = _nearest_building(conn, did, centre[0] + r.dlat, centre[1] + r.dlon)
        c = services.set_pin(conn, c["id"], b["lat"], b["lon"])
        _say(f"officer pins {c['label']} on its house (SCRIPTED choice)")
    c = one(conn, "SELECT * FROM cases WHERE id=?", (c["id"],))
    if c["duplicate_of"]:
        from ringfence import api

        decision = "same_person" if r.same_person else "different_person"
        api.decide_duplicate(c["id"], api.DuplicateDecision(decision=decision), db=conn, user=user)
        _say(f"{c['label']} flagged as a possible duplicate; officer decides: {decision.replace('_', ' ')}")
        if r.same_person:
            return
    if one(conn, "SELECT id FROM rings WHERE case_id=?", (c["id"],)) is None:
        ring = geo.build_ring(conn, c["id"])
        _say(f"{ring['label']}: {ring['buildings']} buildings, ~{ring['households']} households (estimate)")
    _tick()


def _plan_approve_dispatch(conn, user: dict) -> dict | None:
    from ringfence import api
    from ringfence.agents import run_planner

    did = user["district_id"]
    out = run_planner(conn, did, trigger="scenario", time_limit_s=PLAN_TIME_S)
    if out.get("action") == "nothing_to_plan":
        _say("planner: nothing open to plan")
        return None
    p = services.latest_plan(conn, did)
    if p is None or p["status"] != "draft":
        _say(f"planner: no plan to approve ({out.get('action')}): needs the officer")
        return None
    _say(f"planner agent: {out.get('action', 'plan')} · approval code sent to the officer")
    try:
        api.request_approval(p["id"], db=conn, user=user)
        code = approvals.approval_code(p["digest"])
        _tick()
        inbound.receive(conn, did, channel="judge", sender_id=user["id"], text=f"APPROVE {code}")
        api.dispatch(p["id"], db=conn, user=user)
    except (
        approvals.ApprovalError,
        HTTPException,
    ) as e:  # kill switch, refused approval: the officer has to act
        _say(f"approval or dispatch stopped: {getattr(e, 'detail', e)}")
        return None
    _say("officer replied APPROVE <code> (SCRIPTED) · plan dispatched to teams")
    _tick()
    return services.plan_view(conn, p["id"])


def _visits(conn, user: dict, plan: dict, *, sick: bool) -> bool:
    """Scripted team replies for day 0 of the plan. Returns True if a SICK reply was sent."""
    did = user["district_id"]
    sick_sent = False  # one SICK reply, from the first team that has a spare door (not just the first team:
    for a in [a for a in plan["plan"]["assignments"] if a["day"] == 0]:  # its list depends on the solver)
        team = one(conn, "SELECT id, name, leader_id FROM teams WHERE id=?", (a["team_id"],))
        t = a["targets"]
        if not t:
            continue
        done, rest = t[:DONE_PER_TEAM], t[DONE_PER_TEAM:]
        parts = ["DONE " + " ".join(map(str, done))]
        if rest:
            parts.append("LOCKED " + str(rest[0]))
        if sick and not sick_sent and len(rest) > 1:
            parts.append("SICK " + str(rest[1]))
            sick_sent = True
        inbound.receive(conn, did, channel="judge", sender_id=team["leader_id"], text=", ".join(parts))
        _say(f"{team['name']} replies: {', '.join(parts)[:70]} (SCRIPTED counts)")
        _tick()
    # a SICK reply created a located case: the officer rings it like any other
    for c in rows(conn, "SELECT id, label FROM cases WHERE district_id=? AND status='located' AND description LIKE 'SICK reported%'", (did,)):  # fmt: skip
        if one(conn, "SELECT id FROM rings WHERE case_id=?", (c["id"],)) is None:
            ring = geo.build_ring(conn, c["id"])
            _say(f"new sick person found by a team: {c['label']} gets ring {ring['label']}")
            _tick()
    return sick_sent


def run(user: dict, incident: dict | None = None) -> None:
    sim = channels.simulated_only.set(True)  # this run's sends stay in the judge inbox (synthetic data)
    conn = connect(load_settings().db_path)
    try:
        did = user["district_id"]
        d = one(conn, "SELECT centre_lat, centre_lon, bbox_json FROM districts WHERE id=?", (did,))
        if d["centre_lat"] is not None:
            centre = (d["centre_lat"], d["centre_lon"])
        else:
            s, w, n, e = json.loads(d["bbox_json"])
            centre = ((s + n) / 2, (w + e) / 2)
        from ringfence.agents import run_next_day

        days = _replay_days(conn, incident, did, centre) if incident else DAYS
        sick_due = not incident  # the scripted week has one team find a sick person, from day 2 on
        for i, reports in enumerate(days):
            STATE["day"] = i + 1
            if incident:
                info = incident["replay"]["days"][i]
                STATE["day_info"] = info
                real = info.get("real_new_cases")
                if real is not None:
                    head = (f"{info.get('scope', incident['place'])}: {real} new suspected cases "
                            f"(REAL, {incident['sources'][info['source']]['short']})")  # fmt: skip
                else:
                    head = "no case count published for this day"
                _say(f"{info['date']}: {head}; replaying {info['replayed']} here at SIMULATED homes"
                     + (f" · {info['note']}" if info.get("note") else ""))  # fmt: skip
                _tick()
            if i > 0:
                out = run_next_day(conn, did, trigger="scenario", time_limit_s=PLAN_TIME_S)
                _say(
                    f"next day: response day {out.get('day_index')} · reminders sent {out.get('reminders_sent')}"
                )
                _tick()
            if i == KIT_DELIVERY[0] and not incident:
                conn.execute("UPDATE stock SET qty = qty + ?, updated_at=? WHERE district_id=? AND item='hygiene_kit'",
                             (KIT_DELIVERY[1], now(), did))  # fmt: skip
                _say(f"delivery: {KIT_DELIVERY[1]} hygiene kits arrive (SCRIPTED)")
            for r in reports:
                _report(conn, user, r, centre)
            plan = _plan_approve_dispatch(conn, user)
            if plan and _visits(conn, user, plan, sick=(sick_due and i >= 1)):
                sick_due = False  # sent; if day 2 had no plan to dispatch, the next day with visits sends it
        _say(
            "replay finished · see the replay summary"
            if incident
            else "scenario finished · open Daily report for the situation report"
        )
    except Stopped:
        _say("stopped by the officer")
    except Exception as e:  # surfaced in the console, not swallowed
        STATE["error"] = f"{type(e).__name__}: {e}"
        log.exception("scenario failed")
    finally:
        STATE["running"] = False
        STATE["finished_at"] = now()
        channels.simulated_only.reset(sim)
        conn.close()


@router.get("")
def status(user=Depends(current_user)):
    inc = STATE.get("incident")
    return {**{k: v for k, v in STATE.items() if k not in ("stop", "incident")},
            "incident": {"id": inc["id"], "title": inc["title"], "place": inc["place"]} if inc else None,
            "days": len(inc["replay"]["days"]) if inc else len(DAYS),
            "cases_scripted": sum(len(d) for d in DAYS), "incidents": list_incidents()}  # fmt: skip


@router.get("/incidents/{incident_id}")
def incident(incident_id: str, db=Depends(get_db), user=Depends(current_user)):
    try:
        inc = load_incident(incident_id)
        return {**inc, "map_id": map_of(db, inc)}
    except FileNotFoundError:
        raise api_error(404, "not_found", "no such incident file") from None
    except ValueError as e:
        raise api_error(422, "bad_incident_file", str(e)) from None


@router.post("/run", status_code=202)
def start(incident: str | None = None, db=Depends(get_db), user=Depends(current_user)):
    if load_settings().mode != "demo":
        raise api_error(403, "demo_only", "the scripted scenario runs only in DEMO mode")
    inc = None
    if incident:
        try:
            inc = load_incident(incident)
        except FileNotFoundError:
            raise api_error(404, "not_found", "no such incident file") from None
        except ValueError as e:
            raise api_error(422, "bad_incident_file", str(e)) from None
    with _lock:
        if STATE["running"]:
            raise api_error(409, "already_running", "a scenario is already running")
        STATE.update(
            running=True,
            stop=False,
            day=0,
            step="starting",
            log=[],
            started_at=now(),
            finished_at=None,
            error=None,
            script="replay" if inc else "demo",
            incident=inc,
            day_info=None,
        )
    user = dict(user)
    if inc:
        try:
            user["district_id"] = use_map(db, inc, user["id"])
        except Exception as e:
            STATE.update(running=False, finished_at=now(), error=f"{type(e).__name__}: {e}")
            log.exception("replay map could not be set up")
            raise api_error(422, "bad_incident_map", "this replay's map could not be set up") from e
    threading.Thread(target=run, args=(user, inc), daemon=True, name="scenario").start()
    return status(user)


@router.post("/stop")
def stop(user=Depends(current_user)):
    STATE["stop"] = True
    return status(user)
