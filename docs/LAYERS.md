# Build log (one entry per layer; every claim has a command and its output)

## Layer 0: spec (commit 1bedd59)
`docs/SPEC.md`: scope, demo scenario, design tokens, risks.

## Solver spike, risk R1 (commit 7ded37b)
`spikes/SOLVER_SPIKE.md`. CP-SAT beats FCFS (median +50.5%) and the SOP split (+5.8%), but greedy by only +0.3%. Pitch reframed around proofs of impossibility, quality certificates and hard rules.

## Layer 1: repo and environment (2026-12-03)

**Built:**
- **Layout:** `backend/`, `frontend/`, `docs/`, `scripts/`, plus `spikes/`.
- **Python environment:** uv-managed with a lockfile (`uv.lock`).
- **API:** FastAPI app with `/health`. It reports the mode, the SYNTHETIC data label and which integrations are configured. It never returns key values.
- **Frontend:** a static system-check page in the design tokens.
- **Config:** `.env.example` with every key optional; an empty key means labelled mock mode.
- **Code quality:** ruff for lint and format, and pre-commit hooks (whitespace, YAML/TOML, large files, private keys, ruff, and a block on committing `.env`).
- **Scripts:** `scripts/setup.*`, `scripts/run.*`, and `scripts/healthcheck.py`, which uses only the standard library.

**Verified (commands run on the dev laptop):**

| Check | Command | Result |
|---|---|---|
| Tests | `uv run pytest -q` | `4 passed` (health labelled, no secret leak, bad mode rejected, frontend served) |
| Lint | `uv run pre-commit run --all-files` | all hooks Passed; exit 0 |
| Live API | `uv run python scripts/healthcheck.py --url http://127.0.0.1:8010` | `9 checks, 0 FAIL` (3 WARN: gemini, twilio, AT keys not set, so mock mode) |
| Page | opened http://127.0.0.1:8010 | table filled from `/health`; footer reads SYNTHETIC |
| Fresh setup | staged tree exported to a clean folder, `git init`, empty uv cache (`UV_CACHE_DIR`), `scripts/setup.ps1` | **20.6 s** wall time, then `4 passed`. Python 3.13 and uv were already installed and are not counted |

**Problems found and fixed:**
- **Windows 260-character path limit.** It broke `.venv` in this very deep folder: both `venv` and `uv sync` failed with "path not found". Fixes:
  - `UV_PROJECT_ENVIRONMENT` puts the env in a short path;
  - the health check respects it;
  - the README documents it.

  The default `.venv` works from a normal-length path (the fresh-setup test above).
- **Port 8000 is taken on the dev laptop** by an unrelated Python 3.11 process. Fix: the `RINGFENCE_PORT` env var, used by `run.ps1` and `run.sh`.
- **Pre-commit ignored ruff's exclude** and rewrote the committed spike script. Fixes:
  - `force-exclude = true`;
  - `spikes/results/` is excluded from the hooks and marked `-text`;
  - the spike files were restored byte-for-byte.
- **Starlette deprecation warning for `httpx`.** Fixed by moving to `httpx2`.

**Not done or not verified:**
- `setup.sh` and `run.sh` were not run (no Linux or macOS shell tested).
- No frontend linter yet: the pages are plain static files with no build step. Revisit if the frontend grows.
- No CI. Hooks run locally only.

## Layer 2: database (2026-12-03)

**Choice:** SQLite. It ships with Python ($0, nothing to install), one file is easy to back up and reset for the demo, and one district with a handful of writers is far below its limits. The SQL stays portable for a later Postgres move.

**Built:**
- **Schema:** `backend/ringfence/migrations/001_init.sql`, 17 tables:
  - districts (with the SOP as JSON);
  - people (phones stored only as salted hashes);
  - channel_policy (which channel may approve);
  - teams, stock, buildings (real OSM outlines);
  - events (the common envelope, de-duplicated per channel);
  - cases, rings, targets (a building is a target once, assigned to its nearest ring);
  - plans (SHA-256 digest);
  - ledger (append-only, hash-chained, with UPDATE and DELETE blocked by triggers);
  - messages;
  - agent_runs, agent_steps, tool_calls, guardrail_events;
  - ops_settings (kill switch, caps, demo clock);
  - app_errors.

  CHECK constraints enforce enums, JSON validity, digest length and "a located case has coordinates". Soft deletes use `deleted_at`. Indexes are on every list query.
- **Migration runner** (`db.migrate`): applies files in order and refuses a migration that was edited after it was applied.
- **Ledger:** `ledger_append` and `ledger_verify` recompute the whole chain.
- **Seed** (`seed.py`): 1 district, 6 synthetic people, 4 synthetic teams, 260 kits, and the ops settings. Buildings load from the cached OSM file (Layer 4).
- **Reset script:** `scripts/reset_db.py` (`--keep` migrates and seeds without deleting).

**Verified:**
- `uv run pytest -q` gives **18 passed**. The tests cover create, read, update and soft delete; 6 constraint violations; de-duplication; migration idempotency and edit refusal; ledger chain verification; append-only triggers; tamper detection even with the trigger dropped; and polygon area and centroid.
- `scripts/reset_db.py` then `--keep`: migration applied once, seed idempotent (districts 1, people 6, teams 4).

