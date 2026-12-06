from fastapi.testclient import TestClient

from ringfence.app import app

client = TestClient(app)


def test_health_ok_and_labelled():
    r = client.get("/health")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "ok"
    assert body["mode"] in ("demo", "live")
    assert "SYNTHETIC" in body["data"]
    assert set(body["integrations"]) == {"gemini", "twilio_whatsapp", "telegram", "africas_talking_ussd"}
    assert body["integrations"]["africas_talking_ussd"] == "not built (design only)"


def test_health_never_leaks_secret_values(monkeypatch):
    import ringfence.app as appmod
    from ringfence.config import load_settings

    monkeypatch.setenv("GEMINI_API_KEY", "sk-test-should-not-appear")
    monkeypatch.setattr(appmod, "settings", load_settings())
    text = client.get("/health").text
    assert "sk-test-should-not-appear" not in text
    assert client.get("/health").json()["integrations"]["gemini"] == "configured"


def test_bad_mode_rejected(monkeypatch):
    import pytest

    from ringfence.config import load_settings

    monkeypatch.setenv("RINGFENCE_MODE", "production")
    with pytest.raises(ValueError):
        load_settings()


def test_frontend_served():
    r = client.get("/")
    assert r.status_code == 200
    assert "RingFence" in r.text
