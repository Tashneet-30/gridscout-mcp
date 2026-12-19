"""Live open-data adapters for Toronto & Canada (zero proprietary dependencies).

Sources:
- City of Toronto Open Data (CKAN API):
  - RentSafeTO Apartment Building Registration (`apartment-building-registration`)
  - RentSafeTO Apartment Building Evaluations (`apartment-building-evaluation`) — provides exact LAT/LON by RSN
  - Merged TTC GTFS (`merged-gtfs-ttc-routes-and-schedules`) — `stops.txt`
- Ontario Data Catalogue (CKAN API):
  - Electric Vehicles in Ontario – By Forward Sortation Area
- U.S./Canada shared Alt Fuel Stations API (National Laboratory of the Rockies / NRCan):
  - `https://developer.nlr.gov/api/alt-fuel-stations/v1.json` (`country=CA`)
- Open Charge Map API (optional supplement)
- Cached OpenStreetMap Nominatim fallback for any ungeocoded building rows
"""

from __future__ import annotations

import csv
import io
import json
import os
import time
import zipfile
from pathlib import Path
from typing import Any

import duckdb
import httpx

from gridscout.config import REPO_ROOT
from gridscout.store import record_dataset_meta

TORONTO_CKAN_BASE = "https://ckan0.cf.opendata.inter.prod-toronto.ca/api/3/action"
ONTARIO_CKAN_BASE = "https://data.ontario.ca/api/3/action"
# Note: developer.nrel.gov migrated to developer.nlr.gov (National Laboratory of the Rockies).
NLR_STATIONS_URL = "https://developer.nlr.gov/api/alt-fuel-stations/v1/nearest.json"
OCM_POI_URL = "https://api.openchargemap.io/v3/poi/"
NOMINATIM_URL = "https://nominatim.openstreetmap.org/search"
DEFAULT_GEOCODE_CACHE = REPO_ROOT / "data" / "raw" / "geocode_cache.json"

# Conservative fallback FSA population density proxy (Toronto urban avg ~28,000/FSA)
# used only when live StatsCan census counts have not been loaded yet.
FALLBACK_TORONTO_FSA_POP = 28_000


def _fetch_ckan_package_resource_url(
    client: httpx.Client,
    ckan_base: str,
    package_id: str,
    preferred_formats: tuple[str, ...] = ("CSV", "ZIP"),
) -> str:
    """Resolve the active download URL for a CKAN dataset package."""
    resp = client.get(f"{ckan_base}/package_show", params={"id": package_id})
    resp.raise_for_status()
    resources = resp.json()["result"]["resources"]
    for fmt in preferred_formats:
        for res in resources:
            if res.get("format", "").upper() == fmt and res.get("url"):
                return str(res["url"])
    raise ValueError(f"No resource with format in {preferred_formats} found for package '{package_id}'.")


def _load_geocode_cache(cache_path: Path) -> dict[str, tuple[float, float]]:
    if not cache_path.exists():
        return {}
    try:
        raw = json.loads(cache_path.read_text(encoding="utf-8"))
        return {k: (float(v[0]), float(v[1])) for k, v in raw.items() if len(v) == 2}
    except Exception:
        return {}


def _save_geocode_cache(cache_path: Path, cache: dict[str, tuple[float, float]]) -> None:
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    cache_path.write_text(json.dumps(cache, indent=2), encoding="utf-8")


def _geocode_nominatim_fallback(
    client: httpx.Client,
    address: str,
    cache: dict[str, tuple[float, float]],
) -> tuple[float, float] | None:
    """Politely geocode a single Toronto street address via OSM Nominatim with caching."""
    key = address.strip().upper()
    if key in cache:
        return cache[key]
    time.sleep(1.05)  # Respect Nominatim 1 req/sec policy
    resp = client.get(
        NOMINATIM_URL,
        params={"q": f"{address}, Toronto, ON, Canada", "format": "json", "limit": 1},
        headers={"User-Agent": "gridscout-mcp/0.1 (open-source academic EV siting project)"},
    )
    if resp.status_code != 200:
        return None
    hits = resp.json()
    if not hits:
        return None
    coord = (float(hits[0]["lat"]), float(hits[0]["lon"]))
    cache[key] = coord
    return coord