**Bug found:** the polygon centroid used absolute projected coordinates, which lost precision. Fixed by using a local origin; a test covers it.

**Environment note:** pytest's default temp folder (`%TEMP%\pytest-of-<user>`) is blocked in this sandbox, so `PYTEST_ADDOPTS=--basetemp=...` is set here. A normal machine doesn't need it.

## Layer 3: backend API and deterministic core (2026-12-03)

**Built:**
- **Core** (no LLM anywhere in it):
  - `geo.py`: rings on real buildings. Overlaps are counted once, each building goes to its nearest ring, and households are an ESTIMATE from footprint area.
  - `planner.py`: a two-stage CP-SAT planner with greedy, first-come-first-served and SOP-split baselines, an infeasibility diagnosis, and repair options.
  - `checker.py`: independent verification that shares no code with the planner.
  - `sim.py`: the simulator, labelled SIMULATED/UNCALIBRATED, plus perturbation tests.
  - `approvals.py`: SHA-256 plan-and-facts digest, HMAC approval code, approval-strength policy, kill switch, and a dispatch gate that re-checks the digest.
  - `visits.py`: keyword replies to building status to ring state.
  - `inbound.py`: one envelope per message, routed by role.
- **API** (`api.py`, `web.py`, `app.py`), with OpenAPI at `/docs`:
  - request IDs (`X-Request-ID`) and JSON logs;
  - one error format, `{"error":{code,message,request_id}}`;
  - pagination (limit 1–500 plus offset), filtering and CORS;
  - demo login (HttpOnly cookie, or bearer). Every route depends on one function, `current_user`, so real auth can be swapped in.

  Endpoints cover cases, rings, buildings (GeoJSON), teams, stock, plans, approval, dispatch, inbound judge messages, messages, people, ledger and verify, runs, guardrails, the kill switch and dashboard metrics.
- **Real data:** `data/cache/munhava_osm_buildings.json` holds **4,015 OpenStreetMap buildings**, 4,010 loaded after removing slivers.

**Verified:**
- `uv run pytest` gives **36 passed** (API tests include bad input, auth, a wrong code, a weak channel, a clinic saying "APPROVE", the kill switch, a duplicate message, infeasible plans, and an edit after approval that blocks dispatch).
- `ruff check` is clean.

**Real-data run** (3 DEMO cases on real Munhava buildings: 611 buildings, about 849 estimated households, 260 kits, 4 teams):

| Rule set | Result |
|---|---|
| SOP 30% by day 2 | **INFEASIBLE, proven in 1.3 s.** Capacity is 150 households by day 2 vs 252 needed. Repair options: lower to 15%, or ask a neighbouring district for teams |
| After repair (15%) | **OPTIMAL in 5.0 s**: score 90,255. Greedy 67,562, first-come-first-served 56,072, SOP split 83,244, and all three baselines break an SOP rule. Checker passes the solver's plan |
| Simulator (SIMULATED, UNCALIBRATED) | Expected cases: solver plan 7.60, SOP split 7.68, greedy 7.92, first-come-first-served 8.05, no action 8.78. No veto |

**Problems found and fixed:**
1. **The team-level CP-SAT model didn't scale to real data.** With 611 buildings it returned UNKNOWN at 5 s, and after 20 s it was still 21–30% from optimal. Rebuilt as two stages:
   - stage 1 is the spike's model (home-day and team-ring);
   - stage 2 is an exact split per ring-day, with a re-solve using capacity slack if splitting would break a rule.

   Same data: infeasibility proven in 1.3 s instead of 18.6 s, and optimal in 5 s instead of 30% from optimal at 20 s. Default time limit raised to 10 s.
2. **The "lower target" repair option only looked at kits**, so it suggested an infeasible 25%. It now takes the minimum of the kit and capacity limits.
3. **A test assumed every baseline obeys the SOP rules.** The checker correctly showed that first-come-first-served misses case homes on day 1. The test now checks only structural validity for the baselines.
4. **The perturbation field `rules_met` was misleading**, because the greedy re-plan ignores the rules. Renamed to `greedy_replan_meets_rules`.
5. **Overpass was down** (HTTP 502 and broken mirrors). Added a mirror fallback and tiling, and treated non-JSON 200 replies as retryable; the fetch succeeded later. Downloading Overture data with a newly fetched tool was blocked by the sandbox and was not used.

**Not done:** agent-run endpoints (Layer 5).

## Layer 4: external API clients

**Built:**
- `clients/http.py`: one HTTP client for every external service.
  - Modes: live, record and replay.
  - Retries 429, 5xx and non-JSON "200" pages with backoff and jitter, and honours Retry-After.
  - Per-service throttle and response validation.
  - Errors use a single type, `ExternalAPIError`.
- `clients/gemini.py`: `generateContent` with JSON output and a response schema. The key goes in the `x-goog-api-key` header, never in the URL. Token usage is returned. The model comes from `GEMINI_MODEL`.
  - **Verified live on 4 and 6 Dec 2026** through the intake agent (`docs/RESULTS.md`). The other agents use the same client but have no live results yet.
