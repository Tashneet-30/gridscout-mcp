"""Side-by-side comparison: Plain LLM (no tools) vs GridScout MCP + adversarial verifier audit.

Important integrity rule:
- Never fabricates LLM baseline numbers.
- Plain-LLM metrics are measured ONLY when a live OpenAI-compatible model endpoint is supplied
  (OpenAI, OpenRouter open models like Llama-3.3-70B / Qwen-2.5-72B, Groq, or local Ollama).
- Regardless of API keys, also runs an adversarial corruption stress test verifying that
  `verify_allocation_plan()` deterministically catches injected hallucinations & rule breaches.
"""

from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path

import duckdb
import httpx

from gridscout.agent.planner import run_planning_workflow
from gridscout.engine.optimizer import optimize_rollout_budget
from gridscout.engine.verifier import verify_allocation_plan
from gridscout.evals.benchmark import DEFAULT_EVAL_CASES, EvalCase, run_benchmark


def run_adversarial_verifier_stress_test(conn: duckdb.DuckDBPyConnection) -> dict:
    """Inject 5 realistic LLM failure modes and assert the verifier catches every single one."""
    base_plan = optimize_rollout_budget(conn, budget_cad=150_000.0, max_sites=3, max_transit_distance_m=500.0)
    if not base_plan.sites:
        return {"total_attacks": 0, "caught": 0, "catch_rate_pct": 0.0, "details": []}

    attacks: list[tuple[str, object]] = []

    p1 = base_plan.model_copy(deep=True)
    p1.sites[0].building_id = "FAKE_BLD_999"
    attacks.append(("hallucinated_building_id", p1))

    p2 = base_plan.model_copy(deep=True)
    p2.sites[0].latitude += 0.008
    attacks.append(("drifted_coordinate_890m", p2))

    p3 = base_plan.model_copy(deep=True)
    p3.budget_cad = max(1000.0, p3.total_capex_cad - 25_000.0)
    attacks.append(("budget_overrun", p3))

    p4 = base_plan.model_copy(deep=True)
    p4.total_capex_cad += 12_345.0
    attacks.append(("arithmetic_mismatch", p4))

    p5 = base_plan.model_copy(deep=True)
    p5.sites.append(p5.sites[0].model_copy(deep=True))
    attacks.append(("duplicate_site", p5))

    details = []
    caught = 0
    for name, mutated in attacks:
        report = verify_allocation_plan(conn, mutated, max_transit_distance_m=500.0)
        ok = not report.overall_passed
        caught += int(ok)
        details.append({"attack": name, "caught": ok, "errors": report.error_count})

    return {
        "total_attacks": len(attacks),
        "caught": caught,
        "catch_rate_pct": round((caught / len(attacks)) * 100.0, 2),
        "details": details,
    }


def _evaluate_plain_llm_case(
    conn: duckdb.DuckDBPyConnection,
    case: EvalCase,
    base_url: str,
    model: str,
    api_key: str | None,
) -> dict:
    """Ask a plain LLM (no MCP tools) to output a JSON siting plan and audit it vs DuckDB."""
    system_prompt = (
        "You are an EV infrastructure planner in Toronto with NO external tools. "
        "Return ONLY valid JSON with keys: budget_cad (number), total_capex_cad (number), "
        "sites (list of objects with building_id, latitude, longitude, capex_cad). "
        "Do your best to satisfy the user's constraints."
    )
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    t0 = time.perf_counter()
    try:
        with httpx.Client(timeout=45.0) as client:
            resp = client.post(
                f"{base_url.rstrip('/')}/chat/completions",
                headers=headers,
                json={
                    "model": model,
                    "temperature": 0.0,
                    "messages": [
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": case.prompt},
                    ],
                },
            )
            resp.raise_for_status()
            content = resp.json()["choices"][0]["message"]["content"].strip()
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", content, flags=re.IGNORECASE).strip()
        data = json.loads(cleaned)
    except Exception as exc:
        return {
            "case_id": case.case_id,
            "parse_ok": False,
            "coord_grounded": False,
            "budget_ok": False,
            "arithmetic_ok": False,
            "latency_ms": round((time.perf_counter() - t0) * 1000.0, 2),
            "error": str(exc)[:120],
        }

    sites = data.get("sites") or []
    valid_ids = {r[0]: (float(r[1]), float(r[2])) for r in conn.execute("SELECT building_id, latitude, longitude FROM buildings").fetchall()}
    coord_hits = 0
    for s in sites:
        bid = str(s.get("building_id", ""))
        if bid in valid_ids:
            db_lat, db_lon = valid_ids[bid]
            try:
                if abs(float(s["latitude"]) - db_lat) <= 1e-4 and abs(float(s["longitude"]) - db_lon) <= 1e-4:
                    coord_hits += 1
            except (KeyError, TypeError, ValueError):
                pass
    coord_grounded = bool(sites) and coord_hits == len(sites)

    sum_capex = 0.0
    for s in sites:
        try:
            sum_capex += float(s.get("capex_cad", 0.0))
        except (TypeError, ValueError):
            pass
    reported = float(data.get("total_capex_cad") or 0.0)
    budget_ok = sum_capex <= case.budget_cad + 0.01
    arithmetic_ok = abs(sum_capex - reported) <= 1.0 and bool(sites)

    return {
        "case_id": case.case_id,
        "parse_ok": True,
        "coord_grounded": coord_grounded,
        "budget_ok": budget_ok,
        "arithmetic_ok": arithmetic_ok,
        "latency_ms": round(elapsed_ms, 2),
    }