def _fetch_evaluation_coords(client: httpx.Client) -> dict[str, tuple[float, float]]:
    """Fetch RSN -> (lat, lon) lookup from Toronto RentSafeTO Apartment Building Evaluations."""
    coords_by_rsn: dict[str, tuple[float, float]] = {}
    url = _fetch_ckan_package_resource_url(
        client, TORONTO_CKAN_BASE, "apartment-building-evaluation", preferred_formats=("CSV",)
    )
    resp = client.get(url)
    resp.raise_for_status()
    reader = csv.DictReader(io.StringIO(resp.text))
    for rec in reader:
        rsn = str(rec.get("RSN") or "").strip()
        lat_raw = (rec.get("LATITUDE") or "").strip()
        lon_raw = (rec.get("LONGITUDE") or "").strip()
        if not rsn or not lat_raw or not lon_raw:
            continue
        try:
            lat, lon = float(lat_raw), float(lon_raw)
        except ValueError:
            continue
        if -90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0:
            coords_by_rsn[rsn] = (lat, lon)
    return coords_by_rsn


def ingest_toronto_rentsafeto(
    conn: duckdb.DuckDBPyConnection,
    limit: int = 2000,
    max_nominatim_geocode: int = 0,
    cache_path: Path = DEFAULT_GEOCODE_CACHE,
) -> int:
    """Ingest live City of Toronto RentSafeTO buildings joined with Evaluation lat/lon by RSN.

    Falls back to cached OSM Nominatim geocoding for missing RSN coordinates when
    `max_nominatim_geocode > 0`.
    """
    source_url = "https://open.toronto.ca/dataset/apartment-building-registration/"
    with httpx.Client(timeout=60.0, follow_redirects=True) as client:
        eval_coords = _fetch_evaluation_coords(client)
        reg_url = _fetch_ckan_package_resource_url(
            client, TORONTO_CKAN_BASE, "apartment-building-registration", preferred_formats=("CSV",)
        )
        resp = client.get(reg_url)
        resp.raise_for_status()

        cache = _load_geocode_cache(cache_path)
        geocoded_calls = 0
        rows: list[tuple[Any, ...]] = []
        seen_ids: set[str] = set()

        reader = csv.DictReader(io.StringIO(resp.text))
        for rec in reader:
            rsn = str(rec.get("RSN") or "").strip()
            address = str(rec.get("SITE_ADDRESS") or "").strip()
            if not rsn or not address:
                continue
            bld_id = f"TOR_{rsn}"
            if bld_id in seen_ids:
                continue

            coord: tuple[float, float] | None = None
            lat_raw = rec.get("LATITUDE") or rec.get("lat")
            lon_raw = rec.get("LONGITUDE") or rec.get("lon")
            if lat_raw and lon_raw:
                coord = (float(lat_raw), float(lon_raw))
            elif rsn in eval_coords:
                coord = eval_coords[rsn]
            elif geocoded_calls < max_nominatim_geocode:
                coord = _geocode_nominatim_fallback(client, address, cache)
                geocoded_calls += 1

            if coord is None:
                continue

            units_raw = rec.get("CONFIRMED_UNITS") or rec.get("NO_OF_UNITS") or 0
            storeys_raw = rec.get("CONFIRMED_STOREYS") or rec.get("NO_OF_STOREYS") or 0
            try:
                units = int(float(units_raw or 0))
                storeys = int(float(storeys_raw or 0))
            except ValueError:
                continue
            if units <= 0 or storeys <= 0:
                continue

            pc = str(rec.get("PCODE") or "").strip().replace(" ", "").upper()
            fsa = pc[:3] if len(pc) >= 3 else "UNK"
            year_raw = str(rec.get("YEAR_BUILT") or "").strip()
            year_built = int(float(year_raw)) if year_raw.isdigit() else None
            prop_type = str(rec.get("PROPERTY_TYPE") or "Apartment").strip().title()
            ward_val = str(rec.get("WARDNAME") or rec.get("WARD") or "").strip() or None

            seen_ids.add(bld_id)
            rows.append(
                (
                    bld_id,
                    f"{prop_type} · {address.title()}",
                    address.title(),
                    fsa,
                    f"Ward {ward_val}" if ward_val and ward_val.isdigit() else ward_val,
                    coord[0],
                    coord[1],
                    units,
                    storeys,
                    year_built,
                    max(int(units * 0.7), 1),
                    "toronto_rentsafeto",
                )
            )
            if len(rows) >= limit:
                break

        if geocoded_calls > 0:
            _save_geocode_cache(cache_path, cache)

    if rows:
        conn.execute("DELETE FROM buildings WHERE source_dataset = 'toronto_rentsafeto'")
        conn.executemany(
            """
            INSERT OR REPLACE INTO buildings (
                building_id, name, address, fsa, ward, latitude, longitude,
                units, storeys, year_built, parking_spaces_est, source_dataset
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            rows,
        )
        record_dataset_meta(
            conn,
            dataset_name="toronto_rentsafeto",
            data_mode="LIVE_OPEN_DATA",
            source_url=source_url,
            row_count=len(rows),
            notes=(
                "RentSafeTO Registration joined with Evaluation lat/lon by RSN "
                f"(Nominatim fallback calls={geocoded_calls})."
            ),
        )
    return len(rows)


def ingest_ontario_ev_fsa(conn: duckdb.DuckDBPyConnection, toronto_only: bool = True) -> int:
    """Ingest live Ontario EV registrations by FSA from the Ontario Data Catalogue CKAN API."""
    pkg_id = "electric-vehicles-in-ontario-by-forward-sortation-area"
    source_url = f"https://data.ontario.ca/dataset/{pkg_id}"
    with httpx.Client(timeout=45.0, follow_redirects=True) as client:
        pkg = client.get(f"{ONTARIO_CKAN_BASE}/package_show", params={"id": pkg_id})
        pkg.raise_for_status()
        resources = pkg.json()["result"]["resources"]
        latest = next((r for r in resources if r.get("datastore_active")), resources[0])
        latest_name = str(latest.get("name") or "latest")
        if latest.get("datastore_active"):
            res = client.get(
                f"{ONTARIO_CKAN_BASE}/datastore_search",
                params={"id": latest["id"], "limit": 2000},
            )
            res.raise_for_status()
            records = res.json()["result"]["records"]
        else:
            csv_resp = client.get(str(latest["url"]))
            csv_resp.raise_for_status()
            records = list(csv.DictReader(io.StringIO(csv_resp.text)))

    rows: list[tuple[Any, ...]] = []
    for rec in records:
        fsa = str(rec.get("FSA") or "").strip().upper()
        if len(fsa) != 3:
            continue
        if toronto_only and not fsa.startswith("M"):
            continue
        try:
            total_ev = int(float(rec.get("TotalEV") or rec.get("Total") or 0))
        except ValueError:
            total_ev = 0
        rows.append((fsa, FALLBACK_TORONTO_FSA_POP, total_ev, None, "ontario_ev_by_fsa"))

    if rows:
        conn.execute("DELETE FROM fsa_stats WHERE source_dataset = 'ontario_ev_by_fsa'")
        conn.executemany(
            """
            INSERT OR REPLACE INTO fsa_stats (fsa, population, ev_count, murb_share_pct, source_dataset)
            VALUES (?, ?, ?, ?, ?)
            """,
            rows,
        )
        record_dataset_meta(
            conn,
            dataset_name="ontario_ev_by_fsa",
            data_mode="LIVE_OPEN_DATA",
            source_url=source_url,
            row_count=len(rows),
            notes=f"Ontario EV counts by FSA ({latest_name}); pop uses {FALLBACK_TORONTO_FSA_POP}/FSA proxy pending StatsCan WDS.",
        )
    return len(rows)


def ingest_ttc_gtfs(conn: duckdb.DuckDBPyConnection, limit: int = 12000) -> int:
    """Ingest live TTC transit stops from City of Toronto Merged GTFS ZIP."""
    source_url = "https://open.toronto.ca/dataset/merged-gtfs-ttc-routes-and-schedules/"
    with httpx.Client(timeout=90.0, follow_redirects=True) as client:
        zip_url = _fetch_ckan_package_resource_url(
            client, TORONTO_CKAN_BASE, "merged-gtfs-ttc-routes-and-schedules", preferred_formats=("ZIP",)
        )
        resp = client.get(zip_url)
        resp.raise_for_status()

    rows: list[tuple[Any, ...]] = []
    with zipfile.ZipFile(io.BytesIO(resp.content)) as zf:
        with zf.open("stops.txt") as fp:
            reader = csv.DictReader(io.TextIOWrapper(fp, encoding="utf-8-sig"))
            for rec in reader:
                lat_raw = rec.get("stop_lat")
                lon_raw = rec.get("stop_lon")
                stop_id = (rec.get("stop_id") or "").strip()
                stop_name = (rec.get("stop_name") or "").strip()
                if not stop_id or not lat_raw or not lon_raw:
                    continue
                mode = "subway" if "STATION" in stop_name.upper() else "surface"
                rows.append((f"TTC_{stop_id}", stop_name, mode, float(lat_raw), float(lon_raw), "ttc_gtfs"))
                if len(rows) >= limit:
                    break

    if rows:
        conn.execute("DELETE FROM transit_stops WHERE source_dataset = 'ttc_gtfs'")
        conn.executemany(
            """
            INSERT OR REPLACE INTO transit_stops (stop_id, stop_name, mode, latitude, longitude, source_dataset)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            rows,
        )
        record_dataset_meta(
            conn,
            dataset_name="ttc_gtfs",
            data_mode="LIVE_OPEN_DATA",
            source_url=source_url,
            row_count=len(rows),
            notes="TTC stops extracted from Merged GTFS ZIP.",
        )
    return len(rows)


