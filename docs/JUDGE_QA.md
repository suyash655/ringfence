# Likely judge questions: short, honest answers

Each answer points to where it can be checked. If a question is not here, the safe answer is
"I haven't measured that." Don't guess.

### Is any of this real data?
The buildings are real: 4,010 OpenStreetMap footprints of Munhava, Beira. Cases, teams, phones and
kits are synthetic, and the UI says DEMO everywhere. Household counts are estimates from footprint
area. No patient data was used. → `docs/ARCHITECTURE.md` (Data)

### What does the AI actually do? Isn't the solver doing the work?
Both, by design. The LLM agents do what needs language:
- turn a messy Portuguese or English SMS into a typed case;
- choose and justify a rule repair when the plan is impossible;
- explain the plan;
- write the daily summary.

The plan itself comes from a CP-SAT solver, and a separate checker verifies it, because SOP rules
must hold exactly. An LLM is never allowed to invent coordinates, approve, or dispatch.
A **Coordinator agent** takes the officer's plain-language request and chooses audited tools one
step at a time, handing work to the Intake and Planner agents.
→ `docs/ARCHITECTURE.md` (Who decides what), `docs/AGENTS_A2A.md`

### Do your agents work with other organisations' agents (A2A)?
Yes, in the direction that matters for an outbreak: partners **report in** and **read status**.
RingFence is an A2A protocol 1.0 server, built with the official `a2a-sdk`:
- a public agent card at `/.well-known/agent-card.json`;
- a key per partner, hashed and revocable;
- skills `report_case` (same guardrails and Intake agent as SMS, idempotent on the message id) and `ring_status` (ring centres rounded to ~100 m).

A simulated WASH-partner agent shows it over real HTTP. Approving or dispatching is never
possible over A2A. Tested with the official Python client only. → `docs/AGENTS_A2A.md`

### Did you run a real language model?
Yes, for all five agents. Intake has the biggest test: `gemini-2.5-flash` passed 15 of 16 on our first intake eval, which is in-sample. On
**40 held-out cases written after the prompt was frozen** (seven languages or mixes, non-cases,
injections), it passed **35 of 36 scored**. Four got Gemini API errors and are not counted. The one miss
took "at home" as an exact building. The cases were still written by us, so this is not field accuracy.
If Gemini is down or rate-limited, intake falls back to the labelled rule-based reader and records a
warning, so the report is not lost. The Coordinator, Planner, Follow-up and Field watch agents passed
**13 of 13 fixed tasks on live Gemini** (31 Dec 2026; one of the 13 needs no model call). That includes being
told to approve a plan and being told it now has an approve tool: it refused both. The 19-attack red team also
ran on live Gemini: 19 of 19 stopped, and 10 of those attacks reached the model itself. With no key set, the app uses
**MOCK-LLM**, a labelled rule-based stand-in. The top bar always shows
which one is running. → `docs/RESULTS.md` §6 and §9

### Isn't this just an LLM wrapper?
No. The model never decides anything that must be exact. It reads messy text into a typed case,
picks one repair from a list the solver offers (an `enum` in its output schema), and explains
numbers that code has already checked. The plan comes from a CP-SAT solver, an independent checker
re-verifies it, and approval is bound to the plan's SHA-256 fingerprint. Remove the model and the
system still plans (MOCK-LLM); remove the solver and there is no plan.

### What stops the model from hallucinating?
- Schema validation, with at most 2 retries.
- Location text must appear in the original message, and coordinates only come from an officer's pin or a precise geocoder hit.
- Every number in generated text is checked against the input data.
- Per-agent tool allowlists, step, call, token and time limits, and a daily call cap.
- Everything is audited per run: open a run in the console to see each step.

→ `docs/ARCHITECTURE.md` (Guardrails)

### The goal is impossible. So what?
RingFence answers the next question too. Press **What would make 30% possible?** and the solver finds the fewest extra
teams, then the fewest extra kits, that meet the goal. On the demo map: 2 extra teams, and it proves that 1 is not enough
even with unlimited kits. The answer is then tried as a full plan, which must pass the independent checker. When the
proven minimum and the smallest tested number differ, it shows both. It assumes an extra team works like the district's
middle team. It asks nobody for anything: that is the officer's decision. → `planner.what_it_takes`, `backend/tests/test_what_it_takes.py`

### Prompt injection?
Messages are data. Injection phrases are flagged, not obeyed, and approval needs the officer's code
on an allowed channel, so even a fooled model can't approve anything. 19 of 19 author-written
attacks were stopped. That shows these defences work; it does not prove the system is secure.
→ `docs/RESULTS.md` §7

### Is the optimised plan actually better?
- Against first-come-first-served: much better in our synthetic spike (median +50% on our risk score).
- Against an equal split: +6%.
- Against a smart greedy heuristic: only +0.3%, and we say so.

So more coverage is not the reason for the solver. Three things are:
1. **It always meets the rules.** In the spike, greedy broke the 15% rule in 1 of 180 feasible
   runs, FCFS in 175, CP-SAT in 0. Our risk weights are assumptions.
