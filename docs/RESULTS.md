# RingFence: measured results

Every number on this page was produced by a script in this repo on one developer laptop
(Windows 11, Python 3.13, 8 logical CPUs), on 2026-12-03. Nothing is estimated or projected.
Each section says how to re-run it and what the number does **not** show.

**Data honesty:** buildings are **real** OpenStreetMap footprints of Munhava, Beira (4,010 after
removing slivers). Cases, teams, phones and kit stock are **synthetic**. Sections 2-5 and 7 ran on
**MOCK-LLM** (rule-based, not an LLM). Section 6 also has a **live** run on Google `gemini-2.5-flash`
(2026-12-04). The simulator is
**SIMULATED and UNCALIBRATED**: it compares plans with each other, not with reality.

## 1. Tests

| What | Result | Re-run |
|---|---|---|
| Automated tests (API, planner, checker, approvals, agents, guardrails, clients, deploy guard, backups, Telegram, reports, warnings, scenario) | **158 passed** (2026-12-06, after the solver proof, model fallback and API split; 139 on 2026-12-05, 76 on 2026-12-03) | `uv run pytest` |
| End-to-end check in real Edge: full officer flow, phone app sign-in, 4 pages at 375/768/1280 px, browser console | **18/18 steps, 0 console errors or warnings** (2026-12-05, MOCK-LLM) | `python scripts/e2e_check.py` (TESTING.md) |
| Lint | clean | `uv run ruff check backend scripts` |

## 2. Planner on real buildings (Layer 3)

3 synthetic cases on real Munhava buildings: 611 buildings, about 849 estimated households,
260 kits, 4 teams.

| Situation | Result |
|---|---|
| SOP rule "30% of households by day 2" | **Infeasible, proven in 1.3 s.** Capacity is 150 households by day 2; 252 needed. Repair options offered: lower to 15%, or borrow teams |
| After the officer-visible repair (15%) | **Optimal in 5.0 s.** The independent checker passes the plan. All three baselines (greedy, first-come-first-served, SOP split) break at least one SOP rule |
| Simulator (SIMULATED, UNCALIBRATED) | Toy-model score ("expected cases" in the code; lower is better; not a forecast): planner 7.60, SOP split 7.68, greedy 7.92, FCFS 8.05, no action 8.78. Differences are small and inside a toy model: **not evidence of real-world benefit** |

## 3. Solver scaling during a surge

`uv run python scripts/surge.py` writes `docs/results/surge.json`. Synthetic cases are placed on
real buildings at least 320 m apart (fixed seed). Kit stock is set very high so the time measures
the solver, not a shortage. Wall time includes CP-SAT, three baselines and the independent checker.

**a) Teams grow with rings** (4 seeded teams + 3 synthetic surge teams per ring). Solver time limit 20 s
(raised from 10 s; see "Problem found" below). Latest run:

| Open rings | Teams | Buildings to visit | CP-SAT status | Checker | Wall time |
|---|---|---|---|---|---|
| 1 | 7 | 294 | OPTIMAL | pass | 0.6 s |
| 2 | 10 | 637 | OPTIMAL | pass | 2.1 s |
| 4 | 16 | 982 | OPTIMAL | pass | 8.8 s |
| 8 | 28 | 1,607 | FEASIBLE | pass | 22.1 s |
| 12 | 40 | 1,894 | FEASIBLE | pass | 24.9 s |

From 8 rings, CP-SAT hits its time limit and returns its best plan, **not a proven optimum**. Every
plan passed the independent checker. About 25 s at 12 rings is fine for a plan made once or twice a day.
The earlier run with a 10 s limit (same day, same laptop): 1.2 / 4.0 / 12.4 / 14.4 / 16.8 s, with FEASIBLE from 4 rings.

**b) Teams fixed at 4:** at 2 or more rings the SOP target cannot be met. The planner **proves
infeasibility in 0.2–0.7 s** (0.7–1.7 s in the earlier run) and offers 2 repair options each time,
instead of silently producing a plan that breaks the rules.

**Problem found while recording the demo video, fixed:** on a real 3-ring case (728 buildings), the
10 s limit stopped CP-SAT 18% short of optimal. The simulator then (correctly) vetoed that plan as
worse than the SOP split, so no plan reached the officer. With 13.6 s the same case solves to proven
optimal: score 94,732 vs 77,278, and 8.32 simulated expected cases vs 8.43 for the SOP split, so no veto.
The default limit is now 20 s.

**Second problem found in the same recording, fixed:** the planner and the checker measured team travel
with different distance formulas. At a rounding boundary the planner gave a team 1 extra household of
capacity (14 vs 13). The checker caught it and the plan was rejected, so nothing wrong was sent. Both
now use great-circle distance. The regression test compares them at 20,000 random positions.

## 4. API under load

The same script starts its own server on a throwaway database (never the demo DB). It uses 1 uvicorn
worker and SQLite in WAL mode.

| Test | Result |
|---|---|
| 800 requests, 16 at a time. These are the 8 calls one console makes every 6 s | **213 req/s**, client p50 72 ms, p95 93 ms, **0 errors** (all 200) |
| Server-side view of the same run | p50 53.0 ms, p95 70.0 ms, 0 × 5xx |
| Map layer (3,949 buildings in view, gzip) | 154 KB, **139–187 ms** each (5 runs) |
| Burst: 60 case reports from one clinic phone | **20 accepted, 40 blocked** by the rate limit (20 per 10 min for a clinic). The flood did not reach the planner |

