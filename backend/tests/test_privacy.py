"""Names and phone numbers are removed before any text reaches a language model; places are kept."""

import json
from pathlib import Path

import pytest

from ringfence.agents import intake, llm
from ringfence.agents.runtime import Run
from ringfence.privacy import redact

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize(
    ("text", "gone", "kept"),
    [
        ("My name is Joana da Silva and my son has diarrhoea", ["Joana", "Silva"], ["my son has diarrhoea"]),
        (
            "I am Nurse Joana Nhantumbo from Munhava clinic",
            ["Joana", "Nhantumbo"],
            ["Munhava clinic", "Nurse"],
        ),
        (
            "this is Esperança, girl 6 vomiting near the market in Munhava",
            ["Esperança"],
            ["near the market in Munhava"],
        ),
        ("name: Tomas. man 40 watery diarrhoea", ["Tomas"], ["man 40 watery diarrhoea"]),
        ("chamo-me Ana. Criança com diarreia perto do mercado", ["Ana"], ["perto do mercado"]),
        ("Meu nome é Rosa Mucavele, casa 14 na Rua 5", ["Rosa", "Mucavele"], ["casa 14 na Rua 5"]),
        ("Je m'appelle Pierre, enfant malade près de l'école", ["Pierre"], ["près de l'école"]),
        ("Me llamo Juan, niño con diarrea cerca de la escuela", ["Juan"], ["cerca de la escuela"]),
        ("Jina langu ni Amina, mtoto anaharisha karibu na soko", ["Amina"], ["karibu na soko"]),
        ("Dona Maria house near the church", ["Maria"], ["Dona", "house near the church"]),
        ("Mrs Achieng and Dr. Banda saw him at the clinic", ["Achieng", "Banda"], ["at the clinic"]),
        ("Mama Amina na mtoto miaka 3, karibu na soko la Munhava", ["Amina"], ["soko la Munhava"]),
    ],
)
def test_names_removed_places_kept(text, gone, kept):
    out, n = redact(text)
    assert n >= 1
    assert "[NAME]" in out
    for g in gone:
        assert g not in out, out
    for k in kept:
        assert k in out, out


@pytest.mark.parametrize("phone", ["+258 84 123 4567", "841234567", "84-123-4567", "+254712345678"])
def test_phones_removed(phone):
    out, n = redact(f"call me on {phone} about the sick boy")
    assert out == "call me on [PHONE] about the sick boy" and n == 1


@pytest.mark.parametrize(
    "text",
    [
        "near the market in Munhava",
        "This is Chipangara market area, man 40 vomiting",
        "This is Munhava health post. Girl 6 watery diarrhoea",
        "I am worried, 3 children sick in Block C",
        "house 27 lane 5 behind the mosque, at -19.8088123, 34.8554 on 2026-12-04",
        "120 households, 14 kits, ring R3",
    ],
)
def test_places_numbers_dates_untouched(text):
    assert redact(text) == (text, 0)


def _cases():
    out = []
    for f in ("intake_cases.jsonl", "intake_heldout.jsonl"):
        for line in (ROOT / "evals" / f).read_text(encoding="utf-8").splitlines():
            if line.strip():
                out.append(json.loads(line))
    return out


def test_eval_cases_parse_the_same_after_redaction(monkeypatch):
    """Every intake eval case (mock mode) gives the same extraction whether the rule-based reader
    sees the original or the redacted message: redaction does not cost location or case detection."""
    monkeypatch.setenv("RINGFENCE_LLM", "mock")
    cases = _cases()
    assert len(cases) >= 40
    changed = []
    for c in cases:
        a = llm.MOCKS["intake"]({"message": c["text"]})
        red, _ = redact(c["text"])
        b = llm.MOCKS["intake"]({"message": red})
        if a != b:
            changed.append((c["id"], a, b))
    assert not changed, changed


def test_model_receives_redacted_prompt(monkeypatch):
    """The live path: what reaches gemini.generate_json has no name or phone; the count is returned."""
    seen = {}

    def fake(system, user, schema, mode):
        seen["user"] = user
        return {"is_case_report": False}, {"tokens_in": 1, "tokens_out": 1}

    monkeypatch.setenv("RINGFENCE_LLM", "live")
    monkeypatch.setattr(llm.gemini, "configured", lambda: True)
    monkeypatch.setattr(llm.gemini, "generate_json", fake)
    out = intake.extract(
        None, "My name is Joana Nhantumbo, phone +258 84 123 4567. Boy 4 diarrhoea near the market in Munhava"
    )
    assert "Joana" not in seen["user"] and "Nhantumbo" not in seen["user"] and "123 4567" not in seen["user"]
    assert "near the market in Munhava" in seen["user"]
    assert out["usage"]["redactions"] == 2


def test_redactions_recorded_as_agent_step(conn, monkeypatch):
    monkeypatch.setenv("RINGFENCE_LLM", "mock")
    run = Run(conn, "munhava", "intake", "test", {}, tools=set())
    intake.extract(run, "Dona Maria here, call 841234567. Boy 4 watery diarrhoea near the market in Munhava")
    steps = conn.execute(
        "SELECT summary, data_json FROM agent_steps WHERE run_id=? ORDER BY idx", (run.id,)
    ).fetchall()
    priv = [s for s in steps if s[0].startswith("privacy:")]
    assert len(priv) == 1 and json.loads(priv[0][1]) == {"redactions": 2}


def test_patient_cue_and_place_titles():
    from ringfence.privacy import redact

    out, n = redact("Patient Joao Mussa has diarrhoea near Escola Dona Ana")
    assert "Joao" not in out and "Mussa" not in out and "Escola Dona Ana" in out and n == 1
    assert redact("the patient has watery diarrhoea") == ("the patient has watery diarrhoea", 0)
    out, n = redact("Dona Maria called, child named Tomas is vomiting")
    assert "Maria" not in out and "Tomas" not in out and n == 2


def test_usable_cpus_reads_container_quota(monkeypatch, tmp_path):
    from ringfence import config

    real = config.Path

    def fake(p):
        if str(p) == "/sys/fs/cgroup/cpu.max":
            f = tmp_path / "cpu.max"
            f.write_text("10000 100000\n")
            return f
        return real(p)

    monkeypatch.setattr(config, "Path", fake)
    monkeypatch.delenv("RINGFENCE_SOLVER_WORKERS", raising=False)
    assert abs(config.usable_cpus() - 0.1) < 1e-9
    assert config.solver_workers() == 1


def test_names_inside_place_names_are_kept():
    from ringfence.privacy import redact

    assert redact("Mama Lucy Kibaki Hospital")[1] == 0
    assert redact("near Dona Ana school")[1] == 0


@pytest.mark.parametrize(
    "text",
    [
        "case reported on 20261208 in Munhava",
        "OSM 123456789 is the house",
        "building #4455667 near the market",
        "node: 98765432101 by the well",
        "ref 1234567890123456789 for the batch",
    ],
)
def test_ids_and_compact_dates_are_not_phones(text):
    assert redact(text) == (text, 0)


@pytest.mark.parametrize(
    "text",
    ["my number 841234567", "case 3, call 841234567", "ring +258 84 123 4567 now", "id is 84-123-4567"],
)
def test_phones_still_removed_next_to_the_new_exceptions(text):
    out, n = redact(text)
    assert "[PHONE]" in out and n == 1
