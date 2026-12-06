"""Districts anywhere: place search -> real-footprint district (here: SYNTHETIC test squares, no
network) -> language, country profile, local team names, and the whole plan flow in that language."""

import math

import pytest

from ringfence import approvals, districts, i18n, policy, visits
from ringfence.agents import intake
from ringfence.clients import osm

DAKAR = {"name": "Médina, Dakar, Senegal", "lat": 14.6807, "lon": -17.4545, "country_code": "SN",
         "country": "Senegal", "context": "Dakar, Senegal"}  # fmt: skip
NAIROBI = {"name": "Kibera, Nairobi, Kenya", "lat": -1.3133, "lon": 36.7876, "country_code": "KE",
           "country": "Kenya", "context": "Nairobi, Kenya"}  # fmt: skip


def squares(lat, lon, half_m=560, step_m=25):
    """SYNTHETIC test buildings: 10 m x 12 m squares on a grid around the point."""
    kx, ky = 111_320 * math.cos(math.radians(lat)), 110_540
    out, i, y = [], 0, -half_m
    while y < half_m:
        x = -half_m
        while x < half_m:
            la, lo = lat + y / ky, lon + x / kx
            out.append({"id": f"test/{i}", "coords": [[lo, la], [lo + 12 / kx, la], [lo + 12 / kx, la + 10 / ky], [lo, la + 10 / ky]]})  # fmt: skip
            i += 1
            x += step_m
        y += step_m
    return out


@pytest.fixture
def offline(monkeypatch):
    """No network: buildings come from the synthetic grid, geocoding finds nothing."""
    monkeypatch.setattr(districts, "fetch_buildings", lambda lat, lon: squares(lat, lon))
    monkeypatch.setattr(
        intake, "geocode", lambda *a, **k: {"found": False, "precise": False, "reason": "offline test"}
    )


def test_country_profiles_are_honest():
    sn, ke, mz, jp, ng = (policy.profile(c) for c in ("SN", "KE", "MZ", "JP", "NG"))
    # English by default everywhere; the country's own language is offered as a switch
    assert all(p["language"] == "en" for p in (sn, ke, mz, jp, ng))
    assert sn["local_language"] == "fr" and mz["local_language"] == "pt" and "sw" in ke["language_options"]
    assert "pt" in mz["language_options"] and "Portuguese" in mz["language_note"]
    assert jp["local_language"] == "en" and "Messages are in English" in jp["language_note"]
    assert "Kenya Data Protection Act" in ke["data_protection"]["law"]
    assert policy.profile("FR")["data_protection"]["law"].startswith("EU General Data Protection")
    assert (
        mz["data_protection"]["law"] is None and "not in RingFence's table" in mz["data_protection"]["status"]
    )
    assert sn["sop_status"] == "default" and "verify" in sn["sop_note"].lower()
    assert ng["sop_status"] == "partly_national" and "NCDC" in ng["sop"]["radius_source"]
    for p in (sn, ke, mz, jp, ng):
        assert p["verified_by_officer"] is False and "Annex 2" in p["reporting"]


def test_place_search_adds_language(client, monkeypatch):
    monkeypatch.setattr(osm, "search_places", lambda q, mode: [{**DAKAR, "bbox": [], "kind": "suburb"}])
    r = client.get("/api/places?q=Medina Dakar").json()
    item = r["items"][0]
    assert (
        item["language"] == "en"
        and item["local_language"] == "fr"
        and item["local_language_name"] == "French"
    )
    assert client.get("/api/places?q=x").status_code == 422


