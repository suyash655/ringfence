"""OpenStreetMap: Nominatim place search and Overpass building footprints.
Data (c) OpenStreetMap contributors, ODbL. Both services ask for light use: Nominatim is
throttled to 1 request/second and results are cached on disk.
"""

from __future__ import annotations

import time

from ringfence.clients.http import ExternalAPIError, HttpClient, require

NOMINATIM = "https://nominatim.openstreetmap.org/search"
PHOTON = "https://photon.komoot.io/api/"  # komoot's open geocoder over the same OSM data: the fallback
OVERPASS = "https://overpass-api.de/api/interpreter"
OVERPASS_ENDPOINTS = [OVERPASS, "https://overpass.kumi.systems/api/interpreter"]
ATTRIBUTION = "Buildings and streets (c) OpenStreetMap contributors (ODbL)"


def _check_search(body):
    require(isinstance(body, list), "nominatim", "expected a list")
    for r in body:
        require(
            all(k in r for k in ("lat", "lon", "display_name")), "nominatim", "missing lat/lon/display_name"
        )


def search(q: str, *, mode: str = "live", limit: int = 5, client: HttpClient | None = None,
           fallback: HttpClient | None = None) -> list[dict]:  # fmt: skip
    q = q.strip()[:120]
    c = client or HttpClient("nominatim", mode=mode, min_interval_s=1.1)
    try:
        body = c.request(
            "GET", NOMINATIM, params={"q": q, "format": "jsonv2", "limit": limit}, validate=_check_search
        )
    except ExternalAPIError as e:
        return _or_photon(e, q, limit, mode, client, fallback)
    return [
        {
            "name": r["display_name"],
            "lat": float(r["lat"]),
            "lon": float(r["lon"]),
            "bbox": [float(x) for x in r.get("boundingbox", [])],
        }
        for r in body
    ]


def _check_photon(body):
    require(isinstance(body, dict) and isinstance(body.get("features"), list), "photon", "expected features")
    for f in body["features"]:
        require(len((f.get("geometry") or {}).get("coordinates") or []) >= 2, "photon", "missing coordinates")


def _or_photon(err: ExternalAPIError, q: str, limit: int, mode: str, client, fallback) -> list[dict]:
    """Nominatim refuses some shared cloud addresses (on Render it answers HTTP 629, every time). Then
    ask Photon, which searches the same OpenStreetMap data. Only for live calls (recordings stay
    Nominatim-only) and only when the caller did not pin a Nominatim client without a fallback."""
    if mode != "live" or (client is not None and fallback is None):
        raise err
    try:
        return photon(q, limit=limit, client=fallback)
    except ExternalAPIError:
        raise err from None


def photon(q: str, *, limit: int = 6, client: HttpClient | None = None) -> list[dict]:
    """Photon results in the same shape as search_places (English names where OSM has them)."""
    c = client or HttpClient("photon", min_interval_s=1.1)
    body = c.request(
        "GET", PHOTON, params={"q": q.strip()[:120], "limit": limit, "lang": "en"}, validate=_check_photon
    )
    out = []
    for f in body["features"]:
        p = f.get("properties") or {}
        lon, lat = f["geometry"]["coordinates"][:2]
        ext = p.get("extent")  # [west, north, east, south]
        city = next((p[k] for k in ("city", "county", "state") if p.get(k)), None)
        parts = [p.get(k) for k in ("name", "street", "district", "city", "state", "country") if p.get(k)]
        out.append(
            {
                "name": ", ".join(dict.fromkeys(parts)) or f"{lat:.5f}, {lon:.5f}",
                "lat": float(lat),
                "lon": float(lon),
                "bbox": [float(ext[3]), float(ext[1]), float(ext[0]), float(ext[2])]
                if ext and len(ext) == 4
                else [],
                "country_code": (p.get("countrycode") or "").upper() or None,
                "country": p.get("country"),
                "context": ", ".join(x for x in (city, p.get("country")) if x),
                "kind": p.get("osm_value") or p.get("type"),
            }
        )
    return out


_CITY_KEYS = ("city", "town", "village", "municipality", "county", "state_district", "state")


def search_places(
    q: str,
    *,
    mode: str = "live",
    limit: int = 6,
    client: HttpClient | None = None,
    fallback: HttpClient | None = None,
) -> list[dict]:
    """Place search for setting up a district anywhere: adds the country code and a short place
    context ("Beira, Mozambique") from Nominatim's address details. Names come back in English
    where OSM has an English name. Call on submit only (Nominatim forbids autocomplete)."""
    q = q.strip()[:120]
    c = client or HttpClient("nominatim", mode=mode, min_interval_s=1.1)
    try:
        body = c.request(
            "GET",
            NOMINATIM,
            params={"q": q, "format": "jsonv2", "limit": limit, "addressdetails": 1, "accept-language": "en"},
            validate=_check_search,
        )
    except ExternalAPIError as e:
        return _or_photon(e, q, limit, mode, client, fallback)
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


OVERPASS_ROUND_WAITS_S = (10, 20)  # extra rounds over all endpoints when every server was busy


def _overpass(c: HttpClient, q: str) -> dict:
    """Main server first, then a public mirror. A busy Overpass answers "at capacity" (502) or an HTML
    page in a fraction of a second, and frees a slot seconds later; on 19 Dec about half of the calls
    got through. So when every endpoint failed with a retryable error, wait and go round again
    (up to 3 rounds, about 30 s more) before telling the officer to try again."""
    last: ExternalAPIError | None = None
    for wait in (0, *OVERPASS_ROUND_WAITS_S):
        if wait and c.mode == "live":
            time.sleep(wait)
        elif wait:
            break  # recordings: one round only
        for endpoint in OVERPASS_ENDPOINTS:
            try:
                return c.request(
                    "POST", endpoint, data={"data": q}, validate=_check_overpass, record_key_payload=q
                )
            except ExternalAPIError as e:
                last = e
                if not e.retryable:
                    raise
    raise last or ExternalAPIError("overpass", "all endpoints failed")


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
    body = _overpass(c, q)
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
    body = _overpass(c, q)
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
