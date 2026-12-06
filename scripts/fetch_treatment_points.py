"""Fetch real OSM hospitals, clinics and health posts around the demo district and cache them.

Usage:  uv run python scripts/fetch_treatment_points.py      (live call to Overpass)
The output file is committed so the demo works offline. Data (c) OpenStreetMap contributors, ODbL.
Other districts load theirs live when the officer sets them up (or presses "Load from OSM").
"""

from __future__ import annotations

import json
import sys
from datetime import UTC, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from ringfence.clients import osm  # noqa: E402
from ringfence.districts import bbox_around  # noqa: E402
from ringfence.seed import TREATMENT_POINTS  # noqa: E402
from ringfence.treatment import SEARCH_M  # noqa: E402

CENTRE = (-19.80884, 34.85544)  # Munhava, Beira (same as the seeded district centre)


def main() -> None:
    bbox = bbox_around(*CENTRE, SEARCH_M)
    pts = osm.health_facilities(bbox, mode="live")
    TREATMENT_POINTS.write_text(
        json.dumps(
            {
                "attribution": osm.ATTRIBUTION,
                "bbox": bbox,
                "fetched_at": datetime.now(UTC).isoformat(timespec="seconds"),
                "points": pts,
            },
            ensure_ascii=False,
            indent=1,
        ),  # fmt: skip
        encoding="utf-8",
    )
    print(f"{len(pts)} health facilities -> {TREATMENT_POINTS.name}")
    for p in pts[:15]:
        print(f"  {p['kind']:<12} {p['name']}")


if __name__ == "__main__":
    main()
