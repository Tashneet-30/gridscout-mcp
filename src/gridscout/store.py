"""DuckDB (+ optional Spatial extension) storage layer for GridScout MCP."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import duckdb

from gridscout.config import DEFAULT_DB_PATH

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS meta_datasets (
    dataset_name VARCHAR PRIMARY KEY,
    data_mode VARCHAR NOT NULL,
    source_url VARCHAR,
    row_count INTEGER NOT NULL,
    ingested_at_utc VARCHAR NOT NULL,
    notes VARCHAR
);

CREATE TABLE IF NOT EXISTS buildings (
    building_id VARCHAR PRIMARY KEY,
    name VARCHAR NOT NULL,
    address VARCHAR NOT NULL,
    fsa VARCHAR NOT NULL,
    ward VARCHAR,
    latitude DOUBLE NOT NULL,
    longitude DOUBLE NOT NULL,
    units INTEGER NOT NULL,
    storeys INTEGER NOT NULL,
    year_built INTEGER,
    parking_spaces_est INTEGER NOT NULL,
    source_dataset VARCHAR NOT NULL
);

CREATE TABLE IF NOT EXISTS transit_stops (
    stop_id VARCHAR PRIMARY KEY,
    stop_name VARCHAR NOT NULL,
    mode VARCHAR NOT NULL,
    latitude DOUBLE NOT NULL,
    longitude DOUBLE NOT NULL,
    source_dataset VARCHAR NOT NULL
);

CREATE TABLE IF NOT EXISTS ev_stations (
    station_id VARCHAR PRIMARY KEY,
    name VARCHAR NOT NULL,
    address VARCHAR,
    latitude DOUBLE NOT NULL,
    longitude DOUBLE NOT NULL,
    level2_ports INTEGER NOT NULL DEFAULT 0,
    dcfc_ports INTEGER NOT NULL DEFAULT 0,
    access_type VARCHAR NOT NULL DEFAULT 'public',
    network VARCHAR,
    source_dataset VARCHAR NOT NULL
);

CREATE TABLE IF NOT EXISTS fsa_stats (
    fsa VARCHAR PRIMARY KEY,
    population INTEGER NOT NULL,
    ev_count INTEGER NOT NULL,
    murb_share_pct DOUBLE,
    source_dataset VARCHAR NOT NULL
);
"""


def connect_db(db_path: Path | str | None = None, read_only: bool = False) -> duckdb.DuckDBPyConnection:
    """Open a DuckDB connection and ensure tables exist for writable connections."""
    target = Path(db_path) if db_path is not None else DEFAULT_DB_PATH
    if not read_only and str(target) != ":memory:":
        target.parent.mkdir(parents=True, exist_ok=True)
    conn = duckdb.connect(str(target), read_only=read_only)
    if not read_only:
        init_schema(conn)
    return conn


def try_load_spatial(conn: duckdb.DuckDBPyConnection) -> bool:
    """Load DuckDB's `spatial` extension if already installed or reachable offline."""
    try:
        conn.execute("LOAD spatial;")
        return True
    except duckdb.Error:
        try:
            conn.execute("INSTALL spatial; LOAD spatial;")
            return True
        except duckdb.Error:
            return False


def init_schema(conn: duckdb.DuckDBPyConnection) -> None:
    """Create GridScout tables if missing."""
    conn.execute(SCHEMA_SQL)


def record_dataset_meta(
    conn: duckdb.DuckDBPyConnection,
    dataset_name: str,
    data_mode: str,
    source_url: str,
    row_count: int,
    notes: str = "",
) -> None:
    """Upsert ingestion provenance metadata for a dataset."""
    now = datetime.now(UTC).isoformat()
    conn.execute(
        """
        INSERT INTO meta_datasets (dataset_name, data_mode, source_url, row_count, ingested_at_utc, notes)
        VALUES (?, ?, ?, ?, ?, ?)
        ON CONFLICT (dataset_name) DO UPDATE SET
            data_mode = EXCLUDED.data_mode,
            source_url = EXCLUDED.source_url,
            row_count = EXCLUDED.row_count,
            ingested_at_utc = EXCLUDED.ingested_at_utc,
            notes = EXCLUDED.notes
        """,
        [dataset_name, data_mode, source_url, row_count, now, notes],
    )


def get_dataset_summary(conn: duckdb.DuckDBPyConnection) -> dict:
    """Summarize loaded tables and provenance modes."""
    rows = conn.execute(
        """
        SELECT dataset_name, data_mode, source_url, row_count, ingested_at_utc, notes
        FROM meta_datasets
        ORDER BY dataset_name
        """
    ).fetchall()
    modes = {row[1] for row in rows}
    if not modes:
        overall_mode = "SYNTHETIC_DEMO"
    elif len(modes) == 1:
        overall_mode = next(iter(modes))
    else:
        overall_mode = "MIXED"
    return {
        "data_mode": overall_mode,
        "datasets": [
            {
                "dataset_name": r[0],
                "data_mode": r[1],
                "source_url": r[2],
                "row_count": r[3],
                "ingested_at_utc": r[4],
                "notes": r[5],
            }
            for r in rows
        ],
    }


def is_db_populated(conn: duckdb.DuckDBPyConnection) -> bool:
    """Return True if buildings and transit stops tables have rows."""
    b_count = conn.execute("SELECT COUNT(*) FROM buildings").fetchone()[0]
    t_count = conn.execute("SELECT COUNT(*) FROM transit_stops").fetchone()[0]
    return b_count > 0 and t_count > 0