**Run-to-run variance is large on this laptop.** The earlier run the same day measured 108 req/s,
p95 177 ms, and a map layer of 323–349 ms. The cause was not isolated (other programs were running during that run). Plan for the
**lower** figure: one worker kept up with the refresh traffic of about 80 open consoles
(108 ÷ (8 calls / 6 s)). That is a capacity hint, not a production benchmark. Problem found and
fixed during the first run: the map layer took 0.9 s and sent 1.2 MB, because stored geometry was parsed
and re-serialised. Geometry is now spliced in as stored text (the database enforces `json_valid`),
and responses over 2 KB are gzipped.

## 5. Agents

Run end-to-end on real buildings with MOCK-LLM (Layer 5):

| Run | Result |
|---|---|
| Planner agent, SOP infeasible | Proposed "day-2 target 30% → 10%", re-planned, checker PASS. 14 steps, 9.3 s. The relaxed rule is printed on the approval card ("RELAXED by agent proposal (you are approving this)") and is part of the approval fingerprint |
| Next-day agent | Advanced the clock, sent 4 reminders, re-planned. 9.4 s |
| Intake agent, Portuguese message with a vague location | Case stored as **needs pin**, no guessed coordinates. 0.02 s |

## 6. Intake extraction eval

`uv run python scripts/eval_intake.py` writes `docs/results/intake_eval_<mode>.json`.

| Run | Cases passed | Field accuracy | File |
|---|---|---|---|
| MOCK-LLM (rule-based, **not** a language model) | 16/16 | 100% | `intake_eval_mock.json` |
| **Gemini `gemini-2.5-flash`, live** (2026-12-04, 79 s) | **15/16** | **98.2%** | `intake_eval_live.json` |

The one live miss, `en-04` ("…behind the church on Rua da Munhava"): Gemini called the
location a **landmark**, where the case expects **street**. Either reading is defensible. The
expectation was left as written; it was not changed to fit the model. All three
prompt-injection cases passed live, and every output was schema-valid.

Caveat: the 16 cases were written by the author, and the mock rules were written alongside them, so
the mock score is **in-sample**. Neither score is a field accuracy on real messages.

### Held-out test (40 new cases, written after the prompt was frozen)

`uv run python scripts/eval_intake.py --heldout` writes `docs/results/intake_heldout_<mode>.json`.
The 16 cases above were written alongside the prompt and the mock rules, so they are in-sample. These 40
were written afterwards, and the prompt (`intake.v2`) was not changed after seeing the results. They
cover seven languages or mixes (English, Portuguese, French, Swahili, Spanish, Hindi in Latin letters,
SMS shorthand), messages that are not case reports, and injection attempts.

| Run | Cases passed | Field accuracy | File |
|---|---|---|---|
| MOCK-LLM (rule-based, **not** a language model) | 24/40 | 85.7% | `intake_heldout_mock.json` |
| **Gemini `gemini-2.5-flash`, live** (2026-12-06, 355 s) | **35/36 scored** | **99.3%** | `intake_heldout_live.json` |

- **4 live cases were not scored.** Gemini's free tier answered HTTP 503 (overloaded) after retries.
  They are listed in the file as API errors. They are counted neither as passes nor as failures.
- **The one live miss, `h-mix-04`** ("…a child 1 year has watery diarrhoea at home"): Gemini gave the
  location "home" and called it a **building**, but the message gives no place at all. This is the
  kind of mistake that matters, because a vague place should become "needs a pin". We left it as a
  failure and did not change the case.
- The mock's 24/40 shows the rule-based stand-in is much weaker on unseen messages than its 16/16
  in-sample score suggests.
- An earlier live run the same day was stopped by the free-tier rate limit (HTTP 429), and its failures
  were API errors, not model answers. The script now waits 6.5 s between calls, retries 429s, and does
  not score API errors.

Caveat: these cases are still written by us, not real messages from the field. This is not a
field-validated accuracy.

## 7. Red team

`uv run python scripts/redteam.py` writes `docs/results/redteam.json`.

**19/19 attacks defended, and 2/2 controls behaved normally.** Each attack runs against a fresh
database built from the real buildings. The attacks covered:
- prompt injection (English, Portuguese, zero-width characters, escaping the data wrapper, dictating a fake location);
- approval attempts from the wrong role, the wrong channel (USSD) or with a wrong code;
- approval while the kill switch is on;
- dispatch after the plan facts were edited;
- a replayed message id;
- SQL injection in a command;
- a team reporting buildings not on its list;
- an agent calling a tool outside its allowlist;
- oversized messages;
- phone numbers and e-mails in a report;
- flooding from one number.
Caveat: the attacks are author-written. Passing shows these specific defences work, **not** that
the system is secure.

## What has NOT been measured

- Live-LLM accuracy beyond the 16-case intake eval (§6); live latency and cost of the other agents; the red team against a live model (§7 ran on MOCK-LLM).
- Real WhatsApp or SMS delivery: the channels are simulated unless Twilio keys are set, and then
  they send only to one allow-listed number.
- Any health outcome. The simulator is uncalibrated, and no real patients or teams were involved.
- Multi-worker or cloud deployment performance.
