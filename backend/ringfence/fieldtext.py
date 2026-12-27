"""Reads a field team's text message. Deterministic word lists, no LLM.

Grammar: one word, then its building numbers ("DONE 14 15, LOCKED 16"), or the numbers first
("16 locked, 17 sick"). STOCK n reports kits left, UNDO n resets a building.

The rule behind everything here: NEVER GUESS A DOOR. A number counts as a building only when it stands
beside its word, or right after "house", "at", ... Ages, times, dates, distances, phone numbers and
"5 people" are removed first. Any other number is not used, and the reply says so (`unsure`), so the
team leader can write it again. A sick person is the opposite: when in doubt it IS a report.
"""

from __future__ import annotations

import re
import unicodedata

KEYWORDS = {
    word: kind
    for kind, words in {
        "done": "done finished visited complete completed feito feita feitos feitas pronto pronta prontos prontas"
        " concluido concluida visitado visitada visitei acabei acabamos terminei terminamos fiz fizemos"
        " fait faite faits faites termine terminee termines terminees fini finie finis finies visite visitee"
        " hecho hecha hechos hechas hice hicimos listo lista listos listas terminado visitamos acabe"
        " kamili imekamilika zimekamilika tayari nimemaliza tumemaliza nimetembelea tumetembelea",
        "partial": "partial partly parcial partiel partielle nusu",
        "locked": "locked closed fechado fechada fechados fechadas ferme fermee fermes fermees cerrado cerrada"
        " cerrados cerradas trancado trancada shut imefungwa zimefungwa fungwa",
        "refused": "refused recusou recusaram recusado recusada refuse refusee refusent rechazo rechazaron rechazado"
        " rechazada amekataa wamekataa kataa",
        "sick": "sick doente doentes malade malades enfermo enferma enfermos enfermas mgonjwa wagonjwa",
        "undo": "undo desfazer annuler deshacer tendua",
        "stock": "stock",
        "help": "help ajuda aide ayuda msaada",
    }.items()
    for word in words.split()
}
# (French, Spanish and Swahili lists are RingFence's own and not reviewed by native speakers. Accents are
# removed before matching, so FERMÉ and FERME are the same word.)
DOOR_KINDS = {"done", "partial", "locked", "refused", "sick", "undo"}
MAX_NUMBERS = 60
MAX_RANGE = 40  # "DONE 14 to 16" is 14 15 16; a longer range is more likely a mistake


def _set(words: str) -> set[str]:
    return set(words.split())


# ---- words, all without accents -----------------------------------------------------------------------
_JOIN = _set("the c and e et y na is was are were esta est foi ni all both todos todas tous building buildings"
             " edificio edificios batiment batiments jengo majengo number numero nr num")  # fmt: skip
_HOUSE = _set(
    "houses homes doors casas portas maisons portes puertas house home door casa porta maison porte puerta nyumba mlango building edificio batiment jengo"
)
_AT = _set("at in em en au aux a la le chez kwenye katika no na")
_NEG = _set("not no nobody none never without isn wasn didn hasn haven aren weren cannot couldn unable nao nem nunca ninguem nenhum"
            " nenhuma sem pas personne aucun aucune sans jamais nadie ningun ninguno ninguna sin nunca"
            " hakuna hamna bado sio si except excepto exceto sauf menos isipokuwa")  # fmt: skip
_YET = _set("yet encore todavia ainda aun")
_PERSON = _set("child kid boy girl man woman baby infant toddler patient person mother father mum dad son daughter"
               " crianca menino menina homem mulher bebe filho filha mae pai enfant garcon fille homme femme mere"
               " pere nino nina hombre mujer hijo hija madre padre mtoto mvulana msichana mwanaume mwanamke mama"
               " baba mzee")  # fmt: skip
_ANOTHER = _set("also another other second too tambem outro outra segundo aussi autre deuxieme tambien otro otra"
                " pia mwingine wengine")  # fmt: skip
_HARMLESS = _set("today yesterday now ok okay thanks thank please all hoje ontem obrigado aujourd hui merci hoy"
                 " ayer gracias leo jana asante")  # fmt: skip

