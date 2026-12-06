"""Test fixtures. TEST BUILDINGS ARE SYNTHETIC SQUARES on a 25 m grid, not real footprints;
they exist only so tests run without network access."""

import json
import os

# Tests never use the developer's real keys from .env: no live Gemini calls, no real WhatsApp
# sends. Set before ringfence is imported; load_dotenv does not override variables already set.
for _k in (
    "GEMINI_API_KEY",
    "TWILIO_ACCOUNT_SID",
    "TWILIO_AUTH_TOKEN",
    "TWILIO_WHATSAPP_FROM",
    "TWILIO_OFFICER_TO",
    "AT_API_KEY",
    "TELEGRAM_BOT_TOKEN",
):
    os.environ[_k] = ""
os.environ["RINGFENCE_LLM"] = "auto"
os.environ["RINGFENCE_TELEGRAM_POLL"] = "0"

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from ringfence.db import connect, migrate  # noqa: E402
from ringfence.seed import BBOX, seed  # noqa: E402

CENTER = (-19.8088, 34.8554)


def synthetic_buildings(path):
    s, w, n, e = BBOX
    blds = []
    step_lat, step_lon = 25 / 110_540, 25 / (111_320 * 0.941)
    lat = s + step_lat
    i = 0
    while lat < n:
        lon = w + step_lon
        while lon < e:
            d1, d2 = 5 / 110_540, 6 / (111_320 * 0.941)  # ~10 m x 12 m => ~2 households at 60 m2 each
            blds.append(
                {
                    "id": f"test/{i}",
                    "coords": [[lon, lat], [lon + d2, lat], [lon + d2, lat + d1], [lon, lat + d1]],
                }
            )
            i += 1
            lon += step_lon
        lat += step_lat
    path.write_text(json.dumps({"attribution": "TEST FIXTURE (synthetic)", "buildings": blds}))
    return path


@pytest.fixture
def dbpath(tmp_path, monkeypatch):
    p = tmp_path / "rf.db"
    c = connect(p)
    migrate(c)
    seed(c, buildings_path=synthetic_buildings(tmp_path / "b.json"))
    c.close()
    monkeypatch.setenv("RINGFENCE_DB_PATH", str(p))
    return p


@pytest.fixture
def conn(dbpath):
    c = connect(dbpath)
    yield c
    c.close()


@pytest.fixture
def client(dbpath):
    from ringfence.app import app

    c = TestClient(app)
    r = c.post("/api/login", json={"password": "ringfence-demo"})
    assert r.status_code == 200
    return c


@pytest.fixture(autouse=True)
def _no_live_health_facility_lookup(monkeypatch):
    """District set-up loads OSM health facilities live; tests never touch the network. A test that
    passes its own fake client (or patches the function itself) still exercises the real parser."""
    from ringfence.clients import osm

    real = osm.health_facilities
    monkeypatch.setattr(
        osm,
        "health_facilities",
        lambda bbox, mode="live", client=None: real(bbox, client=client) if client else [],
    )
