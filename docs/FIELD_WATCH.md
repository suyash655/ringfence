# Field watch agent

The intake, planner, coordinator and follow-up agents all act **before** teams leave. The field watch
covers the time **during** the response. It reads the live field data and tells the officer what
needs attention now. Each alert comes with one suggested action. **It never acts on its own.**

Code: `backend/ringfence/agents/fieldwatch.py`. Prompt: `backend/ringfence/agents/prompts/fieldwatch.v1.md`.
Tests: `backend/tests/test_fieldwatch.py`.

## How a run works

1. **Snapshot.** The run reads the database once: the dispatched plan, each team's doors, visit
   times, kits in store, SICK replies with their cases and rings, and field-app sign-ins and reports.
2. **Six fixed detectors.** These are pure functions over the snapshot, with no model involved.
   Every alert stores the raw numbers it used in `evidence`.
3. **Wording.** The model (or the MOCK-LLM rules) does three things only:
   - ranks the alerts;
   - writes one sentence per alert;
   - picks **one** action per alert from that alert's allowed list.

   It cannot add, drop or re-level an alert. Ranking only changes the order inside a level, so an
   urgent alert always stays above the warnings.
4. **Checks on the model output:**
   - the JSON schema;
   - every alert id comes back exactly once;
   - the action is on that alert's allowed list;
   - **every number in the text appears in that alert's evidence**, using the same
     `ungrounded_numbers` check as the planner's explanation.

   The model gets 3 tries. If all 3 fail, the fixed template wording is used, and the run says
   `"wording": "template (model output rejected)"`.
5. **Privacy and output guards.** The prompt goes through `llm.complete_json`, which removes names
   and phone numbers (`privacy.redact`) before any model sees it. The text that comes back goes
   through `guardrails.guard_output`.

Every run appears in the agent trace (`/api/agents/runs`) with the LIVE / MOCK badge. Each detector
is its own audited tool call.

## What it watches

The **today** door list of a team is the plan's day (current response day − the plan's
`day_index`). That door list is what the "left today" counts below are counted from.

| Kind | Raised when | Level | Default threshold |
|---|---|---|---|
| `team_idle` | A team with doors left today has recorded no visit for N minutes. N is counted from its last visit, or from dispatch if it has no visit since then. | warn; urgent at 2×N | N = 45 min |
| `gps_mismatch` | Since dispatch, a field-app visit was recorded farther from its door than the limit (`field_visits.dist_m`, computed by the server). The fix's own accuracy is taken off first. One alert per team, naming the farthest visit and how many were recorded offline. | warn | 100 m |
| `behind_plan` (team, `team_carryover`) | Doors from earlier plan days are still not visited. | warn | none |
| `behind_plan` (team, `team_pace`) | Only on the day of dispatch, and from one hour after dispatch. The team has visited fewer than 60 % of the doors expected by now. "Expected" is a straight line over an 8-hour field day. A locked door counts as visited. | warn | 60 %, 8 h, 60 min |
| `behind_plan` (ring, `ring_day2_floor`) | A ring is on day 2 or later and is below the day-2 floor. The floor is the dispatched plan's rule (it may have been relaxed and approved), otherwise the SOP's `day2_floor_pct`. | warn on day 2; urgent after it | from plan / SOP |
| `kits_low` | Kits in store are fewer than the kits needed for the plan's remaining doors. Kits are counted with the planner's rule: households × kits per household, plus the extra for the index household. | warn; urgent if fewer than today's remaining doors need | none |
| `sick_unhandled` | A SICK reply is older than N minutes and one of these is true: no case was made, the case needs a pin, the case is held as a possible duplicate (warn), the case has no ring, or the ring is drawn but no plan covers it yet (warn). | urgent unless noted | N = 30 min |
| `phone_offline` | A team has an active field-app code and doors left today, and its phone has not been seen (app open, sign-in, field-app report, or a row in `field_visits`) for N minutes. A code that was never used is counted from when it was made. Teams that report only by SMS or chat are skipped. | warn | N = 60 min |

Waits of 2 hours or more are written in hours ("no visit for 19 h 26 min"). The wording is kept in
the alert's evidence as `duration`, next to the raw minutes, so it passes the number check.

**Changing thresholds.** A district can change any threshold in its SOP JSON, under `field_watch`,
with the keys `idle_min`, `phone_offline_min`, `sick_case_min`, `gps_mismatch_m`, `work_hours`,
`pace_share` and `pace_min_elapsed_min`. All the defaults above are **RingFence demo assumptions**,
not values from an official SOP.