def test_new_district_in_dakar_runs_the_whole_flow_in_french(client, conn, offline):
    r = client.post("/api/districts", json=DAKAR)
    assert r.status_code == 201, r.text
    d = r.json()
    assert (
        d["language"] == "en" and d["country"] == "SN" and d["buildings"] > 1000 and len(d["demo_cases"]) == 3
    )
    # English until the officer switches to French; the demo teams' names follow the switch
    assert client.patch("/api/district/language", json={"language": "fr"}).json()["language"] == "fr"
    # the officer now works in Dakar: every route follows
    assert client.get("/api/district").json()["id"] == d["id"]
    teams = client.get("/api/teams").json()["items"]
    assert sorted(t["name"] for t in teams) == ["Équipe A", "Équipe B", "Équipe C", "Équipe D"]
    assert all(t["language"] == "fr" and t["synthetic"] == 1 for t in teams)
    cases = client.get("/api/cases").json()["items"]
    assert len(cases) == 3 and all(c["description"].startswith("SYNTHETIC") for c in cases)
    pol = client.get("/api/district/policy").json()
    assert pol["policy"]["sop_status"] == "default" and pol["changes"][-1]["kind"] == "created"
    # plan -> approval card in French -> approve over the simulated phone -> dispatch in French
    for c in cases[:2]:
        assert client.post(f"/api/cases/{c['id']}/ring").status_code == 201
    plan = client.post("/api/plans", json={"time_limit_s": 3, "floor_pct_by_day2": 0}).json()
    assert plan["status"] == "draft", plan
    assert client.post(f"/api/plans/{plan['id']}/request-approval").status_code == 200
    card = conn.execute(
        "SELECT body FROM messages WHERE plan_id=? AND direction='out'", (plan["id"],)
    ).fetchone()[0]
    assert (
        card.startswith("APPROBATION REQUISE")
        and "APPROVE " in card
        and "Vérificateur : PASS" in card
        and "Règles :" in card
    )
    code = approvals.approval_code(plan["digest"])
    assert (
        client.post("/api/inbound/judge", json={"sender_id": "p_officer", "text": f"APPROVE {code}"}).json()[
            "status"
        ]
        == "approved"
    )
    sent = client.post(f"/api/plans/{plan['id']}/dispatch").json()["messages"]
    assert sent
    body = conn.execute(
        "SELECT body FROM messages WHERE plan_id=? AND party LIKE 'Équipe%'", (plan["id"],)
    ).fetchone()[0]
    assert "Bâtiments (les plus proches d'abord)" in body and "FAIT" in body
    # a team answers with French keywords; the acknowledgement is French
    a = next(a for a in plan["plan"]["assignments"] if a["day"] == 0)
    leader = conn.execute("SELECT leader_id FROM teams WHERE id=?", (a["team_id"],)).fetchone()[0]
    res = client.post(
        "/api/inbound/judge",
        json={"sender_id": leader, "text": f"FAIT {a['targets'][0]}, {a['targets'][1]} fermé"},
    ).json()
    assert len(res["applied"]) == 2, res
    ack = conn.execute(
        "SELECT body FROM messages WHERE direction='out' ORDER BY rowid DESC LIMIT 1"
    ).fetchone()[0]
    assert ack.startswith("2 bâtiments mis à jour")
    # a clinic report in French: the intake agent reads it and answers in French
    clinic = f"{d['id']}:clinic"
    r = client.post(
        "/api/inbound/judge",
        json={
            "sender_id": clinic,
            "text": "Enfant de 2 ans avec diarrhée aqueuse et vomissements, près du marché",
        },
    )
    assert r.json()["kind"] == "case_report"
    reply = conn.execute(
        "SELECT body FROM messages WHERE direction='out' ORDER BY rowid DESC LIMIT 1"
    ).fetchone()[0]
    assert reply.startswith("Cas C4 enregistré") and "domicile exact" in reply
    # Munhava is untouched and the officer can switch back
    assert client.post("/api/districts/munhava/activate").json()["language"] == "en"
    assert client.get("/api/district").json()["id"] == "munhava"
    assert client.get("/api/cases").json()["total"] == 0


