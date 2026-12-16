# The problem: the first 72 hours after a cholera case

RingFence exists for one painful job: getting the right teams, with enough kits, to the right
doors around a cholera case, fast, and being able to show it was done.

This page tells that job as one district officer's first three days. **The officer, the place and
the times are an illustrative scenario, not a real person or a real response.** Every pain in it
is tied to a published source, or is marked as our assumption.

## Sources used on this page

| Short name | Source | What we use from it |
|---|---|---|
| **CATI review** | Dunoyer, Ratnayake et al., *PLOS NTD* 2025, a review of 18 published CATI responses, https://pmc.ncbi.nlm.nih.gov/articles/PMC12456772/ | late activation in 8 of 18; lack of resources (funding, staff, supplies) in 11 of 18, with supply stockouts named in 3; hard-to-find homes in 6 of 18; overwhelmed response capacity in 6 of 18; its advice to use a case-cluster or grid approach rather than CATI in dense urban areas with high caseloads and overwhelmed capacity |
| **Nigeria study** | O'Keeffe et al., *PLOS Medicine* 2024, https://journals.plos.org/plosmedicine/article?id=10.1371/journal.pmed.1004404 | in Borno, 94.1% of neighbour households got the full set of activities, but only 44.3% got the full set of supplies |
| **WHO WER** | WHO *Weekly Epidemiological Record* 101(38) | 7,870 cholera deaths reported in 2025, deaths up 30.6% on 2024 |

CATI means case-area targeted intervention: when a case appears, teams visit the homes in a ring
around it with water treatment, hygiene kits and, where available, vaccine.

## Why it matters at all

Cholera is not going away. WHO reported **7,870 cholera deaths in 2025, up 30.6% on 2024**
(WHO WER). A ring response is one of the tools districts use to stop a new outbreak spreading
from the first homes. It only helps if it reaches the right doors, with the right supplies.

## One officer's first 72 hours (illustrative scenario)

Our officer runs the health response for one dense urban district. Two days ago the district had
no cholera.

### Before hour 0: waiting to be allowed to start
The ring response has to be activated first: a declaration, money, contracts, a lab result. In
the CATI review, **late activation was reported in 8 of 18 responses**. Our officer can do nothing
about this from a laptop. **Neither can RingFence.**

### Hour 0: a case report, and no address
A clinic nurse phones. A young man has acute watery diarrhoea. His home is "behind the blue
church, near the water point". There is no street name and no house number.
The officer has to find one home in a district of thousands. In the CATI review, **homes that were
hard to find (incomplete or missing addresses) were reported in 6 of 18 responses**.

### Hours 1 to 6: a circle on a paper map
The officer prints a map, finds the church, and draws a circle with a coin. Which homes are inside
the ring? Nobody can say for sure. The circle is not measured in metres. The homes inside it are
not counted. The officer guesses: "about 200 houses".

### Hour 8: a second case, 180 metres away
A second case is reported down the street. Its ring overlaps the first. Some streets now belong to
both rings. With two hand-drawn circles, one street gets two visits and another gets none. Nobody
notices until the teams come back.

### Hours 8 to 20: teams and kits over WhatsApp
The officer splits the work in a WhatsApp group: "Team A take the north side, Team B the market".
Then the officer counts kits. There are not enough. In the CATI review, **lack of resources
(funding, staff, supplies) was reported in 11 of 18 responses, and supply stockouts in 3**.
The shortage is found at the door, not at the depot.

### Day 2: doors reached, kits not delivered
The teams work hard. They knock on most doors. But kits run out half way round the ring. This is
the gap the Nigeria study measured: **94.1% of neighbour households got the full set of
activities, but only 44.3% got the full set of supplies**.

### Day 2, evening: too many cases for rings
Five more cases arrive. Each wants its own ring, and the rings overlap across whole blocks. The
teams cannot keep up. In the CATI review, **overwhelmed response capacity at high caseloads was
reported in 6 of 18 responses**. The review's advice for this exact situation (a dense area, a high
caseload, overwhelmed capacity) is to switch to **a case-cluster or grid approach rather than
CATI**. Our officer has no simple way to see that the moment has come, or what a grid plan would
need.