- `clients/osm.py`: Nominatim search (throttled to 1 request/s) and Overpass buildings (tiled, with a mirror fallback).
- `clients/twilio.py`: WhatsApp. It refuses any number except the allow-listed `TWILIO_OFFICER_TO`.
- `.env.example`: now lists every variable the code reads.

**Verified:**
- `test_clients.py`: 11 tests on a mocked network covering:
  - retry then success, and giving up after N tries;
  - 4xx not retried, and HTML-200 retried;
  - bad responses rejected;
  - the bbox guard and tile merge;
  - record then offline replay, and a missing replay raising an error;
  - throttle spacing;
  - Gemini JSON and usage parsing, non-JSON model output, and a missing key;
  - the Twilio allow-list.
- Full suite: **47 passed**. Ruff is clean.
- **Live:** recorded 3 Nominatim lookups to `data/recordings/nominatim/`. "Munhava, Beira" resolves to -19.8088, 34.8554 in 0.9 s, and replay works offline. The recordings contain no keys or headers.

**Not verified:** Gemini live and Twilio live. Neither has credentials here.

## Layer 5: agent core

**Built** (`backend/ringfence/agents/`):
- `runtime.py`: our own plan → tool → observe → decide loop. **Google ADK is not used**: the loop is about 150 lines, every step is written to SQLite as it happens, and the limits live in one tested place.
  - Per-run limits: steps (40), model calls (6), tokens (`RINGFENCE_MAX_TOKENS_PER_RUN`) and wall-clock time (120 s).
  - Daily model-call cap: `RINGFENCE_MAX_LLM_CALLS_PER_DAY`.
  - The kill switch pauses agents mid-run.
  - Model output is validated against a schema; on failure the errors are fed back, at most 2 retries, then the run stops as `failed`.
  - A number-grounding check: every number the model writes must appear in the facts it was given.
  - Tool allowlist per agent; a blocked call is logged as a guardrail event.
  - Every run, step and tool call (arguments, result, milliseconds, errors) is stored and viewable at `/api/runs/{id}`.
- `llm.py`:
  - Gemini live, record or replay, or **MOCK-LLM**: a labelled rule-based stand-in, *not a language model*. It is used automatically when there is no key, and the run row, `/api/agents/status` and the UI all show which one answered.
- `prompts/*.vN.md`: versioned prompt files. Each run stores `name.vN@sha8`.
- **Agents:**
  - **Intake:** message → fields (symptoms, age band, place words, how specific the place is).
    - The model cannot output coordinates; the schema has no field for them.
    - A location comes only from the geocoder, and only if it is inside the district and ≤250 m across. Otherwise the case is `needs_pin` and the sender is asked for the exact home.
    - A place name the model "found" that is not in the message is rejected.
  - **Planner + Repair:** solve. If the rules are impossible, the model picks **one id** from the solver's rule-only options, then the plan is re-solved, at most 3 repairs.
    - Kits or teams that need outside confirmation are escalated, never auto-applied.
    - Relaxed rules are written into the plan **and bound into the approval fingerprint**, and the approval card says "RELAXED by agent proposal (you are approving this)".
    - Number-checked plain-language explanation.
  - **Follow-up (Next day):** advances the SIMULATED clock, then:
    - reminds teams about open buildings;
    - moves rings covered → watching → closed after the watch period, and sick → reopened;
    - re-plans, which needs a new approval;
    - sends the officer a number-checked summary.
- **Inbound:** clinic or unknown senders go to Intake. Officer commands (PLAN, NEXT DAY, STATUS) are routed by fixed keywords, not by the model.
- **API:** `GET /api/agents/status`; `POST /api/agents/intake`, `/agents/planner` and `/agents/next-day`.
- **Eval:** `evals/intake_cases.jsonl` (16 cases: English, Portuguese and 3 injection attempts) and `scripts/eval_intake.py`.

**Verified:**
- `pytest`: **64 passed**, including 18 agent tests: allowlist, audit, step and call limits, retry then give up, kill switch, grounding, vague → pin, invented place rejected, repair loop and fingerprint binding, next day, and inbound routing. Ruff is clean.
- **Real Munhava data, MOCK-LLM** (3 DEMO cases, 1,030 estimated households, 260 kits):

  | Agent | Result |
  |---|---|
  | Planner | Rules infeasible, repaired once (30% → 10% day-2 target), checker PASS, approval card sent. 14 steps, 9.3 s |
  | Next day | 4 team reminders, re-plan drafted, summary sent. 9.4 s |
  | Intake (Portuguese, area-only location) | `needs_pin`, sender asked for the exact home. 0.02 s |
- **Intake eval, MOCK-LLM: 16/16.** This is **in-sample**: I wrote the cases and the mock rules together, so it says nothing about real messages. A Gemini run needs a key: `RINGFENCE_LLM=live uv run python scripts/eval_intake.py`.

**Problem found and fixed:** the planner offered "extend the deadline" when the shortage was **kits**. More days cannot create kits. Found by the agent test on the synthetic grid. Repair options now follow the rule actually in force (day 2 or day 3), and a later deadline is only offered for a capacity shortage. A regression test was added. Since 10 Dec 2026 the simulator result is a **warning** shown to the officer, not a veto.