def test_same_place_reopens_and_thin_mapping_is_refused(client, conn, offline, monkeypatch):
    first = client.post("/api/districts", json=NAIROBI).json()
    again = client.post("/api/districts", json={**NAIROBI, "lat": NAIROBI["lat"] + 0.001})
    assert again.json()["reused"] is True and again.json()["id"] == first["id"]
    assert conn.execute("SELECT count(*) FROM districts").fetchone()[0] == 2
    monkeypatch.setattr(districts, "fetch_buildings", lambda lat, lon: squares(lat, lon)[:10])
    r = client.post("/api/districts", json={**DAKAR, "lat": 14.75})
    assert r.status_code == 422 and "too few" in r.json()["error"]["message"]
    assert conn.execute("SELECT count(*) FROM districts").fetchone()[0] == 2


def test_officer_enters_national_sop_and_language(client, conn, offline):
    client.post("/api/districts", json=NAIROBI)
    assert (
        client.patch(
            "/api/district/sop", json={"ring_radius_m": 1000, "source": "Kenya MoH SOP 2024"}
        ).status_code
        == 422
    )
    assert client.patch("/api/district/sop", json={"ring_radius_m": 200, "source": ""}).status_code == 422
    r = client.patch(
        "/api/district/sop", json={"ring_radius_m": 200, "source": "Kenya MoH cholera SOP (example entry)"}
    )
    assert r.status_code == 200 and r.json()["sop"]["ring_radius_m"] == 200
    assert r.json()["policy"]["sop_status"] == "officer_entered"
    assert client.get("/api/district").json()["sop"]["ring_radius_m"] == 200
    r = client.patch("/api/district/language", json={"language": "sw"})
    assert r.json()["language_name"] == "Swahili"
    assert {t["language"] for t in client.get("/api/teams").json()["items"]} == {"sw"}
    kinds = [c["kind"] for c in client.get("/api/district/policy").json()["changes"]]
    assert kinds[:2] == ["language_changed", "sop_changed"]
    assert client.patch("/api/district/language", json={"language": "de"}).status_code == 422


def test_partner_created_in_a_district_reports_into_it(client, conn, offline):
    import asyncio

    import httpx

    from ringfence import partner_agent
    from ringfence.app import app

    d = client.post("/api/districts", json=NAIROBI).json()
    key = client.post("/api/partners", json={"name": "Nairobi WASH partner (TEST)"}).json()["key"]
    script = [
        {"skill": "report_case", "text": "Mtoto wa miaka 3 anaharisha maji na kutapika, karibu na soko"}
    ]
    log = asyncio.run(
        partner_agent.run("http://testserver", key, script, transport=httpx.ASGITransport(app=app))
    )
    assert log[1]["state"] == "completed" and log[1]["data"][0]["case"]["status"] == "needs_pin"
    assert (
        conn.execute(
            "SELECT count(*) FROM cases WHERE district_id=? AND description LIKE 'Mtoto%'", (d["id"],)
        ).fetchone()[0]
        == 1
    )
    assert conn.execute("SELECT count(*) FROM cases WHERE district_id='munhava'").fetchone()[0] == 0


def test_keywords_and_mock_intake_read_five_languages():
    assert visits.parse("FAIT 14 15, 16 FERMÉ")["actions"]["done"] == [14, 15]
    assert visits.parse("hecho 3, 4 cerrado")["actions"]["locked"] == [4]
    assert visits.parse("KAMILI 7, 8 mgonjwa")["actions"]["sick"] == [8]
    from ringfence.agents.llm import _mock_intake

    for text in ("Criança de 2 anos com diarreia aguda", "Niño de 4 años con diarrea y vómitos",
                 "Enfant de 3 ans, diarrhée aqueuse", "Mtoto wa miaka 2 anaharisha maji"):  # fmt: skip
        out = _mock_intake({"message": text})
        assert out["is_case_report"] and out["age_band"] == "under5", text
    for lang in i18n.SUPPORTED:
        assert "C9" in i18n.t(lang, "case_needs_pin", label="C9")
    assert i18n.t("de", "help") == i18n.t("en", "help")  # unsupported -> English
