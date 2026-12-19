"""External clients: retries, rate limits, validation, record/replay, allow-list.
Network is replaced with httpx2.MockTransport; nothing here touches the internet."""

import json

import httpx2
import pytest

from ringfence.clients import gemini, http, osm, twilio
from ringfence.clients.http import ExternalAPIError, HttpClient, ReplayMissing


def transport(responses):
    """Serve the given (status, body) list in order and count calls."""
    calls = []

    def handler(request):
        calls.append(request)
        status, body = responses[min(len(calls) - 1, len(responses) - 1)]
        if isinstance(body, str):
            return httpx2.Response(status, text=body)
        return httpx2.Response(status, json=body)

    return httpx2.MockTransport(handler), calls


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    monkeypatch.setattr(http.time, "sleep", lambda s: None)


def test_retries_on_503_then_succeeds():
    t, calls = transport([(503, {}), (503, {}), (200, [{"lat": "1", "lon": "2", "display_name": "X"}])])
    out = osm.search("x", client=HttpClient("nominatim", transport=t))
    assert out[0]["lat"] == 1.0 and len(calls) == 3


def test_gives_up_after_max_attempts():
    t, calls = transport([(502, {})])
    with pytest.raises(ExternalAPIError, match="502"):
        osm.search("x", client=HttpClient("nominatim", transport=t, max_attempts=3))
    assert len(calls) == 3


def test_4xx_is_not_retried():
    t, calls = transport([(400, {"error": "bad"})])
    with pytest.raises(ExternalAPIError, match="400"):
        osm.search("x", client=HttpClient("nominatim", transport=t))
    assert len(calls) == 1


def test_html_200_is_treated_as_transient():
    t, calls = transport([(200, "<html>runtime error</html>"), (200, [])])
    assert osm.search("x", client=HttpClient("nominatim", transport=t)) == []
    assert len(calls) == 2


def test_validation_rejects_malformed_response():
    t, _ = transport([(200, [{"lat": "1"}])])
    with pytest.raises(ExternalAPIError, match="invalid response"):
        osm.search("x", client=HttpClient("nominatim", transport=t))


def test_overpass_bbox_guard_and_parsing():
    with pytest.raises(ExternalAPIError, match="too large"):
        osm.buildings([-20, 34, -19, 35])
    body = {
        "elements": [
            {
                "type": "way",
                "id": 7,
                "geometry": [
                    {"lat": -19.8, "lon": 34.8},
                    {"lat": -19.8, "lon": 34.81},
                    {"lat": -19.79, "lon": 34.81},
                ],
            }
        ]
    }
    t, calls = transport([(200, body)])
    out = osm.buildings([-19.81, 34.85, -19.80, 34.86], client=HttpClient("overpass", transport=t), tiles=2)
    assert out == [{"id": "way/7", "coords": [[34.8, -19.8], [34.81, -19.8], [34.81, -19.79]]}]
    assert len(calls) == 4  # 2 x 2 tiles, duplicates merged


def test_record_then_replay_offline(tmp_path, monkeypatch):
    monkeypatch.setattr(http, "RECORDINGS", tmp_path)
    t, _ = transport([(200, [{"lat": "-19.8", "lon": "34.8", "display_name": "Munhava"}])])
    live = osm.search("Munhava", client=HttpClient("nominatim", mode="record", transport=t))
    replayed = osm.search("Munhava", client=HttpClient("nominatim", mode="replay"))
    assert live == replayed
    with pytest.raises(ReplayMissing):
        osm.search("somewhere else", client=HttpClient("nominatim", mode="replay"))


def test_rate_limit_spaces_calls(monkeypatch):
    clock = {"t": 100.0}
    slept = []
    monkeypatch.setattr(http.time, "monotonic", lambda: clock["t"])
    monkeypatch.setattr(http.time, "sleep", lambda s: slept.append(s))
    t, _ = transport([(200, [])])
    c = HttpClient("ratelimited-test", transport=t, min_interval_s=1.0)
    c.request("GET", "https://example.invalid/a")
    c.request("GET", "https://example.invalid/b")
    assert slept and slept[0] == pytest.approx(1.0)


