"""OpenStreetMap: Nominatim place search and Overpass building footprints.
Data (c) OpenStreetMap contributors, ODbL. Both services ask for light use: Nominatim is
throttled to 1 request/second and results are cached on disk.
"""

from __future__ import annotations

from ringfence.clients.http import ExternalAPIError, HttpClient, require

NOMINATIM = "https://nominatim.openstreetmap.org/search"
OVERPASS = "https://overpass-api.de/api/interpreter"
OVERPASS_ENDPOINTS = [OVERPASS, "https://overpass.kumi.systems/api/interpreter"]
ATTRIBUTION = "Buildings and streets (c) OpenStreetMap contributors (ODbL)"


def _check_search(body):
    require(isinstance(body, list), "nominatim", "expected a list")
    for r in body:
        require(
            all(k in r for k in ("lat", "lon", "display_name")), "nominatim", "missing lat/lon/display_name"
        )


def search(q: str, *, mode: str = "live", limit: int = 5, client: HttpClient | None = None) -> list[dict]:
    q = q.strip()[:120]
    c = client or HttpClient("nominatim", mode=mode, min_interval_s=1.1)
    body = c.request(
        "GET", NOMINATIM, params={"q": q, "format": "jsonv2", "limit": limit}, validate=_check_search
    )
    return [
        {
            "name": r["display_name"],
            "lat": float(r["lat"]),
            "lon": float(r["lon"]),
            "bbox": [float(x) for x in r.get("boundingbox", [])],
        }
        for r in body
    ]


_CITY_KEYS = ("city", "town", "village", "municipality", "county", "state_district", "state")


def search_places(
    q: str, *, mode: str = "live", limit: int = 6, client: HttpClient | None = None
) -> list[dict]:
    """Place search for setting up a district anywhere: adds the country code and a short place
    context ("Beira, Mozambique") from Nominatim's address details. Names come back in English
    where OSM has an English name. Call on submit only (Nominatim forbids autocomplete)."""
    q = q.strip()[:120]
    c = client or HttpClient("nominatim", mode=mode, min_interval_s=1.1)
    body = c.request(
        "GET",
        NOMINATIM,
        params={"q": q, "format": "jsonv2", "limit": limit, "addressdetails": 1, "accept-language": "en"},
        validate=_check_search,
    )
    out = []
    for r in body:
        a = r.get("address") or {}
        city = next((a[k] for k in _CITY_KEYS if a.get(k)), None)
        out.append(
            {
                "name": r["display_name"],
                "lat": float(r["lat"]),
                "lon": float(r["lon"]),
                "bbox": [float(x) for x in r.get("boundingbox", [])],
                "country_code": (a.get("country_code") or "").upper() or None,
                "country": a.get("country"),
                "context": ", ".join(x for x in (city, a.get("country")) if x),
                "kind": r.get("addresstype") or r.get("type"),
            }
        )
    return out


def _check_overpass(body):
    require(
        isinstance(body, dict) and isinstance(body.get("elements"), list),
        "overpass",
        "expected elements list",
    )


def buildings(
    bbox: list[float], *, mode: str = "live", client: HttpClient | None = None, tiles: int = 2
) -> list[dict]:
    """bbox = [south, west, north, east], fetched as tiles x tiles smaller queries (lighter on the server)."""
    s, w, n, e = bbox
    seen: dict[str, dict] = {}
    for i in range(tiles):
        for j in range(tiles):
            sub = [
                s + (n - s) * i / tiles,
                w + (e - w) * j / tiles,
                s + (n - s) * (i + 1) / tiles,
                w + (e - w) * (j + 1) / tiles,
            ]
            for b in _buildings_tile([round(v, 6) for v in sub], mode=mode, client=client):
                seen[b["id"]] = b  # a building crossing a tile edge comes back twice: keep one
    return list(seen.values())


def _buildings_tile(bbox: list[float], *, mode: str, client: HttpClient | None) -> list[dict]:
    s, w, n, e = bbox
    require(
        -90 <= s < n <= 90 and -180 <= w < e <= 180 and (n - s) * (e - w) < 0.01,
        "overpass",
        "bbox too large or invalid",
    )
    q = f'[out:json][timeout:90];way["building"]({s},{w},{n},{e});out geom;'
    c = client or HttpClient("overpass", mode=mode, timeout_s=120, min_interval_s=2)
    body, last = None, None
    for endpoint in OVERPASS_ENDPOINTS:  # main server first, then a public mirror
        try:
            body = c.request(
                "POST", endpoint, data={"data": q}, validate=_check_overpass, record_key_payload=q
            )
            break
        except ExternalAPIError as e:
            last = e
            if not e.retryable:
                raise
    if body is None:
        raise last or ExternalAPIError("overpass", "all endpoints failed")
    out = []
    for el in body["elements"]:
        geom = el.get("geometry") or []
        if el.get("type") == "way" and len(geom) >= 3:
            out.append({"id": f"way/{el['id']}", "coords": [[p["lon"], p["lat"]] for p in geom]})
    return out


HEALTH_KINDS = ("hospital", "clinic", "health_post", "centre")


def health_facilities(
    bbox: list[float], *, mode: str = "live", client: HttpClient | None = None
) -> list[dict]:
    """Hospitals, clinics and health posts mapped in OSM inside bbox = [south, west, north, east].
    OSM coverage of health facilities varies a lot by country: the officer checks and edits the list.
    Temporary cholera treatment centres are rarely mapped, so the officer adds those by hand."""
    s, w, n, e = bbox
    require(
        -90 <= s < n <= 90 and -180 <= w < e <= 180 and (n - s) * (e - w) < 0.05, "overpass", "bbox too large"
    )
    box = f"{s},{w},{n},{e}"
    q = (
        f'[out:json][timeout:60];(nwr["amenity"~"^(hospital|clinic)$"]({box});'
        f'nwr["healthcare"~"^(hospital|clinic|centre|health_post)$"]({box}););out center tags 300;'
    )
    c = client or HttpClient("overpass", mode=mode, timeout_s=90, min_interval_s=2)
    body, last = None, None
    for endpoint in OVERPASS_ENDPOINTS:
        try:
            body = c.request(
                "POST", endpoint, data={"data": q}, validate=_check_overpass, record_key_payload=q
            )
            break
        except ExternalAPIError as err:
            last = err
            if not err.retryable:
                raise
    if body is None:
        raise last or ExternalAPIError("overpass", "all endpoints failed")
    out, seen = [], set()
    for el in body["elements"]:
        pos = el.get("center") or ({"lat": el["lat"], "lon": el["lon"]} if "lat" in el else None)
        ref = f"{el.get('type')}/{el.get('id')}"
        if not pos or ref in seen:
            continue
        seen.add(ref)
        tags = el.get("tags") or {}
        kind = (
            tags.get("amenity") if tags.get("amenity") in HEALTH_KINDS else tags.get("healthcare", "clinic")
        )
        name = tags.get("name:en") or tags.get("name") or f"Unnamed {kind} (OSM)"
        out.append(
            {
                "osm_ref": ref,
                "name": name[:120],
                "kind": kind,
                "lat": float(pos["lat"]),
                "lon": float(pos["lon"]),
            }
        )
    return out
