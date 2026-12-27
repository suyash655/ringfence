"""Intake agent: one free-text report -> a structured case, or a request for an exact pin.

The model extracts fields only. It can never give coordinates (the schema has no field for
them). A case gets a location only from the geocoder tool, and only when the result is inside
the district and precise enough to centre a 150 m ring (result box <= 250 m across).
Anything vaguer becomes status needs_pin and the sender is asked for an exact location.
"""

from __future__ import annotations

import json
import os
import sqlite3

from ringfence import i18n, inbound, services
from ringfence.agents.runtime import AgentStop, Run, prompt, wrap_untrusted
from ringfence.clients import osm
from ringfence.clients.http import ExternalAPIError, ReplayMissing
from ringfence.geo import metres

SCHEMA = {
    "type": "object",
    "properties": {
        "is_case_report": {"type": "boolean"},
        "symptoms": {
            "type": "array",
            "maxItems": 6,
            "items": {
                "type": "string",
                "enum": ["watery_diarrhoea", "vomiting", "dehydration", "death", "fever", "other"],
            },
        },
        "age_band": {"type": "string", "enum": ["under5", "5to14", "15plus", "unknown"]},
        "location_text": {"type": "string", "nullable": True, "maxLength": 120},
        "location_specificity": {
            "type": "string",
            "enum": ["building", "street", "landmark", "area", "none"],
        },
        "summary": {"type": "string", "maxLength": 240},
        "confidence": {"type": "number", "minimum": 0, "maximum": 1},
    },
    "required": [
        "is_case_report",
        "symptoms",
        "age_band",
        "location_text",
        "location_specificity",
        "summary",
        "confidence",
    ],
}
TOOLS = {"geocode", "create_case", "reply"}
PRECISE_M = 250.0


# A location that names no place ("at home", "em casa") must never become coordinates, even if a
# geocoder returns a hit for the word (held-out case h-mix-04: the live model turned "home" into a place).
_GENERIC = {
    "home",
    "house",
    "my house",
    "his house",
    "her house",
    "their house",
    "at home",
    "the house",
    "casa",
    "em casa",
    "minha casa",
    "a casa",
    "maison",
    "la maison",
    "a la maison",
    "à la maison",
    "mi casa",
    "en casa",
    "nyumbani",
    "here",
    "aqui",
    "ici",
    "aquí",
    "the village",
    "town",
    "the area",
    "nearby",
}


def _generic_place(text: str | None) -> bool:
    t = " ".join((text or "").lower().replace(".", " ").replace(",", " ").split())
    return t in _GENERIC


def extract(run: Run | None, text: str, lang: str = "en") -> dict:
    """The model step alone (used by the agent and by the eval script)."""
    system, _ = prompt("intake")
    user = f"DISTRICT_LANGUAGE: {lang}\n" + wrap_untrusted("untrusted_message", text)

    def check(out):
        # a location copied from the message must really be in the message (no invented places)
        lt = out.get("location_text")
        if lt and lt.lower()[:20] not in text.lower():
            return [f"location_text {lt!r} does not appear in the message"]
        return []

    if run is None:  # eval mode: no DB, same validation
        from ringfence.agents import llm
        from ringfence.agents.schema import validate

        out, usage = llm.complete_json("intake", system, user, SCHEMA, {"message": text})
        errs = validate(out, SCHEMA) or check(out)
        return {"output": out, "errors": errs, "usage": usage}
    try:
        return run.llm_json("intake", system, user, SCHEMA, {"message": text}, check=check)
    except ExternalAPIError as e:
        # The model is unreachable or rate-limited even after retries. A clinic's report must not be
        # lost, so read THIS message with the labelled rule-based fallback (it never invents a
        # location either) and flag it so the officer knows the model did not read it.
        from ringfence.agents import llm

        out = llm.MOCKS["intake"]({"message": text})
        run.step(
            "observe",
            f"model unavailable ({str(e)[:80]}): rule-based MOCK-LLM fallback used for this message",
            out,
        )
        run.guardrail(
            "model_fallback", "flagged", f"intake read by the rule-based fallback: {str(e)[:120]}", None
        )
        return {**out, "read_by": "rule-based fallback (model unavailable)"}