# Symptoms of a cholera-like illness in English, Portuguese, French, Spanish and Swahili
SYMPTOM = (
    r"diarr|diarreia|watery|aguad|rice.?water|agua de arroz|vomit|vomi|desidrat|dehydrat|deshydrat|deshidrat"
    r"|(?:white|loose|liquid) stools?|fezes (?:brancas|liquidas)|selles (?:blanches|liquides)"
    r"|heces (?:blancas|liquidas)|\b(?:ku|ana|wana|ame|wame|nina|ali|wali)hara\b|harish|tapika|\banaendesha\b"
)
_SYMPTOM_RE = re.compile(SYMPTOM)
# "No diarrhoea here", "nobody has diarrhoea", "no longer vomiting": the opposite of a report. Only words
# right before the symptom count, so "no water, diarrhoea" and "cannot drink, diarrhoea" stay reports.
_NOT_ILL = re.compile(
    r"\b(?:no longer(?: ha[sd])?|(?:has |have )?stopped|not|no|nobody|no one|none|without|zero|(?:has|have|had|does|do|did)n'?t"
    r"|sem|nao|nao ha|ninguem|nenhuma?|parou de|deixou de|pas|plus|sans|aucune?|personne n'a|ne vomit plus"
    r"|sin|nadie|ninguna?|ya no|dejo de|hakuna|hamna|hana|hawana|haku|hatapiki)\s+"
    r"(?:(?:has|have|had|having|with|more|new|any|cases? of|signs? of|sick|tem|ter|com|mais|casos? de|sinais de"
    r"|a|la|de|d'|du|tiene|tienen|hay|con|mas|mwenye|wa|ha)\s+){0,3}(?:" + SYMPTOM + r")\w*"
)  # fmt: skip

# ---- numbers that are never a building ------------------------------------------------------------------
_MONTH = (
    r"(?:january|february|march|april|june|july|august|september|october|november|december|jan|feb|apr|jun|jul"
    r"|aug|sept?|oct|nov|dec|janeiro|fevereiro|marco|abril|maio|junho|julho|agosto|setembro|outubro|novembro"
    r"|dezembro|dez|janvier|fevrier|mars|avril|juin|juillet|aout|septembre|octobre|novembre|decembre|enero"
    r"|febrero|marzo|mayo|junio|julio|septiembre|octubre|noviembre|diciembre|januari|februari|machi|aprili|juni"
    r"|julai|agosti|septemba|oktoba|novemba|desemba)\b"
)
_COUNTED = (  # "5 people", "200 m", "3 kits": a number that counts something
    r"(?:m|km|cm|mts?|met(?:er|re|ro)s?|mita|people|persons?|pessoas?|personnes|personas?|gens|watu|children|kids"
    r"|criancas|enfants|ninos|watoto|adult[aeo]?s?|members?|households?|famil(?:y|ies|ias?|les?)|houses|homes|doors"
    r"|casas|portas|maisons|portes|puertas|days?|dias?|jours?|siku|weeks?|semanas?|semaines?|wiki|times?|vezes"
    r"|fois|veces|mara|minutes?|mins?|minutos?|dakika|hours?|hrs?|horas?|heures?|lit(?:er|re|ro)s?|lita|ml"
    r"|percent|cases?|casos?|cas|kits?|cholera|colera)\b"
)
_UNIT_AGE = r"(?:years?|yrs?|yo|y/o|months?|mths?|mos?|anos?|ans?|mes(?:es)?|mois|miezi|miaka)\b"
_LEFT = r"(?:left|remain\w*|rest[ae]\w*|sobra\w*|queda\w*|zimebaki|imebaki|zilizobaki)"
_CLOCK = r"(?:at|around|by|until|till|since|as|a|vers|hacia|saa|alle)"


def _dotted(m: re.Match) -> str:
    """ "9.30" is a time, "27.12" a date, "38.5" a temperature, but "DONE 14.15" is two doors. Only two doors in a
    row that nothing stands in front of are read as doors; the others are asked about."""
    before, a, b = m.group(1) or "", int(m.group(2)), int(m.group(3))
    return f"{before} {a} {b} " if b == a + 1 and not before.strip() else f"{before} {a}<{b} "


