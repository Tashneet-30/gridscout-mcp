"""Budget-constrained site selection optimizer (SciPy MILP with greedy fallback)."""

from __future__ import annotations

from datetime import UTC, datetime

import duckdb
import numpy as np
from scipy.optimize import Bounds, LinearConstraint, milp

from gridscout.config import CostAndLoadAssumptions
from gridscout.engine.economics import compute_npv, simulate_site_load_and_roi
from gridscout.engine.spatial import check_competition, find_candidates
from gridscout.engine.tariffs import get_tariff_profile
from gridscout.models import (
    AllocationPlan,
    CandidateBuilding,
    LoadSimulationResult,
    Provenance,
    RankedAllocationSite,
)
from gridscout.store import get_dataset_summary


def _selection_score(sim: LoadSimulationResult, candidate: CandidateBuilding, max_transit_m: float) -> float:
    """Composite ranking score blending NPV, transit proximity, and underserved demand."""
    transit_bonus = max(0.0, 1.0 - candidate.distance_to_transit_m / max(max_transit_m, 1.0)) * 2000.0
    ev_bonus = min(candidate.ev_per_1000_residents, 60.0) * 40.0
    return sim.horizon_npv_cad + transit_bonus + ev_bonus


def _build_rationale(candidate: CandidateBuilding, sim: LoadSimulationResult) -> str:
    payback = f"{sim.simple_payback_years:.2f} yr" if sim.simple_payback_years is not None else "n/a"
    return (
        f"{candidate.units} units, {candidate.distance_to_transit_m:.0f}m to "
        f"{candidate.nearest_transit_stop_name}; {sim.nearby_l2_ports} nearby L2 ports; "
        f"{candidate.ev_per_1000_residents:.1f} EVs/1k residents; "
        f"{sim.recommended_ports} ports, {sim.horizon_years}-yr ROI {sim.horizon_roi_pct:.1f}% "
        f"(payback {payback})."
    )


