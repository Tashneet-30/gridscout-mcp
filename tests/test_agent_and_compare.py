"""Tests for the deterministic NL query parser, adversarial verifier, and SVG chart builder."""

from __future__ import annotations

from gridscout.agent.nl_parser import parse_query_deterministic
from gridscout.evals.benchmark import DEFAULT_EVAL_CASES
from gridscout.evals.compare import run_comparison


def test_deterministic_nl_parser_extracts_constraints():
    q = (
        "Rank the top 4 apartment blocks in M2N M4W within 450m of transit "
        "under $180k budget using TOU rates, at least 150 units, and min 20% ROI"
    )
    parsed = parse_query_deterministic(q)
    assert parsed.max_sites == 4
    assert parsed.fsas == ["M2N", "M4W"]
    assert parsed.max_transit_distance_m == 450.0
    assert parsed.budget_cad == 180_000.0
    assert parsed.tariff_plan == "tou_winter"
    assert parsed.min_units == 150
    assert parsed.min_roi_pct == 20.0
    assert parsed.parser_mode == "deterministic_fallback"


def test_deterministic_nl_parser_handles_km_and_ward():
    parsed = parse_query_deterministic("Best 3 sites in Spadina within 1.2km under $95,000")
    assert parsed.max_sites == 3
    assert parsed.ward == "Spadina"
    assert parsed.max_transit_distance_m == 1200.0
    assert parsed.budget_cad == 95_000.0


def test_comparison_and_adversarial_stress_test(demo_conn, tmp_path):
    svg_file = tmp_path / "eval_chart.svg"
    res = run_comparison(
        demo_conn,
        cases=DEFAULT_EVAL_CASES[:5],
        llm_api_key=None,
        llm_base_url="https://api.openai.com/v1",
        svg_out=svg_file,
    )
    stress = res["adversarial_verifier_test"]
    assert stress["total_attacks"] == 5
    assert stress["caught"] == 5
    assert stress["catch_rate_pct"] == 100.0
    assert res["plain_llm_summary"] is None
    assert svg_file.exists()
    svg_text = svg_file.read_text(encoding="utf-8")
    assert "<svg" in svg_text and "GridScout MCP Reliability Benchmark" in svg_text
