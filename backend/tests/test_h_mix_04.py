"""Held-out intake case h-mix-04: the one live Gemini miss (docs/RESULTS.md).

Message: "my phone is +258 84 123 4567, call me, a child 1 year has watery diarrhoea at home".
The live model (gemini-2.5-flash, 2026-12-06) answered location_text "home" with specificity
"building", although the message gives no place. This test feeds THAT RECORDED OUTPUT (read from
docs/results/intake_heldout_live.json, not rebuilt by hand) through the real intake path and checks
the case still ends as needs_pin with no coordinates, and that the phone number never reached the model.
"""

import json
from pathlib import Path

import pytest

from ringfence import agents
from ringfence.agents import llm
from ringfence.db import one

ROOT = Path(__file__).resolve().parents[2]


def _case_and_recorded_output():
    text = next(
        json.loads(line)["text"]
        for line in (ROOT / "evals" / "intake_heldout.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip() and json.loads(line)["id"] == "h-mix-04"
    )
    live = json.loads((ROOT / "docs" / "results" / "intake_heldout_live.json").read_text(encoding="utf-8"))
    rec = next(r for r in live["results"] if r["id"] == "h-mix-04")
    return text, rec["output"]


@pytest.fixture(autouse=True)
def demo_mode(monkeypatch):
    monkeypatch.setenv("RINGFENCE_MODE", "demo")  # geocoder replays recordings: never the network


def test_recorded_miss_is_what_we_think():
    _, out = _case_and_recorded_output()
    assert out["location_text"] == "home" and out["location_specificity"] == "building"


def test_h_mix_04_live_miss_still_needs_pin(conn, monkeypatch):
    text, recorded = _case_and_recorded_output()
    sent = {}

    def fake_gemini(system, user, schema, mode):
        sent["user"] = user
        return dict(recorded), {"tokens_in": 1, "tokens_out": 1, "model": "recorded gemini-2.5-flash output"}

    # run the real live path (llm.complete_json -> redaction -> gemini client), with the client
    # replaced by the recorded answer
    monkeypatch.setenv("RINGFENCE_LLM", "live")
    monkeypatch.setattr(llm.gemini, "configured", lambda: True)
    monkeypatch.setattr(llm.gemini, "generate_json", fake_gemini)

    res = agents.run_intake(conn, "munhava", text)
    assert res["status"] == "succeeded" and res["action"] == "case_created"
    assert res["extracted"]["location_specificity"] == "building"  # the model's mistake went in ...
    case = one(conn, "SELECT status, lat, lon FROM cases WHERE id=?", (res["case_id"],))
    assert case["status"] == "needs_pin"  # ... and still no coordinates came out
    assert case["lat"] is None and case["lon"] is None
    assert res["geocode"] is not None and res["geocode"]["found"] is False
    # the phone number in this message was redacted before the model saw it
    assert "123 4567" not in sent["user"] and "[PHONE]" in sent["user"]


def test_h_mix_04_needs_pin_even_if_geocoder_finds_home(conn, monkeypatch):
    """Worst case: a geocoder returns a precise hit for the word "home". The generic-place guard in
    intake still refuses to turn it into coordinates."""
    from ringfence.agents import intake

    text, recorded = _case_and_recorded_output()
    monkeypatch.setenv("RINGFENCE_LLM", "live")
    monkeypatch.setattr(llm.gemini, "configured", lambda: True)
    monkeypatch.setattr(
        llm.gemini,
        "generate_json",
        lambda *a, **k: (dict(recorded), {"tokens_in": 1, "tokens_out": 1, "model": "recorded"}),
    )
    monkeypatch.setattr(
        intake,
        "geocode",
        lambda *a, **k: {"found": True, "precise": True, "lat": -19.8089, "lon": 34.8554, "box_m": 20},
    )
    res = agents.run_intake(conn, "munhava", text)
    case = one(conn, "SELECT status, lat FROM cases WHERE id=?", (res["case_id"],))
    assert case["status"] == "needs_pin" and case["lat"] is None