_CLEAN: list[tuple[str, object]] = [
    # kits left, said in different ways -> "stock n"; kits used or given say nothing about the stock
    (rf"\bstock\W{{0,3}}(\d+)\s*kits?\b(?:\s*{_LEFT}\b)?", r" stock \1 "),
    (rf"\b(?:kits?\s*{_LEFT}|{_LEFT}\s*kits?|{_LEFT})\W{{0,3}}(\d+)(?:\s*kits?\b)?", r" stock \1 "),
    (rf"\b(\d+)\s*kits?\s*{_LEFT}\b(?!\W{{0,3}}\d)", r" stock \1 "),
    (r"^\W*(\d+)\s*kits?\W*$", r" stock \1 "),
    (r"\bkits?\W{1,3}(\d+)\b", r" stock \1 "),
    (r"\b(done|finished|completed) with\b", r" \1 "),
    (r"\b(?:la|au)\s+(\d+)\s*:?\s*personne\b(?=\s*(?:$|[,;.\n]))", r" \1 locked "),  # "la 8 personne" = nobody at 8
    # nobody at home = locked
    (r"\b(?:nobody|no one|no body|noone|not)\s+(?:is\s+|was\s+)?(?:at\s+|in\s+)?home\b|\bninguem em casa\b"
     r"|\bnadie en (?:la )?casa\b|\bpersonne a la maison\b|\bhakuna mtu\b"
     r"|\b(?:nobody|no one)\s+(?:answers?|answered|opens?|opened)\b|\bno answer\b|\bninguem (?:atende|abre|responde)\b"
     r"|\bno hay nadie\b|\bnadie (?:abre|responde|contesta)\b|\bpersonne ne repond\b|\bil n'y a personne\b", " locked "),
    # phone numbers, dates, times, "2nd"
    (r"\b(?:call|phone|tel|telephone|whatsapp|mobile|contact|ligar?|ligue|appele[rz]?|llam\w*|piga|simu)\b[^,;\n\d]*\+?\d[\d \-]{5,}\d", " ~ "),
    (r"\+?\b\d{7,}\b", " ~ "),
    (r"\b\d{4}-\d{1,2}-\d{1,2}\b|\b\d{1,2}[/.\-]\d{1,2}[/.\-]\d{4}\b", " ~ "),
    (r"\b(?:on|em|le|el|dia|date|data|fecha|tarehe)\s+\d{1,2}[/.\-]\d{1,2}(?:[/.\-]\d{2})?\b", " ~ "),
    (r"\b(?:dia|date|data|fecha|tarehe|day|jour|siku ya)\W{1,2}\d{1,2}\b", " ~ "),
    (rf"\b\d{{1,2}}(?:st|nd|rd|th)?\s+(?:de\s+|of\s+)?{_MONTH}|\b{_MONTH}\s+\d{{1,2}}(?:st|nd|rd|th)?\b", " ~ "),
    (r"\b\d{1,2}\s*[:h]\s*\d{2}\b(?:\s*[ap]\.?m\b\.?)?|\b\d{1,2}(?:\.\d{2})?\s*(?:[ap]\.?m\b\.?|h\b|hs\b|o'?clock)", " ~ "),
    (r"\b(?:saa|as|a las|alle)\s+\d{1,2}\b(?=\s*(?:$|[,;.\n]|da |de la |ya |y |asubuhi|jioni|ok|sawa|hech|feit|kamili))", " ~ "),
    (r"\b\d+(?:st|nd|rd|th)\b", " ~ "),
    # ages
    (rf"\b\d{{1,3}}\s*-?\s*{_UNIT_AGE}(?:\s*old\b)?|\b\d{{1,3}}y\b|\b\d{{1,3}}\s*y\s*old\b", " ~ "),  # "5 y 6" is Spanish "and"
    (r"\b(?:aged?|age of|idade|edad|umri|miaka|miezi|under|over|below|above|menos de|moins de|chini ya)\s*(?:wa |de |of |:)?\s*\d{1,3}\b", " ~ "),
    (r"\b(\d+)\s+(?:or|ou|o)\s+(\d+)\b", r" \1<\2 "),  # "14 or 15": which one?
    # "13 of 20 houses": a count, not door 13
    (rf"\b(\d+)\s*(?:of|out of|de|des|dos|das|sur|kati ya)\s*(?:the |las |los |les )?(\d+)\b(?:\s*{_COUNTED})?", r" \1<\2 "),
    # "14 done 3 boys", but "SICK 14 girls vomiting" is door 14
    (r"(\d\s+[^\W\d]+\s+)\d+\s+(?:boys|girls|men|women|babies)\b", r"\1 ~ "),
    # things that are counted
    (rf"\b\d+(?:[.,]\d+)?\s*(?:{_COUNTED}|%)", " ~ "),
    (rf"((?:\d|\b{_CLOCK})\s+)?(?<![\d.])(\d{{1,3}})\.(\d{{1,3}})(?![.\d])", _dotted),
    (rf"(\d\s+{_CLOCK}\s+)(\d{{1,2}}) ([0-5]\d)\b(?!\s*\d)", r"\1 \2<\3 "),  # "DONE 8 at 9 30"
    # "from 14 to 16", but in "DONE 14 from 9 to 11" those are hours
    (r"([^\W\d_]\s+|^\s*)(?:from|du|del|da|de|desde|depuis|kuanzia|kutoka)\s+(?:la |the )?(?=\d+\s*(?:to|a|al|au|ate|hasta|hadi|mpaka)\b)", r"\1 "),
    # ranges: "14-16", "14 to 16"
    (r"\b(\d+)\s*(?:-|–|\bto\b|\bate\b|\bhasta\b|\bau\b|\bhadi\b|\bmpaka\b|\bthrough\b|\bal?\b)\s*(?:la |the |casa |house |nyumba )?(\d+)\b(?!<)", r" \1>\2 "),
]  # fmt: skip
_CLEAN_RE = [(re.compile(rx), to) for rx, to in _CLEAN]
# A question reports nothing: "is 28 done?", "est-ce que 13 est fait", "¿ya está hecha la 12?"
_QUESTION = re.compile(
    r"\?|^\W*(?:is|are|was|were|has|should|shall|can|could|may|must|do|does|did (?:you|we|i|they)|est-ce|devo|posso)\b"
)
_CLAUSES = re.compile(r"(?<=\?)\s+|[,;\n]+|\.(?!\d)|(?<!\d)\.")
_TOKENS = re.compile(r"\d+[<>]\d+|\d+|[^\W\d_]+|[~()]")


