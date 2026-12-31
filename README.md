# 🛟 RingFence

**One cholera case puts the homes next door at risk. RingFence finds those homes and plans which team goes to each door.**

AI reads the messages. A solver makes the plan. A person always approves it.

[![CI](https://github.com/suyash655/ringfence/actions/workflows/ci.yml/badge.svg)](https://github.com/suyash655/ringfence/actions/workflows/ci.yml)

## 🎬 Watch the demo

| Demo (1 min 20 s) | How it works (3 min) |
|---|---|
| [![Watch the RingFence demo on YouTube](docs/screenshots/demo.jpg)](https://youtu.be/0YT7qSDph_Y) | [![Watch the RingFence walkthrough on YouTube](docs/screenshots/walkthrough.jpg)](https://youtu.be/X1lhPUsWV2Q) |

**[▶ Watch the demo](https://youtu.be/0YT7qSDph_Y)** · **[Try it yourself](https://ringfence.onrender.com/console.html?tour=1)** (2-minute guided tour, no login) · **[Website](https://ringfence.onrender.com)**

It runs on a free server, so the first load can take about a minute.

## 🎯 Project Overview

When someone gets cholera, the people living closest are at the highest risk for about a week. Health teams rush to those
homes with clean water supplies, medicine and advice.

The hard part is the planning. In one study from Borno, Nigeria, 94% of neighbour homes got every activity, but only 44% got
every supply ([PLOS Medicine, 2024](https://journals.plos.org/plosmedicine/article?id=10.1371/journal.pmed.1004404)).

RingFence turns one text message into a plan for the district health officer: which homes, which team, which day, and how
many kits.

### How it works

1. **A nurse sends a text.** AI turns it into a case. If the place isn't clear, it asks. It never guesses.
2. **RingFence draws a ring.** It finds every real building within 150 metres.
3. **The solver makes a plan.** If there aren't enough teams, it proves it and says how much more help would fix it.
4. **An officer approves.** The code works for that exact plan only.
5. **Teams go door to door.** The phone app works without signal, and the map turns green as homes are visited.

| It proves what's possible | The AI can't approve a plan | Approving on a real phone |
|---|---|---|
| ![The console proves 30% is impossible today and shows that 2 extra teams would fix it](docs/screenshots/proof.jpg) | ![Asked to approve and send the teams, the agent answers that only the officer can](docs/screenshots/refusal.jpg) | ![An officer approves a demo plan from Telegram on a real phone](docs/screenshots/phone_approve.jpg) |

> **This is a demo.** The buildings, the solver, the AI and the outbreak dates are real. The cases, teams and patients' homes
> are simulated. No health worker has used it yet.

## 🏗️ Architecture

![RingFence architecture: messages in, a proven plan, officer approval, field loop](docs/design/architecture.png)

It is one FastAPI app with a SQLite database. The web pages are plain HTML and JavaScript.

### The five agents

| Agent | What it does | What it can't do |
|---|---|---|
| **📥 Intake** | Turns a messy message into a clear case | Guess a location |
| **🧠 Planner** | Runs the solver and tries repairs when a goal can't be met | Send a plan out |
| **🤝 Coordinator** | Takes a plain request and hands work to Intake and Planner | Approve or send |
| **📅 Follow-up** | Prepares the next day and plans what is left | Skip the officer |
| **👀 Field watch** | Spots problems while teams are out | Act on its own |

More about them: [the agents' README](backend/ringfence/agents/README.md).

### Agent workflow

```mermaid
graph TD
    A[Text message from a clinic] --> B[Safety checks]
    B --> C[Intake agent]
    C --> D[150 m ring on real buildings]
    D --> E[Planner agent and solver]
    E --> F[Separate checker]
    F --> G{Officer approves?}
    G -->|Yes| H[Teams get their door lists]
    H --> I[Field watch agent]
    H --> J[Visits saved, even offline]
    J --> K[Follow-up agent plans the next day]
    K --> E
    J -->|New sick person found| D
```

## ✨ Key Features

### Reading reports
- **Messy messages are fine**, in English or Portuguese
- **No guessing:** an unclear address gets a question, not a pin
- **Duplicates and tricks are flagged**, such as "ignore all previous instructions"

### Planning
- **Real buildings** from OpenStreetMap, with a satellite view
- **Honest answers:** when a goal is impossible, it proves it, then shows the best goal that is possible
- **The smallest fix:** it works out the fewest extra teams and kits that would make the goal possible
- **Double-checked:** a separate checker goes over every plan

### In the field
- **Offline phone app** that saves visits and sends them later, counting each one once
- **Telegram** for reports and approvals on a real phone
- **New cases from the door:** a sick person found on a visit becomes a new case

### For the health office
- **Live map** of which homes have been reached
- **Daily report** to print, and a data export without names
- **Partner agents** can report cases over the open A2A protocol, but can't approve

## 📊 Results

| What we tested | Result |
|---|---|
| Automated tests | **788** pass, plus a 20-step browser check |
| Reading new reports, live Gemini | **35 of 36** correct (4 more not scored: API errors) |
| The other four agents, live Gemini | **13 of 13** tasks |
| Attacks, live Gemini | **19 of 19** blocked |
| 20 districts at once | Planned in **49 seconds** on a laptop |
| Two real outbreaks replayed | Beira 2019 and Harare 2018, 29 cases each, with simulated homes |

We wrote these tests ourselves, so they show the software works. They don't show how it would do in a real outbreak.
Every number and the command behind it: [docs/RESULTS.md](docs/RESULTS.md).

## 🛠️ Technology Stack

- **Backend:** Python 3.12, FastAPI, SQLite
- **AI:** Google Gemini, or a simple rule-based reader (MOCK-LLM) when there is no key
- **Planning:** Google OR-Tools
- **Agents:** five of our own, plus the open A2A protocol for partners
- **Frontend:** HTML, CSS and JavaScript, with an offline phone app
- **Maps:** OpenStreetMap buildings, deck.gl, Esri satellite pictures
- **Messages:** Telegram, and WhatsApp through Twilio (optional, not working yet)
- **Quality:** pytest, Playwright, Ruff, GitHub Actions
- **Hosting:** Docker on Render

## 📋 Prerequisites

- Python 3.12 or newer
- [uv](https://docs.astral.sh/uv/) (`python -m pip install uv`)
- **No API key needed.** Add a Gemini key only if you want live AI

## 🚀 Quick Start

### 1. Clone and set up

```bash
git clone https://github.com/suyash655/ringfence
cd ringfence
./scripts/setup.sh        # Windows: .\scripts\setup.ps1
```

### 2. Run it

```bash
./scripts/run.sh          # Windows: .\scripts\run.ps1
```

### 3. Open it

| Page | What it is |
|---|---|
| <http://127.0.0.1:8000/console.html?tour=1> | Guided tour: start here |
| <http://127.0.0.1:8000/console.html> | The officer's console |
| <http://127.0.0.1:8000/ops.html> | Operations room |
| <http://127.0.0.1:8000/field/> | The team's phone app (get the code from the console: Teams → Code) |
| <http://127.0.0.1:8000/health.html> | What is live and what is mocked |

### 4. Test it

```bash
uv run pytest                                # all tests
uv run python scripts/eval_agents.py         # the agents
uv run python scripts/redteam.py             # the attacks
uv run python scripts/replay_outbreaks.py    # the two real outbreaks
uv run python scripts/scale_districts.py     # 20 districts at once
```

Prefer Docker? Run `docker compose up --build`. To put it online, see [docs/DEPLOY.md](docs/DEPLOY.md).

## 📖 Usage Guide

1. **Open the [guided tour](https://ringfence.onrender.com/console.html?tour=1).** Six steps in the real app, nothing recorded.
2. **Make a plan.** Press **Plan (agent)** and watch the solver work.
3. **See the proof.** The 30% goal is impossible with today's teams, and it shows what would change that.
4. **Try to break it.** Ask the AI to approve the plan. It will refuse.

If the plan doesn't appear, someone else has used the demo. Press **Reset demo** in the system menu.

## 🔧 Configuration

Setup makes a `.env` file for you. Everything can stay empty when you run it on your own computer.

| Variable | What it does | Needed? |
|---|---|---|
| `GEMINI_API_KEY` | Turns on live AI | Optional |
| `TELEGRAM_BOT_TOKEN` | Connects real phones | Optional |
| `RINGFENCE_MODE` | `demo` or `live` | Optional (default `demo`) |
| `RINGFENCE_PORT` | Port to run on | Optional (default `8000`) |
| `RINGFENCE_APPROVAL_SECRET`, `RINGFENCE_SESSION_SECRET`, `RINGFENCE_HASH_SALT` | Keep codes, sessions and phone numbers safe | **Yes, if you put it online** |
| `RINGFENCE_PUBLIC_DEPLOY` | Set to `1` online: it won't start with weak secrets | **Yes, if you put it online** |

The full list, with notes: [.env.example](.env.example).

<details>
<summary>Windows says "path not found" during setup?</summary>

Windows limits how long a path can be. Clone the project somewhere short, like `C:\dev\ringfence`, or keep the environment
outside the project. Leave this set when you run the app and the tests too:

```powershell
$env:UV_PROJECT_ENVIRONMENT = "C:\venvs\ringfence"; .\scripts\setup.ps1
```

</details>

## 📁 Project Structure

| Folder | What's inside |
|---|---|
| [`backend/ringfence/`](backend/ringfence/README.md) | Solver, checker, approvals, safety checks, API |
| [`backend/ringfence/agents/`](backend/ringfence/agents/README.md) | The five agents and their prompts |
| [`backend/tests/`](backend/tests) | The tests |
| [`frontend/`](frontend/README.md) | Console, tour, operations room, phone app |
| [`data/incidents/`](data/incidents/README.md) | The two real outbreaks, with sources |
| [`scripts/`](scripts) | Set up, run and test |
| [`docs/`](docs) | Everything in more detail |

## 🔐 Security & Privacy

- API keys stay in `.env`, which Git ignores
- Phone numbers are stored only as salted hashes
- Every message is checked for size, spam and hidden instructions before the AI sees it
- Every agent run has a limit on steps, tokens and time, and every step is saved
- The public demo has no login and everyone shares it, so **don't enter real patient details**

## 📚 Documentation

- [Our story](HACKATHON_STORY.md): why we built it and what we learned
- [Architecture](docs/ARCHITECTURE.md): how it works, and who decides what
- [Results](docs/RESULTS.md): every measured number
- [Limitations](docs/LIMITATIONS.md): what isn't done yet
- [Judge questions](docs/JUDGE_QA.md): straight answers
- [Partner agents](docs/AGENTS_A2A.md), [phone app](docs/FIELD_APP.md), [Telegram](docs/TELEGRAM.md), [any place in the world](docs/LOCATIONS.md)

## 👥 Team

| Member | GitHub | What they built |
|---|---|---|
| Suyash | [@suyash655](https://github.com/suyash655) | AI and integrations: agents, Telegram, partner agents, outbreak replay, evaluations |
| Aditya Maheshwari | [@Aditya-maheshwari-xd](https://github.com/Aditya-maheshwari-xd) | Core engine: database, rings, solver, checker, approvals, API, Docker and CI |
| Mayank Vaswani | [@MayankVaswani16](https://github.com/MayankVaswani16) | Frontend: design, landing page, console and map, phone app |

We used Claude (Anthropic) as a coding assistant throughout. It wrote much of the code, including the core engine, the agents
and the API. We directed and checked the work.

## 📄 Licence

Our code and docs are under the [MIT licence](LICENSE). Some parts belong to others:

- **Map data** (`data/cache/`, `data/recordings/nominatim/` and the files made from it in `frontend/data/`) is © [OpenStreetMap contributors](https://www.openstreetmap.org/copyright), under the ODbL 1.0
- **`frontend/vendor/qrcode-generator-1.4.4.js`** is © 2009 Kazuhiko Arase, under the MIT licence next to it
- **Outbreak figures** in `data/incidents/` belong to the sources named in each file

## 🌍 Where We Want to Take This

Cholera is where we started. But "which homes, which team, which day, and do we have enough?" is the same question in a lot
of health work. **None of this is built yet. It's where we want to go.**

- **💉 Vaccination drives.** This is the one we want most. Plan door-to-door vaccination the same way: which homes, which team, how many doses, who was out, and who is due a second dose. It could start with the cholera vaccine around a new case, then help with drives for diseases like measles and polio.
- **🦟 Other outbreaks.** Dengue, typhoid and Ebola also need teams to reach the right homes quickly. Each needs its own rules, set by health experts.
- **🌊 Floods and disasters.** Use the same door lists to check on families and hand out clean water, food and medicine.
- **👩‍⚕️ Everyday health visits.** Help community health workers plan their rounds, so no home is forgotten.

**First, though, we need to get cholera right.** That means a drill with a real health team, a clinician checking the advice,
native speakers checking the translations, and a login for each district.

One day, we'd like a health worker anywhere to be able to send one text and know which door to knock on first.
