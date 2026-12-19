"""Deterministic offline Toronto-area SYNTHETIC_DEMO seed dataset.

Every row generated here is explicitly labeled `SYNTHETIC_DEMO` so quickstart runs,
MCP client demos, and CI tests work immediately without API keys or network access.
It contains ZERO proprietary or real resident data.
"""

from __future__ import annotations

import duckdb

from gridscout.store import record_dataset_meta

DEMO_TAG = "SYNTHETIC_DEMO"

# Approximate public corridor coordinates around Toronto transit hubs (synthetic demo records)
DEMO_TRANSIT_STOPS = [
    ("TTC_DEMO_01", "Yonge-Bloor Corridor Hub (Demo)", "subway", 43.6709, -79.3857),
    ("TTC_DEMO_02", "Yonge-Eglinton Corridor Hub (Demo)", "subway", 43.7066, -79.3983),
    ("TTC_DEMO_03", "Spadina-St. George Hub (Demo)", "subway", 43.6682, -79.3997),
    ("TTC_DEMO_04", "North York Centre Hub (Demo)", "subway", 43.7676, -79.4126),
    ("TTC_DEMO_05", "High Park Station Area (Demo)", "subway", 43.6539, -79.4669),
    ("TTC_DEMO_06", "Broadview-Danforth Hub (Demo)", "subway", 43.6770, -79.3585),
    ("TTC_DEMO_07", "Liberty Village Streetcar Stop (Demo)", "streetcar", 43.6383, -79.4201),
    ("TTC_DEMO_08", "Scarborough Town Hub (Demo)", "bus", 43.7745, -79.2577),
    ("TTC_DEMO_09", "Kipling Transit Hub (Demo)", "subway", 43.6373, -79.5359),
    ("TTC_DEMO_10", "St. Clair West Hub (Demo)", "streetcar", 43.6839, -79.4153),
]

DEMO_FSA_STATS = [
    ("M4W", 14800, 520, 74.0),
    ("M4P", 22400, 610, 79.0),
    ("M5S", 16200, 490, 71.0),
    ("M2N", 75600, 2950, 72.0),
    ("M6R", 19800, 460, 58.0),
    ("M4K", 31500, 780, 54.0),
    ("M6K", 41200, 1180, 76.0),
    ("M1P", 45900, 890, 64.0),
    ("M9B", 32100, 810, 46.0),
    ("M6C", 24300, 530, 52.0),
]

# 20 synthetic MURB apartment candidates (mix of near-transit <500m and farther >500m)
DEMO_BUILDINGS = [
    ("BLD_DEMO_001", "Bloorline Residences (Demo)", "100 Demo Bloor St E", "M4W", "University-Rosedale", 43.6716, -79.3834, 240, 24, 2008, 180),
    ("BLD_DEMO_002", "Midtown Park Towers (Demo)", "210 Demo Eglinton Ave W", "M4P", "Eglinton-Lawrence", 43.7059, -79.4012, 310, 28, 2012, 230),
    ("BLD_DEMO_003", "Annex Terrace Suites (Demo)", "45 Demo Huron St", "M5S", "University-Rosedale", 43.6695, -79.3991, 120, 12, 1984, 85),
    ("BLD_DEMO_004", "Willowdale Commons (Demo)", "5020 Demo Yonge St", "M2N", "Willowdale", 43.7662, -79.4139, 420, 34, 2015, 340),
    ("BLD_DEMO_005", "Sheppard Plaza Lofts (Demo)", "18 Demo Doris Ave", "M2N", "Willowdale", 43.7695, -79.4108, 290, 26, 2011, 220),
    ("BLD_DEMO_006", "High Park Manor (Demo)", "88 Demo Bloor St W", "M6R", "Parkdale-High Park", 43.6548, -79.4651, 165, 16, 1978, 120),
    ("BLD_DEMO_007", "Danforth East Courts (Demo)", "120 Demo Broadview Ave", "M4K", "Toronto-Danforth", 43.6761, -79.3556, 190, 18, 1996, 130),
    ("BLD_DEMO_008", "Liberty Foundry Apartments (Demo)", "95 Demo Atlantic Ave", "M6K", "Spadina-Fort York", 43.6391, -79.4184, 340, 22, 2014, 240),
    ("BLD_DEMO_009", "King West Flats (Demo)", "140 Demo Hanna Ave", "M6K", "Spadina-Fort York", 43.6378, -79.4232, 210, 18, 2010, 150),
    ("BLD_DEMO_010", "Town Centre Heights (Demo)", "300 Demo Borough Dr", "M1P", "Scarborough Centre", 43.7732, -79.2598, 380, 30, 2005, 310),
    ("BLD_DEMO_011", "Kipling Gate Apartments (Demo)", "5200 Demo Dundas St W", "M9B", "Etobicoke Centre", 43.6361, -79.5335, 260, 20, 2001, 220),
    ("BLD_DEMO_012", "Cedarvale Towers (Demo)", "77 Demo Vaughan Rd", "M6C", "Toronto-St. Paul's", 43.6852, -79.4178, 145, 14, 1975, 100),
    ("BLD_DEMO_013", "Rosedale Ravine Villa (Demo)", "800 Demo Mount Pleasant Rd", "M4W", "University-Rosedale", 43.6788, -79.3802, 130, 11, 1969, 95),
    ("BLD_DEMO_014", "Eglinton Ridge North (Demo)", "550 Demo Oriole Pkwy", "M4P", "Eglinton-Lawrence", 43.7142, -79.4035, 180, 15, 1988, 135),
    ("BLD_DEMO_015", "Empress Walk Annex (Demo)", "250 Demo Beecroft Rd", "M2N", "Willowdale", 43.7689, -79.4161, 350, 31, 2016, 280),
    ("BLD_DEMO_016", "Sunnyside Point (Demo)", "400 Demo Roncesvalles Ave", "M6R", "Parkdale-High Park", 43.6435, -79.4520, 175, 14, 1982, 125),
    ("BLD_DEMO_017", "Riverdale Overlook (Demo)", "610 Demo Pape Ave", "M4K", "Toronto-Danforth", 43.6838, -79.3490, 200, 17, 1991, 145),
    ("BLD_DEMO_018", "McCowan Meadow Towers (Demo)", "450 Demo Progress Ave", "M1P", "Scarborough Centre", 43.7815, -79.2505, 300, 24, 1999, 260),
    ("BLD_DEMO_019", "Six Points Residences (Demo)", "5550 Demo Bloor St W", "M9B", "Etobicoke Centre", 43.6442, -79.5468, 220, 19, 2009, 185),
    ("BLD_DEMO_020", "Wychwood Green (Demo)", "320 Demo Christie St", "M6C", "Toronto-St. Paul's", 43.6820, -79.4189, 155, 12, 1987, 110),
]

