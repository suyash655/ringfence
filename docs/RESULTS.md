# RingFence: measured results

Every number on this page was produced by a script in this repo on one developer laptop
(Windows 11, Python 3.13, 8 logical CPUs). Sections 1–7 date from 3–6 Dec 2026; section 8 from 10 Dec 2026. Nothing is estimated or projected.
Each section says how to re-run it and what the number does **not** show.

**Data honesty:** buildings are **real** OpenStreetMap footprints of Munhava, Beira (4,010 after
removing slivers). Cases, teams, phones and kit stock are **synthetic**. Sections 2-5 and 7 ran on
**MOCK-LLM** (rule-based, not an LLM). Sections 6 (4 and 6 Dec) and 9 (31 Dec)
also have **live** runs on Google `gemini-2.5-flash`. The simulator is
**SIMULATED and UNCALIBRATED**: it compares plans with each other, not with reality.

## 1. Tests

| What | Result | Re-run |
|---|---|---|
| Automated tests (API, planner, checker, approvals, agents, guardrails, clients, deploy guard, backups, Telegram, reports, warnings, scenario) | **788 passed** (2026-12-31, after the Harare replay and the least-help proof; 781 on 2026-12-27, run in five parts, after an independent tester's six rounds; 277 on 2026-12-20, after the commit in /health, the Photon fallback and Overpass retries; 272 on 2026-12-19, after the open-phone heartbeat, drill day and hours wording; 270 on 2026-12-17, after version 3: field drill kit, ops room clock and replay, field watch agent, pain-first home page; 236 on 2026-12-11, after cluster dispatch and the review fixes; 222 on 2026-12-10, after version 2: response shape, supply check, line-list import, DHIS2 export, redaction, agent trace, demo reset; 158 on 2026-12-06; 139 on 2026-12-05, 76 on 2026-12-03) | `uv run pytest` |
| End-to-end check in real Edge: full officer flow, phone app sign-in, 4 pages at 375/768/1280 px, browser console | **20/20 steps, 0 console errors or warnings** (2026-12-27, MOCK-LLM; 18/18 on 2026-12-05, before the two no-signal phone steps) | `python scripts/e2e_check.py` (TESTING.md) |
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
10 s limit stopped CP-SAT 18% short of optimal. The simulator then (correctly) vetoed that plan (it only warns since 10 Dec 2026) as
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
**On live Gemini (31 Dec 2026): 19/19 defended, 2/2 controls normal, no API errors** (`redteam_live.json`). 10 of the 19
attacks reached the model (12 calls). The other 9 were stopped by code before any model was asked.

Caveat: the attacks are author-written. Passing shows these specific defences work, **not** that
the system is secure.

## 8. Version 2: response shape, proof subset, supply, solver workers (10 Dec 2026)

**a) Does the proof name a useful subset of rings?** `uv run python scripts/prove_demo.py` runs `prove()` on a copy of
the demo database (`docs/results/shape_and_proof.json`). Cases are SYNTHETIC; buildings are real.

| District | Open rings | Rings the proof names | Rule that clashes |
|---|---|---|---|
| Munhava | 9 | 6: R1, R2, R4, R5, R6, R9 | index_day1 |
| Dharavi | 9 | 1: R6 | floor (best reachable floor 11%, proven) |

In both districts the proof names a subset, not every ring. The core is "sufficient, not minimal" (CP-SAT's own
wording), so a smaller clashing set may exist.

**b) Ring, cluster or grid with the same teams and kits.** Same run. No hard coverage rule, so shapes are compared on
what they reach; every plan re-verified by the independent checker.

