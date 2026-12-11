# Integration: line-list import and DHIS2 export

Two ways RingFence exchanges data with the rest of a district's system. Both need the officer
session. Sample data in this repo is **synthetic**.

## 1. Line-list import (CSV)

Console: **Import line list** (top left of the map). API: `POST /api/cases/import` with JSON
`{"csv": "<file text>"}`. Code: `backend/ringfence/linelist.py`.

Sample: `data/samples/linelist_synthetic_50.csv` (50 SYNTHETIC rows in the demo district).

### Columns

Header names are case-insensitive; other columns are ignored. Lines starting with `#` before the
header are skipped. At most 500 rows and 512 KB per import; a bigger file, or one without a
`location_text` or `lat`/`lon` column, is refused as a whole and nothing is imported.

| Column | Meaning | Checks |
|---|---|---|
| `reported_date` | date reported, `YYYY-MM-DD` | optional; a malformed or future date rejects the row |
| `location_text` | address or landmark | used only when lat/lon are empty |
| `lat`, `lon` | decimal degrees | both or neither; must be inside the district's mapped area |
| `age` | years (or `under5` / `5to14` / `15plus`) | turned into the age band used for duplicate checks |
| `sex` | M / F | kept in the case note only; never exported |
| `notes` | free text | stored in the case note (200 characters); never sent to a model |

The whole file is untrusted text. No model reads it: every decision is a rule. Cases are created
with the same function as a typed case (`services.create_case`), so labels, the duplicate check and
the day stamp are identical. Like `POST /api/cases`, the import does **not** build rings; the
officer builds each ring after checking the case. `reported_date` is kept in the case note; the
case's own `reported_at` is the import time, as for a typed case (it drives the 48-hour duplicate window).

### Row statuses

| Status | What happened |
|---|---|
| `created` | case created with a location: lat/lon inside the district, or a place text the geocoder placed inside the district with a result box of 250 m or less (the intake agent's rule) |
| `needs_pin` | case created without a location: no location given, a vague place, a place the geocoder could not find inside the district, or the per-import geocoder limit (25 lookups) was reached. The officer pins it on the map |
| `duplicate` | case created but flagged as a possible duplicate (within 15 m, or the same place text, same age group, within 48 h; rows earlier in the same file count). It cannot get a ring until the officer decides "different person" or "same person" |
| `rejected` | no case created: coordinates outside the district, only one of lat/lon, non-numeric coordinates, or a bad date. The reason is shown per row |

In the offline demo (geocoder in replay mode) a place text only resolves if a recorded geocoder
answer exists, so most landmark rows become `needs_pin`. With the synthetic sample file the result
is: 30 created, 15 needs_pin, 3 duplicate, 2 rejected.

## 2. DHIS2 export

Console: **DHIS2** in the left rail (downloads a JSON file). API: `GET /api/export/dhis2`
(`?download=true` for a file). Code: `backend/ringfence/dhis2.py`.

**This is an export format only.** The payload follows the shape of the DHIS2 Tracker API
events payload (`{"events": [...]}` as posted to `/api/tracker`), but it has **not been tested
against a real DHIS2 server and RingFence has never posted it to one.** It does not call any
DHIS2 or eCHIS endpoint; the officer downloads the file.

### What is mapped

- One event per case (not rejected, not deleted), stage `stage_case`: `occurredAt` = reported time,
  `status` ACTIVE (or COMPLETED when closed), `geometry` Point when the case is located, and data
  values: case label (C1, C2...), RingFence case status, age band, death reported,
  possible-duplicate-of (a RingFence case id).
- One event per home visit (a ring building with status done, partial, locked, refused or sick),
  stage `stage_visit`: `occurredAt` = visit time, `geometry` = building centroid, data values:
  ring label, visit status, estimated households, kits (SOP kits per household x households, plus
  the index-household extra; counted for done and partial visits only), index household yes/no.

Not exported: names, phone numbers, case descriptions, place texts, notes, sex.

### What is placeholder

Every UID: program, the two program stages, org unit and each data element are values like
`PROGRAM_UID_TO_CONFIGURE` in the `DHIS2_MAPPING` dict at the top of `dhis2.py`. A district's DHIS2
administrator must create or choose the matching program and data elements and replace these
before any import. Household counts are estimates from building footprints, and the response
data in the demo is synthetic.