def fold(text: str) -> str:
    """Lower case without accents."""
    text = unicodedata.normalize("NFD", text.lower().replace("’", "'"))
    return "".join(c for c in text if not unicodedata.combining(c))


def without_denials(text: str) -> str:
    """The folded text without "no diarrhoea", "nobody has diarrhoea" and the like."""
    return _NOT_ILL.sub(" ", fold(text))


def ill(text: str) -> bool:
    """True if the text says a person is ill ("no diarrhoea" does not)."""
    return bool(_SYMPTOM_RE.search(without_denials(text))) or any(c["person_sick"] for c in _read(text))


_OK = _set("ok okay sawa")


def _ok_is_done(toks: list[str], i: int, out: list) -> bool:
    """ "9 ok 10 ok 11 locked", "house 9 ok" and "24 and 25 ok" mean done. "10 ok", "meeting at 9 ok" and
    "team of 14 ok" do not say it is a door, and in "DONE 9 10 ok" the ok adds nothing."""
    nxt = toks[i + 1] if i + 1 < len(toks) else ""
    if not out or out[-1][0] != "num" or (nxt and not nxt[0].isdigit() and nxt not in _JOIN | _HOUSE):
        return False
    kinds = [k for k, _ in out]
    if next(k for k in kinds if k in ("num", "kw")) != "num":
        return False
    pairs = sum(1 for a, b in zip(toks, toks[1:], strict=False) if a[0].isdigit() and b in _OK)
    if len(out) > 1 and out[-2][0] == "kw":  # "11 locked 9 ok"
        return True
    if pairs > 1:
        return len(out) < 2 or not (out[-2][0] in ("at", "person") or out[-2][1] in ("of", "de", "as", "las"))
    return set(kinds) <= {"num", "join", "house"} and ("house" in kinds or kinds.count("num") > 1)


