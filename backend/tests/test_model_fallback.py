"""When the live model is rate-limited or down, a clinic's report is still read (by the labelled
rule-based fallback) and flagged, never lost."""

from ringfence.agents import intake, llm
from ringfence.clients import gemini
from ringfence.clients.http import ExternalAPIError


def test_report_is_not_lost_when_the_model_is_rate_limited(conn, monkeypatch):
    monkeypatch.setattr(llm, "mode", lambda: "live")

    def limited(*_a, **_k):
        raise ExternalAPIError("gemini", "HTTP 429", retryable=True)

    monkeypatch.setattr(gemini, "generate_json", limited)
    out = intake.run_intake(
        conn, "munhava", "Child 3 years with watery diarrhoea and vomiting, lives in Munhava"
    )
    assert out["action"] == "case_created"
    assert out["extracted"]["read_by"].startswith("rule-based fallback")
    flagged = conn.execute("SELECT count(*) FROM guardrail_events WHERE rule='model_fallback'").fetchone()[0]
    assert flagged == 1
