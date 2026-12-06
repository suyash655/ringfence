# RingFence design spec (feed this to any coding agent on every screen)

> **The images in this folder are Layer 0 mock-ups, not the built product.** `console.png` shows things
> that were never built (a satellite layer, "Kobo live", USSD) and a "92% of simulated runs" figure that
> was never measured. For what is built and measured, see `README.md` and `docs/RESULTS.md`.

## Idea: "field cartography + dispatch log"
RingFence should look like a printed situation report and a survey map: something a health ministry operations room would pin on a wall. It should not look like a SaaS landing page.

## Banned (common "vibe-coded" tells)
- Purple, indigo or blue-to-purple gradients, and gradient text
- Inter as the only font, chosen by default
- A centred hero followed by three rounded feature cards with an icon and a headline
- Glassmorphism, glow, drop shadows, or a coloured left-border on rounded cards
- Emoji as icons, and a different accent colour on every block
- Vague claims ("Revolutionize outbreak response with AI")
- Invented metrics: every number is a real source or a run output, or is labelled DEMO

## Type
| Role | Font | Use |
|---|---|---|
| Display / labels | Barlow Condensed 600 | Headings, ring IDs, big numbers (signage feel) |
| Body | Barlow 400/500 | Sentences, buttons |
| Data | IBM Plex Mono 400/500 | Timestamps, codes, building numbers, log lines |

- All-caps only for small labels, with letter-spacing of 0.06em.
- In the field app, body text is at least 18px and key numbers at least 40px.

## Colour (one accent: hi-vis orange)
| Token | Hex | Meaning |
|---|---|---|
| paper | #F3F0E8 | Background (printed map paper) |
| ink | #15171A | Text, rules |
| rule | #CEC7B6 | Hairlines, grid |
| signal | #E4570B | Active ring, alerts, the one primary button (hi-vis vest orange) |
| done | #2C7A3F | Home protected / ring covered |
| partial | #D29A00 | Partly done |
| watch | #3E5C76 | Ring in its watch period |
| locked | ink outline, no fill | Locked or refused, needs a revisit |

Status is never shown by colour alone: every status also has a text label or a pattern.

## Shape and layout
- Square corners (2px max). Hairline rules (1px of `rule`) instead of cards.
- Ledger tables with tabular numerals, aligned to a 4px grid.
- The map is the hero of every officer screen: a scale bar, a north arrow, a 150 m ring label and data credits.
- The field app uses touch targets of at least 56px, one decision per screen, an icon plus a word on every button, and a light high-contrast theme for sunlight.

## Content
- Write in plain verbs: "Approve plan", "Record visit", "Next house".
- Every screen shows its data source and whether it is DEMO or real.
