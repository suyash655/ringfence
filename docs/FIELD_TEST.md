# Field test runbook: a RingFence drill on real streets

A **drill** lets a small team walk real streets with their phones and use RingFence end to end:
case → ring → plan → approval → phone door list → visits → debrief. The officer page is
`/drill.html` (console rail → **Drill**). The phone app is `/field/`.

**What is real and what is not.** The buildings are real OpenStreetMap footprints around the
testers. The cases, teams and plan are **SYNTHETIC** and labelled DRILL everywhere: a drill case is
a random mapped building, not a sick person. Household counts are estimates from footprint area.

## Safety rules (read them out before every drill)

1. **No real patients.** Every drill case is synthetic.
2. **Do not knock on real doors as a health worker.** Walk to the building, stand on the street,
   and record the visit from there.
3. **Respect private property and local rules.** Stay on public paths. Do not photograph people or
   homes. If someone asks, say it is a test walk for a phone app.
4. **Walk in pairs, in daylight.** Stop if a place feels unsafe. Watch traffic, not the phone.
5. The drill lead has a phone number every tester can call. Write it on the cards (the drill page
   has a "Safety line on the cards" field; it is printed, never stored on the server).

## Roles

| Role | Who | Does |
|---|---|---|
| Drill lead / officer | 1 person at a laptop | Sets up the drill, prints or shows the cards, approves and sends the plan, watches the debrief, ends the drill. |
| Testers | 1-2 per team, 1-4 teams | One phone per team (the team leader's). The second tester navigates and watches traffic. |

## Choose where RingFence runs

Phones need **HTTPS** for GPS and for the offline mode (service worker). `localhost` counts as secure
only on the laptop itself, not for a phone.

### A. The live HTTPS site on Render (preferred)

- Open `https://ringfence.onrender.com/drill.html` and log in with the site's officer password (the
  Render `RINGFENCE_DEMO_PASSWORD`, not the local demo one).
- **The drill kit exists there only after this branch is merged and deployed.** Check that
  `/drill.html` opens before you go out.
- The free plan sleeps after 15 idle minutes and **loses its database on restart**. While the drill
  runs, the drill page (every 20 s) and the phones (every minute) keep it awake. Do not deploy during
  a drill, and **screenshot the debrief before you end the drill**.
- The free plan has 0.1 CPU: creating a drill (placing cases, planning) can take a minute or two.
  Two or three cases is enough.

### B. A laptop on the same Wi-Fi

Start a server with a fresh database file (an empty file gets the DEMO starting state):

```
PORT=8000 RINGFENCE_DB_PATH=./data/drill.db uv run python scripts/start.py
```

Be honest with yourself about what plain http gives:

- A phone opening `http://<laptop-LAN-IP>:8000/field/` gets the app and can record visits, but
  **most phone browsers block GPS and the service worker on plain http**. So: no "you are N m from
  this door", no GPS distance in the debrief, and no offline mode. The drill page shows a warning
  when the phone address is not https.
- To get HTTPS from a laptop you need a tunnel **that you install and run yourself**. RingFence does
  not install or configure one, and we have not tested one with this build. Two common options (check
  their own documentation):
  - Cloudflare quick tunnel: `cloudflared tunnel --url http://localhost:8000` prints a temporary
    `https://….trycloudflare.com` address.
  - ngrok: `ngrok http 8000` (needs a free account) prints an `https://…` address.
- A tunnel makes the laptop reachable from the whole internet while it runs. Before starting the
  server, set `RINGFENCE_PUBLIC_DEPLOY=1` and the four secrets from `docs/DEPLOY.md` §4 (a strong
  `RINGFENCE_DEMO_PASSWORD`); the server refuses to start otherwise. Stop the tunnel after the drill.
- On the drill page, put the tunnel's https address in **Address phones open** before printing, so
  the QR codes point to it. (If you open the drill page through the tunnel address, it is filled in.)
- Phones then need mobile data or Wi-Fi with internet, since the tunnel goes out through the internet.

## Set-up (about 15 minutes, before walking)

1. **Drill area** (step 1 on `/drill.html`). Search the street or neighbourhood where the testers
   meet, then **Set up drill area here**. RingFence fetches the real buildings in a 1.2 km square
   (usually under a minute, but the public OpenStreetMap server is sometimes slow: on 17 Dec it took
   about 3 minutes for one Maputo neighbourhood; on 19 Dec it was at capacity for hours and the page
   said "busy right now"). The page counts the seconds while it downloads; if the server stays busy,
   it says so, changes nothing, and offers **Try again**. **Set the area up before the testers leave.**
   Re-using a place within 300 m re-opens the same area, with no new download. A seeded demo district
   with open demo rings is refused for drills: use a fresh area.
