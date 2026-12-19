# Operations room (`/ops.html`)

A wall-screen situation board for one district: the screen a district officer (and a judge) keeps
up during an outbreak. It is read-only except for four buttons: **Plan all three** (shape
comparison), **Make cluster plan** (planner agent; approval still happens in the console),
**Check now** (field watch agent) and the replay controls. Every panel names its data source, and
DEMO data is labelled as DEMO.

Files: `frontend/ops.html`, `frontend/css/ops.css`, `frontend/js/ops.js`,
`backend/ringfence/timeline.py`, `backend/ringfence/routes/timeline.py`, tests in
`backend/tests/test_timeline.py`.

## Two clocks, never mixed

| Clock | What it is | Where it shows |
|---|---|---|
| Wall clock | Database timestamps, ISO-8601 UTC (`cases.reported_at`, `rings.created_at`, `ledger.created_at`, `targets.visited_at` ...) | Header "Wall ... UTC", the response clock, the activity log, team last contact |
| Response day | The simulated day counter `ops_settings.clock_day` ("Next day" in the console). Rows are stamped with it (`cases.day_index`, `rings.day_index`, `targets.visited_day`) | Header "Response day ... DEMO clock", D0/D1 labels, the day scrubber, the curve |

The scripted demo runs a whole response day in seconds, so **DEMO wall-clock gaps are seconds or
minutes, not the hours of a real response.** The page says so next to the numbers.

## Layout

- **Wall** (at least 1600 x 860 px, e.g. 1920 x 1080): one screen, no page scroll. Left rail: key
  numbers, response clock, warnings. Centre: the 3D map with the day scrubber. Right rail: field
  watch, team board, activity log. Bottom band: response by day, response shape, rings. Long panels
  scroll inside themselves.
- **Laptop** (900 to 1599 px): the map with the right rail beside it, the left rail under the map,
  then shape, curve and rings; the page scrolls.
- **Phone / narrow** (under 900 px): one column; legend, north arrow and scale bar are hidden.

## Panels

| Panel | Source | Notes |
|---|---|---|
| Key numbers | `GET /api/metrics/dashboard` | Homes are estimates from footprint area |
| Response clock | `GET /api/metrics/clock` | See below |
| Warnings | `GET /api/warnings` | Unchanged |
| 3D map | `GET /api/buildings`, `/api/rings`, `/api/teams`, `/api/strategy` (grid cells) | deck.gl from a pinned CDN; without it the page says so and every other panel still works. North arrow follows the camera; the scale bar is true at the map centre only |
| Day scrubber | `GET /api/timeline/doors` | See below |
| Field watch | `GET` / `POST /api/agents/fieldwatch` | Built on the `fieldwatch` branch. On 404 the panel hides and the page looks again every 2 min |
| Team board | `GET /api/timeline/teams` | See below |
| Activity log | `GET /api/timeline/feed` | See below |
| Response by day | `GET /api/metrics/curve` | Shows the replay day as a dashed rule |
| Response shape, supply | `GET /api/strategy`, `POST /api/strategy/compare`, `POST /api/agents/planner` | Unchanged |
| Rings | `GET /api/rings` | Unchanged |

## Response clock: `GET /api/metrics/clock` (officer session)

The CATI review's first pain is late activation, so the clock measures, per case, how long each
step of the response took:

`reported_at` → `ring_built_at` → `planned_at` → `plan_approved_at` → `dispatched_at` → `first_door_at`

| Field | Taken from |
|---|---|
| `reported_at` | `cases.reported_at` |
| `ring_built_at` | `rings.created_at` of the case's ring |
| `planned_at` | `plans.created_at` of the first non-infeasible plan that sends a team into the ring (a cluster plan's zone map names its member rings) |
| `plan_approved_at` | `ledger.created_at` of the first `approved` row for such a plan |
| `dispatched_at` | `ledger.created_at` of the first `dispatch` row for such a plan |
| `first_door_at` | the earliest `targets.visited_at` in the ring (any outcome: done, partial, locked, refused, sick) |

Each case also has `seconds` and `hours` per step (`report_to_ring`, `ring_to_plan`,
`plan_to_approval`, `approval_to_dispatch`, `dispatch_to_first_door`, and the total
`report_to_first_door`), `slowest_step`, `waiting_for` / `waiting_seconds` for an open case that has
not reached its next step, and `days`: the response day each step happened on. `medians` gives the
district median per step and `n`, the number of cases where both ends of the step happened.

Rules: a step that has not happened is `null`, never estimated. Rejected cases and cases closed as
"same person" duplicates are left out. Limits: a door's `visited_at` is its LATEST report, so
`first_door_at` can be later than the true first knock, never earlier. Times have one-second
resolution.

On the page: a median strip (the slowest median step is marked with the accent), the median from
report to first door, and one horizontal strip per case. Segment widths are proportional within
the row; the slowest step is orange; a step the case is still waiting for is hatched.

## Activity log: `GET /api/timeline/feed?limit=60` (1-200)

Newest first, merged from `cases`, `rings`, `plans`, `ledger`, inbound `messages`,
`guardrail_events` and `agent_runs`. Each item: `at`, `kind` (CASE, RING, PLAN, APPROVAL,
APPROVED, REJECTED, DISPATCH, REFUSED, REPLY (team visit reply), CODE (approval reply), INBOX, BLOCKED, GUARD, AGENT), `text`, `level`
(`info` / `alert`), `source` (table) and `ref`. Message text is shown only for team visit replies
(door numbers); a case report shows the case label, never the report text. Within one second (the timestamp resolution) lines are listed in causal order (message, agent,
case, ring, plan, approval, dispatch, reply). New lines since the last refresh get a marker.

## Day scrubber: `GET /api/timeline/doors`

Returns each ring's `day_index` and each door's `status`, `visited_at` and `visited_day`. The page
replays the map to the end of any response day: a ring appears on the day it was built; a door
takes its status on the day of its report. Only the latest status of a door is stored, so a door
reported locked on D1 and done on D2 shows as "to visit" until D2 and then "done": the replay never
shows a state that is not in the database, but it cannot show overwritten intermediate states.
Rows from before migration 007 have no day and are counted and reported as "no recorded day".
Play steps one day every 1.5 s (2.2 s with reduced motion, with no colour or height tweening), then
returns to Live.
The door history is about 300 KB for a busy district, so the page loads it every 60 s (every
fourth refresh); the other panels refresh every 15 s.

## Team board: `GET /api/timeline/teams`

Per active team: today's list (day 1 of the latest dispatched plan, the same list the field app
shows), doors done / visited / left, kits in the bag **only if the team sent `STOCK n`** (with the
time), and the last contact: the newest inbound message from the team leader or the field app's
last use. A team is flagged "No contact N min" when it has doors left today and no contact for 60
min or more (or none since dispatch). 60 min is a DEMO default for this screen, not an SOP
threshold.

## Field watch contract (shown, not built here)

See the shared contract: `{run_id, at, llm_mode, summary, alerts: [{id, level, kind, team_id,
team, message, suggestion, evidence}]}`. The panel sorts alerts urgent, warn, info; shows message
and suggestion; puts `evidence` behind a disclosure; and treats every field as optional (a missing
or malformed field shows "–", never a made-up value).

## Checks

- `backend/tests/test_timeline.py`: auth on every endpoint; the clock for a case with no ring, with
  a ring only, and with every step; medians from fixed timestamps; rejected cases left out; cluster
  zone maps; the feed, door days and team board after a dispatch, a reply with `STOCK 7`, and two
  hours of silence.
- Every API the page calls answers 200 on a fresh DEMO database (curl, see the final report).
