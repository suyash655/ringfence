"""Remove personal names and phone numbers from free text before it is sent to a language model.

Free-tier model terms forbid sending personal data, and a clinic message can contain the reporter's
or the patient's name and phone number. redact() is rule-based and conservative:

- a name is only removed where something INTRODUCES it ("my name is X", "I am X", "this is X",
  "name: X", "chamo-me X", "meu nome é X", "je m'appelle X", "me llamo X", "jina langu ni X") or a
  personal title stands before it (Mr, Mrs, Ms, Dr, Sr, Sra, Senhor, Senhora, Dona, Mama, Baba);
- a phone number is a run of 7+ digits, optionally with +, spaces or dashes (dates and decimal
  coordinates are left alone).

Place names and landmarks are never targets ("near the market in Munhava" is unchanged): intake
needs them to place the case. This does NOT catch every name (a bare "Joana has diarrhoea" stays),
so the deployment still only handles SYNTHETIC demo data.
"""

from __future__ import annotations

import re

NAME = "[NAME]"
PHONE = "[PHONE]"

_UP = "A-ZÁÀÂÃÄÉÈÊËÍÌÎÏÓÒÔÕÖÚÙÛÜÇÑ"
_CAP = rf"[{_UP}][\w'’-]*"  # a capitalised word
_ANY = r"[^\W\d_][\w'’-]*"  # any word made of letters
_PARTICLE = r"(?:da|de|do|das|dos|di|del|van|von|bin|binti)"
_MORE = rf"(?:\s+(?:{_PARTICLE}\s+)?{_CAP}){{0,2}}"  # up to two more capitalised words
_ROLE = (
    r"(?:(?:nurse|enfermeira|enfermeiro|infirmi[eè]re|infirmier|enfermera|enfermero|muuguzi|doctor|m[ée]dico"
    r"|m[ée]decin|daktari|activist|activista|ape|chw|agente|volunteer|volunt[aá]rio|voluntaria)\s+)?"
)

# Words that are never a person's name here: places, landmarks, roles and common sentence words.
_NOT_NAME = {
    w.lower()
    for w in (
        "Munhava Beira Mozambique Moçambique Sofala Chamba Chipangara Esturro Macuti Manga Inhamizua "
        "Bairro Rua Avenida Street Road Lane Block Quarteirão Market Mercado School Escola Church Igreja "
        "Mosque Mesquita Clinic Clínica Posto Hospital Health Centre Center Centro Saúde Pump Tank Bomba "
        "Team Equipa Equipe Station Estação Soko Shule Kanisa Msikiti Zahanati Hôpital Marché École Église "
        "The A An From Here Calling Writing Reporting Sending Not Very Worried Sick Ill Going Coming "
        "Monday Tuesday Wednesday Thursday Friday Saturday Sunday Today Tomorrow Yesterday"
    ).split()
}
_PLACE_WORDS = {
    "primária",
    "primaria",
    "secundária",
    "secundaria",
    "avenue",
    "ave",
    "praça",
    "praca",
    "travessa",
    "estrada",
}
_PLACE_AFTER = re.compile(
    r"\s*(?:market|mercado|clinic|cl[ií]nica|school|escola|church|igreja|mosque|hospital|health|posto|street|road"
    r"|area|bairro|district|soko|shule|zahanati)\b",
    re.I,
)

