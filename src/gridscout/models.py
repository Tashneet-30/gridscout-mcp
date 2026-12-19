"""Strict Pydantic v2 schemas for spatial siting, economics, provenance, and verification."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel


class Provenance(BaseModel):
    """Audit trail attached to every MCP response so values are traceable."""

    data_mode: Literal["SYNTHETIC_DEMO", "LIVE_OPEN_DATA", "MIXED"]
    dataset_sources: list[str]
    tariff_profile_id: str | None = None
    tariff_effective_date: str | None = None
    query_timestamp_utc: str
    assumptions_note: str | None = None


class CandidateBuilding(BaseModel):
    """Apartment/MURB candidate retrieved directly from DuckDB."""

    building_id: str
    name: str
    address: str
    fsa: str
    ward: str | None = None
    latitude: float
    longitude: float
    units: int
    storeys: int
    year_built: int | None = None
    parking_spaces_est: int
    nearest_transit_stop_id: str
    nearest_transit_stop_name: str
    nearest_transit_mode: str
    distance_to_transit_m: float
    fsa_ev_count: int = 0
    fsa_population: int = 0
    ev_per_1000_residents: float = 0.0
    source_dataset: str


class CompetitionSummary(BaseModel):
    """Nearby existing EV chargers around a candidate building."""

    building_id: str
    radius_m: float
    total_stations_within_radius: int
    total_l2_ports_within_radius: int
    total_dcfc_ports_within_radius: int
    nearest_station_name: str | None = None
    nearest_station_distance_m: float | None = None
    competition_level: Literal["LOW", "MODERATE", "HIGH"]


class TariffSummary(BaseModel):
    """Resolved electricity cost profile from versioned public schedule."""

    profile_id: str
    plan_id: str
    plan_label: str
    utility: str
    currency: str
    effective_date: str
    source_url: str
    commodity_blended_cad_per_kwh: float
    delivery_adder_cad_per_kwh: float
    all_in_electricity_cad_per_kwh: float
    rebate_applied_pct: float
    period_rates_cad_per_kwh: dict[str, float]
    assumed_charging_mix: dict[str, float]
    notes: str


class LoadSimulationResult(BaseModel):
    """Transparent deterministic charging load and financial projection for one site."""

    building_id: str
    name: str
    recommended_ports: int
    capex_cad: float
    annual_opex_cad: float
    annual_sessions: float
    annual_kwh: float
    peak_coincident_kw: float
    avg_utilization_pct: float
    electricity_cost_per_kwh_cad: float
    annual_electricity_cost_cad: float
    annual_revenue_cad: float
    annual_net_cashflow_cad: float
    simple_payback_years: float | None
    horizon_years: int
    horizon_npv_cad: float
    horizon_roi_pct: float
    tariff_plan: str
    nearby_l2_ports: int = 0


class RankedAllocationSite(BaseModel):
    """Single building selected inside a budget-constrained rollout plan."""

    rank: int
    building_id: str
    name: str
    address: str
    fsa: str
    latitude: float
    longitude: float
    units: int
    distance_to_transit_m: float
    nearest_transit_stop_name: str
    allocated_ports: int
    capex_cad: float
    annual_net_cashflow_cad: float
    simple_payback_years: float | None
    horizon_npv_cad: float
    horizon_roi_pct: float
    peak_coincident_kw: float
    nearby_l2_ports: int
    selection_score: float
    rationale: str


class AllocationPlan(BaseModel):
    """Budget-constrained EV charger rollout plan produced by the deterministic optimizer."""

    budget_cad: float
    total_capex_cad: float
    budget_remaining_cad: float
    total_ports_allocated: int
    total_annual_net_cashflow_cad: float
    portfolio_horizon_npv_cad: float
    portfolio_horizon_roi_pct: float
    portfolio_simple_payback_years: float | None
    solver_method: Literal["scipy_milp", "greedy_value_density"]
    tariff_plan: str
    horizon_years: int
    sites: list[RankedAllocationSite]
    provenance: Provenance


class VerificationCheck(BaseModel):
    """Individual deterministic guardrail assertion."""

    check_name: str
    passed: bool
    severity: Literal["ERROR", "WARNING"] = "ERROR"
    detail: str


class VerificationReport(BaseModel):
    """Complete audit report confirming coordinates, spatial radius, budget, and math."""

    overall_passed: bool
    error_count: int
    warning_count: int
    checks: list[VerificationCheck]
    recomputed_total_capex_cad: float
    recomputed_total_ports: int
    provenance: Provenance


class PlanningResponse(BaseModel):
    """End-to-end answer from the deterministic planner or MCP agent workflow."""

    query: str
    summary_markdown: str
    plan: AllocationPlan
    verification: VerificationReport
    tool_trace: list[str]
