"""Country profiles: which language to write in, which SOP values to plan with, and which
data-protection law to point the officer to.

Honesty rules for this file:
- RingFence does NOT hold each country's national cholera SOP. Unless a row below names a source,
  a new district gets the DEFAULT SOP (the demo values, from WHO/GTFCC guidance) marked
  "national SOP not loaded: verify with the Ministry of Health". The officer can enter the
  national values; every change is recorded in district_changes.
- The data-protection table lists only laws we are confident exist, by name. It is a pointer for
  the officer, not legal advice, and every entry is marked "verify the current version".
- Language choice: the country's official language among the five RingFence has message text for
  (en, pt, fr, es, sw). Anything else falls back to English, and the profile says so.
"""

from __future__ import annotations

import copy

from ringfence.i18n import LANG_NAMES, SUPPORTED

DEFAULT_SOP = {
    "name": "Default CATI SOP (RingFence defaults from WHO/GTFCC guidance; national SOP not loaded)",
    "ring_radius_m": 150,
    "radius_source": "WHO/GTFCC CATI guidance gives a ring of 100-250 m; 150 m is RingFence's default",
    "kits_per_household": 1,
    "kits_index_household": 2,
    "horizon_days": 3,
    "day_value": [1.0, 0.6, 0.3],
    "watch_days": 5,
    "m2_per_household": 60,
    "index_day1": True,
    "day2_floor_pct": 0.3,
    "assumptions": "kits per household, day values, the 30% day-2 floor and m2 per household are DEMO ASSUMPTIONS",
}

# Official languages, limited to the five RingFence writes. First entry = default for messages.
_PT = "AO BR CV GW MZ PT ST TL"
_FR = "BF BI BJ CD CF CG CI CM DJ FR GA GN HT KM LU MC MG ML NE SC SN TD TG"
_ES = "AR BO CL CO CR CU DO EC ES GQ GT HN MX NI PA PE PR PY SV UY VE"
LANGUAGES: dict[str, list[str]] = {}
for _codes, _lang in ((_PT, "pt"), (_FR, "fr"), (_ES, "es")):
    for _c in _codes.split():
        LANGUAGES[_c] = [_lang]
LANGUAGES.update({
    "TZ": ["sw", "en"], "KE": ["en", "sw"], "UG": ["en", "sw"], "RW": ["en", "fr", "sw"],
    "CA": ["en", "fr"], "BE": ["fr"], "CH": ["fr"], "CM": ["fr", "en"], "GQ": ["es", "fr", "pt"],
    "TL": ["pt"], "MU": ["en", "fr"], "VU": ["en", "fr"],
})  # fmt: skip

_EU = "AT BE BG HR CY CZ DK EE FI FR DE GR IE IT LV LT LU MT NL PL PT RO SK SI ES SE"
_GDPR = {"law": "EU General Data Protection Regulation (GDPR, Regulation (EU) 2016/679)"}
DATA_PROTECTION: dict[str, dict] = {c: _GDPR for c in _EU.split()}
DATA_PROTECTION.update({c: {"law": "GDPR, applied through the EEA Agreement"} for c in ("IS", "LI", "NO")})
DATA_PROTECTION.update({
    "GB": {"law": "UK GDPR and the Data Protection Act 2018"},
    "KE": {"law": "Kenya Data Protection Act, 2019"},
    "NG": {"law": "Nigeria Data Protection Act, 2023"},
    "ZA": {"law": "Protection of Personal Information Act, 2013 (POPIA)"},
    "BR": {"law": "Lei Geral de Proteção de Dados (LGPD, Lei 13.709/2018)"},
    "IN": {"law": "Digital Personal Data Protection Act, 2023"},
    "GH": {"law": "Ghana Data Protection Act, 2012 (Act 843)"},
    "UG": {"law": "Uganda Data Protection and Privacy Act, 2019"},
    "TZ": {"law": "Tanzania Personal Data Protection Act, 2022"},
})  # fmt: skip

# Countries where a national source for the ring radius is cited. Keep this short and sourced.
NATIONAL_SOP: dict[str, dict] = {
    "NG": {
        "ring_radius_m": 150,
        "radius_source": "150 m was used in a Nigeria CATI study (PLOS Med 2024), taken from the implementing"
        " organisations' SOP; not confirmed as NCDC guidance (verify)",
    },
}