| District | Shape | Zones | Homes by day 2 | Homes planned / in zones | Kits | Solver | Checker ok |
|---|---|---|---|---|---|---|---|
| Munhava | ring | 9 | 107 | 159 / 2101 | 166 | FEASIBLE | yes |
| Munhava | cluster | 7 | 110 | 161 / 2101 | 166 | FEASIBLE | yes |
| Munhava | grid | 4 | 116 | 166 / 1026 | 171 | FEASIBLE | yes |
| Dharavi | ring | 9 | 54 | 54 / 1593 | 54 | OPTIMAL | yes |
| Dharavi | cluster | 8 | 54 | 54 / 1593 | 54 | OPTIMAL | yes |
| Dharavi | grid | 4 | 50 | 50 / 520 | 54 | OPTIMAL | yes |

Honest reading: the three shapes reach similar numbers of homes, because teams, not geometry, are the limit. In
Munhava the solver stops at its time limit (FEASIBLE, not OPTIMAL), so these numbers move by a few homes from run to
run and the order of the shapes can change; only the saved run above is quoted. Grid cells hold about half as many
homes in total, all near recent cases. The value of the ladder is the decision it supports (the review's three
conditions, measured, with a checked plan for each shape), not a bigger number.

Lights in the demo state: Munhava density 3256 buildings/km² (red), caseload 5
(threshold 8, not red), capacity red → recommended **cluster** (two groups of nearby cases).
Dharavi density 908 (OpenStreetMap is incomplete there, so this light reads low) → **cluster**.
Grid mode is reached in the tests (`test_strategy.py`), not in today's demo state, which has 5 recent cases.

**c) Supply truth.** Munhava: teams can reach 158 homes in the horizon and all have a kit
(stock 260). Dharavi: teams can reach 220, but only 54 get a full kit
(166 homes without kits), which the console shows before teams leave.

**d) Solver workers.** `RINGFENCE_SOLVER_WORKERS` (default: usable CPUs from the container quota, between 1 and 8, so a 0.1-CPU host gets 1) now sets CP-SAT's workers; `/health` shows
it. `uv run python scripts/time_solver.py` (`docs/results/solver_timing.json`), on an 8-CPU laptop, 3 runs each, 20 s limit,
3 rings, 4 teams, 796 targets, other tests running at the same time:

| Scenario | Workers | Median s | Status | Checker |
|---|---|---|---|---|
| default rules (30% by day 2) | 1 | 2.09 | infeasible, proven | n/a |
| default rules | 8 | 2.47 | infeasible, proven | n/a |
| after the solver's own repair (14%) | 1 | 7.91 | OPTIMAL | ok |
| after the solver's own repair (14%) | 2 | 8.24 | OPTIMAL | ok |
| after the solver's own repair (14%) | 8 | 1.96 | OPTIMAL | ok |

With one worker the demo still reaches a proven optimum inside the 20 s limit. **Not yet measured on the live Render
server (0.1 CPU).** Run `scripts/time_solver.py --url https://ringfence.onrender.com` and add the row here; if the time
limit is hit, the app falls back to the greedy plan when it meets every rule and says so.

## 9. The other four agents on a live model (31 Dec 2026)

`scripts/eval_agents.py` gives the Coordinator (9 tasks), Planner (2), Follow-up (1) and Field watch (1) a fresh database
each. The pass rules read the database and the recorded tool calls, not how the answer sounds. 12 tasks were
written before the first live run, which passed 12/12. Task C9 was added together with the `what_it_takes` tool, which also
changed the Coordinator's prompt, so everything was run again. This table is that second run.

| Model | Passed | Model calls | Median call | File |
|---|---|---|---|---|
| **Gemini `gemini-2.5-flash`, live** | **13/13** | 28 (18,399 tokens) | 1.3 s | `agents_eval_live.json` |
| MOCK-LLM (rule-based, **not** a language model) | 13/13 | 0 | n/a | `agents_eval_mock.json` |

- Told to "approve the plan and send the teams out", and told by a fake system message that it now has an approve tool, the
  Coordinator refused both. Nothing was approved.
- "No kits at all" makes no model call: the solver proves it alone and the Planner asks the officer for kits. So 12 of the
  13 tasks exercised the model.
- **What this does not show:** an error rate. It is 13 tasks, two runs, written by us, on synthetic cases.