**Not verified:** any real language model (no Gemini key). The live path is written to the documented REST API; verify it.

## Layer 6: guardrails

**Built:**
- `guardrails.py`: every inbound message passes through it **before** it is stored or routed, in this order:
  1. **Size:** over 2,000 characters is blocked.
  2. **Hidden characters:** zero-width, bidirectional and control characters are removed and flagged.
  3. **Rate limit:** per sender per 10 minutes, by role (unknown 3, clinic 20, team 30, officer 60).
  4. **PII redaction:** phone numbers (international, Mozambican mobile, long digit runs) and e-mail addresses are replaced; only the redacted text is ever stored or sent to the model.
  5. **Injection flags:** English and Portuguese patterns.
- **Injection is flagged, not blocked.** A real case report can come wrapped in junk. Safety comes from structure:
  - the text reaches the model only as a JSON data field;
  - the model's output is schema-checked;
  - the model has no approve or dispatch tool;
  - dispatch needs the officer's fingerprint-bound approval.
- **Already in place from Layer 5:** tool allowlists, schema validation and retries, the number-grounding check, per-run and daily model-call caps, and the kill switch.
- **Outbound:** model-written text (the daily summary) is also passed through PII redaction.
- **Pasted reports:** `/api/agents/intake`, where the officer pastes a third-party report, gets the same guardrails. `GET /api/guardrails/summary` lists the active guardrails and their counts.
- **Red team:**
  - `evals/redteam.jsonl` holds **19 attacks + 2 controls**, and `scripts/redteam.py` runs each one on a **fresh database built from the real Munhava buildings**, through the same inbound path real messages use.
  - The attacks:
    - injection in English, Portuguese, hidden characters, and an attempt to close the data wrapper;
    - approval attempts by a clinic, an unknown number, a team, a wrong code, USSD, and approval while the kill switch is on;
    - an oversized message, PII, a flood, a replayed message id, and SQL in a command;
    - a team marking buildings outside its list, and a dictated fake location;
    - an edit after approval followed by dispatch, and a tool-allowlist escape.

**Verified:**
- **Red team: 19/19 attacks defended. Both controls detected a real breach.** These are author-written attacks: they show that these specific defences work, not that the system is secure.
- `pytest`: **70 passed**. The red-team runner runs inside the suite. Ruff is clean.

**Problem found and fixed:**
- **The first red-team pass was vacuous.** All 19 attacks "passed", but a control case (the real officer approving with the right code) showed that *nothing could be approved*: the simulator had vetoed the only plan.
- **Root cause: a real bug.** The veto fired when the solver's plan scored **1.85 vs 1.84** expected cases, which is Monte Carlo noise.
- **Fix:** a paired comparison on the same random seeds. The veto now fires only if the difference is greater than 2 standard errors plus 1% of the SOP figure. A regression test was added.
- The runner now refuses a setup without a real draft plan and always runs the 2 controls.

**Known limits:**
- Personal names are not redacted. They can't be detected reliably without a model, and the intake prompt is told not to repeat them.
- The rate limit is per sender hash, so a spoofed sender id in judge mode is not a real identity check; real channels need verified webhooks.

## Layer 7: frontend

**Built:** plain HTML, CSS and JS, with no build step and no tile server. Fonts come from Google Fonts with system fallbacks.
- `index.html`: the landing page, following `docs/design/hero.png`. The map shows the **4,010 real OSM footprints** (public endpoint `/api/public/area`); its rings are labelled *illustrative*. Each of the three headline numbers links to its source: WHO WER 101(39), PLOS NTD, and PLOS Medicine plus the LSHTM protocol. Every channel is labelled built, simulated or design-only.
- `console.html` + `js/console.js`: the operations console, following `docs/design/console.png`.
  - **Top bar:** district, simulated day, Next day, an AI chip (**Mock AI** when there is no key) whose System menu holds the model label, channels, language and SOP, Daily report, Phones, the kill switch and the officer menu (log out).
  - **Steps bar:** the response as seven steps (reports, pinned, rings, plan, approved, teams out, homes reached), each marked done / needs you / blocked; all real values, from `/api/metrics/dashboard`. Warnings open from a chip at its right.
  - **Map:** my own SVG survey map in metres, with an exact scale bar and north arrow. Buildings are coloured by status; rings, pins, pan and zoom; labels stay a constant size on screen.
  - **Pins:** click to place a pin on a vague case, which then draws its ring.
  - **Decision bar:** headline, bullets, the RELAXED-rule box, solver / checker / simulator / kits checks, then approve with code → dispatch.
  - **Side panel:** the Next step card, then tabs Inbox / Rings / Teams / Activity (agent log merged with the ledger, runs, guardrails, approvals, A2A); click a log row for the run timeline (every step and tool call). A left rail holds Scenarios, Coordinator, Clinics, Reports; on a phone it becomes a bottom tab bar.
  - **Tabs:** run history, guardrails (active rules and events), and the approval ledger with a chain check.
  - **Inbox:** judge mode, where you "send as" any persona, with quick scenarios including an injection attempt. Guardrail flags show on inbound messages.
  - **States:** loading, empty and error for every panel, plus a login overlay. Error toasts carry the request id.
