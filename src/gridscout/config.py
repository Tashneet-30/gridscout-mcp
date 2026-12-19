"""Configuration and transparent public engineering assumptions for GridScout MCP."""

from __future__ import annotations

import os
from pathlib import Path

from pydantic import BaseModel, Field

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DB_PATH = Path(
    os.getenv("GRIDSCOUT_DB_PATH", str(REPO_ROOT / "data" / "processed" / "gridscout.duckdb"))
)
DEFAULT_TARIFF_FILE = Path(
    os.getenv(
        "GRIDSCOUT_TARIFF_FILE",
        str(REPO_ROOT / "config" / "tariffs" / "oeb_toronto_2026.json"),
    )
)


class CostAndLoadAssumptions(BaseModel):
    """Configurable, cited public assumptions for Level 2 MURB charging economics.

    Default ranges reflect public multi-unit residential Level 2 deployment guides
    (e.g., U.S. DOE/NREL workplace & MUD charging cost benchmarks) expressed in CAD
    and are intentionally exposed in every tool output for auditability.
    """

    charger_power_kw: float = Field(default=7.2, gt=0, description="Nameplate AC Level 2 port power (kW).")
    capex_per_port_cad: float = Field(
        default=5800.0,
        gt=0,
        description="Public benchmark installed CapEx per shared L2 port (hardware + make-ready + permitting, CAD).",
    )
    annual_opex_per_port_cad: float = Field(
        default=300.0,
        ge=0,
        description="Annual networking, maintenance, and warranty reserve per port (CAD/yr).",
    )
    user_price_cad_per_kwh: float = Field(
        default=0.40,
        gt=0,
        description="Retail charging tariff billed to drivers/residents (CAD/kWh).",
    )
    avg_kwh_per_session: float = Field(
        default=24.0,
        gt=0,
        description="Average energy delivered per overnight residential session (kWh).",
    )
    base_sessions_per_port_per_day: float = Field(
        default=0.90,
        gt=0,
        description="Baseline daily sessions per port at reference FSA EV adoption density.",
    )
    reference_ev_per_1000_residents: float = Field(
        default=25.0,
        gt=0,
        description="Reference BEV+PHEV adoption density used to scale utilization.",
    )
    discount_rate: float = Field(
        default=0.06,
        ge=0,
        lt=0.5,
        description="Annual discount rate used for NPV calculation.",
    )
    analysis_horizon_years: int = Field(
        default=5,
        ge=1,
        le=20,
        description="Financial evaluation window in years.",
    )
    include_delivery_adder: bool = Field(
        default=True,
        description="Include benchmark local delivery & regulatory adder on top of commodity rate.",
    )
    apply_oer_rebate: bool = Field(
        default=False,
        description="Apply Ontario Electricity Rebate (OER) when eligible (off by default for conservative commercial budgeting).",
    )
    source_note: str = Field(
        default=(
            "Public benchmark defaults inspired by DOE/NREL L2 MUD cost literature "
            "and OEB RPP commodity schedules (effective Nov 1, 2026); override via tool args for site quotes."
        )
    )