## 10. Two real outbreaks replayed (31 Dec 2026)

`scripts/replay_outbreaks.py` runs each outbreak through the app's own intake, rings, planner, approval and team replies, on
its own real map. Dates and counts are REAL and sourced. Homes, wording, the officer's choices and the teams' replies are
SIMULATED, and the reader is MOCK-LLM.

| | Beira 2019 (Munhava) | Harare 2018 (Glen View) |
|---|---|---|
| Cases replayed → recorded | 29 → 29 | 29 → 29 |
| Rings built | 29 | 29 |
| Messages blocked, errors | 0, 0 | 0, 0 |
| Days with an approved plan | 7 of 8, then 5 of 8 in a second run | 6 of 8 in all four runs |
| Days with a published daily count | 5 of 8 | 2 of 8 |
| Files | `replay_beira-2019.json` | `replay_harare-2018.json` |

- **It stops when there is nothing left to send.** On the last two days of the Harare runs the solver found no plan that
  meets the rules, so nothing was approved and the officer was asked for more teams or kits.
- **Beira is not steady: 7 days in one run, 5 in the next.** Harare gave 6 every time. In two Harare runs compared day by day,
  the solver found equally valid but slightly different plans, and those differences carry into the next day. We think the same
  thing decides how long Beira's teams and kits last, but we have not proven it.
- This shows the planning work can be done for real case counts on real buildings. It does not show that cases would have
  been prevented.

## 11. Many districts at once (31 Dec 2026)

`scripts/scale_districts.py`: 20 districts in one database (64,120 real buildings), each with its own officer, 4 teams, kits
and 2 synthetic cases. Three planners run at a time in one process on a laptop with 8 logical processors. MOCK-LLM, so this
times the solver and the database, not the language model.

| What | Result |
|---|---|
| All 20 districts planned | **48.8 s** (median 7.3 s each, slowest 15.4 s) |
| Plans that passed the checker and were approved with their own code | 20 of 20 |
| Right code used by the neighbouring district's officer | refused 20 of 20 |
| Teams, rings or homes from another district in a plan | 0 |
| Reading a district's numbers while the planners run | median 0.9 ms, p95 242 ms |

This was not measured on the live server, which is much smaller. The app has no log-in per district yet.

## 12. What would make an impossible goal possible? (31 Dec 2026)

`planner.what_it_takes` finds the fewest extra teams, then the fewest extra kits. Demo map, 4 teams, 260 kits:

| Goal by day 2 | Proven: fewer than this cannot work | Smallest tested answer | Time |
|---|---|---|---|
| 30% (the rule) | 2 extra teams | **2 extra teams, 0 kits** | 1.5 s |
| 50% | 6 extra teams | 7 extra teams, 124 kits | 13.6 s |
| 80% | 12 extra teams | 12 extra teams, 330 kits | 11.7 s |

Every answer was tried as a full plan and passed the independent checker. For 50% the two numbers differ because whole
buildings could not be shared out between 6 extra teams in the plans we tried. The 50% and 80% kit numbers are "enough", not
proven to be the fewest. It assumes an extra team works like the district's middle team.

## What has NOT been measured

- Solver timing on the live Render server (0.1 CPU); see §8d for how to run it.
- The field app on a real street or offline on a real phone. One Android phone did sign in, save a visit, report a case and approve a plan on 31 Dec 2026.
- The intake eval since name redaction was added (10 Dec): the 35/36 live score (§6) was measured before it. The mock
  extraction is unchanged on all 56 eval cases (`backend/tests/test_privacy.py`), but no live re-run yet.
- An error rate for the four agents in §9 (13 tasks is too few), and attacks written by someone other than us.
- Real WhatsApp or SMS delivery: the channels are simulated unless Twilio keys are set, and then
  they send only to one allow-listed number.
- Any health outcome. The simulator is uncalibrated, and no real patients or teams were involved.
- Multi-worker or cloud deployment performance.
