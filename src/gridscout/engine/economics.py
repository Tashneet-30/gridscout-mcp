"""Transparent deterministic Level 2 load, cost, NPV, payback, and ROI calculations."""

from __future__ import annotations

from gridscout.config import CostAndLoadAssumptions
from gridscout.models import CandidateBuilding, LoadSimulationResult, TariffSummary


def recommend_port_count(
    building: CandidateBuilding,
    min_ports: int = 2,
    max_ports: int = 12,
) -> int:
    """Size Level 2 ports conservatively from building units and FSA EV adoption density."""
    # Higher unit count + higher local EV adoption justify more shared residential ports.
    density_factor = 0.8 + min(max(building.ev_per_1000_residents / 30.0, 0.2), 1.4)
    raw = round((building.units / 60.0) * density_factor)
    # Round to even numbers to reflect common dual-port pedestal deployments.
    even = max(2, int(round(raw / 2.0) * 2))
    capped_by_parking = max(min_ports, min(even, max(building.parking_spaces_est // 8, min_ports)))
    return max(min_ports, min(max_ports, capped_by_parking))


def compute_npv(capex: float, annual_net_cashflow: float, horizon_years: int, discount_rate: float) -> float:
    """Standard discounted cashflow NPV for uniform annual net cashflows."""
    if discount_rate == 0:
        return -capex + annual_net_cashflow * horizon_years
    pv_factor = (1.0 - (1.0 + discount_rate) ** (-horizon_years)) / discount_rate
    return -capex + annual_net_cashflow * pv_factor


def simulate_site_load_and_roi(
    building: CandidateBuilding,
    tariff: TariffSummary,
    assumptions: CostAndLoadAssumptions | None = None,
    ports: int | None = None,
    nearby_l2_ports: int = 0,
) -> LoadSimulationResult:
    """Simulate annual charging demand, peak load, and financial metrics for a candidate site.

    All formulas are deliberately transparent and deterministic:
    - EV density scaling: clamps [0.55, 1.85] relative to reference EVs / 1,000 residents.
    - Building scale lift: larger MURBs sustain slightly steadier shared utilization.
    - Competition damping: nearby public L2 chargers moderately reduce spillover demand.
    - Peak coincident kW: uses diversity factor 0.65 (overnight smart-managed L2 charging).
    """
    cfg = assumptions or CostAndLoadAssumptions()
    n_ports = ports if ports is not None else recommend_port_count(building)
    if n_ports <= 0:
        raise ValueError("ports must be >= 1")

    adoption_ratio = (
        building.ev_per_1000_residents / cfg.reference_ev_per_1000_residents
        if building.ev_per_1000_residents > 0
        else 0.75
    )
    adoption_factor = min(max(adoption_ratio, 0.55), 1.85)
    scale_factor = min(1.25, 0.85 + building.units / 1000.0)
    # Nearby public stations exert mild competition damping (max 20% reduction).
    competition_factor = max(0.80, 1.0 - min(nearby_l2_ports, 20) * 0.01)

    sessions_per_port_per_day = (
        cfg.base_sessions_per_port_per_day * adoption_factor * scale_factor * competition_factor
    )
    annual_sessions = n_ports * sessions_per_port_per_day * 365.0
    annual_kwh = annual_sessions * cfg.avg_kwh_per_session

    max_possible_kwh = n_ports * cfg.charger_power_kw * 8760.0
    avg_utilization_pct = (annual_kwh / max_possible_kwh) * 100.0 if max_possible_kwh > 0 else 0.0
    # Conservative overnight coincidence / diversity factor for shared residential L2 ports.
    coincidence_factor = 0.65
    peak_coincident_kw = n_ports * cfg.charger_power_kw * coincidence_factor

    capex = n_ports * cfg.capex_per_port_cad
    annual_opex = n_ports * cfg.annual_opex_per_port_cad
    annual_elec_cost = annual_kwh * tariff.all_in_electricity_cad_per_kwh
    annual_revenue = annual_kwh * cfg.user_price_cad_per_kwh
    annual_net_cashflow = annual_revenue - annual_elec_cost - annual_opex

    simple_payback = round(capex / annual_net_cashflow, 2) if annual_net_cashflow > 0 else None
    npv = compute_npv(capex, annual_net_cashflow, cfg.analysis_horizon_years, cfg.discount_rate)
    total_profit_undiscounted = annual_net_cashflow * cfg.analysis_horizon_years - capex
    roi_pct = (total_profit_undiscounted / capex) * 100.0 if capex > 0 else 0.0

    return LoadSimulationResult(
        building_id=building.building_id,
        name=building.name,
        recommended_ports=n_ports,
        capex_cad=round(capex, 2),
        annual_opex_cad=round(annual_opex, 2),
        annual_sessions=round(annual_sessions, 1),
        annual_kwh=round(annual_kwh, 1),
        peak_coincident_kw=round(peak_coincident_kw, 2),
        avg_utilization_pct=round(avg_utilization_pct, 2),
        electricity_cost_per_kwh_cad=tariff.all_in_electricity_cad_per_kwh,
        annual_electricity_cost_cad=round(annual_elec_cost, 2),
        annual_revenue_cad=round(annual_revenue, 2),
        annual_net_cashflow_cad=round(annual_net_cashflow, 2),
        simple_payback_years=simple_payback,
        horizon_years=cfg.analysis_horizon_years,
        horizon_npv_cad=round(npv, 2),
        horizon_roi_pct=round(roi_pct, 2),
        tariff_plan=tariff.plan_id,
        nearby_l2_ports=nearby_l2_ports,
    )