# Cues are case-insensitive (?i:...); the name after them is case-sensitive.
_STRONG = re.compile(
    r"(?P<cue>\b(?i:(?:o\s+)?meu\s+nome\s+[ée]|my\s+name\s+is|name\s*:|nome\s*:|nom\s*:|nombre\s*:|jina\s*:"
    r"|chamo-me|me\s+chamo|je\s+m['’]appelle|mon\s+nom\s+est|me\s+llamo|mi\s+nombre\s+es|jina\s+langu\s+ni|naitwa)"
    r"\s*(?i:" + _ROLE + r"))(?P<name>" + _ANY + _MORE + r")"
)
_WEAK = re.compile(
    r"(?P<cue>\b(?i:i\s+am|i['’]m|this\s+is|it['’]s|sou\s+[ao]|aqui\s+[ée](?:\s+[ao])?|ici"
    r"|(?:the\s+|o\s+|a\s+|le\s+|la\s+|el\s+)?(?:patient|paciente|mgonjwa|malade|child|crian[çc]a|enfant|niño|niña|mtoto)"
    r"|named|called|chamad[oa]|llamad[oa]|nomm[ée]e?|anaitwa)\s+(?i:" + _ROLE + r"))"
    r"(?P<name>" + _CAP + _MORE + r")"
)
_TITLE = re.compile(
    r"(?P<cue>\b(?:Mr|Mrs|Ms|Dr|Sr|Sra|Snr|Senhor|Senhora|Dona|Mama|Baba|Bwana|Mme|Mlle|Doña)\.?\s+)"
    r"(?P<name>" + _CAP + _MORE + r")"
)
_PHONE = re.compile(r"(?<![\w.])\+?\d[\d \-]{5,}\d(?!\w|\.\d)")
_DATE = re.compile(r"^\d{4}-\d{1,2}-\d{1,2}$|^\d{1,2}-\d{1,2}-\d{2,4}$")
# A compact date (20261208) and a number labelled as an ID ("OSM 123456789", "building #4455667") are
# not phone numbers. Only a bare digit run is let through this way: "+" or spaces/dashes still mean phone.
_COMPACT_DATE = re.compile(r"^(19|20)\d\d(0[1-9]|1[0-2])(0[1-9]|[12]\d|3[01])$")
_ID_BEFORE = re.compile(r"(?i)\b(?:osm|id|node|way|relation|building|bldg|case|ref|no\.?)\s*[#:=]?\s*$|#\s*$")


def _leading_name_len(name: str) -> int:
    """Length of the leading words that are not places/landmarks/roles ('Joana Munhava' -> len('Joana'))."""
    end, kept = 0, []
    for m in re.finditer(r"\S+", name):
        if m.group(0).lower() in _NOT_NAME:
            break
        kept.append(m)
    while kept and re.fullmatch(_PARTICLE, kept[-1].group(0)):
        kept.pop()
    if kept:
        end = kept[-1].end()
    return end


def redact(text: str) -> tuple[str, int]:
    """(text with names -> [NAME] and phone numbers -> [PHONE], number of redactions)."""
    if not text:
        return text, 0
    n = 0

    def phone(m: re.Match) -> str:
        nonlocal n
        s = m.group(0)
        digits = sum(c.isdigit() for c in s)
        if digits < 7 or digits > 15 or _DATE.match(s) or _COMPACT_DATE.match(s):
            return s  # too short or too long for a phone number (E.164 is at most 15 digits), or a date
        if s.isdigit() and _ID_BEFORE.search(m.string[max(0, m.start() - 20) : m.start()]):
            return s  # a labelled ID such as an OSM building id
        n += 1
        return PHONE

    def named(weak: bool):
        def fn(m: re.Match) -> str:
            nonlocal n
            full = m.group("name")
            k = _leading_name_len(full)
            if not k:
                return m.group(0)
            rest = full[k:]
            # "Escola Dona Ana", "Rua Senhor Joao": a title right after a place word is part of a place name
            before = re.findall(r"[\w'’-]+", m.string[: m.start()])
            if before and before[-1].lower() in _NOT_NAME | _PLACE_WORDS:
                return m.group(0)
            # "this is Chipangara market", "Mama Lucy Kibaki Hospital", "near Dona Ana school": a name
            # followed by a landmark noun is a place name, not a person
            if (rest and _PLACE_AFTER.match(rest)) or (not rest and _PLACE_AFTER.match(m.string, m.end())):
                return m.group(0)
            n += 1
            return m.group("cue") + NAME + rest

        return fn

    text = _PHONE.sub(phone, text)
    text = _STRONG.sub(named(False), text)
    text = _WEAK.sub(named(True), text)
    text = _TITLE.sub(named(False), text)
    return text, n