def test_gemini_parses_json_and_usage(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    body = {
        "candidates": [{"content": {"parts": [{"text": json.dumps({"ok": True})}]}}],
        "usageMetadata": {"promptTokenCount": 12, "candidatesTokenCount": 3},
    }
    t, calls = transport([(200, body)])
    out, usage = gemini.generate_json(
        "sys", "user", {"type": "OBJECT"}, client=HttpClient("gemini", transport=t)
    )
    assert out == {"ok": True} and usage["tokens_in"] == 12
    assert calls[0].headers["x-goog-api-key"] == "test-key"
    assert "test-key" not in str(calls[0].url)  # key never in the URL (logs, proxies)


def test_gemini_rejects_non_json_output_and_missing_key(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "k")
    t, _ = transport([(200, {"candidates": [{"content": {"parts": [{"text": "sure! here you go"}]}}]})])
    with pytest.raises(ExternalAPIError, match="not valid JSON"):
        gemini.generate_json("s", "u", {}, client=HttpClient("gemini", transport=t))
    monkeypatch.delenv("GEMINI_API_KEY")
    with pytest.raises(ExternalAPIError, match="not set"):
        gemini.generate_json("s", "u", {})


def test_twilio_only_sends_to_allow_listed_number(monkeypatch):
    for k, v in {
        "TWILIO_ACCOUNT_SID": "AC1",
        "TWILIO_AUTH_TOKEN": "tok",
        "TWILIO_WHATSAPP_FROM": "whatsapp:+14155238886",
        "TWILIO_OFFICER_TO": "+15550001111",
    }.items():
        monkeypatch.setenv(k, v)
    t, calls = transport([(201, {"sid": "SM1"})])
    assert twilio.send_whatsapp("+15550001111", "hi", client=HttpClient("twilio", transport=t)) == "SM1"
    with pytest.raises(ExternalAPIError, match="allow-listed"):
        twilio.send_whatsapp("+15559999999", "hi", client=HttpClient("twilio", transport=t))
    assert len(calls) == 1


def test_whatsapp_label_is_live_only_after_a_real_send(monkeypatch):
    """Keys alone must not show LIVE: a refused send (e.g. Twilio 21654) shows FAILING instead."""
    from ringfence import channels

    for k, v in {
        "TWILIO_ACCOUNT_SID": "AC1",
        "TWILIO_AUTH_TOKEN": "tok",
        "TWILIO_WHATSAPP_FROM": "whatsapp:+14155238886",
        "TWILIO_OFFICER_TO": "+15550001111",
    }.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setattr(channels, "_last_whatsapp", {"ok": None, "error": None})
    assert channels.capabilities()["whatsapp"]["status"].startswith("CONFIGURED, NOT YET PROVEN")

    def refuse(to, body):
        raise ExternalAPIError("twilio", 'HTTP 400: {"code":21654,"message":"ContentSid Required"}')

    monkeypatch.setattr(twilio, "send_whatsapp", refuse)
    assert channels.send("Officer", "card", to_officer=True) == {"channel": "judge", "status": "simulated"}
    status = channels.capabilities()["whatsapp"]["status"]
    assert status.startswith("FAILING") and "21654" in status

    monkeypatch.setattr(twilio, "send_whatsapp", lambda to, body: "SM1")
    assert channels.send("Officer", "card", to_officer=True)["status"] == "sent"
    assert channels.capabilities()["whatsapp"]["status"] == "LIVE (own phone only)"


PHOTON_CHAMANCULO = {"features": [{"geometry": {"coordinates": [32.5521, -25.9498]}, "properties": {
    "name": "Chamanculo", "city": "Maputo", "country": "Mozambique", "countrycode": "MZ", "osm_value": "suburb",
    "extent": [32.54, -25.94, 32.56, -25.96]}}]}  # fmt: skip


def test_place_search_falls_back_to_photon_when_nominatim_refuses():
    # Render's shared address gets HTTP 629 from Nominatim on every call; the same search then goes to Photon
    nom, nom_calls = transport([(629, {})])
    pho, pho_calls = transport([(200, PHOTON_CHAMANCULO)])
    out = osm.search_places("Chamanculo", client=HttpClient("nominatim", transport=nom, max_attempts=1),
                            fallback=HttpClient("photon", transport=pho))  # fmt: skip
    assert len(nom_calls) == 1 and len(pho_calls) == 1
    assert out == [{"name": "Chamanculo, Maputo, Mozambique", "lat": -25.9498, "lon": 32.5521,
                    "bbox": [-25.96, -25.94, 32.54, 32.56], "country_code": "MZ", "country": "Mozambique",
                    "context": "Maputo, Mozambique", "kind": "suburb"}]  # fmt: skip
    # the case-location geocoder uses the same fallback
    pho2, _ = transport([(200, PHOTON_CHAMANCULO)])
    got = osm.search("Chamanculo", client=HttpClient("nominatim", transport=transport([(629, {})])[0], max_attempts=1),
                     fallback=HttpClient("photon", transport=pho2))  # fmt: skip
    assert got[0]["lat"] == -25.9498


def test_when_both_geocoders_fail_the_nominatim_error_is_reported():
    nom, _ = transport([(629, {})])
    pho, _ = transport([(503, {})])
    with pytest.raises(ExternalAPIError, match="nominatim: HTTP 629"):
        osm.search_places("x", client=HttpClient("nominatim", transport=nom, max_attempts=1),
                          fallback=HttpClient("photon", transport=pho, max_attempts=1))  # fmt: skip


def test_busy_overpass_is_tried_again_after_a_wait(monkeypatch):
    # 19 Dec: every server busy for a moment ("at capacity" 502 from the main one, an HTML page from the
    # mirror), then a slot frees up. Round 1 fails on both, round 2 gets the buildings.
    waits = []
    monkeypatch.setattr(osm.time, "sleep", waits.append)
    way = {"type": "way", "id": 9, "geometry": [{"lat": -25.95, "lon": 32.55}, {"lat": -25.95, "lon": 32.551},
                                                {"lat": -25.949, "lon": 32.551}]}  # fmt: skip
    t, calls = transport([(502, {}), (200, "<html>Error: runtime error</html>"), (200, {"elements": [way]})])
    out = osm.buildings(
        [-25.951, 32.549, -25.949, 32.552],
        client=HttpClient("overpass", transport=t, max_attempts=1),
        tiles=1,
    )
    assert [b["id"] for b in out] == ["way/9"] and len(calls) == 3
    assert 10 in waits  # the round wait, not just the per-request backoff