### Day 3: "Was the ring covered?"
The provincial office asks how many homes in each ring were reached, and which still need a
visit. The answers are in paper notes, voice messages and memory. There is no record of which door
was visited, by whom, with which kit. **We have no published figure for this pain.** It is our
assumption, and one to check in officer interviews (see `docs/LIMITATIONS.md`).

## What goes wrong today

This is our reading of the sources above, plus assumptions we still need to check with officers.
What districts actually do today is listed as an assumption in `docs/LIMITATIONS.md`.

| What goes wrong | Evidence |
|---|---|
| **Paper maps.** The ring is a circle drawn by hand. Homes inside are guessed, not counted. | Assumption. The review reports rings that could not be measured in metres, and overlapping rings (see `docs/IDEA.md`) |
| **Guessing which home.** The case address is vague, so the ring may be centred on the wrong house. | CATI review: hard-to-find homes in 6 of 18 |
| **WhatsApp planning.** Teams are split by message, with no check that every door is assigned once. | Assumption |
| **Kits run out mid-ring.** The shortage is found at the door, not before teams leave. | CATI review: lack of resources in 11 of 18, stockouts in 3. Nigeria study: 94.1% vs 44.3% |
| **Too many rings, too few teams.** Nobody can show when rings can no longer be delivered. | CATI review: overwhelmed capacity in 6 of 18, and its cluster or grid advice |
| **No proof a ring was covered.** Visits live in notes and memory. | Assumption |
| **Starting late.** Declarations, funding, contracts, lab rules. | CATI review: late activation in 8 of 18 |

## Which RingFence part removes each pain

| Pain | RingFence part | What it does |
|---|---|---|
| Guessing which home | **Find the home**: intake agent, precise-geocode gate, officer pin, line-list import | Turns a messy message into a typed case. A case only gets a location from a precise geocode inside the district or the officer's pin. Vague places become "needs pin", never a guess |
| Paper maps | **Rings on real buildings** | Draws the ring in metres (150 m by default, set from your SOP) over real OpenStreetMap footprints, and counts every building inside |
| Overlapping rings | **Overlaps counted once** | A building inside two rings becomes one target, owned by its nearest ring |
| WhatsApp planning | **CP-SAT planner and independent checker** | Splits teams and kits across all open rings. A separate checker re-verifies every rule before the officer sees the plan |
| Kits run out mid-ring | **Supply truth** | Counts kits door by door. Shows visits planned next to full packages planned, and writes the resupply request before teams leave |
| Too many rings, too few teams | **Proof and the response ladder** | When the rules cannot be met, the solver proves it and gives the best target reachable today. Three lights (density, caseload, capacity) show when to move from rings to clusters or a grid |
| No proof a ring was covered | **Approval code and field app** | The officer approves with a code bound to the plan's SHA-256 fingerprint, so the record says exactly what was sent. Teams get their door list on an offline phone app (`/field/`) and report DONE, LOCKED, REFUSED or SICK by building. The map and ledger update; a new sick person reopens the ring |

The home page (`frontend/index.html`) shows these steps as a DEMO replay on real Munhava (Beira)
building footprints. The cases, rings, teams, kits and visits in that replay are synthetic.

## What RingFence still cannot fix

- **Late activation.** It cannot speed up declarations, funding, contracts or lab rules (8 of 18 in
  the CATI review).
- **Missing kits, staff or vaccine.** It can show the shortage on day 0. It cannot create supplies.
- **Wrong maps.** If a home is missing from OpenStreetMap, it is missing from the ring. Some mapped
  buildings are not homes, and household counts are estimates from footprint area.
- **Bad signal and no phones.** The field app works offline, but it has not been tried on a real
  phone in the field.
- **Health outcomes.** RingFence has not been used in a real response. It makes no claim that it
  prevents cases.
- **Official rules.** The 150 m radius, the day-2 target and the ring / cluster / grid thresholds
  are RingFence defaults, not GTFCC rules.

The full list is in `docs/LIMITATIONS.md`.