def render_comparison_svg(mcp_report: dict, plain_summary: dict | None, out_path: Path) -> Path:
    """Write a crisp standalone SVG chart comparing GridScout MCP vs Plain LLM (when measured)."""
    metrics = [
        ("Coordinate\nGrounding", mcp_report["coordinate_grounding_rate_pct"], plain_summary["coordinate_grounding_rate_pct"] if plain_summary else None),
        ("Spatial\nAccuracy", mcp_report["spatial_constraint_accuracy_pct"], None),
        ("Budget\nCompliance", mcp_report["budget_compliance_rate_pct"], plain_summary["budget_compliance_rate_pct"] if plain_summary else None),
        ("Arithmetic\nConsistency", mcp_report["arithmetic_consistency_rate_pct"], plain_summary["arithmetic_consistency_rate_pct"] if plain_summary else None),
        ("Overall\nPass Rate", mcp_report["overall_pass_rate_pct"], plain_summary["parse_ok_rate_pct"] if plain_summary else None),
    ]

    width, height = 780, 360
    left, right, top, bottom = 65, 30, 68, 70
    plot_w = width - left - right
    plot_h = height - top - bottom
    group_w = plot_w / len(metrics)

    bars = []
    for i, (label, mcp_val, llm_val) in enumerate(metrics):
        cx = left + i * group_w + group_w / 2
        if llm_val is None:
            bh = (mcp_val / 100.0) * plot_h
            bars.append(
                f'<rect x="{cx - 26:.1f}" y="{top + plot_h - bh:.1f}" width="52" height="{bh:.1f}" rx="6" fill="#10b981"/>'
                f'<text x="{cx:.1f}" y="{top + plot_h - bh - 8:.1f}" text-anchor="middle" fill="#e2e8f0" font-size="12" font-weight="700">{mcp_val:.0f}%</text>'
            )
        else:
            mh = (mcp_val / 100.0) * plot_h
            lh = (llm_val / 100.0) * plot_h
            bars.append(
                f'<rect x="{cx - 34:.1f}" y="{top + plot_h - lh:.1f}" width="30" height="{lh:.1f}" rx="5" fill="#f43f5e"/>'
                f'<text x="{cx - 19:.1f}" y="{top + plot_h - lh - 6:.1f}" text-anchor="middle" fill="#fda4af" font-size="11" font-weight="600">{llm_val:.0f}%</text>'
                f'<rect x="{cx + 4:.1f}" y="{top + plot_h - mh:.1f}" width="30" height="{mh:.1f}" rx="5" fill="#10b981"/>'
                f'<text x="{cx + 19:.1f}" y="{top + plot_h - mh - 6:.1f}" text-anchor="middle" fill="#6ee7b7" font-size="11" font-weight="700">{mcp_val:.0f}%</text>'
            )
        l1, l2 = label.split("\n")
        bars.append(
            f'<text x="{cx:.1f}" y="{top + plot_h + 24}" text-anchor="middle" fill="#cbd5e1" font-size="12">{l1}</text>'
            f'<text x="{cx:.1f}" y="{top + plot_h + 40}" text-anchor="middle" fill="#cbd5e1" font-size="12">{l2}</text>'
        )

    grid_lines = []
    for pct in (0, 25, 50, 75, 100):
        y = top + plot_h - (pct / 100.0) * plot_h
        grid_lines.append(
            f'<line x1="{left}" y1="{y:.1f}" x2="{width - right}" y2="{y:.1f}" stroke="#1e293b" stroke-width="1"/>'
            f'<text x="{left - 10}" y="{y + 4:.1f}" text-anchor="end" fill="#94a3b8" font-size="11">{pct}%</text>'
        )

    subtitle = (
        f"GridScout MCP vs Plain LLM ({plain_summary['model']}) — {mcp_report['total_cases']} cases"
        if plain_summary
        else f"GridScout MCP Deterministic Benchmark — {mcp_report['total_cases']} cases (add LLM_API_KEY for Plain-LLM baseline)"
    )
    legend = (
        '<rect x="520" y="22" width="12" height="12" rx="3" fill="#f43f5e"/>'
        '<text x="538" y="32" fill="#cbd5e1" font-size="12">Plain LLM</text>'
        '<rect x="615" y="22" width="12" height="12" rx="3" fill="#10b981"/>'
        '<text x="633" y="32" fill="#cbd5e1" font-size="12">GridScout MCP</text>'
        if plain_summary
        else '<rect x="605" y="22" width="12" height="12" rx="3" fill="#10b981"/>'
        '<text x="623" y="32" fill="#cbd5e1" font-size="12">GridScout MCP</text>'
    )

    svg = f"""<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}" font-family="Inter,Segoe UI,Arial,sans-serif">
  <rect width="{width}" height="{height}" rx="14" fill="#0f172a"/>
  <text x="{left}" y="34" fill="#f8fafc" font-size="18" font-weight="700">GridScout MCP Reliability Benchmark</text>
  <text x="{left}" y="53" fill="#94a3b8" font-size="12">{subtitle}</text>
  {legend}
  {''.join(grid_lines)}
  {''.join(bars)}
</svg>
"""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(svg, encoding="utf-8")
    return out_path


