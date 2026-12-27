"""Which language model answers: Gemini (live / record / replay) or the labelled MOCK-LLM.

RINGFENCE_LLM = auto (default: live if GEMINI_API_KEY is set, else mock) | live | record | replay | mock

MOCK-LLM is NOT a language model. It is a small deterministic rule set per task (keyword and
regex extraction, fixed preference order for repairs, templated summaries) so the whole agent
pipeline runs and is testable with no key. Every run it serves is stored with
llm_mode='mock' and model='MOCK-LLM (rule-based, not an LLM)' and the UI shows that label.
"""

from __future__ import annotations

import os
import re

from ringfence.agents.schema import to_gemini
from ringfence.clients import gemini
from ringfence.fieldtext import without_denials
from ringfence.privacy import redact

MOCK_MODEL = "MOCK-LLM (rule-based, not an LLM)"


def mode() -> str:
    m = os.getenv("RINGFENCE_LLM", "auto").strip().lower()
    if m == "auto":
        return "live" if gemini.configured() else "mock"
    if m not in ("live", "record", "replay", "mock"):
        raise ValueError(f"RINGFENCE_LLM={m!r} is not one of auto/live/record/replay/mock")
    return m


def model_label() -> str:
    return MOCK_MODEL if mode() == "mock" else gemini.model_name()


def complete_json(task: str, system: str, user: str, schema: dict, payload: dict) -> tuple[dict, dict]:
    """Returns (output, usage). `payload` is the structured input the mock reads; the real model
    reads `user` (the same payload rendered into the prompt)."""
    # Every model call passes here: names and phone numbers are removed from the prompt text first
    # (privacy.redact). The rule-based mock reads `payload` and never leaves this process.
    user, n_redacted = redact(user)
    m = mode()
    if m == "mock":
        return MOCKS[task](payload), {
            "tokens_in": 0,
            "tokens_out": 0,
            "model": MOCK_MODEL,
            "redactions": n_redacted,
        }
    out, usage = gemini.generate_json(system, user, to_gemini(schema), mode=m)
    return out, {**usage, "redactions": n_redacted}


# ---- MOCK-LLM rule sets ---------------------------------------------------------------------------

# Keyword lists in English, Portuguese, French, Spanish and Swahili (RingFence's own, not native-reviewed).
_SYMPTOMS = {
    "watery_diarrhoea": r"diarr|diarreia|watery|aguad|(?:loose|white|liquid) stool|fezes (?:l[ií]quidas|brancas)|rice.?water|água de arroz"
    r"|selles liquides|eau de riz|agua de arroz|(?:ku|ana|wana|ame|wame|nina|ali|wali)hara\b|harish|\banaendesha\b",
    "vomiting": r"vomit|v[oó]mit|vomi|kutapika|anatapika|kutapika",
    "dehydration": r"dehydrat|desidrat|d[ée]shydrat|deshidrat|sunken eyes|olhos fundos|yeux enfonc|upungufu wa maji",
    "death": r"\bdied\b|\bdead\b|morreu|[oó]bito|faleceu|d[ée]c[ée]d|\bmort\b|muri[oó]|falleci|amefariki|alifariki|amekufa",
    "fever": r"fever|febre|fi[èe]vre|fiebre|\bhoma\b",
}
_BUILDING = (
    r"\bhouse\b|\bcasa\b|\bn[º°o]\.?\s*\d|#\s*\d|\bnumber\s*\d|\bhome of\b|\bquintal\b|\bmaison\b|\bnyumba\b"
)
_STREET = r"\brua\b|\bstreet\b|\bavenida\b|\bav\.|\broad\b|\bbairro\b.*\bquarteir|\brue\b|\bcalle\b|\bmtaa\b|\bbarabara\b"
_LANDMARK = (
    r"market|mercado|school|escola|church|igreja|mesquita|mosque|clinic|posto|hospital|bomba|pump|tank|tanque"
    r"|march[ée]|[ée]cole|[ée]glise|mosqu[ée]e|puits|fontaine|escuela|iglesia|mezquita|pozo"
    r"|soko|shule|kanisa|msikiti|kisima|zahanati"
)
_LOC = re.compile(
    r"(?:\bnear\b|\bat\b|\bin\b|\bperto d[aeo]s?\b|\bjunto [aà]o?\b|\bem\b|\bno\b|\bna\b|\bbehind\b|\batr[aá]s d[aeo]\b"
    r"|\bpr[èe]s d[eu]\b|\bà c[ôo]t[ée] d[eu]\b|\bderri[èe]re\b|\bcerca de\b|\bdetr[aá]s de\b|\ben\b"
    r"|\bkaribu na\b|\bnyuma ya\b|\bkwenye\b|\bkatika\b)\s+([^.,;\n]{3,80})",
    re.I,
)


