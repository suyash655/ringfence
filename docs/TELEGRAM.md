# Real phones through Telegram

Telegram is RingFence's real two-way phone channel. It is free, has no template rules (unlike the
WhatsApp trial, which refused free text with Twilio error 21654), and works on any phone with the
Telegram app. SMS and WhatsApp stay labelled as simulated or failing until proven.

**Status: works with a real bot on the live site.** On 31 Dec 2026, from one Android phone, a text report
became a case (the bot asked for the exact home), and the officer's phone received a plan and approved it
with the code. 6 offline tests cover the channel. **Not tried yet:** a team leader's `DONE` reply from a
real phone, several phones at once, iPhone.

## What it does

| Who | How they join | What they can do |
|---|---|---|
| Anyone (a nurse, a neighbour) | Scan the district's **report QR** (console → **Phones ▾**) and tap **Start** | Read the privacy notice, then send a report in their own words. It goes through the same guardrails and intake agent as every other message and appears as a case within seconds. They get the reply in their chat. They can **never** approve anything. |
| A named person (officer, team leader) | The officer presses **Link** next to the person; the phone scans that one-time QR (10 minutes, single use) | The officer's phone gets approval cards and can reply `APPROVE <code>` (ledger channel `telegram`, strength strong). A team leader's phone gets the house list and can reply `DONE 14 15, SICK 17`. |

`/stop` stops messages to that chat; `/start` again re-joins. Group chats are ignored.

## Set it up (about 3 minutes)

1. In Telegram, open **@BotFather**, send `/newbot`, choose a name and a username ending in `bot`.
2. BotFather replies with a token. Paste it into `.env` as `TELEGRAM_BOT_TOKEN=...`
   **Never paste it into chat, code or a commit.** `.env` is git-ignored and a hook blocks it.
3. Restart RingFence. The console's channel strip shows Telegram as configured, then **LIVE** after
   the first message in or out actually works.
4. Console → **Phones ▾** → **Show QR**. Scan it with a phone and send a test report.

Only one copy of RingFence may poll a bot token at a time (Telegram rule). Test servers set
`RINGFENCE_TELEGRAM_POLL=0`.

## Privacy and safety

- The Telegram chat id is stored only to reply; it is never shown in the console or the API, and
  never logged. The bot token is replaced with `<token>` in every error message.
- A public chat cannot send a report until the privacy notice has been shown.
- A public reporter is a person with no RingFence account: approvals from them are refused like any
  other unknown sender. A stranger who guesses a link code gets nothing (codes are salted hashes,
  single use, 10 minutes).
- The reply to a public reporter says plainly that it is not a diagnosis.