# ---- one clause ------------------------------------------------------------------------------------------
def _elements(clause: str) -> list[tuple[str, object]]:
    """The cleaned clause as (class, value): kw, num, join, house, at, neg, person, soft, other."""
    out: list[tuple[str, object]] = []
    toks = _TOKENS.findall(clause)
    for i, w in enumerate(toks):
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if w in _OK and _ok_is_done(toks, i, out):
            out.append(("kw", "done"))
            continue
        if "<" in w:
            out.append(("odd", [int(x) for x in w.split("<")]))
        elif ">" in w:
            a, b = (int(x) for x in w.split(">"))
            out.append(("num", list(range(a, b + 1))) if 0 < b - a <= MAX_RANGE else ("odd", [a, b]))
        elif w.isdigit():
            out.append(("num", [int(w)]))
        elif w in KEYWORDS:
            out.append(("kw", KEYWORDS[w]))
        elif w in _NEG and not (w in ("no", "na", "si") and nxt[:1].isdigit()):  # "casa no 14" = number 14
            out.append(("neg", w))
        elif w in _PERSON:
            out.append(("person", w))
        elif w in _HOUSE:
            out.append(("house", w))
        elif w in _JOIN:
            out.append(("join", w))
        elif w in _AT:
            out.append(("at", w))
        else:
            out.append(("soft" if w in _HARMLESS else "other", w))
    # "child 5", "crianca de 5": an age, unless the number belongs to a word right after it ("child 7 sick")
    for i, (kind, _) in enumerate(out):
        back = i - 1
        while (
            kind == "num"
            and back >= 0
            and out[back] in (("at", "la"), ("other", "de"), ("other", "of"), ("other", "wa"))
        ):
            back -= 1
        if (
            kind == "num"
            and back >= 0
            and out[back][0] == "person"
            and (i + 1 == len(out) or out[i + 1][0] != "kw")
        ):
            out[i] = ("other", "~")
    return out


_BESIDE = {"join", "house", "at", "soft"}


def _after(els: list, start: int, end: int) -> tuple[list[int], list[int], bool]:
    """(doors, unused numbers, chain unbroken) in els[start:end], read from the left."""
    doors: list[int] = []
    unused: list[int] = []
    whole = True
    for i in range(start, end):
        kind, v = els[i]
        if kind == "num":
            place = i > start and els[i - 1][0] in ("house", "at", "join")
            late_at = doors and els[i - 1][0] == "at" and els[i - 1][1] in ("at", "a", "as")  # "DONE 7 at 10"
            if (whole and not late_at) or (not whole and place and not doors):
                doors += v
                whole = True  # "SICK woman at 27 and 28"
            else:
                unused += v
        elif kind == "odd":
            unused += v
        elif kind == "neg" or kind not in _BESIDE or (kind == "soft" and doors):  # "done 14 now 15"
            whole = False
    return doors, unused, whole


def _before(els: list, start: int, end: int, word: object = "") -> tuple[list[int], list[int]]:
    """(doors, unused numbers) in els[start:end] for a word that follows its numbers, read from the right."""
    doors: list[int] = []
    unused: list[int] = []
    whole = True
    for i in range(end - 1, start - 1, -1):
        kind, v = els[i]
        if kind == "num":
            house = i > start and els[i - 1][0] == "house"
            # "meeting at 9 done": a time?
            clock = word == "done" and i > start and els[i - 1] == ("at", "at") and v[0] <= 24
            if (whole or (house and not doors)) and not clock:
                doors = v + doors
            else:
                unused = v + unused
        elif kind == "odd":
            unused = v + unused
        elif kind not in _BESIDE and kind != "neg":
            whole = False
    return doors, unused


