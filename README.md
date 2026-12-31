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

## Project overview

When someone gets cholera, the homes next door are at the highest risk. Response teams rush there, but the planning is done
by hand. In Borno, Nigeria, 94.1% of neighbour homes got every activity and only 44.3% got every supply
([PLOS Medicine 2024](https://journals.plos.org/plosmedicine/article?id=10.1371/journal.pmed.1004404)).

RingFence turns one text message into a checked plan: which doors, which team, how many kits. It is for the district health
officer handling the first cases of an outbreak. The full story: [HACKATHON_STORY.md](HACKATHON_STORY.md). The problem, with
a source for every step: [docs/PROBLEM.md](docs/PROBLEM.md).

**It is a demo.** Buildings, solver, AI and outbreak dates are real. Cases, teams and messages are synthetic and labelled. It has
not been used in a real response, and it claims no health outcome.

## Architecture

![RingFence architecture: messages in, a proven plan, officer approval, field loop](docs/design/architecture.png)

One FastAPI process with a SQLite database. The pages are plain HTML and JavaScript, served by the same process.

### The five agents

| Agent | What it does | What it cannot do |
|---|---|---|
| **Intake** | Turns a messy message into a typed case | Guess a location |
| **Planner** | Runs the solver, and picks a tested repair at most 3 times | Send a plan out |
| **Coordinator** | Takes a plain request and chooses from 7 audited tools, handing work to Intake and Planner | Approve or dispatch |
| **Follow-up** | Prepares the next day and re-plans what is left | Skip the officer |
| **Field watch** | Spots idle teams, low kits and sick people while teams are out | Act on its own |

Partner organisations' agents can report a case or read ring status over the open A2A protocol. They cannot approve either.

### Agent workflow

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

### Where things are

| Folder | What is in it |
|---|---|
| [`backend/ringfence/agents/`](backend/ringfence/agents/README.md) | The five agents and their versioned prompts |
| [`backend/ringfence/`](backend/ringfence/README.md) | Solver, independent checker, approvals, guardrails, API |
| [`backend/tests/`](backend/tests) | 788 automated tests |
| [`frontend/`](frontend/README.md) | Console, guided tour, operations room, offline phone app |
| [`data/incidents/`](data/incidents/README.md) | The two real outbreaks, with a source for every date and count |
| [`scripts/`](scripts) | Set up, run, and re-run every measurement |
| [`deploy/aws/`](docs/DEPLOY_AWS.md), `Dockerfile` | Deployment |
| [`docs/`](docs) | Architecture, results, limits |

## Key features

- **Case intake that doesn't guess.** Messy clinic messages (Portuguese or English) become typed cases; a vague place gets a request for an exact pin, never a guessed location. Duplicates and injection attempts are flagged.
- **Rings on real buildings.** 150 m rings drawn on OpenStreetMap building footprints, with a **Map / Satellite** switch to see the real roofs.
- **Plans that are proven, not hoped.** A CP-SAT solver assigns doors to teams. When the target is impossible it proves that, gives the best target, and proves the fewest extra teams and kits that would make it possible. A separate checker re-verifies every plan.
- **Human in charge.** Nothing is dispatched until the officer approves with a code that only works for that exact plan.
- **Field loop.** Team replies (or the offline phone app) mark doors done, list locked doors for revisits, and turn a sick person found at a door into a new case.
- **Two real outbreaks replayed.** Beira 2019 and Harare 2018, each on its own real map: real dates and counts with sources, simulated homes, and how many teams the rings would have needed. Re-run both with `scripts/replay_outbreaks.py`.
- **Partners and reports.** A2A agent card for other organisations' agents, Telegram for real phones, a printable daily report and a de-identified CSV.

## How it scales

- **More districts:** 20 districts planned in **49 seconds** by one process on a laptop, each with its own officer, teams and kits. All 20 plans passed the checker, nothing leaked between districts, and a neighbour's officer could not approve. Re-run: `scripts/scale_districts.py`
- **More places:** any town with mapped buildings, by typing its name. Two cities on two maps are included (Beira and Harare). `docs/LOCATIONS.md`
- **More cases:** 12 rings, 40 teams and 1,894 buildings get a checked plan in about 25 s. When rings can no longer keep up, it says so and recommends clusters or a grid. `docs/RESULTS.md` §3
- **More users:** 213 requests a second with no errors on one laptop process. Today it is one server with SQLite, and the screens serve one officer at a time; the next step is Postgres and a log-in per district. `docs/DEPLOY_AWS.md`
- **More partners:** other organisations' agents can report cases and read status over the open A2A protocol. They cannot approve. `docs/AGENTS_A2A.md`

## Measured results

| | |
|---|---|
| Tests | **788** automated, plus a **20**-step check in a real browser |
| Intake agent, live Gemini | **35 of 36** new cases (4 more not scored: API errors) |
| Other four agents, live Gemini | **13 of 13** tasks (one needs no model call) |
| Attacks, live Gemini | **19 of 19** blocked. 10 reached the model; code stopped the rest first |
| Many districts | **20** planned in **49 s** on a laptop, no data leaking between them |
| Real outbreaks replayed | Beira 2019 and Harare 2018: 29 cases and 29 rings each |

We wrote these tests, tasks and attacks ourselves, so they are not field accuracy. The solver beats an equal split by about 6%
but a smart greedy plan by only 0.3%. It is there because it always meets the rules and can prove when they cannot be met.
Every number, with its command: [docs/RESULTS.md](docs/RESULTS.md).

## Technology stack

- **Backend:** Python 3.12, FastAPI, Uvicorn, SQLite
- **Planning:** Google OR-Tools CP-SAT plus an independent checker
- **AI:** Gemini (optional, free tier) or a labelled rule-based MOCK-LLM; versioned prompts in Markdown
- **Agents:** A2A protocol (`a2a-sdk`)
- **Frontend:** plain HTML/CSS/JS, no build step; the phone app is an offline PWA
- **Maps and data:** OpenStreetMap buildings (cached), Esri World Imagery tiles for the satellite view
- **Messaging:** Telegram bot (free), Twilio WhatsApp sandbox (optional)
- **Quality:** pytest (788 tests), Playwright browser check (20 steps), Ruff, pre-commit, GitHub Actions CI

## Prerequisites

- **Python 3.12+** and **[uv](https://docs.astral.sh/uv/)** (`python -m pip install uv`)
- No API key. Without one, a labelled rule-based stand-in (MOCK-LLM) replaces Gemini

## Quick start

### 1. Clone and set up

```sh
git clone https://github.com/suyash655/ringfence
cd ringfence
./scripts/setup.sh        # Windows: .\scripts\setup.ps1
```

### 2. Run it

```sh
./scripts/run.sh          # Windows: .\scripts\run.ps1
```

### 3. Open it

| Page | What it is |
|---|---|
| <http://127.0.0.1:8000/console.html?tour=1> | The guided tour |
| <http://127.0.0.1:8000/console.html> | Officer console |
| <http://127.0.0.1:8000/ops.html> | Operations room |
| <http://127.0.0.1:8000/field/> | Team leader's phone app (sign-in code from the console: Teams → Code) |
| <http://127.0.0.1:8000/health.html> | What is live and what is mocked |

### 4. Test it

| Task | Command |
|---|---|
| All tests | `uv run pytest` |
| Every agent on 13 tasks | `uv run python scripts/eval_agents.py` |
| 19 attacks | `uv run python scripts/redteam.py` |
| Both real outbreaks | `uv run python scripts/replay_outbreaks.py` |
| 20 districts at once | `uv run python scripts/scale_districts.py` |
| Step-by-step manual checks | [TESTING.md](TESTING.md) |

With Docker: `docker compose up --build`. To put it online: [docs/DEPLOY.md](docs/DEPLOY.md).

## Configuration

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

## Documentation

| Read | For |
|---|---|
| [HACKATHON_STORY.md](HACKATHON_STORY.md) | Why we built it, what was hard, what we learned |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | How it works, and who decides what |
| [docs/JUDGE_QA.md](docs/JUDGE_QA.md) | Straight answers to likely judge questions |
| [docs/RESULTS.md](docs/RESULTS.md) | Every measured number |
| [docs/LIMITATIONS.md](docs/LIMITATIONS.md) | What is not done or not verified |
| [docs/AGENTS_A2A.md](docs/AGENTS_A2A.md) | The Coordinator, and partner agents over A2A |
| [docs/FIELD_APP.md](docs/FIELD_APP.md), [docs/FIELD_TEST.md](docs/FIELD_TEST.md) | The phone app, and a drill on real streets |
| [docs/OPS_ROOM.md](docs/OPS_ROOM.md), [docs/FIELD_WATCH.md](docs/FIELD_WATCH.md) | Operations room and its watching agent |
| [docs/TELEGRAM.md](docs/TELEGRAM.md), [docs/LOCATIONS.md](docs/LOCATIONS.md) | Real phones, and any place in the world |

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

## Licence

RingFence's own code and docs are under the [MIT licence](LICENSE). Some things in this repository are not ours to license:

- **Map data** is © [OpenStreetMap contributors](https://www.openstreetmap.org/copyright), under the ODbL 1.0: the building and clinic files in `data/cache/`, the saved place searches in `data/recordings/nominatim/`, and the files made from them in `frontend/data/`.
- **`frontend/vendor/qrcode-generator-1.4.4.js`** is © 2009 Kazuhiko Arase, under the MIT licence next to it.
- **Published outbreak figures** in `data/incidents/` belong to the sources named in each file.
