"""Live open-data adapters for Toronto & Canada (zero proprietary dependencies).

Sources:
- City of Toronto Open Data (CKAN API): RentSafeTO Apartment Building Registration
- City of Toronto Open Data: Merged TTC GTFS (`stops.txt`)
- NREL / NRCan Alternative Fuel Stations API (`country=CA`)
- Open Charge Map API (optional supplement)
"""

from __future__ import annotations

import csv
import io
import os
import zipfile
from typing import Any

import duckdb
import httpx

from gridscout.store import record_dataset_meta

TORONTO_CKAN_BASE = "https://ckan0.cf.opendata.inter.prod-toronto.ca/api/3/action"
NREL_STATIONS_URL = "https://developer.nrel.gov/api/alt-fuel-stations/v1.json"
OCM_POI_URL = "https://api.openchargemap.io/v3/poi/"


def _fetch_ckan_package_resource_url(
    client: httpx.Client,
    package_id: str,
    preferred_formats: tuple[str, ...] = ("CSV", "ZIP"),
) -> str:
    """Resolve the active download URL for a City of Toronto CKAN dataset package."""
    resp = client.get(f"{TORONTO_CKAN_BASE}/package_show", params={"id": package_id})
    resp.raise_for_status()
    resources = resp.json()["result"]["resources"]
    for fmt in preferred_formats:
        for res in resources:
            if res.get("format", "").upper() == fmt and res.get("url"):
                return str(res["url"])
    raise ValueError(f"No resource with format in {preferred_formats} found for package '{package_id}'.")


def ingest_toronto_rentsafeto(conn: duckdb.DuckDBPyConnection, limit: int = 2000) -> int:
    """Ingest live City of Toronto RentSafeTO Apartment Building Registration rows.

    Note: RentSafeTO CSV records do not always include raw lat/lon columns; this adapter
    checks for `LATITUDE`/`LONGITUDE` or GeoJSON coordinates and skips ungeocoded rows
    unless coordinates are present.
    """
    source_url = "https://open.toronto.ca/dataset/apartment-building-registration/"
    with httpx.Client(timeout=60.0, follow_redirects=True) as client:
        try:
            url = _fetch_ckan_package_resource_url(
                client,
                "apartment-building-registration",
                preferred_formats=("GEOJSON", "CSV"),
            )
        except ValueError:
            url = _fetch_ckan_package_resource_url(
                client, "apartment-building-registration", preferred_formats=("CSV",)
            )
        resp = client.get(url)
        resp.raise_for_status()

    rows: list[tuple[Any, ...]] = []
    text = resp.text
    if text.lstrip().startswith("{"):
        data = resp.json()
        for feat in data.get("features", []):
            props = feat.get("properties") or {}
            geom = feat.get("geometry") or {}
            coords = geom.get("coordinates") or []
            if len(coords) < 2:
                continue
            lon, lat = float(coords[0]), float(coords[1])
            units = int(props.get("CONFIRMED_UNITS") or props.get("TOTAL_UNITS") or 0)
            storeys = int(props.get("CONFIRMED_STOREYS") or 0)
            if units <= 0 or storeys <= 0:
                continue
            address = str(props.get("SITE_ADDRESS") or "").strip()
            pc = str(props.get("PCODE") or "").strip().replace(" ", "").upper()
            fsa = pc[:3] if len(pc) >= 3 else "UNK"
            bld_id = f"TOR_{props.get('RSN') or props.get('_id') or len(rows)}"
            name = str(props.get("PROPERTY_TYPE") or "Apartment") + f" - {address}"
            year_raw = props.get("YEAR_BUILT")
            year_built = int(year_raw) if str(year_raw or "").isdigit() else None
            rows.append(
                (
                    bld_id,
                    name,
                    address,
                    fsa,
                    str(props.get("WARDNAME") or props.get("WARD") or "") or None,
                    lat,
                    lon,
                    units,
                    storeys,
                    year_built,
                    max(int(units * 0.7), 1),
                    "toronto_rentsafeto",
                )
            )
            if len(rows) >= limit:
                break
    else:
        reader = csv.DictReader(io.StringIO(text))
        for rec in reader:
            lat_raw = rec.get("LATITUDE") or rec.get("lat")
            lon_raw = rec.get("LONGITUDE") or rec.get("lon")
            if not lat_raw or not lon_raw:
                continue
            units = int(float(rec.get("CONFIRMED_UNITS") or rec.get("TOTAL_UNITS") or 0))
            storeys = int(float(rec.get("CONFIRMED_STOREYS") or 0))
            if units <= 0 or storeys <= 0:
                continue
            address = str(rec.get("SITE_ADDRESS") or "").strip()
            pc = str(rec.get("PCODE") or "").strip().replace(" ", "").upper()
            fsa = pc[:3] if len(pc) >= 3 else "UNK"
            bld_id = f"TOR_{rec.get('RSN') or rec.get('_id') or len(rows)}"
            year_raw = rec.get("YEAR_BUILT")
            year_built = int(float(year_raw)) if year_raw and str(year_raw).replace(".", "").isdigit() else None
            rows.append(
                (
                    bld_id,
                    f"{rec.get('PROPERTY_TYPE', 'Apartment')} - {address}",
                    address,
                    fsa,
                    rec.get("WARDNAME") or rec.get("WARD") or None,
                    float(lat_raw),
                    float(lon_raw),
                    units,
                    storeys,
                    year_built,
                    max(int(units * 0.7), 1),
                    "toronto_rentsafeto",
                )
            )
            if len(rows) >= limit:
                break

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
            notes="City of Toronto RentSafeTO Apartment Building Registration (CKAN API).",
        )
    return len(rows)


def ingest_ttc_gtfs(conn: duckdb.DuckDBPyConnection, limit: int = 12000) -> int:
    """Ingest live TTC transit stops from City of Toronto Merged GTFS ZIP."""
    source_url = "https://open.toronto.ca/dataset/merged-gtfs-ttc-routes-and-schedules/"
    with httpx.Client(timeout=90.0, follow_redirects=True) as client:
        zip_url = _fetch_ckan_package_resource_url(
            client, "merged-gtfs-ttc-routes-and-schedules", preferred_formats=("ZIP",)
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
    api_key: str | None = None,
    limit: int = 500,
) -> int:
    """Ingest live EV charging stations from the shared NREL / NRCan Alt Fuel Stations API."""
    key = api_key or os.getenv("NREL_API_KEY", "DEMO_KEY")
    params = {
        "api_key": key,
        "fuel_type": "ELEC",
        "country": country,
        "state": state,
        "city": city,
        "status": "E",
        "limit": limit,
    }
    with httpx.Client(timeout=45.0) as client:
        resp = client.get(NREL_STATIONS_URL, params=params)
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
                f"NREL_{st['id']}",
                str(st.get("station_name") or "EV Station"),
                str(st.get("street_address") or "") or None,
                float(lat),
                float(lon),
                int(st.get("ev_level2_evse_num") or 0),
                int(st.get("ev_dc_fast_num") or 0),
                str(st.get("access_code") or "public"),
                str(st.get("ev_network") or "") or None,
                "nrel_nrcan_afdc",
            )
        )

    if rows:
        conn.execute("DELETE FROM ev_stations WHERE source_dataset = 'nrel_nrcan_afdc'")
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
            dataset_name="nrel_nrcan_afdc",
            data_mode="LIVE_OPEN_DATA",
            source_url="https://developer.nrel.gov/docs/transportation/alt-fuel-stations-v1/",
            row_count=len(rows),
            notes=f"NREL/NRCan EV stations for {city}, {state}, {country}.",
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