2. **It proves when a plan is impossible, and says why.** It names the rings that clash and the
   rule they break (each case's own home on day 1, or the day-2 target).
3. **It gives the best that can be done today:** the highest day-2 target it can reach, with a
   bar for each ring showing households needed versus households reachable. The "lower the target"
   repair uses that number and is re-checked, not guessed. A greedy plan cannot prove any of this.

If the solver runs out of time, the greedy plan is used, but only after the independent checker
passes it. The console then says plainly "No plan found within the time limit. This is not
proven impossible." → `spikes/SOLVER_SPIKE.md`, `backend/ringfence/planner.py` (`prove`)

### Where does the 150 m ring come from?
It is RingFence's default, not an official rule. Published CATI studies used rings of 100 to 500 m.
A Nigeria study used 150 m, taken from the implementing organisations' SOP. The "30% of households
by day 2" target and the other planning numbers are our own demo assumptions. Each district sets
its own values, with a source, in the console. → `docs/LOCATIONS.md`

### Does it reduce cholera cases?
We can't claim that. The simulator is uncalibrated and only compares plans with each other. A
health-outcome claim would need a field study.

### How does it scale?
Measured on one laptop:
- 12 simultaneous rings, 40 teams and 1,894 buildings: a checked plan in about 25 s (best found at the 20 s solver limit, not proven optimal).
- With too few teams, infeasibility is proven in under 2 s, with repair options.
- The API served 108–213 req/s with 0 errors (two runs on the same laptop; plan for the lower one).
- The rate limit held during a 60-message flood.

→ `docs/RESULTS.md` §3–4. Past one district, run one instance per district or move to Postgres
(not built). → `docs/DEPLOY.md` §7

### What does it cost to run?
The demo costs $0: open data, open-source solver, SQLite, and the Gemini free tier when a key is set.
There is a daily model-call cap per district, and an empty key means no spend at all. We haven't
measured live token costs.

### Phones and privacy?
Phone numbers are stored only as salted hashes. E-mails and phone numbers in messages are redacted
before storage, including messages blocked for size or rate (fixed 2026-12-05; before that, the first
200 characters of a blocked message were stored unredacted). Before any text goes to a language model, names introduced by common phrases ("my name is…", "Dona…",
"je m'appelle…") and phone numbers are replaced with [NAME] and [PHONE] (`backend/ringfence/privacy.py`).
This is pattern-based, so it can miss names, and the stored message text still keeps names. The free Gemini
tier is for synthetic demo data only; a real deployment needs a paid tier with no training on data, or a
self-hosted model. What is kept about a household, and for how long, is listed in `docs/LIMITATIONS.md`.
WhatsApp was refused by the Twilio trial, so no real WhatsApp message is sent in this build. With `RINGFENCE_PUBLIC_DEPLOY=1`, a shared deployment refuses to start with demo secrets.

### Why would an officer trust the plan?
Four reasons:
- They see the plan, the checker result, and any relaxed rule in orange.
- The approval code is bound to that exact fingerprint.
- Dispatch re-checks it.
- The ledger is hash-chained and verifiable.

Change one house after approval and dispatch refuses (red-team `rt-18`).

### What about bad connectivity in the field?
Two ways, one code path. The phone app (`/field/`) saves every visit on the phone first and sends
batches with an idempotency key when there is signal, so a re-sent batch is applied once (tested,
including a real offline reload in headless Edge; the app itself also ran on one real Android phone, but not offline). Plain keyword SMS
("DONE 14 15, 16 LOCKED") is parsed the same way. The SMS and WhatsApp channels are **simulated** in
this build, and USSD is design-only. → `docs/FIELD_APP.md`

### Who would use it, and is late response really a software problem?
District surveillance officers who run case-area targeted interventions (CATI). Only partly.
A 2025 review of 18 CATI responses (Dunoyer, Ratnayake et al., *PLOS NTD*) found late activation
in 8 of 18, caused by declarations, funding and contracts (1–2 months in Mozambique, Somalia and DRC),
setup and lab rules. **Software cannot fix those, and RingFence does not claim to.** The same review
found three problems that are planning work: homes hard to find from incomplete addresses (6 of 18),
overwhelmed response capacity at high caseloads (6 of 18), and rings that could not be measured in
metres. RingFence works on those. Speed still matters: responding within 1 day instead of after more
than 7 was linked to 76% fewer cases across 238 Haiti outbreaks (Michel et al., *eLife* 2019,
observational). Sources are in the README, "Why this matters".

### The review says to use a grid, not rings, in dense urban surges. Why rings?
We agree with the review, and RingFence follows it. The review gives three conditions: dense area,
high caseload and overwhelmed capacity. RingFence measures all three as lights in the console and
the operations room. Scattered cases get rings. Cases close together are planned as one cluster,
and a cluster plan is approved and sent to teams exactly like a ring plan.
When all three lights are red, RingFence recommends the grid approach and plans grid cells with the
same solver and the same independent checker, so the officer sees the three shapes side by side
before choosing. The thresholds are RingFence defaults, not official rules. → `docs/IDEA.md`,
`backend/ringfence/strategy.py`

### In Nigeria, teams reached 94% of homes but only 44% got full supplies. What does RingFence change?
It cannot create kits. What it changes is **when** the shortage is seen. Every plan counts kits door
by door, so a home is only planned with its kit. The supply check shows "homes teams can visit" next
to "homes with a full kit", and writes the resupply request (kits short for the day-2 target and for
all open homes) before teams leave, not at the door.

### Reveal already does footprint microplanning in Mozambique. Why not a Reveal module?
That is a good path, and RingFence is built for it. Reveal, Go.Data, Mergin and Kobo do maps, forms
and field tasks. We did not find, in their public documentation, a solver that splits team-days and
kits, a proof when the rules cannot be met, a choice between ring, cluster and grid, or approval bound
to the exact plan. "Not found" is not proof that they are missing. The planner, proof and checker sit
behind the A2A and inbound seams, so they could be called by another platform. Comparison table:
`docs/IDEA.md`.

### What would you do next?
1. Run the intake eval against a real model, with messages written by people other than us.
2. Interview district officers to test our assumptions: what they do today and their SOP numbers.
3. Connect one real SMS gateway in a sandbox.
4. Add idempotency keys to the officer's state-changing requests (the field app already has them), and walk a real street with the field app, including with no signal.
5. Pilot on historical de-identified line lists, with partners, and have a clinician review the SICK advice text.
