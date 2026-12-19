"""Deterministic DuckDB spatial queries for transit proximity and charger competition."""

from __future__ import annotations

import duckdb

from gridscout.models import CandidateBuilding, CompetitionSummary

# Exact spherical Haversine distance in meters evaluated natively inside DuckDB SQL.
# Works reliably whether or not the optional DuckDB `spatial` extension binary is cached locally.
HAVERSINE_M_SQL = """
(2 * 6371000.0 * asin(least(1.0, sqrt(
    pow(sin(radians(({lat2} - {lat1}) / 2.0)), 2) +
    cos(radians({lat1})) * cos(radians({lat2})) *
    pow(sin(radians(({lon2} - {lon1}) / 2.0)), 2)
))))
"""


def find_candidates(
    conn: duckdb.DuckDBPyConnection,
    max_transit_distance_m: float = 500.0,
    min_units: int = 10,
    fsas: list[str] | None = None,
    ward: str | None = None,
    transit_modes: list[str] | None = None,
    limit: int = 50,
) -> list[CandidateBuilding]:
    """Retrieve apartment buildings joined to their nearest transit stop and FSA EV stats."""
    if max_transit_distance_m <= 0:
        raise ValueError("max_transit_distance_m must be > 0")
    if min_units < 0:
        raise ValueError("min_units must be >= 0")

    dist_expr = HAVERSINE_M_SQL.format(
        lat1="b.latitude", lon1="b.longitude", lat2="t.latitude", lon2="t.longitude"
    )

    filters = ["b.units >= ?"]
    params: list[object] = [min_units]

    if fsas:
        norm_fsas = [f.strip().upper() for f in fsas if f.strip()]
        placeholders = ", ".join(["?"] * len(norm_fsas))
        filters.append(f"upper(b.fsa) IN ({placeholders})")
        params.extend(norm_fsas)

    if ward:
        filters.append("lower(coalesce(b.ward, '')) LIKE ?")
        params.append(f"%{ward.strip().lower()}%")

    stop_filter = ""
    if transit_modes:
        norm_modes = [m.strip().lower() for m in transit_modes if m.strip()]
        placeholders = ", ".join(["?"] * len(norm_modes))
        stop_filter = f"WHERE lower(t.mode) IN ({placeholders})"
        params_stops: list[object] = list(norm_modes)
    else:
        params_stops = []

    where_sql = " AND ".join(filters)
    # Exact conservative lat/lon bounding-box prefilter avoids evaluating Haversine across all
    # city-scale (building x stop) pairs (cuts 500x9802 = 4.9M pairs down to ~5k).
    lat_pad = (max_transit_distance_m / 111_000.0) + 0.002
    lon_pad = (max_transit_distance_m / 75_000.0) + 0.002
    sql = f"""
    WITH filtered_stops AS (
        SELECT stop_id, stop_name, mode, latitude, longitude
        FROM transit_stops t
        {stop_filter}
    ),
    pairs AS (
        SELECT
            b.building_id,
            b.name,
            b.address,
            b.fsa,
            b.ward,
            b.latitude,
            b.longitude,
            b.units,
            b.storeys,
            b.year_built,
            b.parking_spaces_est,
            b.source_dataset,
            t.stop_id AS nearest_transit_stop_id,
            t.stop_name AS nearest_transit_stop_name,
            t.mode AS nearest_transit_mode,
            {dist_expr} AS distance_to_transit_m,
            row_number() OVER (
                PARTITION BY b.building_id
                ORDER BY {dist_expr} ASC, t.stop_id ASC
            ) AS rn
        FROM buildings b
        JOIN filtered_stops t
          ON abs(b.latitude - t.latitude) <= ?
         AND abs(b.longitude - t.longitude) <= ?
        WHERE {where_sql}
    )
    SELECT
        p.building_id,
        p.name,
        p.address,
        p.fsa,
        p.ward,
        p.latitude,
        p.longitude,
        p.units,
        p.storeys,
        p.year_built,
        p.parking_spaces_est,
        p.nearest_transit_stop_id,
        p.nearest_transit_stop_name,
        p.nearest_transit_mode,
        round(p.distance_to_transit_m, 2) AS distance_to_transit_m,
        coalesce(f.ev_count, 0) AS fsa_ev_count,
        coalesce(f.population, 0) AS fsa_population,
        CASE
            WHEN coalesce(f.population, 0) > 0
            THEN round((f.ev_count * 1000.0) / f.population, 2)
            ELSE 0.0
        END AS ev_per_1000_residents,
        p.source_dataset
    FROM pairs p
    LEFT JOIN fsa_stats f ON upper(p.fsa) = upper(f.fsa)
    WHERE p.rn = 1
      AND p.distance_to_transit_m <= ?
    ORDER BY p.distance_to_transit_m ASC, p.units DESC, p.building_id ASC
    LIMIT ?
    """
    rows = conn.execute(
        sql, [*params_stops, lat_pad, lon_pad, *params, max_transit_distance_m, limit]
    ).fetchall()
    return [
        CandidateBuilding(
            building_id=r[0],
            name=r[1],
            address=r[2],
            fsa=r[3],
            ward=r[4],
            latitude=float(r[5]),
            longitude=float(r[6]),
            units=int(r[7]),
            storeys=int(r[8]),
            year_built=int(r[9]) if r[9] is not None else None,
            parking_spaces_est=int(r[10]),
            nearest_transit_stop_id=r[11],
            nearest_transit_stop_name=r[12],
            nearest_transit_mode=r[13],
            distance_to_transit_m=float(r[14]),
            fsa_ev_count=int(r[15]),
            fsa_population=int(r[16]),
            ev_per_1000_residents=float(r[17]),
            source_dataset=r[18],
        )
        for r in rows
    ]


def check_competition(
    conn: duckdb.DuckDBPyConnection,
    building_id: str,
    radius_m: float = 500.0,
) -> CompetitionSummary:
    """Summarize existing public EV chargers within `radius_m` of a building."""
    bld = conn.execute(
        "SELECT latitude, longitude FROM buildings WHERE building_id = ?",
        [building_id],
    ).fetchone()
    if bld is None:
        raise ValueError(f"Unknown building_id: {building_id}")
    b_lat, b_lon = float(bld[0]), float(bld[1])

    dist_expr = HAVERSINE_M_SQL.format(
        lat1="$b_lat", lon1="$b_lon", lat2="s.latitude", lon2="s.longitude"
    )
    rows = conn.execute(
        f"""
        SELECT
            s.name,
            s.level2_ports,
            s.dcfc_ports,
            round({dist_expr}, 2) AS dist_m
        FROM ev_stations s
        ORDER BY dist_m ASC, s.station_id ASC
        """,
        {"b_lat": b_lat, "b_lon": b_lon},
    ).fetchall()

    within = [r for r in rows if float(r[3]) <= radius_m]
    total_l2 = sum(int(r[1]) for r in within)
    total_dcfc = sum(int(r[2]) for r in within)
    nearest_name = rows[0][0] if rows else None
    nearest_dist = float(rows[0][3]) if rows else None

    if total_l2 >= 12 or total_dcfc >= 4:
        level = "HIGH"
    elif total_l2 >= 4 or total_dcfc >= 1:
        level = "MODERATE"
    else:
        level = "LOW"

    return CompetitionSummary(
        building_id=building_id,
        radius_m=radius_m,
        total_stations_within_radius=len(within),
        total_l2_ports_within_radius=total_l2,
        total_dcfc_ports_within_radius=total_dcfc,
        nearest_station_name=nearest_name,
        nearest_station_distance_m=nearest_dist,
        competition_level=level,
    )
