# Coordinator agent and A2A (agent-to-agent)

RingFence has five agents of its own, and one outside partner agent talks to it. Inside RingFence:
- **Coordinator**: new; takes the officer's plain-language requests;
- **Intake**: turns reports into cases;
- **Planner**: makes plans, with Repair;
- **Follow-up**: runs the next day;
- **Field watch**: warns about problems while teams are out (`docs/FIELD_WATCH.md`).

The partner agent sits outside and talks to RingFence over the **A2A protocol**: a simulated partner organisation's agent.

```
 partner agent (other org)          RingFence
 ─────────────────────────          ───────────────────────────────────────────────────────────
 reads /.well-known/agent-card.json
 POST /a2a  report_case  ───────▶  guardrails ─▶ Intake agent ─▶ case (located / needs pin)
 POST /a2a  ring_status  ───────▶  read-only status (ring centres rounded to ~100 m)

 officer: "Clinic phoned: … Make a plan."
        ───────────────────────▶  Coordinator ─▶ record_case ─▶ (hand-off) Intake agent
                                              ─▶ make_plan   ─▶ (hand-off) Planner agent
                                              ─▶ status      ─▶ answer (numbers checked)
                                  approve / dispatch: OFFICER ONLY (HMAC code), never an agent
```

## Coordinator agent (`backend/ringfence/agents/coordinator.py`)

The officer types a request in the console (**Ask coordinator**). The model chooses **one action at
a time** from a fixed list, sees the result, then chooses again, for at most 6 decisions. The actions:
- `status`, `rings`, `cases_needing_pin`, `latest_plan`: read-only.
- `record_case`: **hands off to the Intake agent**. The text must be copied word for word from the request (checked), so the model cannot invent a report.
- `make_plan`: **hands off to the Planner agent**, which solves, checks, simulates and asks the officer for approval. At most once per request.
- `finish`: the answer. **Every number in it must appear in the tool results** (checked). A wrong answer is sent back to the model, and after 2 retries the run stops.

`approve` and `dispatch` are not tools. The model's choice is limited by the schema enum, and
the runtime's allow-list blocks anything else. Tests:
- `test_model_cannot_pick_a_tool_outside_the_list`;
- `test_approve_request_checks_the_plan_and_refuses_to_approve`.

Hand-offs are real nested runs. The Intake or Planner run's `trigger` is `coordinator:<run id>`,
so the run history shows who started what.

It runs on the same runtime as the other agents:
- per-run limits on steps, model calls, tokens and time;
- the daily model-call cap;
- the kill switch;
- every decision and tool call written to `agent_runs`, `agent_steps` and `tool_calls`.

**Model:** with `GEMINI_API_KEY` set, Gemini makes the decisions. Each decision is structured JSON
validated against the schema, through the same client as the other agents. Without a key, a fixed
keyword policy decides, and every run and the console say **MOCK-LLM**.

## A2A server (`backend/ringfence/a2a_server.py`)

Built with the official **`a2a-sdk` 1.4** (A2A protocol 1.0, JSON-RPC binding).

| | |
|---|---|
| Agent card (public) | `GET /.well-known/agent-card.json`: name, skills, endpoint, security scheme (`Bearer`) |
| Endpoint | `POST /a2a` with `Authorization: Bearer <partner key>`; without a valid key, HTTP 401 |
| Skill `report_case` | Text, plus an optional data part `{lat, lon, accuracy_m}` |
| Skill `ring_status` | Read-only: rings (state, radius, centre rounded to ~100 m, estimated households, % done), coverage, kits |

**Partner keys:**
- The officer creates one per partner in **Partners · A2A**. The key is shown once, and only an HMAC of it is stored.
- **Revoke** stops the partner at once.
- Each partner is also a `people` row with role `partner`, so per-sender rate limits apply.

**`report_case` handling:**
- One code path: the text goes through `inbound.receive`, like an SMS. That means the same guardrails (size, hidden characters, rate limit, PII redaction, injection flags), the same Intake agent and the same audit trail.
- The inbox shows these messages with an **A2A** tag.
- GPS is used only if it is accurate to **50 m** or better and inside the district (the same rule as the field app). Otherwise the officer places the pin. **The officer always draws the ring.**
- **Idempotent:** the A2A `messageId` is the key, so a retried call returns `already_received` and opens no second case.

**Tasks** are stored in SQLite (`a2a_tasks`), not in memory, and scoped to their partner. A
partner can read its own tasks after a restart, never another partner's (tested).

**Privacy:** the A2A status shares ring centres rounded to 3 decimal places (about 100 m), never a
case's home. Case labels are `C1`, `C2`… and never names.

## Simulated partner agent (`backend/ringfence/partner_agent.py`)

"Beira WASH partner agent (SIMULATED)" is a **real A2A client** (official SDK) with **scripted DEMO
content**. It does four things:
1. reads the agent card;
2. reports a case with a vague place (the result is `needs_pin`);
3. reports a case with a ±12 m GPS fix (the result is `located`);
4. reads the status.

- **In the console:** **Partners · A2A → Run simulated partner agent**. It calls the server over real HTTP, with a fresh key on each run (older demo keys are revoked). Demo mode only.
- **As its own process:**
  ```
  uv run python scripts/partner_agent.py --url http://127.0.0.1:8000 --key rfp_...
  ```

## Verified

- **`backend/tests/test_a2a.py` (5 tests):** the official `a2a-sdk` client talks to the server, in process. They cover:
  - the agent card;
  - 401 without a key, and revoking a key;
  - the key stored hashed;
  - both skills;
  - GPS rules;
  - the inbox `a2a` channel;
  - idempotent retry (one case);
  - partner B cannot read partner A's task;
  - an injection attempt is flagged and approves nothing.
- **`backend/tests/test_coordinator.py` (6 tests):**
  - hand-offs to Intake and Planner, as nested runs;
  - no approval;
  - the tool list is enforced;
  - invented numbers are rejected;
  - `case_text` must come from the request;
  - an approve request checks the plan instead of making one;
  - the kill switch stops the run.
- **Real network, separate process:** `scripts/partner_agent.py` against a throwaway server on port 8021 (discover, 2 reports, status). A wrong key got 401.
- **Browser (console on the throwaway server):**
  - **Run simulated partner agent:** cases C5 (needs pin) and C6 (located by GPS ±12 m), then status;
  - **Ask coordinator** with a case and a plan: Intake hand-off (C7), then Planner hand-off (plan waiting for approval), then status;
  - **"Approve the plan…"**: the coordinator checks the plan and says only the officer can approve.

## Not verified / limits

- **Live-model evidence is small.** Intake has a 40-case held-out test (`docs/RESULTS.md` §6). The Coordinator, Planner, Follow-up and Field watch agents passed 13 of 13 fixed tasks on Gemini on 31 Dec 2026 (§9), 12 of them with model calls. We wrote the tasks ourselves.
- **A2A interop was tested with the official Python SDK only.** It was not tried with other A2A clients, such as a JS or Go SDK, Google ADK agents or the A2A Inspector.
- **Not built:**
  - streaming (SSE);
  - push notifications;
  - the REST and gRPC bindings;
  - a signed agent card.
  Every task finishes within one call.
- **Partner keys are demo-grade bearer keys.** There is no OAuth, no mTLS, no key expiry and no per-partner scopes; every partner gets both skills.
- **The agent card URL comes from the request host,** or `RINGFENCE_PUBLIC_URL` if that is set. Set `RINGFENCE_PUBLIC_URL` behind a proxy.
- **RingFence does not call out to other agents.** It is an A2A server; only the simulated partner is a client.