DEMO_EV_STATIONS = [
    ("EV_DEMO_01", "Yorkville Garage Public L2 (Demo)", "110 Demo Yorkville Ave", 43.6705, -79.3905, 8, 2, "public", "DemoNet"),
    ("EV_DEMO_02", "Bloor East Plaza Chargers (Demo)", "150 Demo Bloor St E", 43.6719, -79.3812, 4, 0, "public", "DemoNet"),
    ("EV_DEMO_03", "Eglinton Retail Hub (Demo)", "2300 Demo Yonge St", 43.7072, -79.3978, 12, 4, "public", "DemoNet"),
    ("EV_DEMO_04", "North York Civic Garage (Demo)", "5100 Demo Yonge St", 43.7670, -79.4119, 6, 0, "public", "DemoNet"),
    ("EV_DEMO_05", "Liberty Market Lot (Demo)", "170 Demo E Liberty St", 43.6389, -79.4190, 10, 2, "public", "DemoNet"),
    ("EV_DEMO_06", "Danforth Municipal Lot (Demo)", "30 Demo Broadview Ave", 43.6768, -79.3592, 2, 0, "public", "DemoNet"),
    ("EV_DEMO_07", "Scarborough Mall Deck (Demo)", "310 Demo Borough Dr", 43.7740, -79.2571, 6, 4, "public", "DemoNet"),
    ("EV_DEMO_08", "Kipling Park & Ride (Demo)", "5250 Demo Dundas St W", 43.6378, -79.5365, 4, 0, "public", "DemoNet"),
]


def seed_demo_toronto(conn: duckdb.DuckDBPyConnection, replace: bool = True) -> dict[str, int]:
    """Load the clearly tagged SYNTHETIC_DEMO Toronto dataset into DuckDB."""
    if replace:
        for table in ("buildings", "transit_stops", "ev_stations", "fsa_stats", "meta_datasets"):
            conn.execute(f"DELETE FROM {table}")

    conn.executemany(
        """
        INSERT INTO transit_stops (stop_id, stop_name, mode, latitude, longitude, source_dataset)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        [(*row, DEMO_TAG) for row in DEMO_TRANSIT_STOPS],
    )
    conn.executemany(
        """
        INSERT INTO fsa_stats (fsa, population, ev_count, murb_share_pct, source_dataset)
        VALUES (?, ?, ?, ?, ?)
        """,
        [(*row, DEMO_TAG) for row in DEMO_FSA_STATS],
    )
    conn.executemany(
        """
        INSERT INTO buildings (
            building_id, name, address, fsa, ward, latitude, longitude,
            units, storeys, year_built, parking_spaces_est, source_dataset
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        [(*row, DEMO_TAG) for row in DEMO_BUILDINGS],
    )
    conn.executemany(
        """
        INSERT INTO ev_stations (
            station_id, name, address, latitude, longitude,
            level2_ports, dcfc_ports, access_type, network, source_dataset
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        [(*row, DEMO_TAG) for row in DEMO_EV_STATIONS],
    )

    record_dataset_meta(
        conn,
        dataset_name="toronto_demo_buildings",
        data_mode=DEMO_TAG,
        source_url="internal://synthetic-demo",
        row_count=len(DEMO_BUILDINGS),
        notes="Synthetic MURB buildings around Toronto transit corridors for offline testing & CI.",
    )
    record_dataset_meta(
        conn,
        dataset_name="toronto_demo_transit",
        data_mode=DEMO_TAG,
        source_url="internal://synthetic-demo",
        row_count=len(DEMO_TRANSIT_STOPS),
        notes="Synthetic transit hub coordinates for offline spatial distance checks.",
    )
    record_dataset_meta(
        conn,
        dataset_name="toronto_demo_ev_stations",
        data_mode=DEMO_TAG,
        source_url="internal://synthetic-demo",
        row_count=len(DEMO_EV_STATIONS),
        notes="Synthetic public EV charger stations for competition analysis.",
    )
    record_dataset_meta(
        conn,
        dataset_name="toronto_demo_fsa_stats",
        data_mode=DEMO_TAG,
        source_url="internal://synthetic-demo",
        row_count=len(DEMO_FSA_STATS),
        notes="Synthetic FSA population and EV registration counts.",
    )

    return {
        "buildings": len(DEMO_BUILDINGS),
        "transit_stops": len(DEMO_TRANSIT_STOPS),
        "ev_stations": len(DEMO_EV_STATIONS),
        "fsa_stats": len(DEMO_FSA_STATS),
    }
