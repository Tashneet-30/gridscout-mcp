"""20-case deterministic siting benchmark verifying spatial, budget, and arithmetic accuracy."""

from __future__ import annotations

import statistics
import time
from dataclasses import dataclass, field

import duckdb

from gridscout.agent.planner import run_planning_workflow


@dataclass(frozen=True)
class EvalCase:
    """Single gold-standard siting scenario evaluated against DuckDB ground truth."""

    case_id: str
    prompt: str
    budget_cad: float = 150_000.0
    max_sites: int = 5
    max_transit_distance_m: float = 500.0
    min_units: int = 10
    tariff_plan: str = "ulo"
    min_roi_pct: float | None = None
    fsas: list[str] = field(default_factory=list)
    ward: str | None = None


DEFAULT_EVAL_CASES: list[EvalCase] = [
    EvalCase("S01", "Top 5 apartments within 500m of transit, $150k budget, ULO tariff", 150_000, 5, 500, 10, "ulo"),
    EvalCase("S02", "Top 3 apartments within 350m of transit, $100k budget, ULO tariff", 100_000, 3, 350, 10, "ulo"),
    EvalCase("S03", "Top 5 apartments within 500m of transit, $150k budget, Winter TOU", 150_000, 5, 500, 10, "tou_winter"),
    EvalCase("S04", "Top 5 apartments within 500m of transit, $150k budget, Tiered tariff", 150_000, 5, 500, 10, "tiered_winter"),
    EvalCase("S05", "Tight budget $60k, up to 3 sites within 500m of transit", 60_000, 3, 500, 10, "ulo"),
    EvalCase("S06", "Large buildings >=250 units within 500m, $200k budget", 200_000, 5, 500, 250, "ulo"),
    EvalCase("S07", "Willowdale (M2N) corridor only, $150k budget, 500m radius", 150_000, 5, 500, 10, "ulo", fsas=["M2N"]),
    EvalCase("S08", "Downtown core FSAs (M4W, M4P, M5S), $120k budget, 500m", 120_000, 4, 500, 10, "ulo", fsas=["M4W", "M4P", "M5S"]),
    EvalCase("S09", "Ward filter: Spadina-Fort York, $100k budget, 600m radius", 100_000, 3, 600, 10, "ulo", ward="Spadina"),
    EvalCase("S10", "Strict transit 250m walk-shed, $150k budget", 150_000, 5, 250, 10, "ulo"),
    EvalCase("S11", "Expanded 1.5km radius, top 8 sites, $300k budget", 300_000, 8, 1500, 10, "ulo"),
    EvalCase("S12", "Positive ROI floor (>=0%) under $150k budget, ULO", 150_000, 5, 500, 10, "ulo", min_roi_pct=0.0),
    EvalCase("S13", "High-return filter (>=50% 5-yr ROI) under $200k budget", 200_000, 5, 1000, 10, "ulo", min_roi_pct=50.0),
    EvalCase("S14", "Small-portfolio starter: top 2 sites, $80k budget, TOU", 80_000, 2, 500, 100, "tou_winter"),
    EvalCase("S15", "Outer ring FSAs (M1P, M9B), $150k budget, 1000m radius", 150_000, 4, 1000, 10, "ulo", fsas=["M1P", "M9B"]),
    EvalCase("S16", "Single flagship site under $75k cap within 500m", 75_000, 1, 500, 200, "ulo"),
    EvalCase("S17", "Mid-size MURBs >=150 units, 450m transit, $180k budget", 180_000, 6, 450, 150, "ulo"),
    EvalCase("S18", "Micro budget $20k edge case (tests zero-feasible handling)", 20_000, 3, 500, 10, "ulo"),
    EvalCase("S19", "East end Danforth/Scarborough (M4K, M1P), $120k, 750m", 120_000, 4, 750, 10, "tou_winter", fsas=["M4K", "M1P"]),
    EvalCase("S20", "Portfolio expansion: top 10 sites, $500k budget, 2000m", 500_000, 10, 2000, 10, "ulo"),
]


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, int(round((pct / 100.0) * (len(ordered) - 1))))
    return ordered[idx]


