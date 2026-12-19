"""Tests for MILP budget optimization and independent DuckDB verification."""

from __future__ import annotations

from gridscout.engine.optimizer import optimize_rollout_budget
from gridscout.engine.verifier import verify_allocation_plan


def test_optimizer_respects_budget_and_site_limit(demo_conn):
    plan = optimize_rollout_budget(
        demo_conn,
        budget_cad=150_000.0,
        max_sites=5,
        max_transit_distance_m=500.0,
        tariff_plan="ulo",
    )
    assert 1 <= len(plan.sites) <= 5
    assert plan.total_capex_cad <= 150_000.0 + 1e-6
    assert plan.solver_method == "scipy_milp"
    assert plan.provenance.data_mode == "SYNTHETIC_DEMO"

    report = verify_allocation_plan(demo_conn, plan, max_transit_distance_m=500.0)
    assert report.overall_passed is True
    assert report.error_count == 0


def test_verifier_catches_hallucinated_coordinate_and_budget_breach(demo_conn):
    plan = optimize_rollout_budget(demo_conn, budget_cad=150_000.0, max_sites=3)
    assert plan.sites

    # Inject a hallucinated coordinate and inflated capex.
    bad_plan = plan.model_copy(deep=True)
    bad_plan.sites[0].latitude += 0.01
    bad_plan.budget_cad = 10_000.0

    report = verify_allocation_plan(demo_conn, bad_plan, max_transit_distance_m=500.0)
    assert report.overall_passed is False
    failed_names = {c.check_name for c in report.checks if not c.passed}
    assert any(n.startswith("coordinate_grounding:") for n in failed_names)
    assert "budget_compliance" in failed_names


def test_verifier_catches_unknown_building_id(demo_conn):
    plan = optimize_rollout_budget(demo_conn, budget_cad=150_000.0, max_sites=2)
    bad_plan = plan.model_copy(deep=True)
    bad_plan.sites[0].building_id = "HALLUCINATED_999"

    report = verify_allocation_plan(demo_conn, bad_plan, max_transit_distance_m=500.0)
    assert report.overall_passed is False
    assert any("HALLUCINATED_999" in c.detail for c in report.checks if not c.passed)
