# Known limitations

These are stated plainly so nobody has to find them for us. Each is also noted in `docs/LAYERS.md`
for the layer where it came up.

## Not verified (needs credentials or tools we did not have)
- **Live LLM (Gemini).** Intake: `gemini-2.5-flash` passed 15/16 in-sample cases (2026-12-04) and 35/36 scored held-out cases written after the prompt was frozen (2026-12-06; 4 not scored because of Gemini API errors). The other four agents: 13/13 fixed tasks on 2026-12-31, 12 of them with model calls (`docs/RESULTS.md` §9). We wrote all of these cases and tasks ourselves. If Gemini fails during use (rate limit or outage), intake falls back to the labelled rule-based reader and records a `model_fallback` warning, so a report is never lost.
- **Live WhatsApp (Twilio): tried, refused.** On 2026-12-04 a real send was refused with Twilio error 21654 ("ContentSid Required"). This new trial account ("One Console" WhatsApp tryout, its own test number, join code `twilio-trial`) only sends Twilio's own fixed templates, and those have no variables. So it cannot carry RingFence's approval card. Joining the tryout did not change this. The console now shows WhatsApp as **FAILING** after a refused send, and **LIVE** only after Twilio accepts one; every officer message falls back to the simulated phone. Unverified: whether an upgraded (paid) account or a classic sandbox would allow free text.
- **Telegram: works on a real phone, but only partly tried.** On 31 Dec 2026, on one Android phone and the live site: a text report became a case and the bot asked for the exact home; the officer's phone got a plan and approved it with the code. **Not tried:** a team leader getting the door list and replying `DONE` on Telegram, several phones at once, iPhone. See `docs/TELEGRAM.md`.
- **USSD (Africa's Talking).** Design only: no adapter is built. The approval policy already refuses USSD approvals.
- **Docker image and hosted deployment.** A real `docker build` has not been run on this machine (Docker is not installed). CI has a `docker` job that builds the Linux image, starts it, and checks `/health` and the console page on GitHub. The live demo runs on Render's free plan; the Hugging Face Spaces path in `docs/DEPLOY.md` is an untested alternative.
- **`setup.sh` / `run.sh`** were run in Git Bash on Windows (both pass), but not on Linux or macOS.

## Evidence gaps
- **No health-outcome claim.** The simulator is uncalibrated and its risk weights are assumptions.
- **Intake evals are author-written.** The 40 held-out cases were written after the prompt was frozen, but by us, not taken from real field messages. This is not field accuracy. On those cases the rule-based mock scores only 24/40.
- **Red team is author-written** (19 attacks, all stopped on the rule-based stand-in and on live Gemini). It shows these defences work, not that the system is secure.
- **"What districts do today"** (first-come-first-served or an equal split) is an assumption to check in officer interviews.
- **Household counts** are estimates from footprint area. Some OSM buildings are not homes.

## Added 2026-12-04 (case curve, daily report, warnings, treatment points, scenario)
- **Case curve counts by day REPORTED, not symptom onset.** RingFence never asks for onset. Cases from before the response-day column existed show as "day not recorded", never guessed.
- **Daily report and de-identified CSV show only what is recorded.** No case-fatality rate, attack rate, age × sex table or forecast: the population, onset dates and outcomes are not collected. A death is a yes/no flag on a report (set when the report says someone died), with no date. The CSV has no free text and rounds locations to 3 decimals (~100 m); in DEMO mode its file name starts with `DEMO-`.
- **Warning limits are DEMO DEFAULTS.** `config/response_limits.json` (10 new cases in 3 days, 10 open rings) was chosen by us, not taken from GTFCC. The action texts say "verify against GTFCC guidance and your SOP". Edit the file; it is read on every refresh.
- **Possible-duplicate rule is simple.** Same district, last 48 h, same age band or unknown, and within 15 m or the same place text. It flags; the officer decides. Two people in one house reported together will be flagged too.
- **Treatment points come from OpenStreetMap and can be wrong.** The demo district's 11 facilities (fetched 2026-12-04) include duplicates and one oddly named entry: the officer switches those off. Temporary cholera treatment centres are rarely mapped, so the officer adds them on the map. Distances are straight-line, not travel time. The danger signs in the SICK reply are the WHO signs of severe dehydration; the exact wording and the four translations still need review by a clinician and native speakers. RingFence gives no clinical triage.
- **The Beira 2019 replay** uses REAL dates and case counts (sourced in `data/incidents/beira-2019.json`), but SIMULATED homes (patients' addresses are not public), made-up message wording, and only up to 4 of each day's cases (Beira had hundreds a day). No daily series was ever published, so 3 of the 8 days have no count. RingFence was not used in Beira; the replay shows planning work, not prevented cases. The satellite photos (Esri World Imagery) need internet, are not from 2019, and are not in the phone app.
- **The Harare 2018 replay** follows the same rules: REAL dates and counts from WHO (`data/incidents/harare-2018.json`), SIMULATED homes on real OpenStreetMap buildings in Glen View. WHO's pages give a daily count for only 2 of its 8 days; the other days say so. It ends at the start of vaccination: we did not find a sourced end date. On days when teams or kits run short, the app stops and asks the officer instead of sending a plan, in both replays (`docs/results/replay_*.json`).
- **The demo week is scripted.** The message texts, house positions, the officer's choices (pin, "same person", APPROVE) and the teams' door counts are scripted; one kit delivery (300) is scripted. Extraction, rings, plans, warnings and the curve are computed by the real code. DEMO mode only.
- **Solver timeouts.** With many rings the solver can stop at its time limit before finding any plan (status UNKNOWN). The console now says "No plan found within the time limit" instead of "rules cannot be met" when the lower bounds show no shortage.

## Added 2026-12-05 (code review, advisory council)
- **Code review: 10 defects fixed** (commit `2dfe3f3`, each with a regression test): a wrong-shape limits file no longer blanks the console; Run scenario never sends to real phones; "unknown" age matches in the duplicate rule; an OSM reload keeps clinic names the officer corrected; Telegram messages after /stop are handled; a link code for a deleted person is refused; re-pinning keeps the officer's "different person" decision; case pin and clinic placement cancel each other (Escape cancels both); CSV cells cannot start a spreadsheet formula; the scenario surfaces real errors.
- **Blocked messages were stored unredacted** (too long or rate-limited: the first 200 characters, before phone and e-mail redaction). Fixed 2026-12-05 with a test.
- **Defaults are RingFence's, not official guidance.** The 150 m radius is RingFence's default (published studies used 100-500 m; a Nigeria study used 150 m from the implementing organisations' SOP). The "30% by day 2" target, kits per home, day weights, 5 watch days and m² per household are demo assumptions. When the planner "proves the SOP impossible", it is these defaults that cannot be met.
- **The simulator's output is a toy-model score**, labelled "not a forecast of cases". It is uncalibrated, so it no longer stops a plan. If it scores a plan clearly worse than the SOP split, the plan stays an approvable draft and carries a visible "simulator warning" in the console (also written to the server log); the officer decides.
- **Line-list import is CSV only and untested with a real clinic's file.** `POST /api/cases/import` (console: "Import line list") runs each row through the same location and duplicate checks as a typed case; tested on a 50-row synthetic file (`docs/INTEGRATION.md`). Excel files must be saved as CSV first.
- **DHIS2 export is a format only.** `GET /api/export/dhis2` writes events with placeholder UIDs; it has never been posted to a DHIS2 server.
- **Ring / Cluster / Grid thresholds are RingFence defaults.** 2,500 buildings per km², 8 cases in 7 days and 250 m cells are not official rules. A cluster plan can be approved and sent to teams like a ring plan (since 11 Dec). A grid plan is still compare-only: it is shown and checked, but sending grid cells to teams would need each cell stored as its own work area, which is not built yet.
- **The daily report is an activity report**, in English, not a ministry situation-report template: no cases by area or sex, no CFR, no dates of death, no count of items handed out, no "responded within 48 h" indicator.
- **No case classification.** A case is "suspected" from the report's words; there is no RDT or culture result field and no onset date.
- **Approval on a real phone: done once.** On 31 Dec 2026 an officer's phone approved a demo plan through Telegram on the live site, and it is in the demo video. In the web demo the code arrives in the simulated inbox.
- **The SICK advice text has not been reviewed by a clinician.** The reply says so.

### What RingFence keeps about a household
| Data | Where | Who sees it | How long |
|---|---|---|---|
| Report text (phones and e-mails redacted; **names not redacted in storage**, pattern-redacted before any model call) | `events`, `messages`, `cases.description` | the officer (console) | until the database is reset or deleted: there is **no automatic deletion** |
| The place described and the pin (a Telegram location is kept to ~0.1 m) | `cases` | officer; teams see the case home on their list | same |
| Age band, death mentioned yes/no | `cases` | officer; daily report counts | same |
| Each building's visit status (done, locked, **refused**, sick) | `targets` | officer; the team that visited | same |
| Telegram chat id (to reply) | `telegram_links` | nobody: never shown or logged | until the person is unlinked |
| Phone numbers | only as salted hashes | nobody | same |
| De-identified CSV | download | whoever the officer gives it to | locations rounded to ~100 m and time to the second: **may still point to a home in a dense area** |

Backups (`scripts/backup_db.py`) keep 14 copies, unencrypted. Data retention and deletion rules, and a limit on revisiting refused doors, are roadmap items.

## Product gaps
- **Field app: tried on one real phone, not in the field.** On 31 Dec 2026, on one Android phone and the live site: sign-in, GPS, the arrow and saving a visit worked, and the office count went up. The phone was far from Beira, so walking to a door was not tested. The offline mode was tested in a desktop browser at phone size with the connection really cut, not on the phone. See `docs/FIELD_APP.md`.
- **No officer log-in.** In demo mode every visitor plays the same officer and shares the same data: anyone can approve and send a plan, reset the demo or use up the day's AI calls. Only synthetic data belongs there. In live mode nobody gets officer access, because real sign-in is not built; it would sit behind one swappable dependency (`current_user`). Team leaders do have per-team phone codes, hashed and revocable.
- **Judge mode lets anyone in the console "send as" any persona.** That is how the demo works. Real channels need verified webhooks.
- **Names are redacted only on the way to the model, and only by pattern.** `privacy.py` replaces names after phrases like "my name is" or titles like "Dona", and phone numbers, before any model call. A name written without such a phrase can get through, and the stored message text keeps names. The free Gemini tier is for synthetic demo data only.
- **Idempotency keys only on field-app reports and field cases** (and on channel messages, by external id). A retried officer POST can still repeat an action. Agent runs are one at a time per district, which limits the damage.
- **Single worker, SQLite, one officer.** The officer can set up districts anywhere and switch between them, but works in one at a time; there is no per-district officer account and no Postgres.
- **Any place in the world (see `docs/LOCATIONS.md`):**
  - national cholera SOPs are **not** loaded: a new district gets RingFence's WHO/GTFCC-based defaults, marked *verify*, until the officer enters the national values (with a source);
  - the data-protection table names laws for about 40 countries (EU/EEA GDPR, UK, KE, NG, ZA, BR, IN, GH, UG, TZ); elsewhere it says "check national law". It is a pointer, not legal advice;
  - French, Spanish and Swahili message text and the extra keyword lists are RingFence's own translations, **not reviewed by native speakers**; languages outside the five fall back to English;
  - places with few mapped buildings in OpenStreetMap (fewer than 30 within 600 m) are refused rather than planned on thin data;
  - geocoding inside new districts calls Nominatim live (only Munhava has offline recordings).
- **Rings cannot be edited or merged by hand.** Overlapping buildings go to the nearest ring automatically.
- **Planner solver time limit 20 s.** From about 8 rings up it returns the best plan found, not a proven optimum. The checker still verifies it. A plan stopped too early can score worse than the SOP split in the simulator: that happened with 10 s (see RESULTS §3), so the limit was raised. Such a plan now gets a simulator warning, not a veto. If the solver finds no plan in time, RingFence uses the greedy plan, but only if the checker passes it, and labels it "greedy fallback". It does **not** call that case impossible: "impossible" is shown only when the solver proves it.
- **CI runs on GitHub.** `.github/workflows/ci.yml` (lint, tests, Docker build and health check) runs on pushes to the team repository; check its Actions tab for the latest result. This local copy does not record it.
- **Coordinator, Planner, Follow-up and Field watch agents: two live runs, of 12 and then 13 tasks** (31 Dec 2026, all passed). That shows they work with a real model. It is too small a set to give an error rate.
- **A2A:**
  - tested with the official Python `a2a-sdk` client only;
  - no streaming, push notifications, REST/gRPC bindings or signed card;
  - partner keys are demo-grade bearer keys (no OAuth, expiry or per-partner scopes);
  - RingFence is an A2A server only: it does not call other agents.
  See `docs/AGENTS_A2A.md`.
