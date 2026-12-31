# Field app (team leader's phone)

`/field/` is an installable web app (PWA) for the leader of a health-worker team. It follows
`docs/design/field_app.png` and the field rules in `docs/design/DESIGN.md`:
- body text of 18 px or more, key numbers of 40 px or more;
- touch targets of 56 px or more;
- one decision per screen;
- an icon and a word on every button;
- a light, high-contrast theme;
- Portuguese first, with English one tap away.

**DEMO:** the team, cases and plan are synthetic; the buildings are real OpenStreetMap footprints, and
household numbers are estimates. The app says so on every screen.

## What a team leader does

| Tab | What it shows |
|---|---|
| **Today** | Homes left today; the next house with distance and direction (from the phone's GPS when it has a fix, else from the last house recorded, else from the team base); a big "Record visit" button; doors to revisit; the full door list; the team's own numbers, ring progress for the whole team, and the latest message for the team. |
| **Record visit** | "What happened here?" with these choices: Done, Nobody home / locked, Partly done, Refused, Someone is sick here. It shows how many kits to leave (one per household, an estimate). A visit can be undone. |
| **Map** | The team's doors coloured by status, the next door outlined in orange, the ring, and "show me" (GPS). |
| **New case** | A suspected case they met. Its place is either a building on their list, or the phone's GPS if it is accurate to 50 m and inside the district. Otherwise the officer places the pin. Either way, **the officer draws the ring**. |
| **Help** | "Ask the officer for help" with an optional note, the officer's messages, an end-of-day count of kits left in the bag, what each button means, and sign out. |

## How the officer gives a phone access

In the console, open **Teams → Phone app → Code → Create sign-in code**.
- The code (8 characters, e.g. `KUKB-STTS`) is shown **once**. Only a keyed hash (HMAC-SHA256) is stored.
- A code lasts 7 days. Creating a new code replaces the old one, and **Revoke phone access** signs that phone out at once.
- In judge mode, **Open the phone app as this team** opens `/field/#code=…`. The code is in the `#fragment`, so it is never sent to the server or written to its logs, and the app removes it from the address bar after signing in.
- After 10 wrong codes from one address in 10 minutes, sign-in is refused (HTTP 429).
- A phone session can only use `/api/field/*`. The officer API refuses it.

## Walking a real street (field test)

To try the app on real streets with real phones, follow `docs/FIELD_TEST.md`: the officer sets up a
**drill** at `/drill.html` on the real buildings around the testers, prints QR team cards, and reads a
debrief afterwards. For walking, the app also shows:
- the distance to the next door with a large arrow (it follows the compass where the phone gives a
  heading, otherwise it is north-up and says so), and how good the GPS fix is, in words;
- the phone's position and accuracy saved with each visit, so the debrief can show how far from the
  door each visit was recorded;
- a count of visits saved offline and then sent, and a keep-screen-on switch;
- an orange DRILL strip on drill teams, and the drill's own day (day 1 = the drill's first day).

While the app is open it counts as "seen" (it reloads every 60 s), so the operations room and the
field watch can tell an open phone from a lost one.

## Works without signal

- Every tap is saved on the phone first (`localStorage`). Waiting taps are sent as a **batch** with an **idempotency key**.
- If a batch reached the server but the answer was lost, the phone re-sends the **same key** and the server applies it **once**.
- If two taps in one batch are for the same building (for example LOCKED, then DONE on a revisit), the **last one wins**.
- If the server blocks a batch (rate limit), nothing was applied, so the phone retries later with a new key.
- A service worker keeps the app's own files and the district map available offline. It never caches or replays API answers.
- The banner always says where things stand: "No signal · 2 visits saved on phone", "1 report waiting to send", or "All reports sent · 16:42".

## One code path for every channel

The app sends structured taps (`{building, status}`). The server turns them into the **same keyword
text an SMS reply would carry** (`DONE 185 183, LOCKED 186`). That text goes through
`inbound.receive`, so the guardrails, the parser, the audit trail, the "only buildings on this team's
dispatched list" rule, and the SICK → new case → ring reopened rule are all shared with SMS and judge mode.

The officer sees each report in the inbox. A HELP note is shown to the officer as text only and is
**never parsed**, so a note such as "done 14" cannot change a building (test: `test_help_note_is_shown_but_never_parsed`).

## Officer console on a phone

Below 900 px wide, the console stacks its parts in this order:
1. key numbers;
2. map;
3. decision card (approve or dispatch);
4. rings;
5. teams;
6. agent log;
7. inbox.

Buttons are at least 44 px. Checked at 390 × 844 in headless Edge: no sideways scrolling, and no buttons under 40 px.

## Verified

- `backend/tests/test_field.py` (9 tests) covers:
  - the code is hashed;
  - a new code replaces the old one, and revoking ends the session at once;
  - a field session cannot use officer routes;
  - the sign-in rate limit;
  - the door list equals the dispatched plan;
  - a re-sent batch is applied once;
  - a batch blocked by the rate limit gets HTTP 429 and is kept for retry, even if the same key is sent again;
  - the last tap wins;
  - other teams' buildings are rejected;
  - a note is never parsed;
  - SICK reopens the ring;
  - the GPS precision rule.
- Headless Microsoft Edge at 390 × 844, against a throwaway server:
  - sign-in;
  - record a visit;
  - **a real offline reload** (`context.set_offline`): the service worker served the app and the last door list;
  - a visit recorded offline was sent by itself when the network returned, and the server showed it DONE;
  - map, new case and help;
  - no page errors.
- The lost-answer case: the batch reached the server, the phone was told it failed, and it re-sent the same key. The database showed one event, and stock was deducted once.

## Not verified / limits

- **Tried on one Android phone (31 Dec 2026, live site):** sign-in, GPS, the arrow and saving a visit worked. The phone was far from Beira, so nobody walked to a door with it. iPhone, "Add to home screen" and offline mode were not tried on a real phone.
- **Service workers and GPS need HTTPS**, except on `localhost`. A phone opening `http://<laptop-ip>:8000/field/` on the same Wi-Fi gets the app, but **no offline mode and no GPS**. For a real phone, deploy behind HTTPS (`docs/DEPLOY.md`).
- Saved visits live in the phone's browser storage. Clearing site data, or signing out with unsent visits (the app warns first), loses them.
- Directions are a straight line: a distance and an arrow (compass-following only where the phone gives a heading).
  There are no street names or door descriptions: the data has none.
- Compass direction, GPS accuracy at a real door and keep-screen-on have not been checked on a phone.
- The kits-left count is a message to the officer. It does not change the store stock.
- The Portuguese text was written by us and has not been reviewed by a native speaker from Beira.
