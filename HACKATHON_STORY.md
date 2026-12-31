# RingFence: our hackathon story

Try it: [2-minute guided tour](https://ringfence.onrender.com/console.html?tour=1) · Set it up: [README.md](README.md)

## Inspiration

When someone gets cholera, the homes next door are at the highest risk: mostly within about 100 metres, for about a week (Ratnayake et al., Lancet Infectious Diseases, 2021). Response teams rush there. But in Borno, Nigeria, 94.1% of neighbour homes got every activity and only 44.3% got every supply (O'Keeffe et al., PLOS Medicine, 2024). A review of 18 responses found homes were hard to find in 6, and resources ran short in 11 (Dunoyer et al., PLOS Neglected Tropical Diseases, 2025).

Finding the homes, splitting the teams and counting the kits is planning work. Software can do that part.

## What it does

1. A nurse sends one text. AI turns it into a typed case.
2. If the home is not exact, it asks. It never guesses a place.
3. It draws a 150 m ring and counts the real buildings inside.
4. A solver decides which team goes to which door on which day. If the goal is impossible, it proves that, gives the best goal that is possible, and proves the fewest extra teams and kits that would fix it.
5. An officer approves the exact plan with a code. Change the plan, and the code stops working.
6. Teams use a phone app that points to the next door and works without signal.
7. The office sees each home turn green, and an agent warns about teams in trouble.

## How we built it

Message → guardrails → Intake agent → exact home → solver → second checker → officer's code → team phones → live map.

| Part | Who decides |
|---|---|
| Reading a messy message | AI model (Gemini) |
| Where the home is | An officer's pin, or a precise address |
| Which doors, team and day | OR-Tools CP-SAT solver |
| Is the plan valid | A separate checker, written on its own |
| Relaxing a rule | The AI may suggest it. Only an officer can accept it |
| Sending teams out | Only after a person approves |

**Five AI agents**
- **Intake:** free text to a typed case.
- **Planner:** runs the solver, and picks a tested repair at most 3 times.
- **Coordinator:** takes a plain request and hands work to the other two. It has no approve or send tool.
- **Follow-up:** prepares the next day and re-plans what is left.
- **Field watch:** looks for problems while teams are out. It warns, it never acts.

Other organisations' agents can report a case or ask for ring status over the open A2A protocol. They cannot approve. Every step of every agent run is stored and can be opened in the app.

One FastAPI process with a SQLite database. The pages are plain HTML and JavaScript.

## Challenges we ran into

- **AI cannot be trusted with exact rules.** So the model only reads and explains. The solver plans, separate code checks, and every number the model writes is compared with the data.
- **Some goals cannot be met.** A normal planner just fails. Ours proves it, names the rings that clash, gives the best goal that can be reached, and works out the least help that would make the first goal possible. On our demo map that is 2 extra teams, and it proves 1 is not enough.
- **Bad signal.** Visits are saved on the phone and counted once, even if they are sent twice.
- **Tricks hidden in messages** ("ignore all previous instructions") are flagged. The case is kept, so a real report is not lost.
- **A small free server.** With no AI key or a busy model, the app falls back to a clearly labelled rule-based reader.

## Accomplishments that we're proud of

- **788 automated tests** pass, plus a 20-step browser check.
- **Live Gemini:** Intake read **35 of 36** new cases correctly (4 more were not scored, because the API returned errors). The other four agents passed **13 of 13** tasks. One of those needs no model call.
- **19 of 19 attack tests blocked on live Gemini.** 10 of them reached the model; code stopped the other 9 first.
- **20 districts planned in 49 seconds** on one laptop, with no data leaking between districts.
- **Two real outbreaks replayed**, Beira 2019 and Harare 2018: real dates and published counts, simulated homes. 29 cases and 29 rings in each. When teams or kits ran short, it stopped and asked for help.
- **It works on a real phone:** a report and an approval through Telegram, and a visit saved in the field app.

We wrote these tests and tasks ourselves. They are not field results.

## What we learned

Let AI handle language, and let maths handle rules. The most useful thing our agent says is often "no": no, that place is not exact; no, that goal is impossible; no, I cannot approve this.

## What's next for RingFence

1. A field drill with a health team, on real streets. The drill kit is already in the app.
2. A clinician to review the advice text, and native speakers to check the translations.
3. Accounts for each district and a bigger database, so many districts can work at once.

## What is real and what is simulated

- **Real:** building shapes (OpenStreetMap), the solver and its proofs, live Gemini, offline sync, the A2A calls, Telegram on a real phone, and the outbreak dates and counts.
- **Simulated:** cases, teams, messages to the four demo teams, and patients' homes.
- **Not done yet:** no health worker has used it, and a clinician has not reviewed the advice text.

## Credits

Google Gemini, Google OR-Tools, FastAPI, deck.gl, the A2A SDK, map data © OpenStreetMap contributors (ODbL). The videos' voice and character drawings are AI-generated (vidIQ); the music was generated for these videos. We used AI coding tools (Claude Code) to build the project and the videos.