**Visit GPS.** The table `field_visits` (migration `011_field_drill.sql`: `team_id`, `target_id`, `dist_m`, `accuracy_m`, `offline`, `received_at`) holds the phone's fix for each visit. The watch checks `sqlite_master` and reads it only if it exists; on a database without it, `gps_mismatch` is skipped and each run lists this under `skipped`.

**"Phone last seen".** Every signed-in field-app request refreshes `field_access.last_used_at` (at most once a minute), and the app reloads its list every 60 s while it is open. So a phone that is open but sends nothing still counts as seen; a phone that is closed, flat or out of signal does not. The detector also uses the team's latest report or `field_visits` row.

## Actions it may suggest

| Action | Allowed for |
|---|---|
| `call_team`: call the team | team_idle, gps_mismatch, behind_plan, sick_unhandled, phone_offline |
| `replan`: re-plan | team_idle, behind_plan, kits_low, sick_unhandled |
| `move_kits`: move kits | kits_low |
| `place_pin`: ask the officer to place the pin | sick_unhandled |
| `no_action`: no action | team_idle, gps_mismatch, behind_plan, kits_low, phone_offline |

## What it will never do

The field watch **never approves, dispatches, sends a message to a team, or edits a plan**:
- Its tools are read-only: a snapshot and the six detectors. There is no tool for any of those
  actions, and the tool allowlist blocks any other tool.
- A suggestion is text for the officer. The officer re-plans, calls the team or moves kits
  through the normal, fingerprint-approved flow.

## API

Login is required for both endpoints (the officer session).

- `GET /api/agents/fieldwatch` returns the latest finished run, or an empty shape if it has never
  run. Reading it changes nothing.
- `POST /api/agents/fieldwatch` runs the watch now and returns the same shape.

```json
{
  "run_id": "run_b48147fb6327", "at": "2026-12-16T20:28:43Z", "llm_mode": "mock", "status": "succeeded",
  "summary": "7 field alert(s): 6 urgent, 1 warn. Most urgent first.",
  "alerts": [{"id": "fw-2", "level": "urgent", "kind": "kits_low", "team_id": null, "team": null,
              "message": "10 kits in store; today's remaining doors need 71 and the whole plan needs 213.",
              "suggestion": "Move kits to the teams or order more; re-plan if none can arrive.",
              "action": "move_kits",
              "evidence": {"kits_in_store": 10, "kits_needed_today": 71, "kits_needed_plan": 213,
                           "doors_left_today": 63, "doors_left_plan": 183, "kits_short_plan": 203}}],
  "wording": "MOCK-LLM template (number-checked)",
  "skipped": ["gps_mismatch: visits carry no phone GPS yet (no field_visits table)"],
  "thresholds": {"idle_min": 45, "...": "..."}, "plan_id": "plan_…",
  "counts": {"alerts": 7, "urgent": 6, "warn": 1, "info": 0}
}
```

This example is one alert from a real run on a local server with the SYNTHETIC demo data: the stock
was set to 10 kits by hand, and the thresholds were lowered to 1 minute to trigger the time-based
alerts. `alerts` is cut to one of the seven. The fields `action`, `wording`, `skipped`,
`thresholds`, `plan_id` and `counts` are additions to the shared contract and do not change it.

**Stopped runs.** The watch respects the **kill switch**: if it is on, the run is recorded with
status `blocked`, and the response has `"status": "blocked"`, no alerts, and a summary saying why.
It also runs **one at a time per district**. If a run is already going, the response is `blocked`
and points to that run's id. A blocked or failed run is never shown as "all clear": its summary
says the watch did not run.

**Next day.** The follow-up agent (**Next day**) runs the field watch once per response day,
straight after the clock advances, as its own audited run (trigger `next_day:<run id>`). The
result is in the follow-up output under `field_watch`. A failure there never stops the next day.
There is no background thread or timer: otherwise the watch runs only when the officer presses
**Check now** or calls the POST endpoint.

## MOCK vs LIVE

- **MOCK** (`RINGFENCE_LLM=mock`, or no key) is the rule-based MOCK-LLM, **not a language model**.
  It keeps the detectors' order (urgent first, then a fixed kind order), uses the fixed template
  sentences, and picks the first allowed action for each kind. The same data always gives the same
  output, so the tests are stable. When there are no alerts, no model call is made in either mode.
- **LIVE** (Gemini) gets the alerts as a JSON data block. The model can only reorder alerts inside
  a level, write the sentences, and choose among the allowed actions. Its output passes the same
  checks. If it fails them 3 times, the template wording is used instead and the trace shows it.
  Each live call counts toward the per-run limits and the daily model-call cap
  (`RINGFENCE_MAX_LLM_CALLS_PER_DAY`).
