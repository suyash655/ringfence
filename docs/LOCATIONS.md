# Any place in the world

The Munhava demo is still the default. On top of it, the officer can set up a district **anywhere
OpenStreetMap has buildings mapped**, and the agents adapt to it: the language they write in, the
words they read, and the country profile they plan with.

## How it works

Console → click the district name in the top bar (**Munhava, Beira ▾**) → **Districts**.

1. **Search** a place: `GET /api/places?q=…` uses OpenStreetMap Nominatim, live, with address
   details. It searches on submit only, because Nominatim's usage policy forbids search-as-you-type.
   Each result shows the country and the language RingFence will use.
2. **Set up here**: `POST /api/districts`. RingFence then:
   - fetches the **real building footprints** in a 1.2 km × 1.2 km window around the point (Overpass, in 4 tiles, with a mirror fallback);
   - refuses the place if fewer than 30 buildings are mapped there, rather than plan on thin data. It keeps the 12,000 buildings nearest the centre in very dense cities;
   - picks the **language** and the **country profile** (`backend/ringfence/policy.py`);
   - creates **SYNTHETIC** teams with local names ("Équipe A", "Equipo A", "Timu A"…), each based at a real building; a synthetic clinic contact; and 260 kits of DEMO stock;
   - in demo mode, adds 3 **SYNTHETIC** demo cases placed on real buildings, so there is something to plan;
   - makes it the officer's active district. A place within 300 m of an existing district re-opens that district instead of creating a copy.
3. **Switch** between districts in the same dialog. Every console route, the team phone app, the
   simulated phone and new A2A partner keys follow the district they belong to.

Every creation, switch, SOP change and language change is written to `district_changes`
(append-only: the database refuses updates and deletes).

## What the agents change per place

| | How it adapts | Where |
|---|---|---|
| Messages to clinics, teams and the officer's phone | Written in the district's language: case replies, approval card, approval replies, dispatch lists, reminders, visit acknowledgements, STATUS, help | `i18n.py` |
| Intake agent | Gemini gets `DISTRICT_LANGUAGE` and reads any language (prompt `intake.v2`). The MOCK-LLM keyword rules read symptoms, ages and places in en, pt, fr, es and sw | `agents/intake.py`, `agents/llm.py` |
| Geocoder | Searches inside the district's own context ("Dakar, Senegal"), not "Beira, Mozambique" | `agents/intake.py` |
| Team replies | DONE / LOCKED / SICK… are also accepted as FEITO, FAIT, HECHO, KAMILI, FERMÉ, CERRADO, IMEFUNGWA, MALADE, ENFERMO, MGONJWA… | `visits.py` |
| Coordinator agent | Recognises case reports in the five languages; answers the officer in English (the console is English) | `agents/coordinator.py` |
| Team phone app | Opens in the team's language (FR, ES and SW added); the leader can switch to English | `frontend/field/field.js` |
| Console simulator | Example reports in the district's language, sent as that district's synthetic clinic and teams | `frontend/js/console.js` |
| Planner and checker | Use the district's SOP (ring radius, kits, watch days) | `districts.sop_json` |

Command words typed back (`APPROVE <code>`, `PLAN`, `STATUS`, `NEXT DAY`) stay the same in every
language, so an approval code can never be lost in translation.

## Country "policy": what RingFence knows and what it does not

RingFence cannot know every country's cholera rules, so the profile says exactly what it is.

- **Response SOP.** New districts get RingFence's defaults: a 150 m ring, within the 100–500 m used
  in published CATI studies (no formal WHO/GTFCC radius was found; verify). They are marked
  **verify: national SOP not loaded**. Nigeria's row notes that a Nigeria CATI study used 150 m,
  taken from the implementing organisations' SOP; it is not confirmed as NCDC guidance and is marked verify. The officer enters the
  national values in the same dialog: ring radius 50–500 m, kits per household, kits at the case
  home, watch days. A **source is required**, and the change is logged. From then on the profile
  says "officer-entered".