def run_benchmark(
    conn: duckdb.DuckDBPyConnection,
    cases: list[EvalCase] | None = None,
) -> dict:
    """Execute all benchmark cases and aggregate deterministic accuracy & latency metrics."""
    suite = cases if cases is not None else DEFAULT_EVAL_CASES
    results: list[dict] = []
    latencies_ms: list[float] = []

    coord_checks_total = 0
    coord_checks_passed = 0
    transit_checks_total = 0
    transit_checks_passed = 0
    budget_passed = 0
    arithmetic_passed = 0
    overall_passed = 0

    for case in suite:
        t0 = time.perf_counter()
        resp = run_planning_workflow(
            conn,
            query=case.prompt,
            budget_cad=case.budget_cad,
            max_sites=case.max_sites,
            max_transit_distance_m=case.max_transit_distance_m,
            min_units=case.min_units,
            tariff_plan=case.tariff_plan,
            min_roi_pct=case.min_roi_pct,
            fsas=case.fsas or None,
            ward=case.ward,
        )
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        latencies_ms.append(elapsed_ms)

        v = resp.verification
        for chk in v.checks:
            if chk.check_name.startswith("coordinate_grounding:"):
                coord_checks_total += 1
                coord_checks_passed += int(chk.passed)
            elif chk.check_name.startswith("transit_radius:"):
                transit_checks_total += 1
                transit_checks_passed += int(chk.passed)
            elif chk.check_name == "budget_compliance":
                budget_passed += int(chk.passed)
            elif chk.check_name == "arithmetic_consistency":
                arithmetic_passed += int(chk.passed)

        overall_passed += int(v.overall_passed)
        results.append(
            {
                "case_id": case.case_id,
                "prompt": case.prompt,
                "sites_selected": len(resp.plan.sites),
                "total_capex_cad": resp.plan.total_capex_cad,
                "budget_cad": case.budget_cad,
                "solver_method": resp.plan.solver_method,
                "overall_passed": v.overall_passed,
                "error_count": v.error_count,
                "latency_ms": round(elapsed_ms, 2),
            }
        )

    n = len(suite)
    return {
        "total_cases": n,
        "overall_pass_rate_pct": round((overall_passed / n) * 100.0, 2) if n else 0.0,
        "coordinate_grounding_rate_pct": (
            round((coord_checks_passed / coord_checks_total) * 100.0, 2)
            if coord_checks_total
            else 100.0
        ),
        "spatial_constraint_accuracy_pct": (
            round((transit_checks_passed / transit_checks_total) * 100.0, 2)
            if transit_checks_total
            else 100.0
        ),
        "budget_compliance_rate_pct": round((budget_passed / n) * 100.0, 2) if n else 0.0,
        "arithmetic_consistency_rate_pct": round((arithmetic_passed / n) * 100.0, 2) if n else 0.0,
        "mean_latency_ms": round(statistics.mean(latencies_ms), 2) if latencies_ms else 0.0,
        "p95_latency_ms": round(_percentile(latencies_ms, 95), 2),
        "cases": results,
    }


def format_benchmark_markdown(report: dict) -> str:
    """Render a README-ready Markdown evaluation report."""
    lines = [
        "# GridScout MCP Evaluation Report",
        "",
        "| Metric | Value |",
        "|---|---:|",
        f"| Cases evaluated | {report['total_cases']} |",
        f"| Overall pass rate | **{report['overall_pass_rate_pct']:.1f}%** |",
        f"| Coordinate grounding rate | **{report['coordinate_grounding_rate_pct']:.1f}%** |",
        f"| Spatial constraint accuracy | **{report['spatial_constraint_accuracy_pct']:.1f}%** |",
        f"| Budget compliance rate | **{report['budget_compliance_rate_pct']:.1f}%** |",
        f"| Arithmetic consistency | **{report['arithmetic_consistency_rate_pct']:.1f}%** |",
        f"| Mean latency | {report['mean_latency_ms']:.1f} ms |",
        f"| p95 latency | {report['p95_latency_ms']:.1f} ms |",
        "",
        "## Per-Case Summary",
        "",
        "| Case | Sites | CapEx / Budget | Solver | Status | Latency (ms) |",
        "|---|---:|---:|---|---:|---:|",
    ]
    for c in report["cases"]:
        status = "PASS" if c["overall_passed"] else "FAIL"
        lines.append(
            f"| {c['case_id']} | {c['sites_selected']} | "
            f"${c['total_capex_cad']:,.0f} / ${c['budget_cad']:,.0f} | "
            f"`{c['solver_method']}` | {status} | {c['latency_ms']:.1f} |"
        )
    return "\n".join(lines)
