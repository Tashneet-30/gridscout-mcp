"""Integration tests for FastMCP tool definitions and the evaluation harness."""

from __future__ import annotations

import json

from gridscout.agent.planner import run_planning_workflow
from gridscout.evals.benchmark import DEFAULT_EVAL_CASES, run_benchmark
from gridscout.server import (
    active_tariff_schedule,
    check_competition,
    dataset_catalog,
    find_candidates,
    get_tariff_profile,
    optimize_budget,
    simulate_load,
    verify_plan,
)


def _call_tool(tool_obj, **kwargs):
    """Support both raw Python callables and FastMCP FunctionTool wrappers."""
    fn = getattr(tool_obj, "fn", tool_obj)
    return fn(**kwargs)


def test_mcp_tool_pipeline_end_to_end(demo_conn):
    cands = _call_tool(find_candidates, max_transit_distance_m=500.0, limit=5)
    assert cands["count"] > 0
    first_id = cands["candidates"][0]["building_id"]

    comp = _call_tool(check_competition, building_id=first_id, radius_m=500.0)
    assert comp["competition"]["building_id"] == first_id

    tariff = _call_tool(get_tariff_profile, plan_id="ulo")
    assert tariff["plan_id"] == "ulo"

    sim = _call_tool(simulate_load, building_id=first_id, tariff_plan="ulo")
    assert sim["simulation"]["recommended_ports"] >= 2

    plan = _call_tool(
        optimize_budget, budget_cad=150_000.0, max_sites=5, max_transit_distance_m=500.0
    )
    verification = _call_tool(verify_plan, plan_json=plan, max_transit_distance_m=500.0)
    assert verification["overall_passed"] is True

    catalog = json.loads(_call_tool(dataset_catalog))
    assert catalog["data_mode"] == "SYNTHETIC_DEMO"
    schedule = json.loads(_call_tool(active_tariff_schedule))
    assert "ulo" in schedule["plans"]


def test_planning_workflow_produces_trace(demo_conn):
    resp = run_planning_workflow(
        demo_conn,
        query="Rank top 5 apartments within 500m of transit under $150k.",
        budget_cad=150_000.0,
        max_sites=5,
        max_transit_distance_m=500.0,
    )
    assert resp.verification.overall_passed is True
    assert len(resp.tool_trace) == 3
    assert "GridScout Rollout Recommendation" in resp.summary_markdown


def test_eval_benchmark_passes_all_cases(demo_conn):
    report = run_benchmark(demo_conn, cases=DEFAULT_EVAL_CASES)
    assert report["total_cases"] == 20
    assert report["overall_pass_rate_pct"] == 100.0
    assert report["coordinate_grounding_rate_pct"] == 100.0
    assert report["spatial_constraint_accuracy_pct"] == 100.0
    assert report["budget_compliance_rate_pct"] == 100.0
    assert report["arithmetic_consistency_rate_pct"] == 100.0