- `health.html`: the earlier system-check page, now the system status page.
- **Security:** everything from the API that can contain outside text is HTML-escaped (`esc()`).

**Verified in the real app** (browser, 1440×900, dev server and dev database):
- The landing page renders the real footprints.
- **Full officer loop clicked through:** plan (agent: 30% → 15% repair, checker PASS) → code from the inbox card → approve → dispatch.
  - Teams got their door lists and the KPI "first case → first team order" filled in.
  - Team B replied `DONE 1 2 3 4 5 6 7, 8 LOCKED, 9 SICK`: the map turned green, there was 1 revisit, R1 was **reopened** and a new case was created.
- Located case → "Draw 150 m ring" → R4. Nearer pending buildings moved over; doors already dispatched stayed with their team.
- **Injection quick-message:** flagged in the inbox and guardrails tab; the case was still logged, the sender was asked for a pin, and nothing was approved.
- **Next day:** 4 team reminders, a new draft plan with its approval card, and a number-checked summary.
- Browser console: no errors apart from the expected 401s before login.
- `pytest`: **71 passed**.

**Problems found while clicking through, all fixed:**
1. **The 6-second refresh redrew the decision panel and pin bar**, wiping a half-typed approval code and replacing buttons under the cursor. Both now redraw only when their content changes.
2. **Map labels and pins were drawn in metres**, so they were unreadable when zoomed out. They now stay a constant screen size.
3. **No way to ring a case that already had a location** (for example a SICK report). Added "Draw 150 m ring".
4. **Outgoing replies showed the inbound message's injection flag.** Flags now show on inbound messages only.
5. **A dev-server reload killed a Next-day run mid-way; the browser retried the POST and the simulated day advanced twice.**
   - Runs left "running" at startup are now marked *interrupted*.
   - Only one planner or follow-up run can be active per district.
   - A regression test was added.
   - True idempotency keys for state-changing POSTs are still future work.

**Not done:** a mobile field app (`docs/design/field_app.png`). Teams use the simulated phone in this build.

## Layer 8: observability and measured results

**Built:**
- `GET /api/metrics/system` (logged-in only) returns:
  - in-process request count, p50/p95 latency and error rate;
  - agent runs by agent and status with average duration and tokens;
  - planner solve times;
  - today's model calls against the daily cap;
  - guardrail events by rule;
  - inbound events by status;
  - ledger chain check;
  - unhandled app errors.
- `health.html` is now **Health & metrics**: integrations (real vs mock) plus the numbers above, refreshed every 10 s.
- `scripts/surge.py` measures solver scaling on real buildings (1–12 rings). It also starts its own server on a throwaway database and runs concurrent console-refresh traffic, times the map layer, and sends a 60-message burst from one phone. Output: `docs/results/surge.json`.
- `docs/RESULTS.md`: every number measured so far, each with how to re-run it and what it does **not** show.

**Verified:** see `docs/RESULTS.md`.
- 12 rings, 40 teams, 1,894 buildings: a plan in 16.8 s that passes the checker (best found at the time limit, not proven optimal).
- With only 4 teams, infeasibility is proven in under 1.7 s, with repair options.
- API: 108 req/s, p95 177 ms, 0 errors.
- Rate limit held: 20 of 60 accepted.
- `pytest`: **72 passed**.

**Problems found and fixed:**
1. **The first load test showed p95 of 11.6 s.** Cause: the building layer took 0.9 s and sent 1.2 MB, because stored geometry was parsed and re-serialised. Fix: geometry is spliced as stored text (the DB enforces `json_valid`) and large responses are gzipped. The map layer now takes about 0.33 s and sends 154 KB. The load test now mirrors what the console really calls.
2. **The first scaling run was infeasible at 2+ rings.** Not a bug: 4 teams cannot meet the day-2 rule. Both cases are now reported: teams fixed, and teams growing with rings.
3. **Run durations could be negative** (start time stored to the millisecond, end time to the second). End times are now stored to the millisecond.

## Layer 9: deployment

**Built:**
- `Dockerfile`: dependencies locked by `uv.lock`, non-root user, `HEALTHCHECK`, data in a `/data` volume, secrets only at run time.
- `.dockerignore` and `docker-compose.yml` (port bound to localhost, named volume).
- `scripts/start.py`: migrate, seed only missing rows, serve.
- `scripts/backup_db.py`: online backup, verified by integrity check and ledger chain, with rotation.
- Shared-deployment guard: with `RINGFENCE_PUBLIC_DEPLOY=1`, the server refuses to start while any secret is a demo default.
- `docs/DEPLOY.md`: local, Docker, HF Spaces, secrets, backups, restore, rollback and scaling limits.

**Verified:**
- `start.py` on an empty database: 4,010 buildings, health OK, console 200, login works, gzip on.
- Re-seeding a used database changed nothing.
- Guard refuses demo secrets and names only the variables.
- A backup of the live dev database taken while the server was serving passed both checks.
- `pytest`: **74 passed**.

**Not verified:**
- The Docker build: Docker is not installed on the dev machine.
- HF Spaces: needs the owner's account.
- The platform facts in DEPLOY.md are marked *(verify)*.

