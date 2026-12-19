# GridScout MCP

**Auditable Spatial-Energy Model Context Protocol (MCP) Server & 3D EV Siting Studio.**

GridScout MCP lets AI agents and MCP clients (Claude Desktop, Cursor, or open-model runners via Ollama / OpenRouter / Groq) answer plain-English EV siting questions with **deterministic DuckDB spatial math, SciPy MILP budget optimization, and independent verification guardrails** — so coordinates, distances, budgets, and ROI numbers are never hallucinated.

> **Example query:** *"Rank the top 5 apartment blocks within 500m of transit for Level 2 chargers, respecting a $150k budget and 5-year ROI."*

[![CI](https://github.com/Tashneet-30/gridscout-mcp/actions/workflows/ci.yml/badge.svg)](https://github.com/Tashneet-30/gridscout-mcp/actions/workflows/ci.yml)
![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue)
![License: MIT](https://img.shields.io/badge/license-MIT-green)

![GridScout MCP Reliability Benchmark](docs/assets/eval_comparison.svg)

---

## Architecture

```text
Open Data Feeds (RentSafeTO Reg + Eval, Ontario EV-by-FSA, TTC GTFS, NLR/NRCan, OEB Tariffs)
        │
        ▼  gridscout-ingest (--mode demo | --mode live)
┌───────────────────────────────────────────┐
│  DuckDB local analytical store            │  buildings · transit_stops · ev_stations · fsa_stats
└──────────────────┬────────────────────────┘
                   │
                   ▼
┌───────────────────────────────────────────┐
│  FastMCP Server (`gridscout-mcp`)         │  6 typed Pydantic v2 tools + 2 resources + Provenance
│   1. find_candidates()                    │  Exact Haversine proximity filter
│   2. check_competition()                  │  Existing L2/DCFC port density
│   3. get_tariff_profile()                 │  Versioned public OEB TOU / ULO / Tiered rates
│   4. simulate_load()                      │  Transparent kWh, peak kW, NPV, payback & ROI
│   5. optimize_budget()                    │  SciPy MILP knapsack under $ & site caps
│   6. verify_plan()                        │  Independent DuckDB coordinate & math audit
└──────────────────┬────────────────────────┘
                   │
       ┌───────────┴───────────┐
       ▼                       ▼
 3D PyDeck Studio (`app.py`)   Eval Harness (`gridscout-eval --compare`)
 (Interactive 3D towers,       (20 siting cases + adversarial verifier
  transit walk-shed rings,      stress test + optional live Plain-LLM
  existing charger beacons,     baseline via OpenRouter/Ollama/OpenAI)
  tool-trace audit panel)
```

---

## Quickstart (Zero API Keys Required)

```bash
git clone https://github.com/Tashneet-30/gridscout-mcp.git
cd gridscout-mcp

uv sync --extra dev --extra ui

# 1. Seed the offline SYNTHETIC_DEMO bundle (or swap `--mode live` for real Toronto open data!)
uv run gridscout-ingest --city toronto --mode demo

# 2. Launch the 3D PyDeck EV Siting Studio in your browser
uv run streamlit run app.py

# 3. Run the 20-case eval benchmark + adversarial verifier test + SVG chart
uv run gridscout-eval --compare --svg-out docs/assets/eval_comparison.svg

# 4. Run unit & integration tests
uv run pytest -v
```

### Live Toronto Open Data (Zero Paid API Keys Required)

```bash
uv run gridscout-ingest --city toronto --mode live --building-limit 1000
```

Pulls real City of Toronto **RentSafeTO Registration joined with Evaluation coordinates by `RSN`** (plus optional cached OSM Nominatim fallback via `--max-geocode N`), **Ontario EV registrations by FSA**, **TTC GTFS stops**, and **NLR/NRCan EV charging stations** (`developer.nlr.gov`). All sources and licenses are documented in [DATA_SOURCES.md](DATA_SOURCES.md).

---

## Host Live for Free (Shareable URL on Your Resume)

### Option A: Streamlit Community Cloud (Fastest — 2 minutes)
1. Push this repo to GitHub (done: `Tashneet-30/gridscout-mcp`).
2. Go to [share.streamlit.io](https://share.streamlit.io) → **New app**.
3. Pick `Tashneet-30/gridscout-mcp`, branch `main`, main file **`app.py`**.
4. Click **Deploy** — it installs `requirements.txt`, auto-seeds the offline demo DB on first boot, and serves the interactive **3D PyDeck Siting Studio** publicly!
5. *(Optional)* Add `LLM_API_KEY`, `LLM_BASE_URL` (e.g. `https://openrouter.ai/api/v1`), and `LLM_MODEL` (e.g. `meta-llama/llama-3.3-70b-instruct:free`) in Streamlit **Secrets** to enable open-model natural-language parsing.

### Option B: Hugging Face Spaces (Streamlit or Docker)
Create a new Space → choose **Streamlit** SDK → connect this GitHub repo.

---

## Which Model Runs Behind MCP?

**MCP is a protocol (like USB-C for AI tools), not a model.** GridScout MCP is intentionally **model-agnostic**:
- **Zero-key mode:** Built-in deterministic parser + SciPy MILP optimizer (`app.py` works instantly online).
- **Open-weight reasoning models (local via Ollama or hosted via OpenRouter/Groq):**
  - `llama-3.3-70b-instruct` (great tool calling & speed)
  - `qwen2.5-72b-instruct` / `qwen2.5:14b` (strong structured JSON & coding)
  - `deepseek-r1` (strong reasoning for complex trade-off explanations)
- **Hosted frontier models:** Claude Desktop / Cursor / GPT-4o-mini via `gridscout-mcp` stdio server.

### Compare Plain LLM vs. GridScout MCP

```bash
# Example using a free/open model via OpenRouter
export LLM_BASE_URL=https://openrouter.ai/api/v1
export LLM_MODEL=meta-llama/llama-3.3-70b-instruct:free
export LLM_API_KEY=your_key_here
uv run gridscout-eval --compare --svg-out docs/assets/eval_comparison.svg

# Or using a 100% local open model via Ollama (no API key!)
uv run gridscout-eval --compare --llm-base-url http://localhost:11434/v1 --llm-model qwen2.5:14b
```

---

## Connect to Claude Desktop / Cursor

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

## Latest Benchmark Results (20 Cases + Adversarial Audit)

| Metric | Value |
|---|---:|
| Overall pass rate | **100.0%** (20 / 20) |
| Coordinate grounding rate | **100.0%** |
| Spatial constraint accuracy | **100.0%** |
| Budget compliance rate | **100.0%** |
| Arithmetic consistency | **100.0%** |
| Adversarial verifier catch rate | **100.0%** (5 / 5 injected attacks) |
| Mean / p95 latency | 162.9 ms / 449.6 ms |

## Clean-Room & Assumptions Policy

- **100% open & independent:** No proprietary datasets, internal pricing, or commercial code.
- **Explicit provenance:** Every response tags `data_mode` (`SYNTHETIC_DEMO`, `LIVE_OPEN_DATA`, or `MIXED`), dataset sources, and tariff effective date.
- **Auditable math:** Default benchmark assumptions live in `src/gridscout/config.py` and are returned verbatim with every simulation.