- **Data protection.** For about 40 countries the profile names the law: EU GDPR (27 states, and
  the EEA 3); UK GDPR and the DPA 2018; and the laws of Kenya, Nigeria, South Africa (POPIA),
  Brazil (LGPD), India (DPDP), Ghana, Uganda and Tanzania. Each one is marked "verify the current
  version; not legal advice". Every other country says "not in RingFence's table: check the
  national law". That includes Mozambique.
- **Reporting.** Every profile notes that cholera is named in Annex 2 of the WHO International
  Health Regulations (2005). National reporting rules come from the Ministry of Health.
- **Rules that never change by country:**
  - only the officer approves a dispatch, with the code;
  - phone numbers are stored only as salted hashes;
  - case homes are never shared outside the team (A2A rounds ring centres to about 100 m);
  - everything synthetic is labelled.

**Languages.** The country's official language among en, pt, fr, es and sw; anything else falls
back to English, and the profile says so. The officer can change the language. The French,
Spanish and Swahili text is RingFence's own and **not reviewed by native speakers**; the console
and the phone app say so.

## What is real and what is synthetic

- **Real:** the place, its coordinates, the building footprints (© OpenStreetMap contributors, ODbL).
- **Synthetic and labelled:** teams, people, stock and demo cases.
- **Estimates:** household counts, from footprint area.

## Verified

- `backend/tests/test_districts.py` (7 tests, offline, using SYNTHETIC square buildings in place of the network):
  - country profiles: language, fallback note, data-protection law or "not in table", the NCDC row, the verify flags;
  - place search adds the language;
  - **a full flow in Dakar, in French:**
    - creation, local team names, 3 synthetic cases;
    - rings, a plan, and the approval card ("APPROBATION REQUISE");
    - approval by SMS code;
    - dispatch in French;
    - a team reply with French keywords ("FAIT …, … fermé"), acknowledged in French;
    - a French clinic report read by the Intake agent and answered in French;
    - switching back to Munhava, which is untouched (Portuguese, no Dakar cases);
  - re-opening a nearby place, and refusing a place with too few buildings;
  - officer SOP entry (out-of-range values and a missing source are refused) and a language change, both logged;
  - an A2A partner created in Nairobi reports a Swahili case into Nairobi, not Munhava;
  - the keyword parser and the MOCK intake rules in all five languages.
- **Live, in the browser** (throwaway server and database, MOCK-LLM, real OpenStreetMap services):
  - searched "Medina, Dakar": Nominatim answered in 0.6 s, giving Commune de Médina, Senegal, in French;
  - **Set up here** fetched **2,693 real buildings**. It took **144 s**: the main Overpass server was returning intermittent 502s and the retries got through. The mirror was down (its database was missing);
  - the top bar showed the district with **FR**; the teams were Équipe A–D, with 3 synthetic cases;
  - drew 2 rings, then sent the console's French clinic example. The Intake agent replied "Cas C4 enregistré…";
  - the planner agent made a plan with the approval card fully in French ("APPROBATION REQUISE… Vérificateur : PASS… Règles…"), which was approved with the code over the simulated phone;
  - the 4 dispatch lists went out in French;
  - **Team A: done** built "FAIT … FERME … MALADE" from the French list, and the reply was acknowledged in French;
  - the team phone app (375 px) opened in French on its own, with an FR/EN switch and the "not reviewed by a native speaker" label. Its map loaded the Dakar footprints.
- Full suite: **103 passed** (see `docs/LAYERS.md`).

## Not verified / limits

- **No real Gemini run.** The adaptation was exercised through the MOCK-LLM rules; the Gemini path gets the language hint but has not been called (no key).
- **Translations are not reviewed by native speakers.** Swahili is the least certain.
- **The coordinator answers the officer in English**, and agent-written text stays in English: the planner's repair proposals and the follow-up summary.
- **Overpass can be slow or down.** Setting up a place can take minutes, or fail with a clear "try again" message. There is no background job or progress bar: the request just waits.
- **Command words stay in English** in every language: `APPROVE`, `PLAN`, `STATUS`, `NEXT DAY`.
- **Very large or sparsely mapped places:** only a 1.2 km window is fetched; there are no admin-boundary districts.
