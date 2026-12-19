"""Tests for tariff loading and deterministic Level 2 load/ROI simulation."""

from __future__ import annotations

import pytest

from gridscout.config import CostAndLoadAssumptions
from gridscout.engine.economics import compute_npv, simulate_site_load_and_roi
from gridscout.engine.spatial import find_candidates
from gridscout.engine.tariffs import get_tariff_profile


def test_oeb_tariff_plans_load_correctly():
    ulo = get_tariff_profile("ulo", include_delivery_adder=False)
    tou = get_tariff_profile("tou_winter", include_delivery_adder=False)
    # Overnight-heavy charging on ULO should be materially cheaper than Winter TOU.
    assert ulo.all_in_electricity_cad_per_kwh < tou.all_in_electricity_cad_per_kwh
    assert ulo.effective_date == "2026-11-01"


def test_tariff_rejects_bad_plan_or_weights():
    with pytest.raises(ValueError, match="Unknown tariff plan"):
        get_tariff_profile("not_a_plan")
    with pytest.raises(ValueError, match="sum to 1.0"):
        get_tariff_profile("ulo", custom_mix={"ultra_low_overnight": 0.5, "on_peak": 0.2})


def test_simulation_math_is_consistent(demo_conn):
    cand = find_candidates(demo_conn, max_transit_distance_m=500.0, limit=1)[0]
    tariff = get_tariff_profile("ulo")
    cfg = CostAndLoadAssumptions(capex_per_port_cad=6500.0, analysis_horizon_years=5)
    sim = simulate_site_load_and_roi(cand, tariff=tariff, assumptions=cfg, ports=4, nearby_l2_ports=2)

    assert sim.capex_cad == pytest.approx(26_000.0)
    assert sim.annual_opex_cad == pytest.approx(4 * cfg.annual_opex_per_port_cad)
    assert sim.annual_net_cashflow_cad == pytest.approx(
        sim.annual_revenue_cad - sim.annual_electricity_cost_cad - sim.annual_opex_cad,
        abs=0.05,
    )
    expected_npv = compute_npv(sim.capex_cad, sim.annual_net_cashflow_cad, 5, cfg.discount_rate)
    assert sim.horizon_npv_cad == pytest.approx(expected_npv, abs=0.05)


def test_competition_damps_demand(demo_conn):
    cand = find_candidates(demo_conn, max_transit_distance_m=500.0, limit=1)[0]
    tariff = get_tariff_profile("ulo")
    low_comp = simulate_site_load_and_roi(cand, tariff=tariff, ports=4, nearby_l2_ports=0)
    high_comp = simulate_site_load_and_roi(cand, tariff=tariff, ports=4, nearby_l2_ports=16)
    assert high_comp.annual_kwh < low_comp.annual_kwh
