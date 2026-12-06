# Architecture

**One sentence:** language models handle the messy text, a solver makes the plan, separate code checks
it, and a human approves the exact fingerprint before anything is sent.

```mermaid
flowchart LR
  subgraph Outside["Outside world (SIMULATED in demo)"]
    N[Clinic nurse<br/>SMS / WhatsApp]
    T[Team leaders<br/>SMS replies]
    O[District officer<br/>phone + console]
  end

  subgraph Edge["Inbound path: every message"]
    G[Guardrails<br/>size · hidden chars · rate limit<br/>PII redaction · injection flags]
    R[Router by sender role<br/>clinic / team / officer]
  end

  subgraph Agents["Agents: own loop, hard limits"]
    CO[Coordinator agent<br/>officer's plain request →<br/>one audited tool at a time]
    I[Intake agent<br/>LLM → typed case<br/>no guessed coordinates]
    P[Planner agent<br/>calls solver, proposes<br/>rule repairs]
    F[Follow-up agent<br/>next day, reminders,<br/>number-checked summary]
  end

  subgraph Core["Deterministic core: no LLM"]
    GEO[Ring builder<br/>real OSM footprints<br/>household ESTIMATES]
    S[CP-SAT planner<br/>2-stage + baselines]
    C[Independent checker<br/>shares no code with S]
    SIM[Simulator<br/>SIMULATED, uncalibrated]
    A[Approvals<br/>SHA-256 fingerprint<br/>HMAC code · policy]
    D[Dispatch gate<br/>re-checks fingerprint]
    L[(SQLite WAL<br/>hash-chained ledger<br/>audit tables)]
  end

  N --> G --> R
  T --> G
  O --> G
  R -- case report --> I --> GEO
  R -- visit report --> V[Keyword parser<br/>DONE / LOCKED / SICK] --> L
  R -- APPROVE code --> A
  O -- console --> P
  P --> S --> C --> SIM --> A
  A --> D --> T
  F --> P
  I & P & F --> L
  A & D --> L
```

## Who decides what

| Decision | Made by | Why not an LLM |
|---|---|---|
| Is this a cholera case report, and what does it say? | Intake agent (LLM; MOCK-LLM in demo) | Free text in two languages is what LLMs are good at. The output is schema-validated, and the location must appear in the message |
| Where is the case? | **The officer** drops a pin, or a geocoder hit that is ≤250 m precise and inside the district | A wrong ring sends teams to the wrong street. The agent may not invent coordinates |
| Which houses, which team, which day | CP-SAT solver | Hard rules (case home on day 1, coverage floor, kits, capacity) must hold exactly |
| Is the plan valid? | Independent checker | A second implementation catches solver or model bugs |
| Can the rules be relaxed? | The agent may **propose** a relaxation; **only the officer** can accept it, by approving the plan that shows it in orange | Relaxing an SOP is a human, accountable decision |
| Which tool runs next for an officer's plain request? | Coordinator agent (LLM; MOCK-LLM keyword policy in demo) picks from a fixed list | It can hand work to Intake and Planner, but approve / dispatch are not tools: the officer keeps them |
| Can another organisation's agent report a case? | Yes, over A2A with a partner key. It enters the same inbound path as SMS | One set of guardrails for every channel; the partner cannot approve, and sees ring centres only to ~100 m |
| Send to teams | Dispatch gate, only after approval with a code bound to the plan fingerprint | Stops "approve one thing, send another" |

## Guardrails, in order

1. **Inbound text** (`guardrails.guard_input`), in this order:
   - size limit: 2,000 characters;
   - hidden or zero-width characters removed;
   - rate limit per sender per 10 minutes (unknown 3, clinic 20, team 30, officer 60);
   - PII redaction (e-mails and phone numbers; long digit runs);
   - injection phrases are **flagged, not blocked**, so a real case report is never lost.

   Only the cleaned, redacted text is stored, including for blocked messages. Names in free text are not redacted.
2. **Agents** (`agents/runtime.py`):
   - each agent has its own tool allowlist;
   - limits per run: 40 steps, 6 model calls, a token cap and 120 s;
   - a daily model-call cap per district;
   - JSON-schema validation with at most 2 retries;
   - every number in generated text must appear in the input data. Failing output is retried; after that, explanations fall back to a fixed template and repair choices stop the run;
   - one planner or follow-up run per district at a time;
   - runs cut off by a restart are marked *interrupted*.
3. **Kill switch:** pauses every agent, approval and dispatch.
4. **Approvals:**
   - the code is an HMAC over the SHA-256 of the plan, its facts, rules and repairs;
   - an approval-strength policy applies per channel (USSD cannot approve);
   - dispatch recomputes the fingerprint.
5. **Ledger:** hash-chained, append-only, with verification at `/api/ledger/verify` and in every backup.

## Data

| Data | Status |
|---|---|
| Buildings (4,010 in Munhava, Beira) | **Real**: OpenStreetMap, ODbL, cached in `data/cache/` |
| Households per building | **Estimate** from footprint area (labelled everywhere) |
| Cases, teams, people, phones, kit stock | **Synthetic (DEMO)** |
| Geocoder responses | **Real**, recorded from Nominatim and replayed in demo mode |
| Simulator outputs | **SIMULATED, uncalibrated**: they compare plans with each other only |
| Phone numbers | Stored only as salted SHA-256 hashes |

## Code map

```
backend/ringfence/
  app.py, api.py, web.py      FastAPI app, routes, auth (one swappable dependency), request IDs, JSON logs
  inbound.py, guardrails.py   one inbound path for every channel; input/output guardrails
  agents/                     runtime (limits, audit), coordinator, intake, planner_agent, followup, llm modes, prompts/
  a2a_server.py               A2A protocol 1.0 server: agent card, partner keys, report_case / ring_status
  partner_agent.py            SIMULATED partner agent (A2A client) used by the demo button and scripts/partner_agent.py
  geo.py                      rings on real footprints
  planner.py, checker.py      CP-SAT 2-stage + baselines + diagnosis; independent checker
  sim.py                      simulator + paired comparison + veto
  approvals.py, visits.py     fingerprint/code/policy/dispatch; team reply parser + ring states
  field.py                    phone app API: hashed team sign-in codes, door list, idempotent batched reports
  db.py, migrations/          SQLite WAL, checksummed forward-only migrations, hash-chained ledger
  clients/                    Gemini + HTTP client with record/replay
frontend/                     landing, console, health (vanilla JS + SVG map, no build step)
frontend/field/               team leader's phone app (PWA: offline queue, service worker, PT/EN)
scripts/                      setup, run, start, demo_reset, backup_db, eval_intake, redteam, surge
```