def geocode(
    location_text: str, bbox: list[float], context: str = "Beira, Mozambique", data_mode: str = "replay"
) -> dict:
    """Nominatim, searched inside the district's own place context ("Beira, Mozambique").
    The seeded demo district replays recorded answers (offline); live mode, and districts the
    officer made from a place search, call the service."""
    mode = "live" if os.getenv("RINGFENCE_MODE", "demo") == "live" or data_mode == "live" else "replay"
    q = f"{location_text}, {context}" if context else location_text
    try:
        res = osm.search(q, mode=mode, limit=3)
    except ReplayMissing:
        return {"found": False, "precise": False, "reason": "this demo has no saved map answer for that place", "mode": mode}  # fmt: skip
    except ExternalAPIError as e:
        return {"found": False, "precise": False, "reason": f"place search unavailable: {e}", "mode": mode}
    s, w, n, e = bbox
    for r in res:
        inside = s <= r["lat"] <= n and w <= r["lon"] <= e
        size = metres(r["bbox"][0], r["bbox"][2], r["bbox"][1], r["bbox"][3]) if len(r["bbox"]) == 4 else 1e9
        if inside:
            return {"found": True, "precise": size <= PRECISE_M, "lat": r["lat"], "lon": r["lon"],
                    "box_m": round(size), "name": r["name"][:120], "mode": mode}  # fmt: skip
    return {"found": False, "precise": False, "reason": "no result inside the district", "mode": mode}


def run_intake(conn: sqlite3.Connection, district_id: str, text: str, *, event_id: str | None = None,
               sender: dict | None = None, trigger: str = "inbound") -> dict:  # fmt: skip
    _, pv = prompt("intake")
    run = Run(
        conn,
        district_id,
        "intake",
        trigger,
        {"event_id": event_id, "chars": len(text)},
        tools=TOOLS,
        prompt_version=pv,
    )
    try:
        lang = i18n.district_lang(conn, district_id)
        run.step(
            "plan",
            f"Extract case fields; locate only via geocoder; ask for a pin if vague; reply in {i18n.LANG_NAMES[lang]}",
        )
        f = extract(run, text, lang)
        if not f["is_case_report"]:
            run.step("decide", "Not a case report: no case created")
            if sender:
                run.tool("reply", {"to": sender["name"]}, lambda: inbound.reply(conn, district_id, sender,
                         i18n.t(lang, "not_a_case"), event_id=event_id))  # fmt: skip
            return run.finish({"action": "not_a_case", "extracted": f})
        if f["confidence"] < 0.5:
            run.guardrail("low_confidence", "flagged", f"intake confidence {f['confidence']}", event_id)
        loc = None
        if f["location_text"] and f["location_specificity"] in ("building", "street", "landmark"):
            d = conn.execute(
                "SELECT bbox_json, geo_context, data_mode FROM districts WHERE id=?", (district_id,)
            ).fetchone()
            bbox = json.loads(d[0])
            loc = run.tool(
                "geocode",
                {"q": f["location_text"]},
                lambda: geocode(f["location_text"], bbox, d[1] or "", d[2]),
            )
            run.step(
                "observe",
                f"geocoder: found={loc['found']} precise={loc['precise']}"
                + (f" box={loc.get('box_m')} m" if loc["found"] else ""),
                loc,
            )
        use = (
            loc
            if loc and loc["found"] and loc["precise"] and not _generic_place(f["location_text"])
            else None
        )
        run.step(
            "decide",
            "Precise location inside district: create located case"
            if use
            else "Location vague or missing: create case that needs an exact pin",
        )
        case = run.tool("create_case", {"has_location": bool(use)}, lambda: services.create_case(
            conn, district_id, description=text, location_text=f["location_text"],
            lat=use["lat"] if use else None, lon=use["lon"] if use else None,
            age_band=f["age_band"], event_id=event_id, death_reported="death" in f["symptoms"]))  # fmt: skip
        if sender:
            msg = i18n.t(lang, "case_located" if use else "case_needs_pin", label=case["label"])
            if case.get("duplicate_of"):
                first = conn.execute("SELECT label FROM cases WHERE id=?", (case["duplicate_of"],)).fetchone()
                run.step("observe", f"possible duplicate of {first[0]}: {case['duplicate_reason']}")
                msg = i18n.t(lang, "case_duplicate", label=case["label"], first=first[0])
            run.tool(
                "reply",
                {"to": sender["name"]},
                lambda: inbound.reply(conn, district_id, sender, msg, event_id=event_id),
            )
        return run.finish({"action": "case_created", "case_id": case["id"], "label": case["label"], "case_status": case["status"],
                           "duplicate_of": case.get("duplicate_of"),
                           "extracted": f, "geocode": loc})  # fmt: skip
    except AgentStop as e:
        return run.fail(e)
    except Exception as e:  # recorded on the run, then surfaced
        run.fail(e)
        raise
