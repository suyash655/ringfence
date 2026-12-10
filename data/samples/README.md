# Sample data (SYNTHETIC)

`linelist_synthetic_50.csv` is a **synthetic** line list made up for testing the RingFence line-list
import (`POST /api/cases/import`, or "Import line list" in the console). No row describes a real
person. Coordinates and place names are placed in the seeded demo district (Munhava, Beira,
bbox south -19.8143, west 34.8496, north -19.8033, east 34.8612) only so the import has something to check.

Mix of rows (50):
- 30 with lat/lon inside the district
- 10 with only a landmark or street text (the geocoder gate decides; offline replay mode has no
  recording for most of them, so they become needs_pin)
- 5 vague or empty locations (needs_pin)
- 3 probable duplicates of earlier rows (2 within 15 m of an earlier case, 1 with the same place text)
- 2 with coordinates outside the district (rejected)

See docs/INTEGRATION.md for the columns and what each import status means.
