"""Field replies -> building status -> ring progress. Deterministic keyword parser (no LLM).

Grammar: clauses split by comma, semicolon or new line. In each clause one keyword applies to
every building number in it, wherever the keyword sits:  "DONE 14 15, 16 locked, SICK 17".
English and Portuguese keywords. STOCK n reports kits left. UNDO n resets a building.
"""

from __future__ import annotations

import json
import re
import sqlite3

from ringfence.db import now, one, rows

KEYWORDS = {
    "done": "done", "feito": "done",
    "partial": "partial", "parcial": "partial",
    "locked": "locked", "fechado": "locked", "closed": "locked",
    "refused": "refused", "recusou": "refused", "recusado": "refused",
    "sick": "sick", "doente": "sick",
    "undo": "undo", "desfazer": "undo",
    "stock": "stock", "kits": "stock",
    "help": "help", "ajuda": "help",
    # French, Spanish, Swahili (with and without accents; RingFence's own word lists, not native-reviewed)
    "fait": "done", "termine": "done", "terminé": "done", "hecho": "done", "listo": "done",
    "kamili": "done", "imekamilika": "done", "tayari": "done",
    "partiel": "partial", "nusu": "partial",
    "ferme": "locked", "fermé": "locked", "cerrado": "locked", "imefungwa": "locked", "fungwa": "locked",
    "refuse": "refused", "refusé": "refused", "rechazo": "refused", "rechazó": "refused", "rechazado": "refused",
    "amekataa": "refused", "kataa": "refused",
    "malade": "sick", "enfermo": "sick", "enferma": "sick", "mgonjwa": "sick",
    "annuler": "undo", "deshacer": "undo", "tendua": "undo",
    "aide": "help", "ayuda": "help", "msaada": "help",
}  # fmt: skip
MAX_NUMBERS = 60

# Words that mean "a person has cholera-like illness" (English, Portuguese, French, Spanish, Swahili).
# A team leader's text with one of these is a case report, not (only) a door list.
SYMPTOM_RE = re.compile(
    r"diarr|diarreia|watery|aguad|rice.?water|água de arroz|vomit|v[oó]mit|vomi|desidrat|dehydrat"
    r"|d[ée]shydrat|deshidrat|kuhara|kuharisha|anaharisha|tapika"
    r"|(?:white|loose|liquid) stools?|fezes (?:brancas|l[ií]quidas)|selles (?:blanches|liquides)|heces (?:blancas|l[ií]quidas)",
    re.I,
)


# "No diarrhoea here", "nobody has diarrhoea": the opposite of a report. Only a word right before the symptom
# counts, so "no water, diarrhoea" and "cannot drink, diarrhoea" stay reports. When unsure: it is a report.
_NOT_ILL = re.compile(
    r"\b(?:no|nobody|no one|none|without|zero|sem|n[aã]o h[aá]|ningu[eé]m|nenhuma?|pas de|sans|aucune?|personne n'a"
    r"|sin|nadie|ning[uú]na?|hakuna|hamna)\s+(?:(?:has|have|had|with|more|new|any|cases? of|tem|com|mais|casos? de"
    r"|la|de|tiene|con|m[aá]s|mwenye|wa)\s+){0,2}(?:" + SYMPTOM_RE.pattern + r")\w*",
    re.I,
)
_CLAUSES = re.compile(r"[,;\n]+|\.(?=\s|$)")
_WORDS = re.compile(r"[^\W\d_]+|\d+")  # letters in any language, or numbers
# A number next to one of these is somebody's age, never a door.
_AGE_AFTER = set("year years yr yrs yo month months ano anos mes mês meses ans mois año años miezi".split())
_AGE_BEFORE = set("aged age idade âge edad umri miaka miezi".split())
_PERSON = set(
    "child boy girl man woman baby infant patient person criança crianca menino menina homem mulher bebé bebe"
    " doente enfant garçon fille homme femme niño niña hombre mujer mtoto mvulana msichana mwanaume mwanamke".split()
)
_BETWEEN = set(
    "and e et y na at in no building buildings house houses door doors casa casas edifício maison nyumba".split()
)
_NOT = {"not", "não", "nao", "pas", "sio"}


def ill(text: str) -> bool:
    """True if the text says a person is ill ("no diarrhoea" does not)."""
    return bool(SYMPTOM_RE.search(_NOT_ILL.sub(" ", text)))


