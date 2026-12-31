# Real-outbreak replays

Each `*.json` file here is one real outbreak that the console can replay (**Scenarios → Replay**).
Adding or swapping an outbreak needs no code change: drop in a file in this format, restart the server.

## The honesty rules the code enforces

- Every timeline line and every real daily count names a `source` key, and that key must be listed under `sources`.
  If one does not, the file is refused and is not offered in the console.
- `replayed` (cases actually played through RingFence that day) can never exceed `real_new_cases`.
- Patients' homes are never public, so replayed cases sit on random real buildings of `map_district`
  (fixed `seed`, at least `min_gap_m` apart). The console labels them **SIMULATED homes**. Message wording is made up.

## Format

```jsonc
{
  "id": "beira-2019",                 // same as the file name
  "title": "Beira 2019 (after Cyclone Idai)",
  "place": "Beira", "country": "Mozambique",
  "map_district": "munhava",          // the RingFence district whose real buildings are used
  "declared": "2019-03-27", "ended": "2019-06-17",  // REAL; leave "ended" out if no source gives it
  "map": {"name": "Glen View, Harare, Zimbabwe", "lat": -17.9, "lon": 30.9, "country_code": "ZW",
          "buildings": "glen_view_osm_buildings.json"},  // optional: its own map, from a file in data/cache
  "summary": "…plain-language summary, every number also in the timeline…",
  "honesty": "…what is real and what is simulated…",
  "sources": {
    "pbs30": {"short": "AP via PBS, 30 Mar 2019", "title": "…", "url": "https://…", "published": "2019-03-30"}
  },
  "timeline": [                       // REAL events, oldest first; the last one is the "end" date
    {"date": "2019-03-27", "event": "Cholera declared in Beira with 5 cases", "number": 5, "source": "pbs30"},
    {"date": "…", "event": "…", "source": "…", "verify": true}   // verify: shown with a VERIFY tag
  ],
  "replay": {
    "seed": 2019, "min_gap_m": 120, "place_words": "Munhava",
    "vaccination_began": "2019-04-03",
    "days": [                         // one entry per replayed day
      {"date": "2019-03-29", "real_new_cases": 134, "scope": "Beira", "source": "pbs29",
       "derived": "139 cumulative minus 5", "replayed": 4},
      {"date": "2019-03-31", "real_new_cases": null, "replayed": 4,
       "note": "no count found for this day"}  // null = no published count; say so in the note
    ]
  }
}
```

## Beira 2019: where the numbers come from

Compiled 2026-12-05 from WHO, OCHA, UNICEF, MISAU bulletins, AP and WHO/MapAction maps (all linked in the
file). Spot-checked by hand: the vaccine doses (884,953), the request date (21 March), "almost 1500" cases on 3 April,
271 cases on 30 March, and the 70–100 m radius in Finger et al. 2018. Marked `verify`: the first confirmed case
at the Munhava health centre (UNICEF), the peak date (inferred), and Beira's final total of 4,745 (read from a PDF
table that was not re-checked). No daily case series was ever published, so only the days with a published
count have one.

## Harare 2018: where the numbers come from

Compiled 2026-12-31 from two WHO Disease Outbreak News pages (20 Sep and 5 Oct 2018) and a WHO AFRO page, all linked in the
file. They give a daily count for only 2 of the 8 replayed days (25 on 5 September, 473 on 9 September). The other days say so.
Cases rose fastest in Glen View and Budiriro, so the replay uses Glen View's real OpenStreetMap buildings.
