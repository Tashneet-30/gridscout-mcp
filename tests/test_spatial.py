"""Tests for spatial transit filtering and nearby charger competition checks."""

from __future__ import annotations

import pytest

from gridscout.engine.spatial import check_competition, find_candidates


def test_find_candidates_respects_radius_and_order(demo_conn):
    results = find_candidates(demo_conn, max_transit_distance_m=500.0, min_units=10)
    assert len(results) >= 5
    assert all(c.distance_to_transit_m <= 500.0 for c in results)
    distances = [c.distance_to_transit_m for c in results]
    assert distances == sorted(distances)


def test_find_candidates_fsa_and_unit_filters(demo_conn):
    results = find_candidates(
        demo_conn, max_transit_distance_m=1000.0, min_units=250, fsas=["M2N"]
    )
    assert results
    assert all(c.fsa == "M2N" and c.units >= 250 for c in results)


def test_check_competition_returns_counts(demo_conn):
    comp = check_competition(demo_conn, building_id="BLD_DEMO_001", radius_m=500.0)
    assert comp.building_id == "BLD_DEMO_001"
    assert comp.total_stations_within_radius >= 1
    assert comp.total_l2_ports_within_radius >= 4
    assert comp.competition_level in {"LOW", "MODERATE", "HIGH"}


def test_check_competition_rejects_unknown_building(demo_conn):
    with pytest.raises(ValueError, match="Unknown building_id"):
        check_competition(demo_conn, building_id="DOES_NOT_EXIST")
