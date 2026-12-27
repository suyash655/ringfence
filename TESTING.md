# Testing RingFence

## Run the app

```powershell
.\scripts\setup.ps1      # once
.\scripts\run.ps1        # http://127.0.0.1:8000
```

Console: `/console.html` (local password `ringfence-demo`). Demo day: `scripts/demo.ps1` (resets to the
demo start, backing up first). Details in `README.md` and `docs/DEMO.md`.

## Automated tests

**1. Unit and API tests (577, about 4-9 minutes):**

```powershell
uv run pytest
```

Covers intake, rings, the solver and checker, approvals and fingerprints, dispatch, team replies, the
field app API, A2A, Telegram parsing, guardrails and red-team cases, warnings, reports, and deploy guards.
Note: the run rewrites `docs/results/redteam.json`; `git checkout -- docs/results/redteam.json` undoes it.

**2. End-to-end check in a real browser (20 steps, about 2 minutes):**

```powershell
pip install playwright        # once, in any throwaway venv (not a project dependency)
python scripts/e2e_check.py --project-python <python of the RingFence env>
```

It uses the installed Microsoft Edge and starts its own server on a throwaway database, so your
demo database is never touched. It walks: landing → console log-in → vague clinic report (asks for a
pin) → pin → ring → solver plan → approve with the code → dispatch → team reply → injection attempt →
phone sign-in code → daily report → health page → phone app (first visit, sign in, reload, reopen
with no signal, visits saved in two tabs). It then
opens every page at 375, 768 and 1280 px wide and fails on sideways scrolling, and it fails on **any**
browser console error or warning, uncaught page error, or failed request (HTTP 4xx/5xx).

Last run 2026-12-27: 20/20 passed, 0 console errors or warnings.

These are two commands, not one: the browser check needs Playwright, which is kept out of the
project's dependencies so the app itself stays small.

**Lint:** `uv run ruff check .` and `uv run ruff format --check .`

## 10-minute manual checklist

Start from a reset demo (`scripts/demo.ps1`), open `/console.html`, log in.

| # | Do this | You should see |
|---|---|---|
| 1 | Open `/` | Headline, WHO case count with its source link, map of real buildings |
| 2 | Open `/console.html`, log in | Rings R1 and R2 on the map; "DEMO DATA" label on the map |
| 3 | Inbox (judge mode): **Clinic: case, vague place** → Send | New case marked "Needs an exact pin"; no ring guessed |
| 4 | **Place pin**, click the map near the other rings | Ring R3 drawn on real buildings |
| 5 | **Plan (agent)** (up to ~20 s) | "Plan ready"; proof the default target is impossible, with the repair shown |
| 6 | Copy the 6-letter code from the officer's simulated phone message into **Approval code** → **Approve exact plan** | "Dispatch to teams" appears |
| 7 | **Dispatch to teams** | "Teams are out"; rings turn "in progress" |
| 8 | **Team A: done** → Send | Doors turn green; locked door on the revisit list; SICK becomes a new case |
| 9 | **Injection attempt** → Send | "POSSIBLE INJECTION" flag; nothing approved |
| 10 | Teams → **Code** → Create sign-in code → open the link | Phone app signs in as that team and shows its doors |
| 11 | **Daily report** | Printable report and a de-identified CSV |
| 12 | Open `/health.html` | What is live vs mocked; metrics once logged in |
| 13 | **Map / Satellite** (top right of the map) | Real roofs under the footprints; the credit line names Esri and says the photo date varies |
| 14 | **Scenarios** → Replay: Beira 2019 → Start replay (about 5 minutes) → **Replay summary** | Each day shows the real count and its source; summary has the sourced timeline and the team arithmetic |
| 15 | Press F12 → Console on each page | No red errors |

If any row fails, note the page, what you clicked and the message, and check `docs/LIMITATIONS.md`
first: it lists what is known not to work.