def _pairs(clause: str) -> list[tuple[str, int | None]]:
    """(keyword, building number) pairs of one clause; (keyword, None) when it has no number.
    "DONE 14 15" and "14 15 done" both work, and so does "DONE 14 SICK 16". When the clause is about a
    person ("DONE 4 child 6 years watery diarrhoea"), only the numbers right beside the keyword are doors."""
    words = _WORDS.findall(clause)
    kinds = []
    for i, w in enumerate(words):
        if w in KEYWORDS and not (i and words[i - 1] in _NOT):
            kinds.append(("kw", KEYWORDS[w]))
        elif w.isdigit():
            age = (i + 1 < len(words) and words[i + 1] in _AGE_AFTER) or (i and words[i - 1] in _AGE_BEFORE)
            kinds.append(("other", w) if age else ("num", int(w)))
        else:
            kinds.append(("between" if w in _BETWEEN else "other", w))
    first = next((k for k, _ in kinds if k in ("kw", "num")), None)
    if first == "num":  # "16 locked": the keyword follows its numbers
        kinds.reverse()
    person = bool(SYMPTOM_RE.search(clause)) or any(w in _PERSON and w not in KEYWORDS for w in words)
    out: list[tuple[str, int | None]] = []
    kw, beside = None, False
    for kind, v in kinds:
        if kind == "kw":
            kw, beside = v, True
            out.append((v, None))
        elif kind == "num" and kw and (beside or not person):
            out.append((kw, v))
        elif kind == "other":
            beside = False
    if first == "num":
        out.reverse()
    return out


def parse(text: str) -> dict:
    out: dict[str, list[int]] = {}
    stock = None
    help_ = False
    unknown: list[str] = []
    for clause in _CLAUSES.split(text.lower()):
        unknown += [w for w in _WORDS.findall(clause) if not w.isdigit() and w not in KEYWORDS and len(w) > 2]
        for kw, n in _pairs(clause):
            if kw == "stock":
                stock = n if stock is None else stock
            elif kw == "help":
                help_ = True
            else:
                nums = out.setdefault(kw, [])
                if n is not None and len(nums) < MAX_NUMBERS:
                    nums.append(n)
    return {"actions": out, "stock_left": stock, "help": help_, "unrecognised": unknown[:10]}


def has_doors(text: str) -> bool:
    """True if the reply says something about doors, kits or HELP ("DONE 14", "STOCK 3", "HELP")."""
    p = parse(text)
    return bool(p["help"] or p["stock_left"] is not None or any(p["actions"].values()))


def _sick_door(clause: str) -> bool:
    return any(kw == "sick" and n is not None for kw, n in _pairs(clause.lower()))


def sick_words(text: str) -> str:
    """What the leader wrote about the person at a SICK door ("SICK 7 child 9 years watery diarrhoea")."""
    return ", ".join(c.strip() for c in _CLAUSES.split(text) if _sick_door(c) and SYMPTOM_RE.search(c))


def case_words(text: str, *, sick_doors_done: bool = False) -> str:
    """The part of a team reply that describes a sick person: clauses with a symptom and what follows them
    without a door keyword, usually the place ("DONE 184, child 5 years watery diarrhoea, near school" ->
    "child 5 years watery diarrhoea, near school"). sick_doors_done: SICK <door> already opened a case for
    the person in that clause, so it is not a second one."""
    out: list[str] = []
    for clause in _CLAUSES.split(text):
        if sick_doors_done and _sick_door(clause):
            continue
        door = any(w in KEYWORDS for w in _WORDS.findall(clause.lower()))
        if ill(clause) or (out and not door):
            out.append(clause.strip())
    return ", ".join(c for c in out if c)


