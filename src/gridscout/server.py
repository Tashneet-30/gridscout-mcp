"""FastMCP server exposing GridScout's deterministic spatial-energy tools and resources."""

from __future__ import annotations

import json
from datetime import UTC, datetime

import duckdb
from fastmcp import FastMCP

from gridscout.config import DEFAULT_DB_PATH, CostAndLoadAssumptions
from gridscout.engine.economics import simulate_site_load_and_roi
from gridscout.engine.optimizer import optimize_rollout_budget
from gridscout.engine.spatial import check_competition as _check_competition
from gridscout.engine.spatial import find_candidates as _find_candidates
from gridscout.engine.tariffs import get_tariff_profile as _get_tariff_profile
from gridscout.engine.tariffs import load_tariff_document
from gridscout.engine.verifier import verify_allocation_plan
from gridscout.ingest.sample_toronto import seed_demo_toronto
from gridscout.models import (
    AllocationPlan,
    CandidateBuilding,
    CompetitionSummary,
    LoadSimulationResult,
    Provenance,
    TariffSummary,
    VerificationReport,
)
from gridscout.store import connect_db, get_dataset_summary, is_db_populated

mcp = FastMCP(
    name="gridscout-mcp",
    instructions=(
        "Auditable spatial-energy MCP server for multi-unit residential EV charging siting. "
        "Always retrieve building coordinates, distances, tariffs, and financial projections "
        "using these deterministic tools—never estimate coordinates or compute ROI mentally. "
        "Always call `verify_plan` before presenting a final rollout recommendation."
    ),
)

_ACTIVE_CONN: duckdb.DuckDBPyConnection | None = None


def get_conn() -> duckdb.DuckDBPyConnection:
    """Return a ready DuckDB connection, auto-seeding SYNTHETIC_DEMO if empty."""
    global _ACTIVE_CONN
    if _ACTIVE_CONN is None:
        conn = connect_db(DEFAULT_DB_PATH)
        if not is_db_populated(conn):
            seed_demo_toronto(conn, replace=True)
        _ACTIVE_CONN = conn
    return _ACTIVE_CONN


def set_conn(conn: duckdb.DuckDBPyConnection | None) -> None:
    """Override the active DuckDB connection (used by tests and embedded callers)."""
    global _ACTIVE_CONN
    _ACTIVE_CONN = conn


def _make_provenance(tariff: TariffSummary | None = None) -> Provenance:
    summary = get_dataset_summary(get_conn())
    return Provenance(
        data_mode=summary["data_mode"],
        dataset_sources=[d["dataset_name"] for d in summary["datasets"]],
        tariff_profile_id=tariff.profile_id if tariff else None,
        tariff_effective_date=tariff.effective_date if tariff else None,
        query_timestamp_utc=datetime.now(UTC).isoformat(),
    )


@mcp.tool()
def find_candidates(
    max_transit_distance_m: float = 500.0,
    min_units: int = 10,
    fsas: list[str] | None = None,
    ward: str | None = None,
    transit_modes: list[str] | None = None,
    limit: int = 25,
) -> dict:
    """Find apartment buildings within `max_transit_distance_m` of a transit stop."""
    candidates: list[CandidateBuilding] = _find_candidates(
        get_conn(),
        max_transit_distance_m=max_transit_distance_m,
        min_units=min_units,
        fsas=fsas,
        ward=ward,
        transit_modes=transit_modes,
        limit=limit,
    )
    return {
        "count": len(candidates),
        "candidates": [c.model_dump() for c in candidates],
        "provenance": _make_provenance().model_dump(),
    }


@mcp.tool()
def check_competition(building_id: str, radius_m: float = 500.0) -> dict:
    """Measure existing public EV charging stations and port density near a building."""
    summary: CompetitionSummary = _check_competition(
        get_conn(), building_id=building_id, radius_m=radius_m
    )
    return {
        "competition": summary.model_dump(),
        "provenance": _make_provenance().model_dump(),
    }