2. **Set up the drill** (step 2). Teams (1-4), synthetic cases (1-5), how far the cases may be
   (150-300 m walk), households per team today (planner capacity; our starting guess for a one-hour walk is 10-15, adjust after the first drill), and
   the meeting point (area centre, this computer's location, or typed coordinates from a phone map).
   **Create drill**. RingFence:
   - places the cases on real buildings within that walk, at least 60 m apart where it can;
   - draws their rings with the district's ring radius;
   - adds DRILL teams based at the meeting point and **pauses the district's own teams** (ending
     the drill switches them back on), so any re-plan uses only drill teams;
   - plans with the normal solver. A short drill cannot meet the SOP's day-2 coverage target, and
     sometimes not "every case home on day 1"; then those rules are relaxed and the page says which
     (the relaxation is part of the plan's approval fingerprint);
   - makes **one phone sign-in code per team**.
3. **Team cards.** Print them now (or show them on screen): **the codes are shown once** and are not
   stored in the page. Lost a card? **Issue new codes** (the old codes and phones stop working).
   Each card has the QR code (opens `/field/#code=…` and signs in), the code as text, the area, the
   team's door count for today, the street rules and the safety line.
4. **Phones.** Each team leader scans the QR code (or opens `/field/` and types the code), allows
   location, and taps **Keep screen on**. On Android Chrome or iPhone Safari, "Add to Home screen"
   installs the app (https only). The orange strip at the top says DRILL.

## The 60-minute drill script

| Time | Who | What |
|---|---|---|
| 0:00 | Lead | Safety briefing (rules above). Check every phone shows the team name and the DRILL strip. |
| 0:05 | Lead | Step 3: **Request approval code**, read the card, type the code, **Approve**, then **Send to teams**. The response clock starts. |
| 0:06 | Teams | Wait up to a minute (or reload the page): the door list appears. Note the GPS bar: good / fair / rough. |
| 0:06-0:40 | Teams | Follow **Next house**: the arrow and "you are N m from this door". Stop on the street in front of it, tap **Record visit**, pick what you would have recorded (Done, Nobody home, Partly done, Refused). |
| ~0:15 | Each team | **Offline test:** turn on airplane mode, record 2 visits (the banner counts them), walk on, turn airplane mode off. The banner goes back to "Synced" and says how many were saved offline, then sent. |
| ~0:20 | One team | **SICK test:** on one door, tap **Someone is sick here** (synthetic). The officer sees a new case in the console; optionally rings it and re-plans there. |
| ~0:30 | One team | **Help test:** Help tab → "Ask the officer for help" with a short note. |
| 0:40 | Teams | Walk back to the meeting point. Send any visits still waiting. |
| 0:45 | All | Debrief on the laptop (below). Testers say what was confusing. |
| 0:55 | Lead | Screenshots (below). |
| 1:00 | Lead | **End drill**: revokes every phone code of the drill, closes its rings and cases, switches the district's teams back on. The data stays for the debrief. |

## What to screenshot

- Drill page: the drill status block (area, rings, teams, rules relaxed) and the map.
- One printed team card (cover the code if you share it before the drill ends).
- Each phone: Today with the arrow and "you are N m", the GPS bar, the banner with visits waiting
  offline, then the "Synced" banner.
- The debrief: timeline, headline numbers and the team table. **Before ending the drill on Render.**
- The console inbox showing the SICK report and the HELP note.

## How to read the debrief

All numbers are computed from database rows when you open it; a step that has not happened is
"not yet", never estimated. Times are server times.

| Line | Meaning |
|---|---|
| Timeline | First case created → rings built → plan saved → approved → sent to teams → first door report received. |
| First case → first door | Minutes from the drill's first case to the first door report from any team. In a drill it mostly measures your set-up and walking time. |
| Sent → first door | Minutes from dispatch to the team's first door report the server received. |
| Doors planned / visited / left | The team's day-1 doors in the drill's first plan, and how many now have a report (any status) or none. |
| By status | done, locked, partial, refused, sick, assigned (= still to visit). |
| Phone visits | Buildings changed by the phone app's batches. |
| Recorded offline, then synced | Visits the phone saved with no connection and sent later (the phone's own flag). A visit saved offline counts when it reached the server, so offline time is in the "first door" times. |
| GPS: median phone-to-door | Median distance between the phone's GPS fix at the tap and the building's centroid, only for taps that sent a fix, with the median accuracy the phone reported. Expect some metres even when standing at the right door: the centroid is inside the building and the phone's own accuracy is in the same cell. A distance much larger than the accuracy means a door was recorded from somewhere else, or the GPS was poor. |
| SICK reports → new cases | SICK taps, and the cases they created (each SICK creates a located case and reopens the ring). |
| New cases from the phone | Cases sent from the phone's **New case** tab. |

## What changed in the field app for field tests

- **GPS bar** under the banner: "GPS ±8 m · good" (≤ 20 m), "fair" (≤ 50 m) or "rough", always in
  words as well as a coloured square; "GPS off" if location is refused; "No GPS on this page (it
  needs https)" on plain http.
- **"You are N m from this door"** and a large arrow, on Today and on the Record visit screen. The
  arrow follows the phone's compass where the browser gives a heading (Android Chrome; on iPhone
  tap **Use compass**); otherwise north is up and the arrow says so. Without a fresh GPS fix it falls
  back to the distance from the last recorded building or the team base, and says which.