def _order(els: list, kws: list[int]) -> str:
    """Numbers on both sides of the word. "after": the word follows its numbers ("14 done at 9", "14 done
    15 done 16"). "ask": nobody can tell ("14 done 15"). "": the word comes first ("team 3 done 14 15")."""
    front = _before(els, 0, kws[0])[0]
    if not front or els[kws[0]][1] not in DOOR_KINDS:
        return ""
    if len(kws) > 1:
        every = all(_before(els, a + 1, b)[0] for a, b in zip(kws, kws[1:], strict=False))
        return "after" if every else ""
    starts = all(k in _BESIDE or k == "num" for k, _ in els[: kws[0]])
    first = next(i for i in range(kws[0] + 1, len(els)) if els[i][0] == "num")
    if els[first - 1] in (("at", "at"), ("at", "a")):
        return "after" if starts else "ask"
    if els[kws[0]][1] == "sick":  # a sick person is never only asked about
        return "after" if starts else ""
    return "ask" if starts else ""


def _excluded(els: list) -> list[int]:
    """Numbers right after a "not" or "except": "10 to 14 except 12", "but not in 13", and the one right
    before a "not (yet)" that ends the clause: "4 done 5 not yet"."""
    out: list[int] = []
    end = [(k, v) for k, v in els if not isinstance(v, str) or v not in _YET]
    if len(end) > 1 and end[-1][0] == "neg" and end[-2][0] == "num":
        out.append(end[-2][1][-1])
    on = False
    for kind, v in els:
        if kind == "neg":
            on = True
        elif kind == "num" and on:
            out += v  # type: ignore[operator]
        elif kind not in _BESIDE and kind != "num":
            on = False
    return out