@mcp.tool()
def get_tariff_profile(
    plan_id: str = "ulo",
    include_delivery_adder: bool = True,
    apply_oer_rebate: bool = False,
) -> dict:
    """Retrieve a versioned public electricity tariff and blended charging rate (CAD/kWh)."""
    tariff: TariffSummary = _get_tariff_profile(
        plan_id=plan_id,
        include_delivery_adder=include_delivery_adder,
        apply_oer_rebate=apply_oer_rebate,
    )
    return tariff.model_dump()


@mcp.tool()
def simulate_load(
    building_id: str,
    tariff_plan: str = "ulo",
    ports: int | None = None,
    competition_radius_m: float = 500.0,
    capex_per_port_cad: float = 5800.0,
    user_price_cad_per_kwh: float = 0.40,
    horizon_years: int = 5,
) -> dict:
    """Simulate annual EV charging load, peak coincident kW, payback, NPV, and ROI for one site."""
    conn = get_conn()
    matches = _find_candidates(conn, max_transit_distance_m=100_000.0, min_units=0, limit=5000)
    building = next((b for b in matches if b.building_id == building_id), None)
    if building is None:
        raise ValueError(f"Unknown building_id: {building_id}")

    comp = _check_competition(conn, building_id=building_id, radius_m=competition_radius_m)
    tariff = _get_tariff_profile(plan_id=tariff_plan)
    cfg = CostAndLoadAssumptions(
        capex_per_port_cad=capex_per_port_cad,
        user_price_cad_per_kwh=user_price_cad_per_kwh,
        analysis_horizon_years=horizon_years,
    )
    sim: LoadSimulationResult = simulate_site_load_and_roi(
        building,
        tariff=tariff,
        assumptions=cfg,
        ports=ports,
        nearby_l2_ports=comp.total_l2_ports_within_radius,
    )
    return {
        "simulation": sim.model_dump(),
        "assumptions": cfg.model_dump(),
        "provenance": _make_provenance(tariff).model_dump(),
    }


@mcp.tool()
def optimize_budget(
    budget_cad: float = 150_000.0,
    max_sites: int = 5,
    max_transit_distance_m: float = 500.0,
    min_units: int = 10,
    competition_radius_m: float = 500.0,
    tariff_plan: str = "ulo",
    min_roi_pct: float | None = None,
    fsas: list[str] | None = None,
    ward: str | None = None,
    capex_per_port_cad: float = 5800.0,
    user_price_cad_per_kwh: float = 0.40,
    horizon_years: int = 5,
) -> dict:
    """Optimize site selection & charger allocation under budget, transit, and ROI constraints."""
    cfg = CostAndLoadAssumptions(
        capex_per_port_cad=capex_per_port_cad,
        user_price_cad_per_kwh=user_price_cad_per_kwh,
        analysis_horizon_years=horizon_years,
    )
    plan: AllocationPlan = optimize_rollout_budget(
        get_conn(),
        budget_cad=budget_cad,
        max_sites=max_sites,
        max_transit_distance_m=max_transit_distance_m,
        min_units=min_units,
        competition_radius_m=competition_radius_m,
        tariff_plan=tariff_plan,
        min_roi_pct=min_roi_pct,
        fsas=fsas,
        ward=ward,
        assumptions=cfg,
    )
    return plan.model_dump()


@mcp.tool()
def verify_plan(
    plan_json: dict,
    max_transit_distance_m: float = 500.0,
    min_roi_pct: float | None = None,
) -> dict:
    """Independently verify coordinates, transit distances, uniqueness, budget, and arithmetic."""
    plan = AllocationPlan.model_validate(plan_json)
    report: VerificationReport = verify_allocation_plan(
        get_conn(),
        plan=plan,
        max_transit_distance_m=max_transit_distance_m,
        min_roi_pct=min_roi_pct,
    )
    return report.model_dump()


@mcp.resource("gridscout://datasets")
def dataset_catalog() -> str:
    """Return active DuckDB dataset provenance and row counts."""
    return json.dumps(get_dataset_summary(get_conn()), indent=2)


@mcp.resource("gridscout://tariffs/active")
def active_tariff_schedule() -> str:
    """Return the active versioned electricity tariff JSON document."""
    return json.dumps(load_tariff_document(), indent=2)


def main() -> None:
    """Run the GridScout FastMCP server over stdio."""
    mcp.run()


if __name__ == "__main__":
    main()
