"""CLI entrypoint for running GridScout's evaluation benchmark (`gridscout-eval`)."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from gridscout.config import DEFAULT_DB_PATH
from gridscout.evals.benchmark import (
    DEFAULT_EVAL_CASES,
    format_benchmark_markdown,
    run_benchmark,
)
from gridscout.evals.compare import run_comparison
from gridscout.ingest.sample_toronto import seed_demo_toronto
from gridscout.store import connect_db, is_db_populated


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run GridScout MCP deterministic siting evals.")
    parser.add_argument("--db-path", default=str(DEFAULT_DB_PATH), help="Path to DuckDB file.")
    parser.add_argument("--limit", type=int, default=0, help="Evaluate only the first N cases (0 = all).")
    parser.add_argument("--json-out", default="", help="Optional path to save full JSON report.")
    parser.add_argument(
        "--compare",
        action="store_true",
        help="Also run adversarial verifier stress test and Plain-LLM baseline (when LLM_API_KEY/Ollama is configured).",
    )
    parser.add_argument("--svg-out", default="", help="Optional path to write standalone SVG chart.")
    parser.add_argument("--llm-model", default="", help="Model name for Plain-LLM baseline.")
    parser.add_argument("--llm-base-url", default="", help="OpenAI-compatible base URL (OpenRouter/Ollama/Groq/OpenAI).")
    args = parser.parse_args(argv)

    conn = connect_db(Path(args.db_path))
    try:
        if not is_db_populated(conn):
            seed_demo_toronto(conn, replace=True)
        cases = DEFAULT_EVAL_CASES[: args.limit] if args.limit > 0 else DEFAULT_EVAL_CASES
        if args.compare:
            comp = run_comparison(
                conn,
                cases=cases,
                llm_model=args.llm_model or None,
                llm_base_url=args.llm_base_url or None,
                svg_out=Path(args.svg_out) if args.svg_out else None,
            )
            report = comp["mcp_report"]
            print(format_benchmark_markdown(report))
            stress = comp["adversarial_verifier_test"]
            print(
                f"\n## Adversarial Verifier Stress Test\n\n"
                f"Caught **{stress['caught']} / {stress['total_attacks']}** injected failures "
                f"(**{stress['catch_rate_pct']:.1f}%**)."
            )
            if comp["plain_llm_summary"]:
                p = comp["plain_llm_summary"]
                print(
                    f"\n## Plain-LLM Baseline ({p['model']})\n\n"
                    f"- JSON parse OK: {p['parse_ok_rate_pct']:.1f}%\n"
                    f"- Coordinate grounding: {p['coordinate_grounding_rate_pct']:.1f}%\n"
                    f"- Budget compliance: {p['budget_compliance_rate_pct']:.1f}%\n"
                    f"- Arithmetic consistency: {p['arithmetic_consistency_rate_pct']:.1f}%"
                )
            else:
                print(
                    "\n_Plain-LLM baseline skipped (set `LLM_API_KEY` or run local Ollama at "
                    "`http://localhost:11434/v1` with `--llm-base-url` to measure live LLM hallucinations)._"
                )
            if comp["svg_chart_path"]:
                print(f"\nSaved SVG chart -> {comp['svg_chart_path']}")
            payload = comp
        else:
            report = run_benchmark(conn, cases=cases)
            print(format_benchmark_markdown(report))
            payload = report

        if args.json_out:
            out_path = Path(args.json_out)
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
            print(f"\nSaved JSON report -> {out_path}")
    finally:
        conn.close()
    return 0 if report["overall_pass_rate_pct"] == 100.0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
