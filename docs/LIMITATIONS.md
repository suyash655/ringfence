# Known limitations

These are stated plainly so nobody has to find them for us. Each is also noted in `docs/LAYERS.md`
for the layer where it came up.

## Not verified (needs credentials or tools we did not have)
- **Live LLM (Gemini): verified for intake.** `gemini-2.5-flash` passed 15/16 in-sample cases (2026-12-04). It also passed 35/36 scored held-out cases written after the prompt was frozen (2026-12-06; 4 not scored because of Gemini API errors). See `docs/RESULTS.md` §6. The other agents' live runs are not scored yet. If Gemini fails during use (rate limit or outage), intake falls back to the labelled rule-based reader and records a `model_fallback` warning, so a report is never lost.
- **Live WhatsApp (Twilio): tried, refused.** On 2026-12-04 a real send was refused with Twilio error 21654 ("ContentSid Required"). This new trial account ("One Console" WhatsApp tryout, its own test number, join code `twilio-trial`) only sends Twilio's own fixed templates, and those have no variables. So it cannot carry RingFence's approval card. Joining the tryout did not change this. The console now shows WhatsApp as **FAILING** after a refused send, and **LIVE** only after Twilio accepts one; every officer message falls back to the simulated phone. Unverified: whether an upgraded (paid) account or a classic sandbox would allow free text.
- **Telegram: connected, not yet proven end to end.** A real bot token is configured in `.env`, and the bot connects and receives messages. A full round trip on a real phone (a report becomes a case, a team gets its list, the officer approves from the phone) has not been recorded yet. The two-way channel passes 6 offline tests. See `docs/TELEGRAM.md`.
- **USSD (Africa's Talking).** Design only: no adapter is built. The approval policy already refuses USSD approvals.
- **Docker image and hosted deployment.** A real `docker build` has not been run on this machine (Docker is not installed). CI now has a `docker` job that builds the Linux image, starts it, and checks `/health` and the console page. It runs on the first push to GitHub, so until then the Linux build is untested. HF Spaces needs the owner's account.
- **`setup.sh` / `run.sh`** were run in Git Bash on Windows (both pass), but not on Linux or macOS.

## Evidence gaps
- **No health-outcome claim.** The simulator is uncalibrated and its risk weights are assumptions.
- **Intake evals are author-written.** The 40 held-out cases were written after the prompt was frozen, but by us, not taken from real field messages. This is not field accuracy. On those cases the rule-based mock scores only 24/40.
- **Red team is author-written** (19 attacks). It shows these defences work, not that the system is secure.
- **"What districts do today"** (first-come-first-served or an equal split) is an assumption to check in officer interviews.
- **Household counts** are estimates from footprint area. Some OSM buildings are not homes.

## Added 2026-12-04 (case curve, daily report, warnings, treatment points, scenario)
- **Case curve counts by day REPORTED, not symptom onset.** RingFence never asks for onset. Cases from before the response-day column existed show as "day not recorded", never guessed.
- **Daily report and de-identified CSV show only what is recorded.** No case-fatality rate, attack rate, age × sex table or forecast: the population, onset dates and outcomes are not collected. A death is a yes/no flag on a report (set when the report says someone died), with no date. The CSV has no free text and rounds locations to 3 decimals (~100 m); in DEMO mode its file name starts with `DEMO-`.
- **Warning limits are DEMO DEFAULTS.** `config/response_limits.json` (10 new cases in 3 days, 10 open rings) was chosen by us, not taken from GTFCC. The action texts say "verify against GTFCC guidance and your SOP". Edit the file; it is read on every refresh.
- **Possible-duplicate rule is simple.** Same district, last 48 h, same age band or unknown, and within 15 m or the same place text. It flags; the officer decides. Two people in one house reported together will be flagged too.
- **Treatment points come from OpenStreetMap and can be wrong.** The demo district's 11 facilities (fetched 2026-12-04) include duplicates and one oddly named entry: the officer switches those off. Temporary cholera treatment centres are rarely mapped, so the officer adds them on the map. Distances are straight-line, not travel time. The danger signs in the SICK reply are the WHO signs of severe dehydration; the exact wording and the four translations still need review by a clinician and native speakers. RingFence gives no clinical triage.
- **The Beira 2019 replay** uses REAL dates and case counts (sourced in `data/incidents/beira-2019.json`), but SIMULATED homes (patients' addresses are not public), made-up message wording, and only up to 4 of each day's cases (Beira had hundreds a day). No daily series was ever published, so 3 of the 8 days have no count. RingFence was not used in Beira; the replay shows planning work, not prevented cases. The satellite photos (Esri World Imagery) need internet, are not from 2019, and are not in the phone app.
- **The demo week is scripted.** The message texts, house positions, the officer's choices (pin, "same person", APPROVE) and the teams' door counts are scripted; one kit delivery (300) is scripted. Extraction, rings, plans, warnings and the curve are computed by the real code. DEMO mode only.
- **Solver timeouts.** With many rings the solver can stop at its time limit before finding any plan (status UNKNOWN). The console now says "No plan found within the time limit" instead of "rules cannot be met" when the lower bounds show no shortage.

## Added 2026-12-05 (code review, advisory council)
- **Code review: 10 defects fixed** (commit `2dfe3f3`, each with a regression test): a wrong-shape limits file no longer blanks the console; Run scenario never sends to real phones; "unknown" age matches in the duplicate rule; an OSM reload keeps clinic names the officer corrected; Telegram messages after /stop are handled; a link code for a deleted person is refused; re-pinning keeps the officer's "different person" decision; case pin and clinic placement cancel each other (Escape cancels both); CSV cells cannot start a spreadsheet formula; the scenario surfaces real errors.
- **Blocked messages were stored unredacted** (too long or rate-limited: the first 200 characters, before phone and e-mail redaction). Fixed 2026-12-05 with a test.
- **Defaults are RingFence's, not official guidance.** The 150 m radius is RingFence's default (published studies used 100-500 m; a Nigeria study used 150 m from the implementing organisations' SOP). The "30% by day 2" target, kits per home, day weights, 5 watch days and m² per household are demo assumptions. When the planner "proves the SOP impossible", it is these defaults that cannot be met.
- **The simulator's output is a toy-model score**, labelled "not a forecast of cases". It is uncalibrated, and it can still stop a plan that scores worse than the SOP split from reaching the officer.
- **Cases come in one at a time.** There is no import of a district's Excel line list. Today RingFence fits the first scattered cases best; line-list import is the first roadmap item.
- **The daily report is an activity report**, in English, not a ministry situation-report template: no cases by area or sex, no CFR, no dates of death, no count of items handed out, no "responded within 48 h" indicator.
- **No case classification.** A case is "suspected" from the report's words; there is no RDT or culture result field and no onset date.
- **Approval on a real phone has not been recorded.** The officer's approval code reaches a phone only through Telegram. The bot is now connected, but this round trip has not been tried yet. In the demo the code arrives in the simulated inbox.
- **The SICK advice text has not been reviewed by a clinician.** The reply says so.

### What RingFence keeps about a household
| Data | Where | Who sees it | How long |
|---|---|---|---|
| Report text (phones and e-mails redacted; **names not redacted**) | `events`, `messages`, `cases.description` | the officer (console) | until the database is reset or deleted: there is **no automatic deletion** |
| The place described and the pin (a Telegram location is kept to ~0.1 m) | `cases` | officer; teams see the case home on their list | same |
| Age band, death mentioned yes/no | `cases` | officer; daily report counts | same |
| Each building's visit status (done, locked, **refused**, sick) | `targets` | officer; the team that visited | same |
| Telegram chat id (to reply) | `telegram_links` | nobody: never shown or logged | until the person is unlinked |
| Phone numbers | only as salted hashes | nobody | same |
| De-identified CSV | download | whoever the officer gives it to | locations rounded to ~100 m and time to the second: **may still point to a home in a dense area** |

Backups (`scripts/backup_db.py`) keep 14 copies, unencrypted. Data retention and deletion rules, and a limit on revisiting refused doors, are roadmap items.

## Product gaps
- **Field app not tried on a real phone.** It was tested in headless Edge at phone size, including a real offline reload. Offline mode and GPS need HTTPS, except on localhost. See `docs/FIELD_APP.md`.
- **One officer account, demo-grade login** (team leaders have per-team phone codes, hashed and revocable). Auth sits behind one swappable dependency (`current_user`), but real auth is not built.
- **Judge mode lets anyone in the console "send as" any persona.** That is how the demo works. Real channels need verified webhooks.
- **Personal names in messages are not redacted.** Names can't be detected reliably without a model.
- **Idempotency keys only on field-app reports and field cases** (and on channel messages, by external id). A retried officer POST can still repeat an action. Agent runs are one at a time per district, which limits the damage.
- **Single worker, SQLite, one officer.** The officer can set up districts anywhere and switch between them, but works in one at a time; there is no per-district officer account and no Postgres.
- **Any place in the world (see `docs/LOCATIONS.md`):**
  - national cholera SOPs are **not** loaded: a new district gets RingFence's WHO/GTFCC-based defaults, marked *verify*, until the officer enters the national values (with a source);
  - the data-protection table names laws for about 40 countries (EU/EEA GDPR, UK, KE, NG, ZA, BR, IN, GH, UG, TZ); elsewhere it says "check national law". It is a pointer, not legal advice;
  - French, Spanish and Swahili message text and the extra keyword lists are RingFence's own translations, **not reviewed by native speakers**; languages outside the five fall back to English;
  - places with few mapped buildings in OpenStreetMap (fewer than 30 within 600 m) are refused rather than planned on thin data;
  - geocoding inside new districts calls Nominatim live (only Munhava has offline recordings).
- **Rings cannot be edited or merged by hand.** Overlapping buildings go to the nearest ring automatically.
- **Planner solver time limit 20 s.** From about 8 rings up it returns the best plan found, not a proven optimum. The checker still verifies it. A plan stopped too early can be vetoed by the simulator: that happened with 10 s (see RESULTS §3), so the limit was raised. If the solver finds no plan in time, RingFence uses the greedy plan, but only if the checker passes it, and labels it "greedy fallback". It does **not** call that case impossible: "impossible" is shown only when the solver proves it.
- **CI not yet run on GitHub.** `.github/workflows/ci.yml` (lint, tests, Docker build and health check) is written but runs only once the repository is pushed.
- **Coordinator agent: MOCK-LLM only.** Its Gemini path has not been run (no key), and the keyword policy is a stand-in, not a model.
- **A2A:**
  - tested with the official Python `a2a-sdk` client only;
  - no streaming, push notifications, REST/gRPC bindings or signed card;
  - partner keys are demo-grade bearer keys (no OAuth, expiry or per-partner scopes);
  - RingFence is an A2A server only: it does not call other agents.
  See `docs/AGENTS_A2A.md`.
