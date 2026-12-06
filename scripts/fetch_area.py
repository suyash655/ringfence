"""Fetch real OSM building footprints for the demo window and cache them in the repo.

Usage:  uv run python scripts/fetch_area.py            (live fetch from Overpass, ~4k buildings)
The output file is committed so the demo works offline. Data (c) OpenStreetMap contributors, ODbL.
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from ringfence.clients import osm  # noqa: E402
from ringfence.seed import BBOX, DEFAULT_BUILDINGS  # noqa: E402


def main() -> None:
    t0 = time.perf_counter()
    blds = osm.buildings(BBOX, mode="live")
    for b in blds:  # 6 decimals ~ 0.1 m: enough, and keeps the file small
        b["coords"] = [[round(x, 6), round(y, 6)] for x, y in b["coords"]]
    DEFAULT_BUILDINGS.parent.mkdir(parents=True, exist_ok=True)
    DEFAULT_BUILDINGS.write_text(
        json.dumps(
            {
                "attribution": osm.ATTRIBUTION,
                "bbox": BBOX,
                "fetched_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                "source": osm.OVERPASS,
                "buildings": blds,
            },
            separators=(",", ":"),
        ),
        encoding="utf-8",
    )
    kb = DEFAULT_BUILDINGS.stat().st_size // 1024
    print(f"{len(blds)} buildings -> {DEFAULT_BUILDINGS} ({kb} KB) in {time.perf_counter() - t0:.1f}s")


if __name__ == "__main__":
    main()
