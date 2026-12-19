"""CLI for populating GridScout's local DuckDB database (`gridscout-ingest`)."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from gridscout.config import DEFAULT_DB_PATH
from gridscout.ingest.sample_toronto import seed_demo_toronto
from gridscout.ingest.toronto import (
    ingest_nrel_ev_stations,
    ingest_ontario_ev_fsa,
    ingest_open_charge_map,
    ingest_toronto_rentsafeto,
    ingest_ttc_gtfs,
)
from gridscout.store import connect_db, get_dataset_summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Ingest open geospatial & EV data into DuckDB.")
    parser.add_argument("--city", default="toronto", choices=["toronto"], help="Target city bundle.")
    parser.add_argument(
        "--mode",
        default="demo",
        choices=["demo", "live"],
        help="'demo' loads offline SYNTHETIC_DEMO seed data; 'live' pulls public open-data APIs.",
    )
    parser.add_argument("--db-path", default=str(DEFAULT_DB_PATH), help="Path to DuckDB file.")
    parser.add_argument(
        "--building-limit",
        type=int,
        default=1000,
        help="Maximum buildings to ingest in live mode (default: 1000).",
    )
    parser.add_argument(
        "--max-geocode",
        type=int,
        default=0,
        help="Max OSM Nominatim fallback lookups for rows missing Evaluation coords (1 req/sec).",
    )
    parser.add_argument(
        "--include-ocm",
        action="store_true",
        help="In live mode, also supplement stations from Open Charge Map.",
    )
    args = parser.parse_args(argv)

    conn = connect_db(Path(args.db_path))
    try:
        if args.mode == "demo":
            counts = seed_demo_toronto(conn, replace=True)
            print(f"[gridscout-ingest] Loaded SYNTHETIC_DEMO Toronto bundle -> {args.db_path}")
            print(json.dumps(counts, indent=2))
        else:
            b = ingest_toronto_rentsafeto(
                conn,
                limit=args.building_limit,
                max_nominatim_geocode=args.max_geocode,
            )
            f = ingest_ontario_ev_fsa(conn, toronto_only=True)
            t = ingest_ttc_gtfs(conn)
            s = ingest_nrel_ev_stations(conn, city="Toronto", state="ON", country="CA")
            ocm = ingest_open_charge_map(conn) if args.include_ocm else 0
            print(f"[gridscout-ingest] Live ingestion complete -> {args.db_path}")
            print(
                json.dumps(
                    {
                        "buildings": b,
                        "fsa_stats": f,
                        "transit_stops": t,
                        "nlr_stations": s,
                        "ocm_stations": ocm,
                    },
                    indent=2,
                )
            )
        summary = get_dataset_summary(conn)
        print(f"[gridscout-ingest] Provenance mode: {summary['data_mode']}")
    finally:
        conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