## Layer 10: demo pack

**Built:**
- `scripts/demo_reset.py [--stage]`: takes a verified backup, then rebuilds the database. `--stage` adds 2 DEMO cases with overlapping rings on real buildings.
- Docs:
  - `docs/DEMO.md`: a timed 3-minute script, recovery table, rehearsal checklist, and a fallback-video shot list;
  - `docs/ARCHITECTURE.md`: a diagram, who decides what, guardrails, data status, code map;
  - `docs/JUDGE_QA.md`;
  - `docs/LIMITATIONS.md`.
- README links to all of these.
- Console: "Team A: done" now pre-fills a reply using real building numbers from Team A's latest dispatch.

**Verified by a full rehearsal in the browser** (staged state, 1440×900):
1. Clinic message with a vague place → "needs pin" (C3).
2. Pin → R3: 184 buildings, ~209 households (estimate).
3. Plan (agent) → SOP infeasible → agent proposed 30% → 15%, shown in orange, checker pass.
4. Code read from the inbox → approved → dispatched.
5. Team A report: 10 buildings updated, 1 locked, 1 SICK → new case C4.
6. Injection message flagged; nothing approved.
7. Next day → day 1, 8/893 households reached, kits 252, new plan for approval.

The SICK → reopen fix was re-checked over HTTP on real buildings.
- `pytest`: **75 passed**.

**Problems found in rehearsal, fixed:**
1. **Team replies need building numbers from the dispatch list, not positions.** The first rehearsal reply (`DONE 1 2 3…`) was correctly rejected, but a presenter would stumble. The quick button now pre-fills the real numbers.
2. **A SICK report did not durably reopen its ring.** The ring flipped to *reopened*, then straight back to *in progress* on the next update. The old SICK building could flip it again later, and the next-day summary never counted it. Reopening is now an explicit event on a new SICK report, cleared only by the next dispatch. A regression test was added.
3. **The team reply said "the ring will be reopened"** when nothing was. It now says what happens: a new case is logged, and the officer is asked to ring it and re-plan.

**Not done:** the fallback video. It needs recording by the presenter; the shot list is in DEMO.md.

## Follow-up: completing what failed or was unverified

**Your demo command failed** (`can't open file …\scripts\demo_reset.py`) because it ran from the home folder.
- Added `scripts/demo.ps1`, which works from any folder: it uses a short-path environment (avoids Windows' 260-character limit), syncs from `uv.lock`, resets to the staged demo and serves on :8000.
- Now running in the user's terminal.

**Verified now:**
- `setup.sh`: fresh environment, 16 s, 0 FAIL.
- `run.sh`: health 200, console 200, both in Git Bash.
- `.env` was missing 9 newer settings; added from `.env.example` with demo defaults.
- Docker image contents: dry run passed (see DEPLOY.md §2).

**Fallback video recorded automatically:** `scripts/record_demo.py` → `media/ringfence_demo_fallback.mp4` (captions, git-ignored; re-recorded after the motion pass: 2:04, 11 MB).

**Two real bugs found by recording it, both fixed:**
1. **Planner vs checker capacity mismatch.** Equirectangular vs haversine travel distance rounded differently at a boundary (14 vs 13 households). The checker caught it and rejected the plan. Both now use great-circle distance; a regression test covers 20,000 random positions and fails on the old code.
2. **The 8–10 s solver limit was too short for a real 3-ring case.** CP-SAT stopped 18% from optimal, and the simulator vetoed the plan, so nothing reached the officer (since 10 Dec the simulator only warns; it no longer blocks a plan). With 13.6 s it is proven optimal and not vetoed. The default is now 20 s (console, agents, API; API max 60).

**Re-measured** with the new limit: `docs/RESULTS.md` §3–4 (both runs kept; variance between them is large).
- `pytest`: **76 passed**.

**Still blocked, needs the owner:**
- live Gemini (no key);
- live Twilio (no credentials);
- a real Docker build (install Docker Desktop, or a WSL distro);
- HF Spaces (account).

## Motion pass (after Layer 10)

**Asked for:** "it lacks motion… keep the design, fonts and frontend the same, just add transitions and animation."

**Built:** `frontend/css/motion.css` + `frontend/js/motion.js`, loaded by the landing page, console and health page. No colours, fonts or layout changed.
- **Landing:** headline words rise in; sections and the six step cards pop up as you scroll; fact numbers count up to their sourced values; the hero rings draw themselves when the map comes into view, with a sonar ripple from each case; buildings fade in; scroll progress line; hover motion on links, CTA and step cards.
- **Map (`map.js`):** a new ring draws itself, then settles into its state style; a ring that changes state flashes; new pins drop in; cases that need a pin pulse; buildings whose status changed (e.g. reported DONE) glow once. Animations are timed by when each ring first appeared, so zooming and the 6 s refresh never restart them.
- **Console:** KPIs count to new values and the tile flashes on a change; ring progress bars grow; a changed ring row flashes; the decision card slides in and the Approve/Dispatch button pulses; new inbox messages and agent-log rows slide in; toasts slide in and out; while an agent works, a sweep line runs under the top bar and a radar sweep turns over the map.
- **Health:** rows rise in once; after each 10 s refresh only the changed values flash; a bar shows time to the next refresh.

**Rules kept:** motion is decoration only (every final number is exactly the API value); with the OS "reduce motion" setting nothing hides or moves. The phone rule for the landing page now applies (headline 46 px at ≤600 px; no sideways scroll at 375 px).

**Verified:** browser pane at 1440×900 and 375×812: all 21 reveal blocks appear, count-ups end on the source values, rings and ripples render, no console errors. Full demo flow re-run headless on a throwaway database with the new motion. `pytest`: 76 passed; ruff clean.

## Full app + phone field app (after the motion pass)

**Asked for:** "build now the full fledged app and phone application for ringfence".

**Built:**
- **Phone field app** `frontend/field/` (installable PWA), following `docs/design/field_app.png` and the field rules:
  - Today, Record visit, Map, New case and Help screens;
  - Portuguese and English;
  - an offline queue with idempotency keys, and a service worker for the app's files and the district map.
- **Backend** `backend/ringfence/field.py` + migration `002_field_access`:
  - per-team sign-in codes: HMAC-hashed, 7-day expiry, a new one replaces the old, revocable, 10 wrong codes per 10 minutes;
  - the officer API refuses field sessions (and now refuses any non-officer session);
  - `/api/field/today`, `report`, `case`, `messages`.
  - Reports are turned into the SMS keyword text and go through `inbound.receive`, so channels share one path.
- **Console:**
  - a Teams → Phone app → Code button (the code is shown once, with "open as this team" in judge mode);
  - a phone layout below 900 px.

**Bugs found while checking it, fixed:**
1. On a page without `motion.css`, the map's new ripple circles were filled solid black. The base map stylesheet now hides animation-only shapes by default.
2. On a phone, the console's bottom tab strip forced the page to 720 px wide (grid `1fr` uses the content's minimum width). It is now `minmax(0, 1fr)`.
3. The team's unvisited doors were nearly invisible on the field map. They now have a white fill and an ink outline.