def optimize_rollout_budget(
    conn: duckdb.DuckDBPyConnection,
    budget_cad: float = 150_000.0,
    max_sites: int = 5,
    max_transit_distance_m: float = 500.0,
    min_units: int = 10,
    competition_radius_m: float = 500.0,
    tariff_plan: str = "ulo",
    min_roi_pct: float | None = None,
    fsas: list[str] | None = None,
    ward: str | None = None,
    assumptions: CostAndLoadAssumptions | None = None,
    use_milp: bool = True,
) -> AllocationPlan:
    """Select the highest-value apartment sites under hard budget and site-count caps."""
    if budget_cad <= 0:
        raise ValueError("budget_cad must be > 0")
    if max_sites <= 0:
        raise ValueError("max_sites must be > 0")

    cfg = assumptions or CostAndLoadAssumptions()
    tariff = get_tariff_profile(
        plan_id=tariff_plan,
        include_delivery_adder=cfg.include_delivery_adder,
        apply_oer_rebate=cfg.apply_oer_rebate,
    )
    candidates = find_candidates(
        conn,
        max_transit_distance_m=max_transit_distance_m,
        min_units=min_units,
        fsas=fsas,
        ward=ward,
        limit=100,
    )

    evaluated: list[tuple[CandidateBuilding, LoadSimulationResult, float]] = []
    for cand in candidates:
        comp = check_competition(conn, cand.building_id, radius_m=competition_radius_m)
        sim = simulate_site_load_and_roi(
            cand,
            tariff=tariff,
            assumptions=cfg,
            nearby_l2_ports=comp.total_l2_ports_within_radius,
        )
        # Skip sites exceeding the entire budget or failing an explicit ROI floor.
        if sim.capex_cad > budget_cad:
            continue
        if min_roi_pct is not None and sim.horizon_roi_pct < min_roi_pct:
            continue
        score = _selection_score(sim, cand, max_transit_distance_m)
        evaluated.append((cand, sim, score))

    selected_indices: list[int] = []
    solver_method: str = "greedy_value_density"

    if evaluated:
        if use_milp:
            c = np.array([-score for _, _, score in evaluated], dtype=float)
            capex_vec = np.array([sim.capex_cad for _, sim, _ in evaluated], dtype=float)
            count_vec = np.ones(len(evaluated), dtype=float)
            constraints = [
                LinearConstraint(capex_vec, lb=0.0, ub=budget_cad),
                LinearConstraint(count_vec, lb=0.0, ub=float(max_sites)),
            ]
            integrality = np.ones(len(evaluated), dtype=int)
            bounds = Bounds(lb=0.0, ub=1.0)
            res = milp(c=c, constraints=constraints, integrality=integrality, bounds=bounds)
            if res.success and res.x is not None:
                selected_indices = [i for i, val in enumerate(res.x) if val > 0.5]
                solver_method = "scipy_milp"

        if not selected_indices and solver_method != "scipy_milp":
            # Deterministic greedy fallback ranked by score per dollar.
            ranked = sorted(
                range(len(evaluated)),
                key=lambda i: (evaluated[i][2] / evaluated[i][1].capex_cad, evaluated[i][2]),
                reverse=True,
            )
            spent = 0.0
            for idx in ranked:
                capex = evaluated[idx][1].capex_cad
                if len(selected_indices) >= max_sites:
                    break
                if spent + capex <= budget_cad + 1e-6:
                    selected_indices.append(idx)
                    spent += capex

    # Sort selected sites descending by composite score for clean ranking.
    selected_indices.sort(key=lambda i: (evaluated[i][2], evaluated[i][1].horizon_roi_pct), reverse=True)

    sites: list[RankedAllocationSite] = []
    total_capex = 0.0
    total_ports = 0
    total_net_cf = 0.0

    for rank, idx in enumerate(selected_indices, start=1):
        cand, sim, score = evaluated[idx]
        total_capex += sim.capex_cad
        total_ports += sim.recommended_ports
        total_net_cf += sim.annual_net_cashflow_cad
        sites.append(
            RankedAllocationSite(
                rank=rank,
                building_id=cand.building_id,
                name=cand.name,
                address=cand.address,
                fsa=cand.fsa,
                latitude=cand.latitude,
                longitude=cand.longitude,
                units=cand.units,
                distance_to_transit_m=cand.distance_to_transit_m,
                nearest_transit_stop_name=cand.nearest_transit_stop_name,
                allocated_ports=sim.recommended_ports,
                capex_cad=sim.capex_cad,
                annual_net_cashflow_cad=sim.annual_net_cashflow_cad,
                simple_payback_years=sim.simple_payback_years,
                horizon_npv_cad=sim.horizon_npv_cad,
                horizon_roi_pct=sim.horizon_roi_pct,
                peak_coincident_kw=sim.peak_coincident_kw,
                nearby_l2_ports=sim.nearby_l2_ports,
                selection_score=round(score, 2),
                rationale=_build_rationale(cand, sim),
            )
        )

    portfolio_npv = compute_npv(
        total_capex, total_net_cf, cfg.analysis_horizon_years, cfg.discount_rate
    )
    portfolio_profit = total_net_cf * cfg.analysis_horizon_years - total_capex
    portfolio_roi = (portfolio_profit / total_capex) * 100.0 if total_capex > 0 else 0.0
    portfolio_payback = round(total_capex / total_net_cf, 2) if total_net_cf > 0 else None

    ds_summary = get_dataset_summary(conn)
    provenance = Provenance(
        data_mode=ds_summary["data_mode"],
        dataset_sources=[d["dataset_name"] for d in ds_summary["datasets"]],
        tariff_profile_id=tariff.profile_id,
        tariff_effective_date=tariff.effective_date,
        query_timestamp_utc=datetime.now(UTC).isoformat(),
        assumptions_note=cfg.source_note,
    )

    return AllocationPlan(
        budget_cad=round(budget_cad, 2),
        total_capex_cad=round(total_capex, 2),
        budget_remaining_cad=round(budget_cad - total_capex, 2),
        total_ports_allocated=total_ports,
        total_annual_net_cashflow_cad=round(total_net_cf, 2),
        portfolio_horizon_npv_cad=round(portfolio_npv, 2),
        portfolio_horizon_roi_pct=round(portfolio_roi, 2),
        portfolio_simple_payback_years=portfolio_payback,
        solver_method=solver_method,  # type: ignore[arg-type]
        tariff_plan=tariff.plan_id,
        horizon_years=cfg.analysis_horizon_years,
        sites=sites,
        provenance=provenance,
    )