def ingest_nrel_ev_stations(
    conn: duckdb.DuckDBPyConnection,
    city: str = "Toronto",
    state: str = "ON",
    country: str = "CA",
    latitude: float = 43.6532,
    longitude: float = -79.3832,
    radius_miles: float = 15.0,
    api_key: str | None = None,
    limit: int = 200,
) -> int:
    """Ingest live EV charging stations from the shared NLR (formerly NREL) / NRCan API."""
    key = api_key or os.getenv("NREL_API_KEY", "DEMO_KEY")
    # DEMO_KEY enforces max limit=200 on the NLR nearest endpoint.
    safe_limit = min(limit, 200) if key == "DEMO_KEY" else limit
    params = {
        "api_key": key,
        "fuel_type": "ELEC",
        "country": country,
        "latitude": latitude,
        "longitude": longitude,
        "radius": radius_miles,
        "status": "E",
        "limit": safe_limit,
    }
    with httpx.Client(timeout=45.0) as client:
        resp = client.get(NLR_STATIONS_URL, params=params)
        resp.raise_for_status()
        stations = resp.json().get("fuel_stations", [])

    rows: list[tuple[Any, ...]] = []
    for st in stations:
        lat = st.get("latitude")
        lon = st.get("longitude")
        if lat is None or lon is None:
            continue
        rows.append(
            (
                f"NLR_{st['id']}",
                str(st.get("station_name") or "EV Station"),
                str(st.get("street_address") or "") or None,
                float(lat),
                float(lon),
                int(st.get("ev_level2_evse_num") or 0),
                int(st.get("ev_dc_fast_num") or 0),
                str(st.get("access_code") or "public"),
                str(st.get("ev_network") or "") or None,
                "nlr_nrcan_afdc",
            )
        )

    if rows:
        conn.execute("DELETE FROM ev_stations WHERE source_dataset = 'nlr_nrcan_afdc'")
        conn.executemany(
            """
            INSERT OR REPLACE INTO ev_stations (
                station_id, name, address, latitude, longitude,
                level2_ports, dcfc_ports, access_type, network, source_dataset
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            rows,
        )
        record_dataset_meta(
            conn,
            dataset_name="nlr_nrcan_afdc",
            data_mode="LIVE_OPEN_DATA",
            source_url="https://developer.nlr.gov/docs/transportation/alt-fuel-stations-v1/",
            row_count=len(rows),
            notes=f"NLR/NRCan EV stations for {city}, {state}, {country}.",
        )
    return len(rows)


def ingest_open_charge_map(
    conn: duckdb.DuckDBPyConnection,
    latitude: float = 43.6532,
    longitude: float = -79.3832,
    distance_km: float = 25.0,
    max_results: int = 300,
    api_key: str | None = None,
) -> int:
    """Optionally supplement stations with Open Charge Map POIs."""
    key = api_key or os.getenv("OPEN_CHARGE_MAP_API_KEY")
    params: dict[str, Any] = {
        "output": "json",
        "latitude": latitude,
        "longitude": longitude,
        "distance": distance_km,
        "distanceunit": "KM",
        "maxresults": max_results,
        "compact": "true",
        "verbose": "false",
    }
    headers = {"X-API-Key": key} if key else {}
    with httpx.Client(timeout=45.0, headers=headers) as client:
        resp = client.get(OCM_POI_URL, params=params)
        resp.raise_for_status()
        items = resp.json()

    rows: list[tuple[Any, ...]] = []
    for item in items:
        addr = item.get("AddressInfo") or {}
        lat = addr.get("Latitude")
        lon = addr.get("Longitude")
        if lat is None or lon is None:
            continue
        conns = item.get("Connections") or []
        l2 = 0
        dcfc = 0
        for c in conns:
            level = c.get("LevelID")
            qty = int(c.get("Quantity") or 1)
            if level == 3:
                dcfc += qty
            else:
                l2 += qty
        rows.append(
            (
                f"OCM_{item.get('ID')}",
                str(addr.get("Title") or "OCM Station"),
                str(addr.get("AddressLine1") or "") or None,
                float(lat),
                float(lon),
                l2,
                dcfc,
                "public",
                "OpenChargeMap",
                "open_charge_map",
            )
        )

    if rows:
        conn.execute("DELETE FROM ev_stations WHERE source_dataset = 'open_charge_map'")
        conn.executemany(
            """
            INSERT OR REPLACE INTO ev_stations (
                station_id, name, address, latitude, longitude,
                level2_ports, dcfc_ports, access_type, network, source_dataset
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            rows,
        )
        record_dataset_meta(
            conn,
            dataset_name="open_charge_map",
            data_mode="LIVE_OPEN_DATA",
            source_url="https://openchargemap.org/site/develop/api",
            row_count=len(rows),
            notes=f"Open Charge Map POIs within {distance_km}km of ({latitude}, {longitude}).",
        )
    return len(rows)