def apply_report(conn: sqlite3.Connection, team_id: str, text: str) -> dict:
    """Apply a team's reply. Only buildings assigned to this team's ring(s) can be changed."""
    parsed = parse(text)
    team = one(conn, "SELECT * FROM teams WHERE id = ?", (team_id,))
    plan = one(
        conn,
        "SELECT * FROM plans WHERE district_id=? AND status='dispatched' ORDER BY created_at DESC, rowid DESC LIMIT 1",
        (team["district_id"],),
    )
    allowed: set[int] = set()
    if plan:
        for a in json.loads(plan["plan_json"])["assignments"]:
            if a["team_id"] == team_id:
                allowed.update(a["targets"])
    # Doors from an EARLIER plan this team was sent: a phone without signal can report them after the
    # officer has sent a new plan. The visit happened, so it counts, unless the door is already done.
    earlier: set[int] = set()
    for old in rows(
        conn,
        "SELECT plan_json FROM plans WHERE district_id=? AND status='superseded'"
        " AND id IN (SELECT plan_id FROM ledger WHERE kind='dispatch')",
        (team["district_id"],),
    ):
        for a in json.loads(old["plan_json"])["assignments"]:
            if a["team_id"] == team_id:
                earlier.update(a["targets"])
    earlier -= allowed
    allowed |= earlier
    applied, rejected, sick_targets = [], [], []
    undone_sick: list[int] = []  # a SICK taken back: the officer decides about the case
    kit_delta = 0
    # one query for every building number in the reply (at most MAX_NUMBERS per keyword)
    wanted = sorted({n for nums in parsed["actions"].values() for n in nums} & allowed)
    found: dict[int, dict] = {}
    for i in range(0, len(wanted), 500):
        chunk = wanted[i : i + 500]
        q = ",".join("?" * len(chunk))
        found.update({r["id"]: r for r in rows(conn, f"SELECT * FROM targets WHERE id IN ({q})", chunk)})  # noqa: S608 (only ? placeholders)
    for action, nums in parsed["actions"].items():
        for n in nums:
            t = found.get(n)
            if t is None or n not in allowed:
                rejected.append({"building": n, "reason": "not in this team's dispatched list"})
                continue
            if n in earlier and t["status"] == "done" and action != "done":
                rejected.append({"building": n, "reason": "already done under a newer plan"})
                continue
            if t["status"] != "done" and action == "done":
                kit_delta += t["households"]  # kits go out once per building, not per report
            elif t["status"] == "done" and action == "undo":
                kit_delta -= t["households"]  # undoing a DONE puts its kits back
            found[n] = {
                **t,
                "status": "assigned" if action == "undo" else action,
            }  # a repeat in one reply sees this
            if action == "undo":
                conn.execute(
                    "UPDATE targets SET status='assigned', visited_at=NULL, updated_at=? WHERE id=?",
                    (now(), n),
                )
            else:
                conn.execute(
                    "UPDATE targets SET status=?, visited_at=?, updated_at=? WHERE id=?",
                    (action, now(), now(), n),
                )
            if action == "sick":
                sick_targets.append(n)
            elif action == "undo" and t["status"] == "sick":
                undone_sick.append(n)
            applied.append({"building": n, "status": action})
    if kit_delta:
        conn.execute(
            "UPDATE stock SET qty = max(0, qty - ?), updated_at=? WHERE district_id=? AND item='hygiene_kit'",
            (kit_delta, now(), team["district_id"]),
        )
    rings_touched = {found[a["building"]]["ring_id"] for a in applied}
    for rid in rings_touched:
        update_ring_state(conn, rid)
    # A NEW sick person inside a ring means the ring needs re-planning. This is an event, set once
    # here; it stays 'reopened' until a new plan is dispatched (approvals.dispatch -> in_progress).
    for n in sick_targets:
        rid = found[n]["ring_id"]
        conn.execute(
            "UPDATE rings SET state='reopened', state_note=?, updated_at=? WHERE id=? AND state IN ('in_progress','covered','watching')",
            (f"SICK reported at building {n}", now(), rid),
        )
    return {
        **parsed,
        "applied": applied,
        "rejected": rejected,
        "sick_targets": sick_targets,
        "undone_sick": undone_sick,
        "kits_used": kit_delta,  # negative when an UNDO returned kits
    }


def update_ring_state(conn: sqlite3.Connection, ring_id: str) -> str:
    r = one(conn, "SELECT * FROM rings WHERE id=?", (ring_id,))
    c = one(
        conn,
        "SELECT sum(CASE WHEN status IN ('pending','assigned') THEN 1 ELSE 0 END) AS open,"
        " sum(CASE WHEN status='done' THEN households ELSE 0 END) AS hh_done, sum(households) AS hh,"
        " sum(CASE WHEN status='sick' THEN 1 ELSE 0 END) AS sick FROM targets WHERE ring_id=?",
        (ring_id,),
    )
    state = r["state"]
    # 'reopened' is set only by a new SICK report (apply_report) and cleared only by dispatch, so a
    # ring cannot flip back and forth on later reports from the same old SICK building.
    if state in ("planned", "in_progress") and c["hh_done"]:
        state = "covered" if not c["open"] and c["hh_done"] >= 0.8 * (c["hh"] or 1) else "in_progress"
    if state != r["state"]:
        conn.execute("UPDATE rings SET state=?, updated_at=? WHERE id=?", (state, now(), ring_id))
    return state