def _read(text: str) -> list[dict]:
    """Every clause: {raw, doors: [(word, number)], stock, help, unused, ill, person, person_sick, door_word}."""
    raws = _split(text)
    out: list[dict] = []
    carry: str | None = None  # "DONE 1, 2 and 3": the word the next clause may continue
    waiting: list[tuple[dict, int]] = []  # "14, 15 done": numbers seen before their word
    for raw, clean in raws:
        els = _elements(clean)
        kws = [i for i, (k, v) in enumerate(els) if k == "kw" and v != "help"]
        c: dict = {"raw": raw, "doors": [], "stock": None, "help": ("kw", "help") in els, "unused": []}
        c["ill"] = bool(_SYMPTOM_RE.search(without_denials(raw)))
        c["person"] = any(k == "person" for k, _ in els)
        c["another"] = any(v in _ANOTHER for k, v in els if k == "other")
        c["not"] = _excluded(els)
        c["undo_bare"] = False
        c["door_word"] = False
        c["person_sick"] = False
        out.append(c)
        if not kws:
            doors, unused, whole = _after(els, 0, len(els))
            beside = (
                doors
                if els
                and (els[0][0] in ("num", "join", "house") or els[0][1] in ("la", "na"))
                and not (c["ill"] or c["person"])
                else []
            )
            if whole and beside and all(k in _BESIDE or k == "num" for k, _ in els):
                if carry:
                    c["doors"] = [(carry, n) for n in beside]
                else:
                    waiting += [(c, n) for n in beside]
            elif carry and beside and not any(k == "other" for k, _ in els):  # "DONE 1, 2 and 3 not 4"
                c["doors"] = [(carry, n) for n in beside]
                c["unused"] = unused
                carry = None
            else:
                c["unused"] = unused + doors
                carry = None
            continue
        segs = []  # (kind, negated, doors) in the order written
        negated = [any(k == "neg" for k, _ in els[max(0, i - 3, (kws[j - 1] + 1) if j else 0) : i])
                   for j, i in enumerate(kws)]  # fmt: skip
        tail = _after(els, kws[-1] + 1, len(els))
        lead = any(k in ("num", "odd") for k, _ in els[: kws[0]])
        whole = True
        order = _order(els, kws) if lead and tail[0] and not carry else ""
        if order == "ask":
            front = _before(els, 0, kws[0])
            c["unused"] += front[1] + front[0] + tail[0] + tail[1]
            carry = None
        elif order == "after" or (
            lead and not tail[0]
        ):  # "14 done 15 locked": every word follows its numbers
            start = 0
            for j, i in enumerate(kws):
                doors, unused = _before(els, start, i, els[i][1])
                segs.append((els[i][1], negated[j], doors))
                c["unused"] += unused
                start = i + 1
            c["unused"] += tail[0] + tail[1]
            if waiting and not negated[0] and els[kws[0]][1] in DOOR_KINDS:
                for w, n in waiting:
                    w["doors"].append((els[kws[0]][1], n))
                waiting = []
            carry = None
        else:
            doors, unused = _before(els, 0, kws[0])
            if carry and els[0][0] == "num" and not c["person"]:  # "DONE 4,5 LOCKED 6"
                c["doors"] += [(carry, n) for n in doors]
            else:
                c["unused"] += doors
            c["unused"] += unused
            for j, i in enumerate(kws):
                end = kws[j + 1] if j + 1 < len(kws) else len(els)
                doors, unused, whole = _after(els, i + 1, end)
                segs.append((els[i][1], negated[j], doors))
                c["unused"] += unused
            # "DONE 14 15 locked": is 15 done or locked? Ask.
            again = _before(els, kws[-2] + 1, kws[-1])[0][-1:] if len(kws) > 1 else []
            said = [n for k, v in els[:-1] if k == "num" for n in v].count(again[0]) if again else 0  # type: ignore[attr-defined]
            if (
                again
                and not segs[-1][2]
                and not segs[-1][1]
                and segs[-1][0] in ("locked", "refused", "partial")
            ):
                if again[0] in segs[-2][2]:
                    segs[-2][2].remove(again[0])
                if said > 1:  # "DONE 30 31 wait no 31 is locked": corrected in the same sentence
                    segs[-1][2].append(again[0])
                else:  # "DONE 14 is locked"
                    c["unused"].append(again[0])
            elif (
                len(segs) > 1
                and not segs[-1][2]
                and not segs[-1][1]
                and len(segs[-2][2]) > 1
                and els[kws[-1] - 1][0] == "num"
            ):
                c["unused"].append(segs[-2][2].pop())
            kind, neg, doors = segs[-1]
            carry = (
                kind
                if doors and not neg and kind in DOOR_KINDS and whole and not (c["ill"] or c["person"])
                else None
            )
        for kind, neg, doors in segs:
            if kind == "stock":
                c["stock"] = doors[0] if doors and c["stock"] is None else c["stock"]
            elif neg:
                c["unused"] += doors
            else:
                c["undo_bare"] = c["undo_bare"] or (kind == "undo" and not doors)
                c["door_word"] = c["door_word"] or kind != "sick" or bool(doors)
                c["doors"] += [(kind, n) for n in doors]
                if kind == "sick" and not doors and c["person"]:  # "my child is sick": a person, no door
                    c["person_sick"] = True
        for w, n in waiting:
            w["unused"].append(n)
        waiting = []
    for w, n in waiting:
        w["unused"].append(n)
    for c in out:
        if _QUESTION.search(fold(c["raw"])):  # nothing is marked, but a SICK in a question is still a SICK
            c["unused"] += [n for kind, n in c["doors"] if kind != "sick"]
            c["doors"] = [(kind, n) for kind, n in c["doors"] if kind == "sick"]
    return out


def _split(text: str) -> list[tuple[str, str]]:
    """(clause as written, clause without ages, times, ...). Cleaning comes first, on the whole text, so
    "26 Dec." or "10.30 am" is not cut in two; a mark keeps both versions in step."""
    folded = fold(text)
    if len(folded) != len(text):  # an accent written as its own character: read the folded text
        text = folded
    clean: list[tuple[str, str]] = []
    pos = 0
    cuts = [m for m in _CLAUSES.finditer(folded)] + [None]
    for m in cuts:
        end = m.start() if m else len(folded)
        part = folded[pos:end]
        for rx, to in _CLEAN_RE:
            part = rx.sub(to, part)
        clean.append((text[pos:end].strip(), part))
        pos = m.end() if m else end
    return [(raw, c) for raw, c in clean if raw]