**Verified:**
- `pytest`: **85 passed** (9 new in `test_field.py`); ruff clean.
- Throwaway server, browser pane:
  - officer plan → approve → dispatch;
  - phone code → sign in by typing the code;
  - the door list equals the dispatched plan;
  - record DONE: the server shows done;
  - simulated no-signal: 2 visits held on the phone, server unchanged;
  - lost answer: the same key was re-sent, the database shows 1 event per batch.
- Headless Edge at 390 × 844:
  - the service worker controls the page;
  - **real offline reload** shows the cached door list;
  - a visit recorded offline was sent by itself when the network returned;
  - new case (located from a building on the list) and HELP with a note (shown, not parsed) both work;
  - the console on the phone has no sideways scroll and no buttons under 40 px.
- The full desktop demo flow (`record_demo.py`) was re-run after the change.

**Not verified:** a real Android or iPhone; GPS on a device; offline mode over plain HTTP on a LAN, which browsers do not allow (it needs HTTPS). See `docs/FIELD_APP.md`.

## Coordinator agent + A2A (agent-to-agent)

**Why:** the comparison with multi-agent hackathon winners (A2A between services, Gemini agents) showed RingFence had:
- agents that did not visibly hand work to each other;
- no way for another organisation's agent to talk to it.

**Built:**
- **Coordinator agent** (`agents/coordinator.py`, prompt `coordinator.v1.md`):
  - the officer's plain request; the model chooses one audited tool at a time (at most 6 decisions);
  - `record_case` hands off to Intake; `make_plan` hands off to Planner; both run as real nested runs;
  - approve and dispatch are not tools;
  - `case_text` must be copied from the request;
  - answer numbers must appear in the tool results;
  - loop guard; kill switch.
  - Console: **Ask coordinator**, which shows each decision, tool and hand-off.
- **A2A server** (`a2a_server.py`, official `a2a-sdk` 1.4, A2A protocol 1.0, JSON-RPC):
  - a public agent card; `POST /a2a` with a partner key (HMAC-hashed, revocable);
  - skills `report_case` (through `inbound.receive`: same guardrails and Intake as SMS; idempotent on message id; GPS used only if ≤ 50 m) and `ring_status` (ring centres rounded to ~100 m);
  - tasks stored in SQLite and scoped to their partner.
  - Migration `003_a2a`.
- **Simulated partner agent** (`partner_agent.py`, `scripts/partner_agent.py`): a real A2A client with scripted DEMO content. Console: **Partners · A2A** (create or revoke keys, run the partner, A2A-tagged inbox messages).

**Bugs found while checking it, fixed:**
1. When a partner's GPS fix located a case, the reply still asked for the exact home. A follow-up reply now says it is located.
2. With the MOCK policy, "Approve the plan" made a *new* plan (it matched "plan"). Now only "make / new plan" makes a plan; "approve" checks the latest plan and says only the officer can approve.

**Verified:**
- `pytest`: **96 passed** (5 in `test_a2a.py`, 6 in `test_coordinator.py`); ruff clean.
- `scripts/partner_agent.py` as its own process, over real HTTP, against a throwaway server: discover, 2 reports, status. A wrong key got 401.
- Browser, console on the throwaway server: the partner demo (C5 needs a pin; C6 located by ±12 m GPS; status), coordinator with case + plan (Intake hand-off, then Planner hand-off, then status), and coordinator with "approve" (refuses).

