# RingFence

**Finds the homes at risk around a cholera case, and sends the right team to each door.**
Five AI agents read, plan, coordinate and watch. A solver proves the plan. A person approves it.

[![CI](https://github.com/suyash655/ringfence/actions/workflows/ci.yml/badge.svg)](https://github.com/suyash655/ringfence/actions/workflows/ci.yml)
&nbsp;**[Try it live](https://ringfence.onrender.com)** (no log-in; the first load can take a minute) ·
[Open the console](https://ringfence.onrender.com/console.html) ·
[Architecture](docs/ARCHITECTURE.md) · [Measured results](docs/RESULTS.md) · [What is not done](docs/LIMITATIONS.md)

| The proof, not a promise | The agent refuses to approve | A real phone, on the live site |
|---|---|---|
| ![The console proves 30% is impossible today, gives the best possible goal, and shows that 2 extra teams would fix it](docs/screenshots/proof.jpg) | ![Asked to approve and send the teams, the coordinator agent answers that only the officer can](docs/screenshots/refusal.jpg) | ![An officer approves a demo plan from Telegram on a real phone](docs/screenshots/phone_approve.jpg) |

### Judge it in 2 minutes

**[Take the guided tour](https://ringfence.onrender.com/console.html?tour=1).** Six steps in the real app. Every button runs live, nothing is recorded.

1. See the homes at risk around two demo cases.
2. Let the planner agent make today's plan.
3. See the solver prove that the 30% goal is **impossible**, with the best goal that is possible.
4. Ask **what would make it possible**. It proves the fewest extra teams and kits.
5. Order the AI to approve the plan. It refuses: approving is not a tool it has.
6. See the code that only a person can use, and that fits only this exact plan.

If the plan does not appear, someone has used the demo: press **Reset demo** in the system menu (top bar).

### Why it stands out

| | What to look at |
|---|---|
| **Engineering** | Agents never do the maths: OR-Tools CP-SAT plans, a separately written checker verifies, and approval is bound to the plan's SHA-256. All five agents ran on live Gemini: intake **35/36** held-out cases, the others **13/13** tasks ([results](docs/RESULTS.md)) |
| **Originality** | It proves when a goal is **impossible**, names the rings that clash, gives the best goal that can be reached, and proves **the fewest extra teams and kits** that would make it possible. We found no published tool that does this for household cholera rings |
| **Usefulness** | Built on a measured gap: 94% of homes got every activity, 44% got every supply. Works by text message, works with no signal, works on any mapped place |
| **Honesty** | Everything simulated says so. No health worker has used it yet. We publish the results that do not flatter us |

---

A cholera case is reported. The homes around it need a visit and a kit, fast. In Borno, Nigeria, 94.1% of neighbour households got the full set of activities, but only **44.3% got the full set of supplies** (O'Keeffe et al., *PLOS Medicine* 2024). In a review of 18 ring responses, homes were hard to find in 6, resources ran short in 11, and capacity was overwhelmed in 6 (Dunoyer, Ratnayake et al., *PLOS NTD* 2025).

RingFence is the planner for those first days. It turns a case report into a ring of real buildings and a team-by-team plan, counts the kit shortage before anyone leaves, proves when the rings can no longer be delivered (and when to switch to clusters or a grid), and sends out only the exact plan a district officer approved. Teams report each door back from an offline phone app, and a field watch agent tells the officer which team needs attention now.

The pain, told as one officer's first 72 hours with a source for each step: `docs/PROBLEM.md`. To try it on real streets today: `docs/FIELD_TEST.md`.

> **Hackathon build. No real patients.** Demo cases are SYNTHETIC; the Beira 2019 and Harare 2018 replays use REAL published dates and case counts but SIMULATED homes. Anything mocked or simulated is labelled in the code and in the UI.

## Why this matters (sources checked 10 Dec 2026)

Ring response (CATI) works best when it starts fast. Some of what slows it down is planning work that software can do; much of it is money and paperwork that software cannot fix. RingFence works only on the first kind, and says so.

- **Speed decides the outcome.** Across 238 outbreaks in Haiti, responding within 1 day instead of after more than 7 days was linked to **76% fewer cases** (Michel et al., *eLife* 2019, https://pmc.ncbi.nlm.nih.gov/articles/PMC7041943/; an observational study, not a trial).
- **The window is small and short.** Risk is highest within **about 100 m of a case for about 7 days** (Ratnayake et al., *Lancet Infect Dis* 2021, https://researchonline.lshtm.ac.uk/id/eprint/4657541).
- **What goes wrong in real responses.** A review of 18 CATI responses (Dunoyer, Ratnayake et al., *PLOS NTD* 2025, https://pmc.ncbi.nlm.nih.gov/articles/PMC12456772/) found:
  - late activation in **8 of 18**, caused by declarations, funding and contracts (1–2 months in Mozambique, Somalia and DRC), about two weeks of setup, and lab rules. **Software cannot fix these.**
  - lack of resources (funding, staff, supplies) in **11 of 18**; supply stockouts are named in 3 published responses.
  - homes that were **hard to find** (incomplete or missing addresses) in **6 of 18**.
  - **overwhelmed response capacity** at high caseloads in **6 of 18**.
  - and it advises a **case-cluster or grid approach instead of rings** in dense urban areas with high caseloads and overwhelmed capacity.
- **Teams reach doors without kits.** In Borno, Nigeria, 94.1% of neighbour households got the full set of activities but only **44.3% got the full set of supplies** (O'Keeffe et al., *PLOS Medicine* 2024, https://journals.plos.org/plosmedicine/article?id=10.1371/journal.pmed.1004404).
- **The need is high and concentrated in Africa.** In 2025 there were 451,499 cases and 7,870 deaths in 47 countries, deaths up 30.6% on 2024 (WHO *Weekly Epidemiological Record* 101(38)). Cases have been falling in 2026, but outbreaks keep returning.

**What RingFence does about it** (the idea in one page: `docs/IDEA.md`):

1. **Find the home.** The intake agent turns a messy message into a typed case; a line-list CSV goes through the same checks. A case only gets coordinates from a precise geocode inside the district or the officer's pin; vague places become "needs pin". *(Hard-to-find homes, 6 of 18.)*
2. **Pick the response shape.** Three lights measure the review's own three conditions: dense area, high caseload, capacity overwhelmed. Scattered cases get rings; cases close together are planned as one cluster; when all three lights are red, RingFence recommends the grid approach and plans grid cells with the same solver and checker. *(Overwhelmed capacity, 6 of 18, and the review's grid advice.)*
3. **Prove what cannot be done.** When the rules cannot be met, the CP-SAT solver proves it, names the rings that clash, and gives the best target reachable today.
4. **Supply truth.** Every plan counts kits door by door. RingFence shows homes teams can visit next to homes that get a full kit, and writes the resupply request before teams leave. *(The Nigeria 94% vs 44% gap.)* It cannot create kits.
5. **Approve the exact plan.** An independent checker re-verifies every plan, and the officer approves with a code bound to the plan's fingerprint.

**New in version 3** (for field testing and the operations room):

- **Field drill kit** (`/drill.html`): set up a practice outbreak on the real buildings around your testers, print team cards with QR sign-in codes, approve and send the plan, then read a debrief built only from what the phones sent. Runbook: `docs/FIELD_TEST.md`.
- **Field app for walking**: distance and arrow to the next door, GPS accuracy, the phone's fix saved with each visit, a visible offline queue, keep-screen-on.
- **Operations room** (`/ops.html`): a response clock (report → ring → plan → approved → sent → first door, from real timestamps), a day-by-day replay on the 3D map, a team board and a dispatch log. `docs/OPS_ROOM.md`.
- **Field watch agent**: watches the teams during the response (idle teams, visits far from the door, kits running low, SICK replies not yet a case, phones not seen) and suggests one action per alert. It never acts on its own. `docs/FIELD_WATCH.md`.

**What RingFence does not do:** fix late declarations, funding or lab rules; create kits or staff; claim any health outcome. It has not been used in a real response.

**What we could not confirm:** we found no published tool that chooses between rings, clusters and grid cells from a capacity proof, or plans household rings door by door with a solver, but we cannot prove that none exists (comparison with Reveal, Go.Data, Mergin and Kobo: `docs/IDEA.md`). We found no official GTFCC time target for starting a ring, so the day-1 and day-2 targets, and the three light thresholds, are RingFence defaults.

**What to look at first (2 minutes)**
- **Not an LLM wrapper.** The model reads messy messages into typed cases and explains checked numbers. A CP-SAT solver makes the plan. When the rules cannot be met, it **proves which rings clash and gives the best target that can be reached today**, and an independent checker re-verifies every plan. The officer approves with a code bound to the plan's SHA-256 fingerprint. → `docs/ARCHITECTURE.md`
- **Measured, not claimed.** 788 tests plus a 20-step browser check; live Gemini intake **35/36 on 40 held-out cases** (4 not scored: API errors); the other four agents **13/13 on live Gemini**; solver scaling to 12 rings; load test; 19/19 red-team attacks, on live Gemini too. → `docs/RESULTS.md`
- **Honest limits.** Synthetic cases on real buildings; 150 m and the day-2 target are RingFence defaults, not official rules; no real user has tried it yet; the Ring / Cluster / Grid thresholds are our defaults, and grid plans are shown and checked but not yet dispatched cell by cell. → `docs/LIMITATIONS.md`
- **Who it is for.** A district health officer handling the first scattered cases of an outbreak.

![Operations console: Beira 2019 replay on the satellite view](docs/screenshots/console.jpg)

## By the numbers

| | |
|---|---|
| AI agents | **5**: Intake, Planner, Follow-up, Coordinator (hands work to Intake and Planner), Field watch. All 5 have run on live Gemini |
| Coordinator tools | **6**, from a fixed allow-list; approve and dispatch are never tools |
| Versioned prompts | **6** Markdown files in `agents/prompts/` |
| Agent-to-agent (A2A) | **2** skills other organisations' agents can call: report a case, ask ring status |
| API routes | **80+** (7 added in version 2) |
| Outside services | **4** (Gemini, OpenStreetMap, Telegram, Twilio), each with a labelled mock |
| Languages | **English by default**; Portuguese, French, Spanish or Swahili with one switch (System menu). Team replies are understood in all 5. Translations are RingFence's own, not native-reviewed |
| Tests | **788** automated + **20**-step browser check + **19/19** red-team attacks defended |
| Live model results | Intake **35/36** on held-out cases written after the prompt was frozen (4 more not scored: Gemini API errors), 15/16 on the original in-sample set. The other 4 agents **13/13** fixed tasks (31 Dec 2026; one needs no model call). We wrote every case and task ourselves |

**Agent design patterns used**

- **Human in the loop:** nothing is dispatched until the officer approves with a code bound to the plan's SHA-256 fingerprint.
- **Review / critique:** an independent checker re-verifies every solver plan, and every number in a model's answer is checked against tool results; a wrong answer goes back to the model.
- **Iterative refinement:** when the rules can't be met, the Planner picks a repair, re-solves, and repeats (at most 3 times).
- **Agent hand-off:** the Coordinator delegates to the Intake and Planner agents, each with its own limits and audit trail.
- **Self-correcting output:** model output that fails its schema is sent back with the errors (at most 2 retries).
- **Retry queue with dead letters:** failed Telegram messages are retried with growing waits, then flagged to the officer.

## Architecture

![RingFence architecture: messages in, a proven plan, officer approval, field loop](docs/design/architecture.png)

*Source: [docs/design/architecture.html](docs/design/architecture.html). The same flow as text:*

One FastAPI process with a SQLite database; the pages are plain HTML/JS served by the same process.

```mermaid
graph LR
    M["Clinic messages<br/>(simulated phone, Telegram,<br/>WhatsApp, partner agents over A2A)"] --> G[Guardrails<br/>rate limits, injection check]
    G --> I["Intake agent<br/>(Gemini or labelled MOCK-LLM)"]
    I -->|typed case, exact pin| R[Ring on real<br/>OSM buildings]
    R --> P[CP-SAT planner<br/>or proof it can't be done]
    P --> C[Independent checker]
    C --> O{Officer approves<br/>code bound to the<br/>plan's SHA-256}
    O --> D[Dispatch to teams]
    D --> F[Phone app / team replies]
    F -->|doors done, new sick person| R
    F --> RP[Daily report, warnings, case curve]
```

| Part | Where | Job |
|---|---|---|
| Web and API | `backend/ringfence/app.py`, `routes/` (one file per area), `web.py` | Routes, sessions, static pages |
| Use cases | `services.py`, `approvals.py`, `visits.py`, `reports.py`, `scenario.py` | Report a case, plan, approve, dispatch, replay |
| Core rules | `planner.py` (CP-SAT), `checker.py`, `policy.py`, `geo.py`, `guardrails.py` | The maths and the rules; no web code |
| AI agents | `agents/` (prompts in `agents/prompts/*.md`) | Read messages into cases, explain checked numbers, coordinator |
| Outside services | `clients/` (one file each: Gemini, OSM, Telegram, Twilio) | Every external call, each with a labelled mock |
| Data | `db.py`, `migrations/`, `data/` | SQLite, cached OSM buildings, outbreak replays |
| Settings | `config.py`, `.env`, `config/response_limits.json` | All settings in one place |

More detail, including who decides what (LLM vs solver vs human): [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## How it scales

- **More districts:** 20 districts planned in **49 seconds** by one process on a laptop, each with its own officer, teams and kits. All 20 plans passed the checker, nothing leaked between districts, and a neighbour's officer could not approve. Re-run: `scripts/scale_districts.py`
- **More places:** any town with mapped buildings, by typing its name. Two cities on two maps are included (Beira and Harare). `docs/LOCATIONS.md`
- **More cases:** 12 rings, 40 teams and 1,894 buildings get a checked plan in about 25 s. When rings can no longer keep up, it says so and recommends clusters or a grid. `docs/RESULTS.md` §3
- **More users:** 213 requests a second with no errors on one laptop process. Today it is one server with SQLite, and the screens serve one officer at a time; the next step is Postgres and a log-in per district. `docs/DEPLOY_AWS.md`
- **More partners:** other organisations' agents can report cases and read status over the open A2A protocol. They cannot approve. `docs/AGENTS_A2A.md`

## Features

- **Case intake that doesn't guess.** Messy clinic messages (Portuguese or English) become typed cases; a vague place gets a request for an exact pin, never a guessed location. Duplicates and injection attempts are flagged.
- **Rings on real buildings.** 150 m rings drawn on OpenStreetMap building footprints, with a **Map / Satellite** switch to see the real roofs.
- **Plans that are proven, not hoped.** A CP-SAT solver assigns doors to teams, proves when the day-2 target is impossible, and proposes a repair; a separate checker re-verifies every plan.
- **Human in charge.** Nothing is dispatched until the officer approves with a code that only works for that exact plan.
- **Field loop.** Team replies (or the offline phone app) mark doors done, list locked doors for revisits, and turn a sick person found at a door into a new case.
- **Two real outbreaks replayed.** Beira 2019 and Harare 2018, each on its own real map: real dates and counts with sources, simulated homes, and how many teams the rings would have needed. Re-run both with `scripts/replay_outbreaks.py`.
- **Partners and reports.** A2A agent card for other organisations' agents, Telegram for real phones, a printable daily report and a de-identified CSV.

## Tech stack

- **Backend:** Python 3.12, FastAPI, Uvicorn, SQLite
- **Planning:** Google OR-Tools CP-SAT plus an independent checker
- **AI:** Gemini (optional, free tier) or a labelled rule-based MOCK-LLM; versioned prompts in Markdown
- **Agents:** A2A protocol (`a2a-sdk`)
- **Frontend:** plain HTML/CSS/JS, no build step; the phone app is an offline PWA
- **Maps and data:** OpenStreetMap buildings (cached), Esri World Imagery tiles for the satellite view
- **Messaging:** Telegram bot (free), Twilio WhatsApp sandbox (optional)
- **Quality:** pytest (788 tests), Playwright browser check (20 steps), Ruff, pre-commit, GitHub Actions CI

## Quick start (fresh clone, about 2 minutes; see the timing in `docs/LAYERS.md`)

You need **Python 3.12+** and **[uv](https://docs.astral.sh/uv/)** (`python -m pip install uv`).

Windows PowerShell:

```powershell
.\scripts\setup.ps1
.\scripts\run.ps1
```

macOS / Linux / Git Bash:

```sh
./scripts/setup.sh
./scripts/run.sh
```

On first start, an empty database gets the labelled DEMO starting state on its own (real buildings, synthetic teams, rings R1 and R2), so the console works right away. Then open <http://127.0.0.1:8000> (landing page) and `/console.html` (operations console; no log-in, because this is a demo with made-up data). `/health.html` shows what is configured, what runs in mock mode, and live metrics. `/field/` is the team leader's phone app: the officer creates its sign-in code in the console (Teams → Phone app). The console also has a **Daily report** (printable situation report and an anonymised CSV), response **warnings** from an editable limits file (`config/response_limits.json`), a **case curve**, **treatment points** from OpenStreetMap that the officer can correct, and **Scenarios**: a **replay of the real Beira 2019 cholera outbreak** (real dates and case counts with their sources, simulated homes; see `data/incidents/`) or a scripted 7-day DEMO outbreak, both through the real code paths. The map has a **Map / Satellite** switch. Other organisations' agents reach RingFence over the A2A protocol: agent card at `/.well-known/agent-card.json`, endpoint `POST /a2a` (console: Partners · A2A).

## How to use it (8-minute tour)

Start from a fresh demo (`scripts/demo.ps1`, or `uv run python scripts/demo_reset.py --stage` with the server stopped).

1. **Landing page `/`.** The problem in one screen, on real building footprints in Munhava, Beira. (The **Map / Satellite** switch is on the console map.)
2. **Console `/console.html`** (opens straight away, no log-in). Rings R1 and R2, the seven-step progress bar (report → pin → ring → plan → approve → teams out → homes reached), and the **⚠ warnings** chip the app raises on its own.
3. **A vague report.** Inbox (judge mode): **Clinic: case, vague place** → Send. The app asks for an exact pin instead of guessing. **Place pin**, then click the map: ring R3 appears.
4. **Plan (agent).** The solver plans door by door, **proves** the default target cannot be met, and shows the repair; the checker re-verifies it.
5. **Approve.** Copy the 6-letter code from the officer's simulated phone into **Approval code** → **Approve exact plan** → **Dispatch to teams**. The code is valid only for that exact plan.
6. **Field replies.** **Team A: done** turns doors green, lists a locked door for a revisit, and turns a sick person into a new case. **Injection attempt** is flagged and approves nothing.
7. **Scenarios → Replay: Beira 2019** (or **Harare 2018**, which moves the map to Glen View). **Sources & numbers** shows the real, sourced timeline (82 days from declaration to the end of the outbreak) and the team arithmetic; **Start replay** plays the first 8 days through the app (about 5 minutes).
8. **Extras.** Teams → **Code** opens the phone app as that team; **Daily report**; `/health.html` (what is live vs mocked); `/.well-known/agent-card.json` (A2A).

Step-by-step checks with the expected result for each: [TESTING.md](TESTING.md).

## Screenshots

| Landing page | Beira 2019 replay summary |
|---|---|
| ![Landing page on the satellite view](docs/screenshots/landing.jpg) | ![Replay summary with sourced timeline](docs/screenshots/beira_replay_summary.jpg) |

## Read next

| For | File |
|---|---|
| The 3-minute demo, rehearsal checklist and fallback-video shot list | [docs/DEMO.md](docs/DEMO.md) |
| How it works, and who decides what (LLM vs solver vs human) | [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) |
| Every measured number, with how to re-run it | [docs/RESULTS.md](docs/RESULTS.md) |
| Honest answers to likely judge questions | [docs/JUDGE_QA.md](docs/JUDGE_QA.md) |
| The phone app for team leaders (offline, sign-in codes) | [docs/FIELD_APP.md](docs/FIELD_APP.md) |
| Coordinator agent and A2A: partner agents talk to RingFence | [docs/AGENTS_A2A.md](docs/AGENTS_A2A.md) |
| Any place in the world: place search, local language, country profile | [docs/LOCATIONS.md](docs/LOCATIONS.md) |
| Real phones through Telegram (report QR, staff links) | [docs/TELEGRAM.md](docs/TELEGRAM.md) |
| What is not done or not verified | [docs/LIMITATIONS.md](docs/LIMITATIONS.md) |
| Docker, secrets, backups, rollback | [docs/DEPLOY.md](docs/DEPLOY.md) |
| Moving to AWS (one server, HTTPS, data kept) | [docs/DEPLOY_AWS.md](docs/DEPLOY_AWS.md) |
| Which of 33 common backend topics RingFence has, and which it leaves out on purpose | [docs/BACKEND_CHECKLIST.md](docs/BACKEND_CHECKLIST.md) |
| Build log, layer by layer, with the bugs found | [docs/LAYERS.md](docs/LAYERS.md) |

| Task | Command |
|---|---|
| Health check (app running) | `uv run python scripts/healthcheck.py` |
| Demo day, one command (Windows, any folder) | `& "<repo>\scripts\demo.ps1"` |
| Reset to the demo start (server stopped) | `uv run python scripts/demo_reset.py --stage` |
| Re-record the fallback video | `python scripts/record_demo.py` (see docs/DEMO.md) |
| Production-style start | `uv run python scripts/start.py` |
| Backup (safe while running) | `uv run python scripts/backup_db.py` |
| All agents on 13 tasks | `uv run python scripts/eval_agents.py` |
| Replay both real outbreaks | `uv run python scripts/replay_outbreaks.py` |
| Intake eval / red team / surge | `uv run python scripts/eval_intake.py` · `scripts/redteam.py` · `scripts/surge.py` |
| Tests | `uv run pytest` (how to test everything: [TESTING.md](TESTING.md)) |
| End-to-end check in a real browser | `python scripts/e2e_check.py` (needs Playwright; see TESTING.md) |
| Lint / format | `uv run ruff check .` / `uv run ruff format .` |
| All pre-commit hooks | `uv run pre-commit run --all-files` |

### Keys (all optional)

Setup copies `.env.example` to `.env`. Every key can stay empty; that integration then runs in labelled mock mode. Never commit `.env`: it is git-ignored, and a pre-commit hook blocks it.

| Variable | What it does | Needed? |
|---|---|---|
| `RINGFENCE_MODE` | `demo` (synthetic data, labelled mocks) or `live` | No (default `demo`) |
| `RINGFENCE_DB_PATH` / `RINGFENCE_PORT` | Database file and port | No (`data/ringfence.db`, `8000`) |
| `RINGFENCE_APPROVAL_SECRET` / `RINGFENCE_SESSION_SECRET` / `RINGFENCE_HASH_SALT` | Signs approval codes and sessions; salts phone-number hashes | No locally; **yes** on a public deploy |
| `RINGFENCE_PUBLIC_DEPLOY` | `1` = refuse to start while any of the three above is a demo default or too short | Set `1` on any public deploy |
| `GEMINI_API_KEY` / `GEMINI_MODEL` | Live LLM intake; empty = labelled MOCK-LLM | No |
| `RINGFENCE_MAX_TOKENS_PER_RUN` / `RINGFENCE_MAX_LLM_CALLS_PER_DAY` | Hard spend limits for agent runs | No |
| `TELEGRAM_BOT_TOKEN` / `RINGFENCE_TELEGRAM_POLL` | Real phones through a Telegram bot; poll on one server only | No |
| `TWILIO_ACCOUNT_SID` / `TWILIO_AUTH_TOKEN` / `TWILIO_WHATSAPP_FROM` / `TWILIO_OFFICER_TO` | WhatsApp sandbox, sends only to your own number | No |
| `AT_USERNAME` / `AT_API_KEY` | Reserved for Africa's Talking USSD; **not used yet** (no adapter built, see LIMITATIONS) | No |
| `RINGFENCE_CORS_ORIGINS` / `RINGFENCE_PUBLIC_URL` | Allowed browser origins; public URL in the A2A agent card | No |

The full list with comments is in [.env.example](.env.example).

### Windows: "path not found" during setup

Windows limits paths to 260 characters. If the repo sits in a very deep folder, installing packages into `.venv` can fail. Either clone it somewhere shorter (for example `C:\dev\ringfence`), or keep the environment outside the repo:

```powershell
$env:UV_PROJECT_ENVIRONMENT = "C:\venvs\ringfence"; .\scripts\setup.ps1
```

Keep the same variable set when you run the app, the tests or the health check.

## Layout

```
backend/ringfence/   FastAPI app (app.py), settings from env (config.py)
backend/tests/       pytest
frontend/            static pages served by the API (no build step); design tokens in css/tokens.css
frontend/field/      phone app for team leaders (PWA: offline queue, service worker, PT/EN)
backend/ringfence/a2a_server.py   A2A server (agent card, partner keys, report_case, ring_status)
backend/ringfence/partner_agent.py SIMULATED partner agent (real A2A client, scripted content)
data/                cached OSM buildings, recorded place searches, incidents/ (real-outbreak replays)
config/              response_limits.json (editable warning limits)
docs/                SPEC.md (scope, demo scenario, risks), design/ (early mock-ups), screenshots/, LAYERS.md (build log)
scripts/             setup, run, start, demo(.ps1), demo_reset, record_demo, backup_db, healthcheck, eval_intake, redteam, surge
spikes/              throwaway experiments, kept with their raw results (solver spike: SOLVER_SPIKE.md)
```

## Team

RingFence was built by three people for the hackathon. Each of us owned one area, and some parts we
built together (those commits carry `Co-authored-by` lines).

| Member | GitHub | What they built |
|---|---|---|
| Suyash | [@suyash655](https://github.com/suyash655) | AI and integrations: the model layer with MOCK-LLM fallback, intake agent, agent runtime, Telegram bot, A2A server, Beira 2019 replay, district search and languages, treatment points, and the evaluations |
| Aditya Maheshwari | [@Aditya-maheshwari-xd](https://github.com/Aditya-maheshwari-xd) | Core engine and deploy: database and migrations, rings on OSM buildings, the CP-SAT planner and checker, approvals and ledger, guardrails, the API, Docker and CI |
| Mayank Vaswani | [@MayankVaswani16](https://github.com/MayankVaswani16) | Frontend: design system, landing page, officer console and map, messages panel, the field phone app, health page and screenshots |

Built together: the Beira replay, district search and languages (all three); treatment points and
guardrails, Docker and CI (Suyash and Aditya); evaluations (Suyash and Mayank); the CP-SAT planner
and the messages panel (Aditya and Mayank).

**We used Claude (Anthropic) as a coding assistant throughout.** It wrote much of the code, including the
core engine, the agents and the API. The team directed and checked the work. Only some commits, mostly
frontend and small changes, carry a `Co-Authored-By: Claude` line. A commit without that line may still
have been made with Claude's help.

## Honesty rules

- Seeded, mocked or simulated data is labelled where it appears.
- Every number in the pitch comes from a source or a committed run output.
- Spike results: `spikes/SOLVER_SPIKE.md`. CP-SAT beats first-come-first-served by a median of +50% and an equal split by +6%, but a smart greedy plan by only +0.3%. So the solver is not there for extra coverage. It is there because it always meets the rules, it **proves** when they cannot be met and which rings clash, and it gives the best target that can be reached. A greedy plan can do none of these. If the solver runs out of time, RingFence falls back to the greedy plan, but only if the checker passes it.

## Licence

RingFence's own code and docs are under the [MIT licence](LICENSE). Some things in this repository are not ours to license:

- **Map data** is © [OpenStreetMap contributors](https://www.openstreetmap.org/copyright), under the ODbL 1.0: the building and clinic files in `data/cache/`, the saved place searches in `data/recordings/nominatim/`, and the files made from them in `frontend/data/`.
- **`frontend/vendor/qrcode-generator-1.4.4.js`** is © 2009 Kazuhiko Arase, under the MIT licence next to it.
- **Published outbreak figures** in `data/incidents/` belong to the sources named in each file.