# ---- the whole message -----------------------------------------------------------------------------------
def parse(text: str) -> dict:
    """{actions: {word: [building, ...]}, stock_left, help, unsure: [numbers not used], unrecognised}."""
    clauses = _read(text)
    actions: dict[str, list[int]] = {}
    taken_back: list[int] = []
    last: list[tuple[str, int]] = []
    for c in clauses:
        if c[
            "undo_bare"
        ]:  # "DONE 9 UNDO": which door? Not guessed: nothing is changed, and the reply says so
            back = [n for kind, n in c["doors"] or last if kind != "sick"]
            taken_back += back
            c["doors"] = [(k, n) for k, n in c["doors"] if n not in back]
            for nums in actions.values():
                nums[:] = [n for n in nums if n not in back]
        last = c["doors"] or last
        for kind, n in c["doors"]:
            # the last word about a door counts; a SICK is only taken back by UNDO, never by DONE
            for other, nums in actions.items():
                if other != kind and n in nums and (other != "sick" or kind == "undo") and kind != "sick":
                    nums.remove(n)
            nums = actions.setdefault(kind, [])
            if n not in nums and len(nums) < MAX_NUMBERS:
                nums.append(n)
    for i, c in enumerate(clauses):  # "10 to 14 except 12": 12 was not visited
        for n in c["not"]:
            if any(d == n and k != "sick" for x in clauses[: i + 1] for k, d in x["doors"]):
                taken_back.append(n)
                for kind, nums in actions.items():
                    if kind != "sick" and n in nums:
                        nums.remove(n)
    used = {n for nums in actions.values() for n in nums}
    unsure = [n for c in clauses if not (c["ill"] or c["person_sick"]) for n in c["unused"] if n not in used]
    unsure += [n for n in taken_back if n not in used]
    words = [w for w in _TOKENS.findall(fold(text)) if w[0].isalpha() and w not in KEYWORDS and len(w) > 2]
    return {
        "actions": {k: v for k, v in actions.items() if v},
        "stock_left": next((c["stock"] for c in clauses if c["stock"] is not None), None),
        "help": any(c["help"] for c in clauses),
        "unsure": list(dict.fromkeys(unsure))[:20],
        "unrecognised": words[:10],
    }


def has_doors(text: str) -> bool:
    """True if the reply says something about doors, kits or HELP ("DONE 14", "STOCK 3", "HELP")."""
    p = parse(text)
    return bool(p["help"] or p["stock_left"] is not None or p["actions"])


def people(text: str) -> tuple[dict[int, str], str]:
    """The sick people in a team reply: ({door: words about the person there}, words about anybody else).
    "SICK 18. Child 5 years watery diarrhoea" is ONE person, at door 18. "DONE 14, child 5 years watery
    diarrhoea, near school" is one person who is not at a door of the list."""
    at: dict[int, list[str]] = {}
    rest: list[str] = []
    here: list[int] = []  # the SICK doors the next words may still be about
    told = in_rest = False
    for c in _read(text):
        sick = [n for kind, n in c["doors"] if kind == "sick"]
        if sick:
            here = here + sick if here and not told and len(at[here[0]]) == 1 else sick
            for n in sick:
                at.setdefault(n, []).append(c["raw"])
            told, in_rest = c["ill"], False
        elif c["door_word"]:
            here, in_rest = [], c["ill"]
            if c["ill"]:
                rest.append(c["raw"])
        elif here and not c["another"] and not (told and c["person"]):
            for n in here:
                at[n].append(c["raw"])
            told = told or c["ill"]
        elif c["ill"] or c["person_sick"]:
            here, in_rest = [], True
            rest.append(c["raw"])
        elif in_rest:
            rest.append(c["raw"])
    return {n: ", ".join(w) for n, w in at.items()}, ", ".join(rest)


def case_words(text: str, *, opened: object = ()) -> str:
    """The words about sick people who have no case yet. opened: the SICK doors that got one (True = all).
    A SICK door that is not on the team's list opened none, so its words are still a report."""
    at, rest = people(text)
    left = (
        []
        if opened is True
        else [w for n, w in at.items() if n not in opened and _SYMPTOM_RE.search(without_denials(w))]
    )  # type: ignore[operator]
    return ", ".join(dict.fromkeys([w for w in (*left, rest) if w]))