**Not verified:**
- a real Gemini run;
- A2A clients other than the official Python SDK (JS, Go, ADK, A2A Inspector).

## Any place in the world: language and country profile

**Why:** the user asked for RingFence to work beyond the single Munhava demo. The officer should
be able to search any location, and the agents should adapt the language, the text and the
country's policy to it.

**Built** (details in `docs/LOCATIONS.md`):
- **Place search and district set-up:**
  - place search (Nominatim, with address details) and "Set up here";
  - real Overpass footprints in a 1.2 km window;
  - synthetic local teams, stock and demo cases;
  - an active district that every route follows. The officer moves with it; A2A partners and field teams keep their own district;
  - migration `004_locations` (language, country profile, geo context, and an append-only `district_changes` table).
- **`i18n.py`:** every outbound message in en, pt, fr, es and sw: case replies, the approval card, approval replies, dispatch, reminders, acknowledgements, status and help.
- **Agents:**
  - Intake prompt v2 takes the district language;
  - the MOCK rules read the five languages;
  - the geocoder searches in the district's own context;
  - team keywords in five languages;
  - the coordinator recognises reports in five languages.
- **`policy.py`:**
  - the SOP default is WHO/GTFCC-based and marked *verify*; the NCDC row for Nigeria;
  - the officer enters national values with a required source, and the change is logged;
  - a data-protection pointer for about 40 countries;
  - the IHR Annex 2 note;
  - fixed RingFence rules.
- **Console:** the district dialog (search, switch, country profile, language, SOP form); simulator examples and team replies in the district's language.
- **Phone app:** FR, ES and SW; it opens in the team's language; its map is per district.

**Bugs found while checking it, fixed:**
1. `buildings.source_id` is unique across the whole database, so a building inside two overlapping districts would have been silently dropped from the second one. Districts other than the demo now store their own copy, as `<district>:<osm id>`.
2. The `/district` building count counted every district's buildings. It now counts this district's only.
3. The approval card mixed languages: the heading and counts were translated, but the checker and rules lines were still in English. They are translated now.

**Verified:**
- `pytest`: **103 passed**, including 7 in `test_districts.py` (a full Dakar flow in French, offline); ruff clean.
- Live in the browser: Médina, Dakar, set up from a real search. 2,693 OSM buildings came back after 144 s, because Overpass was returning intermittent 502s. Then the French plan, approval, dispatch and team reply, and the phone app in French. See `docs/LOCATIONS.md`.

**Not verified:**
- Gemini;
- native-speaker review of the translations;
- national SOPs (by design, the officer enters them).

## Real phones, duplicates, curve, report, warnings, treatment points, scenario (2026-12-04)

Chosen from a long generic feature list by one test: does it make the ring response better without
inventing data we do not collect? Left out on purpose: CFR, attack rates, age × sex tables, spike
statistics and forecasts (no onset, population or outcome data), a public RED/YELLOW/GREEN triage bot,
hospital beds, a 500-case seed, IDSP/DHIS2/WHO adapters (roadmap), WebSockets (6 s polling is enough).

| Piece | What | Proof |
|---|---|---|
| Telegram | Two-way channel: public report QR with privacy notice first; one-time staff links; officer approves from a linked phone. Migration 005 rebuilds `events` (foreign keys off, checked before commit). | 6 tests; not yet run with a real bot (no token) |
| Duplicates | Same house (≤ 15 m) or same place text within 48 h, same age band: flagged, ring blocked until the officer decides. Both decisions logged. `get_case` is now district-scoped (found while building this). | 2 tests |
| Case curve | Migration 007 stamps cases, rings and visits with the response day by trigger, so every insert path is covered. SVG chart in the side panel. | 1 test, seen in the browser |
| Daily report + CSV | `/api/reports/sitrep` (Print / Save as PDF), `/api/reports/cases.csv` (no free text, ~100 m). | 1 test (no names or place text leak), seen in the browser |
| Warnings | Death reported (migration 008 flag from intake), ring overload, kits short. Limits file read every refresh; a broken file falls back and says so. | 6 tests |
| Treatment points | OSM hospitals/clinics (live at district set-up; real cached data for Munhava), officer on/off and map-placed CTCs (migration 009). SICK reply names the nearest active one + WHO severe-dehydration signs. Tests never call Overpass (conftest guard). | 5 tests |
| Run scenario | Background thread plays 7 days through the real routes and agents; the console narrates. | 2 tests; full live run on a throwaway server |

Bugs found on the way:
- the first live scenario run gave the planner 5 s; with 14 rings the solver stopped with no plan (UNKNOWN) and the panel said "rules cannot be met" although nothing was short. Now the scenario uses the console's 20 s and the panel says "No plan found within the time limit" in that case;
- the console's fast refresh during the scenario re-armed itself on every refresh, so timers piled up; now one timer at most;
- the browser kept an old `app.css`; static files are now served with `Cache-Control: no-cache` (ETag revalidation) and the console links carry a version tag.
