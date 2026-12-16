# RingFence: the idea in one page

**The pain.** A cholera case is reported. The homes around it need a visit and a kit, fast. The
officer must find the home from a vague address (hard-to-find homes: 6 of 18 responses in the review
below), split teams across overlapping rings, and may learn at the door that the kits have run
out: in Borno, Nigeria, 94.1% of neighbour households got the full set of activities, but only
**44.3% got the full set of supplies** (O'Keeffe et al., *PLOS Medicine* 2024). Afterwards there may
be no record of which doors were covered (our assumption, still to check with officers).

**The one line.** RingFence turns a case report into a ring of real buildings and a checked team
and kit plan, shows the kit shortage before teams leave, proves when the rings can no longer be
delivered (and when to switch to clusters or a grid), and only ever sends out the exact plan an
officer approved.

The pain told as one officer's first 72 hours, with a source for each step: **[docs/PROBLEM.md](PROBLEM.md)**.

## The problem, in the words of the evidence

A review of 18 real CATI (case-area targeted intervention) responses (Dunoyer, Ratnayake et al.,
*PLOS NTD* 2025, https://pmc.ncbi.nlm.nih.gov/articles/PMC12456772/) found these recurring problems.
RingFence works on the four marked "yes". Cholera deaths rose in 2025: WHO reported 7,870,
up 30.6% on 2024 (*Weekly Epidemiological Record* 101(38)).

| Problem the review reports | How often | Can software help? | RingFence part |
|---|---|---|---|
| Late activation: declarations, funding, contracts, setup, lab rules | 8 of 18 | **No.** Software cannot fix money or politics | None. We say so |
| Lack of resources (funding, staff, supplies) | 11 of 18 (supply stockouts named in 3) | **Partly:** it cannot make kits, but it can show the gap early | **Supply truth** (below) |
| Hard to find the case's home (incomplete or missing addresses) | 6 of 18 | **Yes** | **Find the home**: intake agent, precise-geocode gate, officer pin, line-list import |
| Overwhelmed response capacity at high caseloads | 6 of 18 | **Yes** | **Response ladder** and **proof** |
| Ring could not be measured in metres; overlapping rings | Reported (one MSF team used Mergin maps) | **Yes** | Rings on real buildings, overlaps counted once |

The review also gives advice that version 1 ignored: in **dense urban areas with high caseloads
and overwhelmed capacity**, use a **case-cluster or grid approach rather than CATI**. Version 2
builds that advice into the product.

A second study (O'Keeffe et al., *PLOS Medicine* 2024, Nigeria) shows the supply gap clearly:
in Borno, 94.1% of neighbour households got the full set of activities, but only 44.3% got the
full set of supplies. Teams reached the doors without enough kits.

## What is new in version 2

### 1. The response ladder: Ring, then Cluster, then Grid

RingFence watches three signals. They are the review's own three conditions.

| Signal | What RingFence measures | Light turns red when (RingFence default, not an official rule) |
|---|---|---|
| **Density** | buildings per km² in the active area, from the real building map | 2,500 or more buildings per km² |
| **Caseload** | located cases reported in the last 7 days | 8 or more |
| **Capacity** | can the teams and kits meet the day-2 target? From the planner's capacity check, and the solver's proof when it has run | the needed homes or kits exceed what is available |

- **0 or 1 red: Ring.** One 150 m ring per case, as today.
- **Rings overlap heavily: Cluster.** Cases close together (within 2 ring radii) are planned as one
  zone, so teams are not split across rings that share streets. A cluster plan goes through the
  same approval code and dispatch as a ring plan ("Make cluster plan" in the operations room).
- **All 3 red: Grid.** RingFence recommends the grid approach, as the review advises. It divides the
  active area into 250 m cells, ranks the cells that contain recent cases, and plans team-days for the
  cells with **the same solver and the same independent checker** as rings.

The officer always decides. RingFence shows the three lights, the reason, and the plan for each
shape side by side.

### 2. Supply truth

- Every plan counts kits door by door. A door is only "fully covered" when its kit was planned.
- RingFence reports two numbers, as the Nigeria study did: **visits planned** and **full packages
  planned**. If they differ, the officer sees the gap before teams leave.
- It writes a **resupply request**: how many kits are short for the day-2 target and for full
  coverage, and which rings run out first.
- RingFence cannot create kits. It makes the shortage visible on day 0 instead of at the door.

### 3. Find the home (version 1, extended)

- The intake agent turns a messy message into a typed case. A case only gets coordinates from a
  precise geocode inside the district, or from the officer's pin. Vague places become "needs pin".
- **New:** a line-list import (CSV). Each row goes through the same checks, so a spreadsheet from
  a clinic becomes cases, pins to place, and duplicates to review.

### 4. Proof and safe approval (version 1)

- When the rules cannot be met, the CP-SAT solver proves it, names the rings that clash, and gives
  the best target that can be reached today. That proof is also the **Capacity** light.
- An independent checker re-verifies every plan. The officer approves with a code bound to the
  exact plan. The model can never pin, approve or dispatch.

## Why this is different from existing tools

| | Footprint maps | Offline field tasks | Case-triggered rings | Team and kit allocation by solver | Proof when the rules cannot be met | Picks ring, cluster or grid | Approval bound to the exact plan |
|---|---|---|---|---|---|---|---|
| Akros Reveal (malaria campaigns) | Yes | Yes | Focus investigation (malaria) | Not found | Not found | Not found | Not found |
| WHO Go.Data | No | Yes | No (contact tracing) | Not found | Not found | Not found | Not found |
| Mergin Maps (used by MSF) | Yes | Yes | Draws a radius | No | No | No | No |
| KoboToolbox | No | Forms | No | No | No | No | No |
| **RingFence** | Yes (OpenStreetMap) | Yes (PWA, Telegram) | Yes | Yes (CP-SAT) | Yes | **Yes** | Yes |

"Not found" means we read the public documentation and did not find the feature. It does not
prove the feature is missing. RingFence's planner and proof could also be a module inside one of
these tools: the agent-to-agent (A2A) and inbound seams are where it would attach.

## What RingFence still does not do

- It does not fix late declarations, funding or lab rules.
- It does not create kits, staff or vaccine.
- It has not been used in a real response, and makes no health-outcome claim.
- The thresholds above (2,500 buildings per km², 8 cases, 250 m cells) are RingFence defaults that
  an officer can change. They are not official GTFCC rules.
