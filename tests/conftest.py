"""Shared pytest fixtures using an isolated in-memory DuckDB populated with SYNTHETIC_DEMO."""

from __future__ import annotations

import duckdb
import pytest

from gridscout.ingest.sample_toronto import seed_demo_toronto
from gridscout.server import set_conn
from gridscout.store import connect_db


@pytest.fixture()
def demo_conn() -> duckdb.DuckDBPyConnection:
    conn = connect_db(":memory:")
    seed_demo_toronto(conn, replace=True)
    set_conn(conn)
    yield conn
    set_conn(None)
    conn.close()
