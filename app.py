"""GridScout MCP — Interactive 3D Spatial-Energy EV Siting Studio (Streamlit + PyDeck)."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pandas as pd
import pydeck as pdk
import streamlit as st

from gridscout.agent.nl_parser import parse_siting_query
from gridscout.agent.planner import run_planning_workflow
from gridscout.config import DEFAULT_DB_PATH, CostAndLoadAssumptions
from gridscout.engine.spatial import find_candidates
from gridscout.engine.tariffs import get_tariff_profile
from gridscout.evals.benchmark import DEFAULT_EVAL_CASES, run_benchmark
from gridscout.evals.compare import run_adversarial_verifier_stress_test
from gridscout.ingest.sample_toronto import seed_demo_toronto
from gridscout.store import connect_db, get_dataset_summary, is_db_populated

st.set_page_config(
    page_title="GridScout MCP — 3D EV Siting Studio",
    page_icon="⚡",
    layout="wide",
    initial_sidebar_state="expanded",
)

CUSTOM_CSS = """
<style>
  .block-container { padding-top: 1.4rem; padding-bottom: 2rem; }
  .hero-title {
    font-size: 2.05rem;
    font-weight: 800;
    letter-spacing: -0.02em;
    background: linear-gradient(90deg, #10b981 0%, #38bdf8 55%, #a78bfa 100%);
    -webkit-background-clip: text;
    -webkit-text-fill-color: transparent;
    margin-bottom: 0.15rem;
  }
  .hero-sub { color: #94a3b8; font-size: 0.96rem; margin-bottom: 0.9rem; }
  .badge {
    display: inline-block;
    padding: 0.18rem 0.6rem;
    border-radius: 999px;
    font-size: 0.72rem;
    font-weight: 700;
    letter-spacing: 0.04em;
    margin-right: 0.4rem;
    border: 1px solid rgba(255,255,255,0.12);
  }
  .badge-demo { background: rgba(245, 158, 11, 0.16); color: #fcd34d; }
  .badge-live { background: rgba(16, 185, 129, 0.18); color: #6ee7b7; }
  .badge-pass { background: rgba(16, 185, 129, 0.18); color: #6ee7b7; }
  .badge-fail { background: rgba(244, 63, 94, 0.18); color: #fda4af; }
  .kpi-card {
    background: linear-gradient(145deg, rgba(17,24,39,0.92), rgba(15,23,42,0.92));
    border: 1px solid rgba(148,163,184,0.16);
    border-radius: 14px;
    padding: 0.85rem 1.05rem;
    margin-bottom: 0.5rem;
  }
  .kpi-label { color: #94a3b8; font-size: 0.75rem; text-transform: uppercase; letter-spacing: 0.06em; }
  .kpi-value { color: #f8fafc; font-size: 1.5rem; font-weight: 750; margin-top: 0.15rem; }
  .kpi-sub { color: #64748b; font-size: 0.76rem; margin-top: 0.1rem; }
</style>
"""
st.markdown(CUSTOM_CSS, unsafe_allow_html=True)

EXAMPLE_QUERIES = [
    "Top 5 apartments within 500m of transit under a $150k budget using ULO overnight rates",
    "Best 3 buildings >=200 units within 350m of transit under $120k budget",
    "Rank top 4 sites in M4W M4P M5S within 500m under $120k using TOU rates",
    "Expand portfolio: top 8 apartments within 1.5km of transit under $300k budget",
]


@st.cache_resource
def _get_connection(db_path_str: str):
    """Open DuckDB connection (read-only when already populated to prevent file locks)."""
    target = Path(db_path_str)
    if target.exists():
        try:
            ro_conn = connect_db(target, read_only=True)
            if is_db_populated(ro_conn):
                return ro_conn
            ro_conn.close()
        except Exception:
            pass
    conn = connect_db(target)
    if not is_db_populated(conn):
        seed_demo_toronto(conn, replace=True)
    return conn


def _kpi_card(label: str, value: str, sub: str = "") -> str:
    return (
        f'<div class="kpi-card">'
        f'<div class="kpi-label">{label}</div>'
        f'<div class="kpi-value">{value}</div>'
        f'<div class="kpi-sub">{sub}</div>'
        f'</div>'
    )


def _discover_db_options() -> dict[str, str]:
    options: dict[str, str] = {}
    live_path = Path("data/processed/live_test.duckdb")
    default_path = Path(DEFAULT_DB_PATH)
    if live_path.exists():
        options["Live Toronto Open Data (live_test.duckdb)"] = str(live_path)
    options["Default Local Store (gridscout.duckdb / DEMO)"] = str(default_path)
    return options


# --- Header ---
st.markdown('<div class="hero-title">⚡ GridScout MCP — 3D EV Siting Studio</div>', unsafe_allow_html=True)
st.markdown(
    '<div class="hero-sub">Auditable spatial-energy planning powered by DuckDB, SciPy MILP optimization, '
    'FastMCP typed tools, and independent DuckDB verification guardrails.</div>',
    unsafe_allow_html=True,
)

# --- Sidebar Controls ---
with st.sidebar:
    st.markdown("### 🗄️ Data & Model")
    db_options = _discover_db_options()
    selected_db_label = st.selectbox("Active DuckDB Store", list(db_options.keys()))
    active_db_path = db_options[selected_db_label]
    conn = _get_connection(active_db_path)
    ds_summary = get_dataset_summary(conn)

    st.markdown("### 🎛️ Siting Constraints")
    budget_cad = st.slider("Budget Cap (CAD)", 20_000, 500_000, 150_000, step=10_000)
    max_sites = st.slider("Max Sites", 1, 15, 5)
    max_transit_m = st.slider("Max Distance to Transit (m)", 150, 2500, 500, step=50)
    min_units = st.slider("Min Building Units", 10, 400, 10, step=10)
    tariff_plan = st.selectbox(
        "OEB Tariff Plan",
        ["ulo", "tou_winter", "tiered_winter"],
        format_func=lambda p: {
            "ulo": "Ultra-Low Overnight (ULO)",
            "tou_winter": "Time-of-Use (Winter)",
            "tiered_winter": "Tiered (Winter)",
        }[p],
    )
    use_roi_floor = st.checkbox("Enforce Minimum 5-yr ROI Floor", value=False)
    min_roi_pct = st.slider("Min 5-yr ROI (%)", 0, 150, 10, step=5) if use_roi_floor else None

    with st.expander("⚙️ Economic Assumptions", expanded=False):
        capex_per_port = st.number_input("CapEx / L2 Port (CAD)", 2000.0, 15000.0, 5800.0, step=200.0)
        user_price = st.number_input("Charging Price (CAD/kWh)", 0.15, 0.90, 0.40, step=0.02)
        horizon_years = st.slider("Evaluation Horizon (yrs)", 3, 15, 5)
        include_delivery = st.checkbox("Include Delivery Adder ($0.045/kWh)", value=True)
        apply_oer = st.checkbox("Apply OER Rebate (15.7%)", value=False)

    with st.expander("🤖 Optional Open / Hosted LLM", expanded=False):
        st.caption(
            "Works with **zero keys** via deterministic parser. Add an API key or local Ollama URL "
            "to parse free-form questions with Llama 3.3, Qwen 2.5, DeepSeek-R1, or GPT-4o-mini."
        )
        llm_base_url = st.text_input("Base URL", value=os.getenv("LLM_BASE_URL", "https://openrouter.ai/api/v1"))
        llm_model = st.text_input("Model", value=os.getenv("LLM_MODEL", "meta-llama/llama-3.3-70b-instruct:free"))
        llm_api_key = st.text_input("API Key (optional)", type="password", value=os.getenv("LLM_API_KEY", ""))

    st.markdown("### 🎥 3D Camera")
    cam_preset = st.radio("View Mode", ["3D City (52°)", "High Angle (35°)", "Top-Down (0°)"], horizontal=False)
    pitch_val = {"3D City (52°)": 52, "High Angle (35°)": 35, "Top-Down (0°)": 0}[cam_preset]
    show_buffers = st.checkbox("Show Transit Walk-Shed Rings", value=True)
    show_chargers = st.checkbox("Show Existing EV Chargers", value=True)

# --- Agentic Query Bar ---
st.markdown("##### Ask a plain-English siting question")
chip_cols = st.columns(len(EXAMPLE_QUERIES))
for i, example in enumerate(EXAMPLE_QUERIES):
    short = f"Preset {i + 1}"
    if chip_cols[i].button(short, help=example, width="stretch"):
        st.session_state["nl_query"] = example

nl_col, btn_col = st.columns([5, 1])
query_text = nl_col.text_input(
    "Query",
    value=st.session_state.get("nl_query", EXAMPLE_QUERIES[0]),
    label_visibility="collapsed",
    placeholder="e.g. Rank the top 5 apartment blocks within 500m of transit under $150k budget...",
)
run_nl = btn_col.button("Run Agent", type="primary", width="stretch")

active_fsas: list[str] | None = None
active_ward: str | None = None
parser_badge = "Sidebar controls"

if run_nl and query_text.strip():
    parsed = parse_siting_query(
        query_text,
        api_key=llm_api_key or None,
        base_url=llm_base_url or None,
        model=llm_model or None,
    )
    budget_cad = parsed.budget_cad
    max_sites = parsed.max_sites
    max_transit_m = parsed.max_transit_distance_m
    min_units = parsed.min_units
    tariff_plan = parsed.tariff_plan
    min_roi_pct = parsed.min_roi_pct
    active_fsas = parsed.fsas or None
    active_ward = parsed.ward
    parser_badge = (
        f"LLM ({parsed.model_used})" if parsed.parser_mode == "llm_structured" else "Deterministic NL Parser"
    )
    st.info(
        f"**Parsed query** via `{parser_badge}` → Budget **${budget_cad:,.0f}**, "
        f"Top **{max_sites}** sites, Transit ≤ **{max_transit_m:.0f}m**, "
        f"Min **{min_units}** units, Tariff **`{tariff_plan}`**"
        + (f", FSAs **{active_fsas}**" if active_fsas else "")
        + (f", Ward **{active_ward}**" if active_ward else "")
    )

# --- Execute Deterministic Plan -> Verify Pipeline ---
assumptions = CostAndLoadAssumptions(
    capex_per_port_cad=capex_per_port,
    user_price_cad_per_kwh=user_price,
    analysis_horizon_years=horizon_years,
    include_delivery_adder=include_delivery,
    apply_oer_rebate=apply_oer,
)
response = run_planning_workflow(
    conn,
    query=query_text,
    budget_cad=budget_cad,
    max_sites=max_sites,
    max_transit_distance_m=max_transit_m,
    min_units=min_units,
    tariff_plan=tariff_plan,
    min_roi_pct=min_roi_pct,
    fsas=active_fsas,
    ward=active_ward,
    assumptions=assumptions,
)
plan = response.plan
verification = response.verification

# Status badges
mode_cls = "badge-live" if plan.provenance.data_mode == "LIVE_OPEN_DATA" else "badge-demo"
ver_cls = "badge-pass" if verification.overall_passed else "badge-fail"
ver_label = "VERIFIED · 0 ERRORS" if verification.overall_passed else f"FAILED · {verification.error_count} ERRORS"
st.markdown(
    f'<span class="badge {mode_cls}">{plan.provenance.data_mode}</span>'
    f'<span class="badge {ver_cls}">{ver_label}</span>'
    f'<span class="badge" style="color:#cbd5e1;">SOLVER: {plan.solver_method.upper()}</span>'
    f'<span class="badge" style="color:#93c5fd;">TARIFF: {plan.tariff_plan.upper()}</span>',
    unsafe_allow_html=True,
)
st.write("")

# --- KPI Ribbon ---
k1, k2, k3, k4, k5 = st.columns(5)
k1.markdown(
    _kpi_card(
        "CapEx Allocated",
        f"${plan.total_capex_cad:,.0f}",
        f"of ${plan.budget_cad:,.0f} cap (${plan.budget_remaining_cad:,.0f} left)",
    ),
    unsafe_allow_html=True,
)
k2.markdown(
    _kpi_card(
        "Sites & L2 Ports",
        f"{len(plan.sites)} sites · {plan.total_ports_allocated} ports",
        f"{plan.total_ports_allocated * 7.2 * 0.65:.1f} kW peak coincident",
    ),
    unsafe_allow_html=True,
)
k3.markdown(
    _kpi_card(
        f"{plan.horizon_years}-Yr Portfolio NPV",
        f"${plan.portfolio_horizon_npv_cad:,.0f}",
        f"Annual net CF: ${plan.total_annual_net_cashflow_cad:,.0f}/yr",
    ),
    unsafe_allow_html=True,
)
k4.markdown(
    _kpi_card(
        f"{plan.horizon_years}-Yr Portfolio ROI",
        f"{plan.portfolio_horizon_roi_pct:.1f}%",
        f"Payback: {plan.portfolio_simple_payback_years:.2f} yrs" if plan.portfolio_simple_payback_years else "Payback: n/a",
    ),
    unsafe_allow_html=True,
)
k5.markdown(
    _kpi_card(
        "Grounding Audit",
        f"{sum(1 for c in verification.checks if c.passed)}/{len(verification.checks)} Checks",
        "Zero hallucinated coords",
    ),
    unsafe_allow_html=True,
)

# --- Main Tabs ---
tab_map, tab_charts, tab_audit, tab_eval = st.tabs(
    ["🗺️ 3D Siting Map", "📊 Economics & Tariffs", "🔍 Audit Trail & Provenance", "🧪 Live Benchmark"]
)

with tab_map:
    # Load all buildings, transit stops, and EV stations for rich 3D context
    bld_df = conn.execute(
        "SELECT building_id, name, address, fsa, latitude, longitude, units, storeys FROM buildings"
    ).df()
    stop_df = conn.execute(
        "SELECT stop_id, stop_name, mode, latitude, longitude FROM transit_stops LIMIT 600"
    ).df()
    ev_df = conn.execute(
        "SELECT station_id, name, latitude, longitude, level2_ports, dcfc_ports FROM ev_stations"
    ).df()

    selected_lookup = {s.building_id: s for s in plan.sites}
    eligible_ids = {
        c.building_id
        for c in find_candidates(
            conn,
            max_transit_distance_m=max_transit_m,
            min_units=min_units,
            fsas=active_fsas,
            ward=active_ward,
            limit=500,
        )
    }

    def _row_color(bid: str) -> list[int]:
        if bid in selected_lookup:
            return [16, 185, 129, 235]  # Emerald glow for MILP-selected sites
        if bid in eligible_ids:
            return [56, 189, 248, 175]  # Sky blue for eligible candidates
        return [71, 85, 105, 110]  # Muted slate for excluded buildings

    def _row_status(bid: str) -> str:
        if bid in selected_lookup:
            s = selected_lookup[bid]
            return f"SELECTED (#{s.rank}) · {s.allocated_ports} ports · ROI {s.horizon_roi_pct:.1f}% · CapEx ${s.capex_cad:,.0f}"
        if bid in eligible_ids:
            return "ELIGIBLE CANDIDATE"
        return "Outside current constraints"

    bld_df["color"] = bld_df["building_id"].apply(_row_color)
    bld_df["elevation"] = bld_df.apply(
        lambda r: float(max(r["storeys"] * 22, 120) * (1.8 if r["building_id"] in selected_lookup else 1.0)),
        axis=1,
    )
    bld_df["status"] = bld_df["building_id"].apply(_row_status)
    bld_df["tooltip_title"] = bld_df["name"]

    # Center camera on selected sites (or all buildings)
    focus_df = bld_df[bld_df["building_id"].isin(selected_lookup.keys())] if selected_lookup else bld_df
    center_lat = float(focus_df["latitude"].mean()) if not focus_df.empty else 43.68
    center_lon = float(focus_df["longitude"].mean()) if not focus_df.empty else -79.40

    layers: list[pdk.Layer] = []
    if show_buffers and not stop_df.empty:
        layers.append(
            pdk.Layer(
                "ScatterplotLayer",
                data=stop_df,
                get_position="[longitude, latitude]",
                get_radius=max_transit_m,
                get_fill_color=[245, 158, 11, 22],
                get_line_color=[245, 158, 11, 95],
                stroked=True,
                line_width_min_pixels=1,
                pickable=False,
            )
        )
        layers.append(
            pdk.Layer(
                "ScatterplotLayer",
                data=stop_df,
                get_position="[longitude, latitude]",
                get_radius=35,
                get_fill_color=[251, 191, 36, 220],
                pickable=True,
            )
        )

    if show_chargers and not ev_df.empty:
        ev_df["total_ports"] = ev_df["level2_ports"] + ev_df["dcfc_ports"]
        layers.append(
            pdk.Layer(
                "ScatterplotLayer",
                data=ev_df,
                get_position="[longitude, latitude]",
                get_radius="total_ports * 12 + 45",
                get_fill_color=[217, 70, 239, 195],
                get_line_color=[245, 208, 254, 220],
                stroked=True,
                line_width_min_pixels=1,
                pickable=True,
            )
        )

    # 3D Extruded Apartment Columns
    layers.append(
        pdk.Layer(
            "ColumnLayer",
            data=bld_df,
            get_position="[longitude, latitude]",
            get_elevation="elevation",
            elevation_scale=1,
            radius=58,
            disk_resolution=12,
            extruded=True,
            get_fill_color="color",
            pickable=True,
            auto_highlight=True,
        )
    )

    view_state = pdk.ViewState(
        latitude=center_lat,
        longitude=center_lon,
        zoom=12.1 if selected_lookup else 11.2,
        pitch=pitch_val,
        bearing=-18 if pitch_val > 0 else 0,
    )
    deck = pdk.Deck(
        layers=layers,
        initial_view_state=view_state,
        map_style="https://basemaps.cartocdn.com/gl/dark-matter-gl-style/style.json",
        tooltip={
            "html": (
                "<b>{name}</b><br/>"
                "{address} ({fsa})<br/>"
                "Units: {units} · Storeys: {storeys}<br/>"
                "<span style='color:#6ee7b7;'>{status}</span>"
            ),
            "style": {
                "backgroundColor": "#0f172a",
                "color": "#f8fafc",
                "border": "1px solid #334155",
                "borderRadius": "8px",
                "fontSize": "12px",
            },
        },
    )
    st.pydeck_chart(deck, width="stretch", height=560)
    st.caption(
        "Legend: 🟢 **Selected MILP EV Sites** (3D emerald towers) · 🔵 **Eligible Candidates** (sky blue) · "
        "⚫ **Excluded Buildings** · 🟣 **Existing Public Chargers** · 🟡 **Transit Stops & Walk-Shed Rings**  "
        "|  Drag to orbit, right-drag/Ctrl+drag to tilt & rotate 3D camera."
    )

    if plan.sites:
        st.markdown("#### Ranked Allocation Table")
        site_df = pd.DataFrame([s.model_dump() for s in plan.sites])[
            [
                "rank",
                "building_id",
                "name",
                "fsa",
                "distance_to_transit_m",
                "allocated_ports",
                "capex_cad",
                "annual_net_cashflow_cad",
                "horizon_npv_cad",
                "horizon_roi_pct",
                "simple_payback_years",
                "nearby_l2_ports",
            ]
        ]
        st.dataframe(site_df, width="stretch", hide_index=True)

with tab_charts:
    if plan.sites:
        c_left, c_right = st.columns(2)
        chart_df = pd.DataFrame(
            [
                {
                    "Site": f"#{s.rank} {s.name[:22]}",
                    "CapEx (CAD)": s.capex_cad,
                    f"{plan.horizon_years}-Yr NPV (CAD)": s.horizon_npv_cad,
                    "ROI (%)": s.horizon_roi_pct,
                    "Peak kW": s.peak_coincident_kw,
                }
                for s in plan.sites
            ]
        ).set_index("Site")
        with c_left:
            st.markdown("##### CapEx vs. Horizon NPV (CAD)")
            st.bar_chart(chart_df[["CapEx (CAD)", f"{plan.horizon_years}-Yr NPV (CAD)"]])
        with c_right:
            st.markdown("##### Site ROI (%)")
            st.bar_chart(chart_df[["ROI (%)"]], color="#10b981")

    st.markdown("##### OEB Public Tariff Comparison (Nov 2026 Benchmark)")
    tariff_rows = []
    for pid in ("ulo", "tou_winter", "tiered_winter"):
        t = get_tariff_profile(pid, include_delivery_adder=include_delivery, apply_oer_rebate=apply_oer)
        tariff_rows.append(
            {
                "Plan": t.plan_label,
                "Commodity (CAD/kWh)": t.commodity_blended_cad_per_kwh,
                "Delivery Adder": t.delivery_adder_cad_per_kwh,
                "All-In Rate (CAD/kWh)": t.all_in_electricity_cad_per_kwh,
                "Effective Date": t.effective_date,
            }
        )
    st.dataframe(pd.DataFrame(tariff_rows), width="stretch", hide_index=True)

with tab_audit:
    col_a, col_b = st.columns(2)
    with col_a:
        st.markdown("##### Exact Tool Execution Trace")
        for step in response.tool_trace:
            st.code(step, language="text")
        st.markdown("##### Active Assumptions")
        st.json(assumptions.model_dump())
    with col_b:
        st.markdown("##### Independent `verify_plan` Guardrails")
        chk_df = pd.DataFrame([c.model_dump() for c in verification.checks])
        st.dataframe(chk_df, width="stretch", hide_index=True)

    st.markdown("##### Dataset Provenance")
    st.dataframe(pd.DataFrame(ds_summary["datasets"]), width="stretch", hide_index=True)

    dl1, dl2 = st.columns(2)
    dl1.download_button(
        "⬇️ Download Full Plan JSON",
        data=json.dumps(response.model_dump(), indent=2),
        file_name="gridscout_plan.json",
        mime="application/json",
        width="stretch",
    )
    if plan.sites:
        dl2.download_button(
            "⬇️ Download Sites CSV",
            data=pd.DataFrame([s.model_dump() for s in plan.sites]).to_csv(index=False),
            file_name="gridscout_sites.csv",
            mime="text/csv",
            width="stretch",
        )

with tab_eval:
    st.markdown("##### Run Live 20-Case Benchmark + Adversarial Verifier Stress Test")
    st.caption(
        "Re-runs all 20 siting cases against the active DuckDB database plus injects 5 synthetic LLM hallucinations "
        "(fake building ID, 890m coordinate drift, budget overrun, arithmetic mismatch, duplicate site)."
    )
    if st.button("▶️ Run Benchmark Now", type="primary"):
        with st.spinner("Running 20 deterministic siting cases + adversarial stress test..."):
            bench = run_benchmark(conn, cases=DEFAULT_EVAL_CASES)
            stress = run_adversarial_verifier_stress_test(conn)
        m1, m2, m3, m4 = st.columns(4)
        m1.metric("Overall Pass Rate", f"{bench['overall_pass_rate_pct']:.1f}%")
        m2.metric("Coordinate Grounding", f"{bench['coordinate_grounding_rate_pct']:.1f}%")
        m3.metric("Adversarial Catch Rate", f"{stress['catch_rate_pct']:.1f}%")
        m4.metric("Mean Latency", f"{bench['mean_latency_ms']:.1f} ms")
        st.dataframe(pd.DataFrame(bench["cases"]), width="stretch", hide_index=True)
        st.markdown("###### Adversarial Guardrail Attacks")
        st.dataframe(pd.DataFrame(stress["details"]), width="stretch", hide_index=True)