- **Each visit carries** the phone's GPS fix (if under a minute old) and whether it was saved
  offline. Older app versions send neither; the server accepts both.
- **Banner**: "No signal · 3 visits saved on phone", "2 reports waiting to send", then
  "Synced · all reports sent · 10:42 · 2 saved offline, then sent". The Today tab shows the count.
- **Keep screen on** (Screen Wake Lock API). Where the browser does not support it, the app says
  so: set a longer screen timeout in the phone's settings instead.
- **DRILL strip** with the street rules for drill teams.
- Service worker cache `rf-field-v4`, so phones that opened an older version take the new files.

Privacy: the phone's position is stored with each visit (`field_visits`), only when the phone sends
it, and the debrief shows only medians. Testers should know their walk is recorded. Ending a drill
does not delete it.

## API (officer login required)

| Method | Path | Does |
|---|---|---|
| GET | `/api/drill` | Drills (all districts), the running one in the active district, the safety text. |
| POST | `/api/drill` | Create: `{teams 1-4, cases 1-5, radius_m 50-300, doors_per_team 5-60, lat?, lon?, name?, plan_time_s?}`. Returns the drill and `codes` (once). 409 if a drill runs in the district or it has other open rings; 422 if the meeting point is outside the area or too few free buildings. |
| GET | `/api/drill/{id}` | The drill: plan, teams (doors today, phone signed in), rings, relaxed rules. No codes. |
| POST | `/api/drill/{id}/codes` | New codes for every team (old ones stop working). 409 after the end. |
| GET | `/api/drill/{id}/debrief` | The numbers above. |
| POST | `/api/drill/{id}/end` | Revoke codes, close the drill's rings and cases (and the cases its teams reported), supersede its live plans, restore paused teams. Repeating it is harmless. |

Phone side: `POST /api/field/report` visits may now include `lat`, `lon`, `accuracy_m`, `offline`.

Tests: `backend/tests/test_drill.py` (create on real-building positions within the radius, rings,
saved plan with recorded relaxations, codes hashed; debrief numbers from seeded phone batches,
including GPS median, offline count and SICK → case; nulls before dispatch; end revokes codes and
restores teams; new codes; auth; input checks) and
`test_field.py::test_visit_can_carry_the_phone_gps_and_offline_flag`.

## Limits and what is not verified

- **Not tried on a real phone or on real streets in this build.** The GPS bar, arrow, compass and
  wake lock were written against the browser APIs but not exercised on a device. Compass headings
  vary between phones and may need calibrating.
- Not run on Render yet (the branch must be deployed first). Planning time there is unmeasured.
- The laptop's own location ("Use this computer's location") is usually Wi-Fi based and can be off
  by 50 m or more: prefer the search or coordinates read from a phone map.
- One building is one target. A second drill in the same streets skips buildings already used by an
  earlier drill's rings; pick other streets or another area.
- DONE visits reduce the district's (synthetic) hygiene-kit stock, as in a real response.
- The tunnel commands above are the tools' own quick-starts, not tested by us.
