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


def test_health_shows_the_running_commit(monkeypatch):
    monkeypatch.delenv("RINGFENCE_GIT_COMMIT", raising=False)
    monkeypatch.delenv("RENDER_GIT_COMMIT", raising=False)
    assert client.get("/health").json()["commit"] is None
    monkeypatch.setenv("RENDER_GIT_COMMIT", "76c7915a0b1c2d3e4f5a6b7c8d9e0f1a2b3c4d5e")
    assert client.get("/health").json()["commit"] == "76c7915"
    monkeypatch.setenv("RINGFENCE_GIT_COMMIT", "ABCDEF1234567")  # set at build time on other hosts: wins
    assert client.get("/health").json()["commit"] == "abcdef1"
    monkeypatch.setenv("RINGFENCE_GIT_COMMIT", "<script>")  # never echoed: only a hex SHA is shown
    assert client.get("/health").json()["commit"] == "76c7915"