RINGFENCE_RULES = [
    "Only the officer approves a dispatch, with the approval code. No agent can.",
    "Phone numbers are stored only as salted hashes.",
    "Case homes stay inside the district team; partner (A2A) status rounds ring centres to about 100 m.",
    "Anything SIMULATED, SYNTHETIC or an ESTIMATE is labelled as such.",
]
IHR_NOTE = (
    "Cholera is one of the diseases named in Annex 2 of the WHO International Health Regulations (2005): "
    "events are assessed and may need notifying to WHO through the country's IHR National Focal Point. "
    "National reporting rules (who reports, how fast) come from the Ministry of Health."
)


def languages_for(country_code: str | None) -> list[str]:
    langs = LANGUAGES.get((country_code or "").upper(), ["en"])
    return [x for x in langs if x in SUPPORTED] or ["en"]


def profile(country_code: str | None, country_name: str | None = None) -> dict:
    """The country profile stored on a new district (policy_json). Pure function."""
    cc = (country_code or "").upper()
    langs = languages_for(cc)
    sop = copy.deepcopy(DEFAULT_SOP)
    national = NATIONAL_SOP.get(cc)
    if national:
        sop.update(national)
        sop["name"] = f"CATI SOP with the {cc} ring radius (other values are RingFence defaults)"
    dp = DATA_PROTECTION.get(cc)
    return {
        "country_code": cc or None,
        "country": country_name,
        # English by default everywhere; the country's own language is one switch away (System menu)
        "language": "en",
        "local_language": langs[0],
        "language_options": sorted(set(langs) | {"en"}),
        "language_note": (
            f"Messages are in English by default. {LANG_NAMES[langs[0]]}, an official language here, is available: "
            "switch it in the System menu. RingFence's own translations, not reviewed by native speakers."
            if cc in LANGUAGES and langs[0] != "en"
            else "Messages are in English. The officer can switch to another of RingFence's five languages "
            "(en, pt, fr, es, sw) in the System menu."
        ),
        "sop": sop,
        "sop_status": "partly_national" if national else "default",
        "sop_note": (
            "Ring radius from the national source named in the SOP; the other values are RingFence defaults. "
            "Verify with the Ministry of Health."
            if national
            else "National cholera SOP not loaded for this country. RingFence uses its defaults (WHO/GTFCC "
            "ring range 100-250 m). Verify with the Ministry of Health and enter the national values."
        ),
        "data_protection": (
            {
                **dp,
                "status": "listed in RingFence's table: verify the current version; this is not legal advice",
            }
            if dp
            else {"law": None, "status": "not in RingFence's table: check the national data-protection law"}
        ),
        "reporting": IHR_NOTE,
        "ringfence_rules": RINGFENCE_RULES,
        "verified_by_officer": False,
    }


SOP_LIMITS = {  # what the officer may enter (wide enough for any SOP we know, narrow enough to catch typos)
    "ring_radius_m": (50, 500),
    "kits_per_household": (1, 10),
    "kits_index_household": (1, 20),
    "watch_days": (1, 28),
    "m2_per_household": (10, 500),
}


def apply_sop_change(sop: dict, changes: dict, source: str) -> dict:
    """Validated copy of the SOP with the officer's values. Raises ValueError with a plain reason."""
    if not source or len(source.strip()) < 5:
        raise ValueError("say where the values come from (for example the national SOP and its year)")
    out = copy.deepcopy(sop)
    for k, v in changes.items():
        if k not in SOP_LIMITS:
            raise ValueError(f"{k} cannot be changed here")
        lo, hi = SOP_LIMITS[k]
        if not isinstance(v, (int, float)) or not lo <= v <= hi:
            raise ValueError(f"{k} must be between {lo} and {hi}")
        out[k] = int(v)
    if out["kits_index_household"] < out["kits_per_household"]:
        raise ValueError("kits for the index household cannot be fewer than for other households")
    out["name"] = "Officer-entered SOP"
    out["radius_source"] = source.strip()[:200]
    return out
