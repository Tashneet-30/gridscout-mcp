"""Auditable end-to-end planning workflow orchestrating deterministic GridScout tools.

This module executes the exact tool sequence expected of an MCP planning agent:
1. Resolve active tariff profile
2. Optimize candidate sites under spatial/budget/ROI constraints (SciPy MILP)
3. Independently verify every coordinate, transit radius, budget cap, and total
4. Render a concise Markdown memo with full tool trace & provenance
"""

from __future__ import annotations

import duckdb

from gridscout.config import CostAndLoadAssumptions
from gridscout.engine.optimizer import optimize_rollout_budget
from gridscout.engine.tariffs import get_tariff_profile
from gridscout.engine.verifier import verify_allocation_plan
from gridscout.models import AllocationPlan, PlanningResponse, VerificationReport


def format_plan_markdown(plan: AllocationPlan, verification: VerificationReport) -> str:
    """Format an allocation plan and verification audit into a crisp Markdown summary."""
    status = "PASSED" if verification.overall_passed else "FAILED"
    lines = [
        f"### GridScout Rollout Recommendation ({plan.provenance.data_mode})",
        "",
        f"- **Solver:** `{plan.solver_method}` | **Tariff:** `{plan.tariff_plan}` | **Verification:** **{status}** ({verification.error_count} errors, {verification.warning_count} warnings)",
        f"- **Budget:** `${plan.total_capex_cad:,.0f}` / `${plan.budget_cad:,.0f}` (`${plan.budget_remaining_cad:,.0f}` remaining)",
        f"- **Total Ports:** {plan.total_ports_allocated} L2 | **{plan.horizon_years}-yr NPV:** `${plan.portfolio_horizon_npv_cad:,.0f}` | **Portfolio ROI:** `{plan.portfolio_horizon_roi_pct:.1f}%`",
        "",
    ]
    if not plan.sites:
        lines.append("_No candidate sites met all spatial, budget, and ROI constraints._")
        return "\n".join(lines)

    lines.extend(
        [
            "| # | Building | FSA | Transit Dist | Ports | CapEx | 5-yr ROI | Payback |",
            "|---:|---|---|---:|---:|---:|---:|---:|",
        ]
    )
    for s in plan.sites:
        pb = f"{s.simple_payback_years:.2f} yr" if s.simple_payback_years is not None else "n/a"
        lines.append(
            f"| {s.rank} | {s.name} (`{s.building_id}`) | {s.fsa} | {s.distance_to_transit_m:.0f}m | "
            f"{s.allocated_ports} | `${s.capex_cad:,.0f}` | `{s.horizon_roi_pct:.1f}%` | {pb} |"
        )
    lines.append("")
    lines.append(f"**Provenance:** {', '.join(plan.provenance.dataset_sources)}")
    return "\n".join(lines)


def run_planning_workflow(
    conn: duckdb.DuckDBPyConnection,
    query: str,
    budget_cad: float = 150_000.0,
    max_sites: int = 5,
    max_transit_distance_m: float = 500.0,
    min_units: int = 10,
    tariff_plan: str = "ulo",
    min_roi_pct: float | None = None,
    fsas: list[str] | None = None,
    ward: str | None = None,
    assumptions: CostAndLoadAssumptions | None = None,
) -> PlanningResponse:
    """Execute the deterministic plan -> verify -> summarize loop with an explicit trace."""
    trace: list[str] = []

    tariff = get_tariff_profile(plan_id=tariff_plan)
    trace.append(
        f"get_tariff_profile(plan_id={tariff_plan!r}) -> all_in={tariff.all_in_electricity_cad_per_kwh} CAD/kWh"
    )

    plan = optimize_rollout_budget(
        conn,
        budget_cad=budget_cad,
        max_sites=max_sites,
        max_transit_distance_m=max_transit_distance_m,
        min_units=min_units,
        tariff_plan=tariff_plan,
        min_roi_pct=min_roi_pct,
        fsas=fsas,
        ward=ward,
        assumptions=assumptions,
    )
    trace.append(
        f"optimize_budget(budget_cad={budget_cad}, max_sites={max_sites}, "
        f"max_transit_distance_m={max_transit_distance_m}) -> "
        f"{len(plan.sites)} sites, ${plan.total_capex_cad:,.0f} capex, solver={plan.solver_method}"
    )

    verification = verify_allocation_plan(
        conn,
        plan=plan,
        max_transit_distance_m=max_transit_distance_m,
        min_roi_pct=min_roi_pct,
    )
    trace.append(
        f"verify_plan(...) -> overall_passed={verification.overall_passed} "
        f"({verification.error_count} errors)"
    )

    return PlanningResponse(
        query=query,
        summary_markdown=format_plan_markdown(plan, verification),
        plan=plan,
        verification=verification,
        tool_trace=trace,
    )
