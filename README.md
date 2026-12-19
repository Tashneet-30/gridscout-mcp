# GridScout MCP

**Auditable Spatial-Energy Model Context Protocol (MCP) Server for EV Charger Siting.**

GridScout MCP lets AI agents and MCP clients (Claude Desktop, Cursor, custom LangGraph/agent runners) answer plain-English EV siting questions with **deterministic DuckDB spatial math, SciPy MILP budget optimization, and independent verification guardrails** — so coordinates, distances, budgets, and ROI numbers are never hallucinated.

> **Example query:** *"Rank the top 5 apartment blocks within 500m of transit for Level 2 chargers, respecting a $150k budget and 5-year ROI."*

[![CI](https://github.com/Tashneet-30/gridscout-mcp/actions/workflows/ci.yml/badge.svg)](https://github.com/Tashneet-30/gridscout-mcp/actions/workflows/ci.yml)
![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue)
![License: MIT](https://img.shields.io/badge/license-MIT-green)

---

## Architecture

```text
Open Data Feeds (RentSafeTO, TTC GTFS, NREL/NRCan, Open Charge Map, OEB Tariffs)
        │
        ▼  gridscout-ingest (--mode demo | --mode live)
┌──────────────────────────────────────┐
│  DuckDB local analytical store       │  buildings · transit_stops · ev_stations · fsa_stats
└──────────────────┬───────────────────┘
                   │
                   ▼
┌──────────────────────────────────────┐
│  FastMCP Server (`gridscout-mcp`)    │  Typed Pydantic v2 tools + Provenance metadata
│   1. find_candidates()               │  Exact Haversine proximity filter
│   2. check_competition()             │  Existing L2/DCFC port density
│   3. get_tariff_profile()            │  Versioned public OEB TOU / ULO / Tiered rates
│   4. simulate_load()                 │  Transparent kWh, peak kW, NPV, payback & ROI
│   5. optimize_budget()               │  SciPy MILP knapsack under $ & site caps
│   6. verify_plan()                   │  Independent DuckDB coordinate & math audit
└──────────────────┬───────────────────┘
                   │
                   ▼
   MCP Clients (Claude Desktop / Cursor)  +  20-Case Eval Benchmark (`gridscout-eval`)
```

---

## Quickstart (Zero API Keys Required)

```bash
git clone https://github.com/Tashneet-30/gridscout-mcp.git
cd gridscout-mcp

uv sync --extra dev

# 1. Seed the offline SYNTHETIC_DEMO Toronto bundle (clearly tagged in provenance)
uv run gridscout-ingest --city toronto --mode demo

# 2. Run the 20-case deterministic evaluation benchmark
uv run gridscout-eval

# 3. Run unit & integration tests
uv run pytest -v
```

### Load Live Public Open Data (Toronto / Canada)

```bash
cp .env.example .env
# Optionally set NREL_API_KEY and OPEN_CHARGE_MAP_API_KEY in .env
uv run gridscout-ingest --city toronto --mode live --include-ocm
```

All datasets, licenses, and assumptions are documented in [DATA_SOURCES.md](DATA_SOURCES.md).

---

## Connect to Claude Desktop / Cursor

Add this to your MCP client config (e.g., `claude_desktop_config.json`):

```json
{
  "mcpServers": {
    "gridscout-mcp": {
      "command": "uv",
      "args": ["run", "--directory", "/absolute/path/to/gridscout-mcp", "gridscout-mcp"]
    }
  }
}
```

### Exposed MCP Tools & Resources

| Type | Name | Purpose |
|---|---|---|
| Tool | `find_candidates` | Spatial filter for apartment buildings within transit walk-shed |
| Tool | `check_competition` | Count nearby public L2 & DCFC stations/ports |
| Tool | `get_tariff_profile` | Return versioned OEB RPP blended electricity cost (CAD/kWh) |
| Tool | `simulate_load` | Deterministic kWh, peak coincident kW, NPV, payback & ROI |
| Tool | `optimize_budget` | SciPy MILP site selection under budget, transit, and ROI caps |
| Tool | `verify_plan` | Re-audit coordinates, transit radius, budget cap & totals vs DuckDB |
| Resource | `gridscout://datasets` | Active DuckDB dataset provenance & row counts |
| Resource | `gridscout://tariffs/active` | Active versioned utility tariff JSON |

---

## Latest Benchmark Results (`SYNTHETIC_DEMO`, 20 Cases)

Measured with `uv run gridscout-eval` against DuckDB ground truth:

| Metric | Value |
|---|---:|
| Overall pass rate | **100.0%** (20 / 20) |
| Coordinate grounding rate | **100.0%** |
| Spatial constraint accuracy | **100.0%** |
| Budget compliance rate | **100.0%** |
| Arithmetic consistency | **100.0%** |
| Mean latency | 162.9 ms |
| p95 latency | 449.6 ms |

## Clean-Room & Assumptions Policy

- **100% open & independent:** No proprietary datasets, internal pricing, or commercial code.
- **Explicit provenance:** Every response tags `data_mode` (`SYNTHETIC_DEMO`, `LIVE_OPEN_DATA`, or `MIXED`), dataset sources, and tariff effective date.
- **Auditable math:** Default Level 2 CapEx, OpEx, utilization, and discount-rate assumptions live in `src/gridscout/config.py` and are returned verbatim with every simulation.

## Next Roadmap Milestones

- [ ] Add live plain-LLM vs. LLM+MCP side-by-side comparison mode in `gridscout-eval`
- [ ] Add interactive Streamlit + PyDeck map explorer with expandable tool-trace audit panel
- [ ] Add U.S. open-data adapter (OpenEI URDB live tariffs + NREL AFDC `country=US`)
