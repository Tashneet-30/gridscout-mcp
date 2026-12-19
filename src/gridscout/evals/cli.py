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
from gridscout.ingest.sample_toronto import seed_demo_toronto
from gridscout.store import connect_db, is_db_populated


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run GridScout MCP deterministic siting evals.")
    parser.add_argument("--db-path", default=str(DEFAULT_DB_PATH), help="Path to DuckDB file.")
    parser.add_argument("--limit", type=int, default=0, help="Evaluate only the first N cases (0 = all).")
    parser.add_argument("--json-out", default="", help="Optional path to save full JSON report.")
    args = parser.parse_args(argv)

    conn = connect_db(Path(args.db_path))
    try:
        if not is_db_populated(conn):
            seed_demo_toronto(conn, replace=True)
        cases = DEFAULT_EVAL_CASES[: args.limit] if args.limit > 0 else DEFAULT_EVAL_CASES
        report = run_benchmark(conn, cases=cases)
        print(format_benchmark_markdown(report))
        if args.json_out:
            out_path = Path(args.json_out)
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
            print(f"\nSaved JSON report -> {out_path}")
    finally:
        conn.close()
    return 0 if report["overall_pass_rate_pct"] == 100.0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