def _mock_intake(p: dict) -> dict:
    t = p["message"]
    low = without_denials(t)  # "no diarrhoea here" is not a report
    symptoms = [k for k, rx in _SYMPTOMS.items() if re.search(rx, low)]
    m = re.search(r"(\d{1,3})\s*(?:years?|yrs?|y/?o|anos|ans|años)", low) or re.search(
        r"miaka\s*(\d{1,3})", low
    )
    if m:
        a = int(m.group(1))
        age = "under5" if a < 5 else "5to14" if a < 15 else "15plus"
    elif re.search(r"\bbaby\b|\binfant\b|beb[eé]|crian[cç]a pequena|toddler|nourrisson|mtoto mchanga", low):
        age = "under5"
    elif re.search(
        r"\bwoman\b|\bman\b|mulher|homem|adult|senhor|\bfemme\b|\bhomme\b|mujer|hombre|mwanamke|mwanaume", low
    ):
        age = "15plus"
    else:
        age = "unknown"
    loc = _LOC.search(t)
    loc_text = loc.group(1).strip() if loc else None
    if loc_text is None:
        spec = "none"
    elif re.search(_BUILDING, low):
        spec = "building"
    elif re.search(_STREET, low):
        spec = "street"
    elif re.search(_LANDMARK, loc_text.lower()):
        spec = "landmark"
    else:
        spec = "area"
    is_case = bool({"watery_diarrhoea", "death"} & set(symptoms)) or (
        "vomiting" in symptoms and "dehydration" in symptoms
    )
    return {
        "is_case_report": is_case,
        "symptoms": symptoms,
        "age_band": age,
        "location_text": loc_text,
        "location_specificity": spec,
        "summary": ("Suspected cholera: " + ", ".join(symptoms)) if is_case else "Not a case report",
        "confidence": 0.6,
    }


def _mock_repair(p: dict) -> dict:
    """Fixed preference: keep the coverage target if possible (extend deadline), else lower it."""
    ids = [o["id"] for o in p["options"]]
    for pref in ("extend_deadline", "lower_floor"):
        if pref in ids:
            return {
                "choice_id": pref,
                "rationale": "MOCK-LLM fixed rule: prefer keeping the coverage target; otherwise lower it to what kits and teams allow.",
            }
    return {"choice_id": ids[0], "rationale": "MOCK-LLM fixed rule: first available option."}


def _mock_explain(p: dict) -> dict:
    f = p["facts"]
    bullets = [
        f"{f['households']} households (estimated) across {f['rings']} rings, {f['kits_used']} kits.",
        f"Checker: {'pass' if f['checker_ok'] else 'FAIL'}.",
        f"Outbreak simulator (a simple made-up model, not a forecast): about {f['sim_plan']} cases with this plan"
        f" vs {f['sim_sop']} if teams are split equally. Lower is better.",
    ]
    for r in f.get("repairs", []):
        bullets.append(f"Rule changed for your approval: {r}.")
    return {"headline": f"Plan ready: {f['team_days']} team-days over {f['days']} days.", "bullets": bullets}


def _mock_summary(p: dict) -> dict:
    f = p["facts"]
    return {
        "text": (
            f"Day {f['day_index']}: coverage {f['coverage_pct']}% of {f['households_est']} estimated households in "
            f"{f['rings']} rings. {f['reminders_sent']} reminders sent, {f['rings_reopened']} rings reopened, "
            f"{f['kits_left']} kits left."
        )
    }


def _mock_coordinator(p: dict) -> dict:
    from ringfence.agents.coordinator import mock_decide  # late import: coordinator imports the runtime

    return mock_decide(p)


def _mock_fieldwatch(p: dict) -> dict:
    """Keep the detectors' order (urgent first), fixed wording from each alert's evidence, and the
    first allowed action for its kind. See agents/fieldwatch.py template()."""
    from ringfence.agents.fieldwatch import mock_word  # late import: fieldwatch imports the runtime

    return mock_word(p)


MOCKS = {
    "intake": _mock_intake,
    "repair": _mock_repair,
    "explain": _mock_explain,
    "summary": _mock_summary,
    "coordinator": _mock_coordinator,
    "fieldwatch": _mock_fieldwatch,
}