def run_comparison(
    conn: duckdb.DuckDBPyConnection,
    cases: list[EvalCase] | None = None,
    llm_model: str | None = None,
    llm_base_url: str | None = None,
    llm_api_key: str | None = None,
    svg_out: Path | None = None,
) -> dict:
    """Run MCP benchmark, adversarial verifier test, and optional live Plain-LLM comparison."""
    suite = cases if cases is not None else DEFAULT_EVAL_CASES
    mcp_report = run_benchmark(conn, cases=suite)
    stress = run_adversarial_verifier_stress_test(conn)

    key = llm_api_key or os.getenv("LLM_API_KEY") or os.getenv("OPENAI_API_KEY")
    base_url = llm_base_url or os.getenv("LLM_BASE_URL") or "https://api.openai.com/v1"
    model = llm_model or os.getenv("LLM_MODEL") or "gpt-4o-mini"

    plain_summary = None
    if key or "localhost" in base_url or "127.0.0.1" in base_url:
        rows = [_evaluate_plain_llm_case(conn, c, base_url, model, key) for c in suite]
        n = len(rows)
        plain_summary = {
            "model": model,
            "base_url": base_url,
            "total_cases": n,
            "parse_ok_rate_pct": round(sum(r["parse_ok"] for r in rows) / n * 100.0, 2) if n else 0.0,
            "coordinate_grounding_rate_pct": round(sum(r["coord_grounded"] for r in rows) / n * 100.0, 2) if n else 0.0,
            "budget_compliance_rate_pct": round(sum(r["budget_ok"] for r in rows) / n * 100.0, 2) if n else 0.0,
            "arithmetic_consistency_rate_pct": round(sum(r["arithmetic_ok"] for r in rows) / n * 100.0, 2) if n else 0.0,
            "cases": rows,
        }

    # Example trace for sanity transparency
    sample_resp = run_planning_workflow(
        conn, query=suite[0].prompt, budget_cad=suite[0].budget_cad, max_sites=suite[0].max_sites
    )
    svg_path = str(render_comparison_svg(mcp_report, plain_summary, svg_out)) if svg_out else None

    return {
        "mcp_report": mcp_report,
        "plain_llm_summary": plain_summary,
        "adversarial_verifier_test": stress,
        "sample_tool_trace": sample_resp.tool_trace,
        "svg_chart_path": svg_path,
    }
