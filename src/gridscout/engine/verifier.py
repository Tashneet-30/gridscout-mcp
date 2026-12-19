"""Deterministic verification guardrails auditing coordinates, radius, budget, and math."""

from __future__ import annotations

from datetime import UTC, datetime

import duckdb

from gridscout.engine.spatial import HAVERSINE_M_SQL
from gridscout.models import AllocationPlan, Provenance, VerificationCheck, VerificationReport
from gridscout.store import get_dataset_summary


def verify_allocation_plan(
    conn: duckdb.DuckDBPyConnection,
    plan: AllocationPlan,
    max_transit_distance_m: float = 500.0,
    min_roi_pct: float | None = None,
    coord_tol_deg: float = 1e-5,
) -> VerificationReport:
    """Independently re-check an AllocationPlan directly against DuckDB ground truth."""
    checks: list[VerificationCheck] = []
    seen_ids: set[str] = set()
    dist_expr = HAVERSINE_M_SQL.format(
        lat1="$b_lat", lon1="$b_lon", lat2="t.latitude", lon2="t.longitude"
    )

    recomputed_capex = 0.0
    recomputed_ports = 0

    for site in plan.sites:
        recomputed_capex += site.capex_cad
        recomputed_ports += site.allocated_ports

        # 1. Duplicate check
        dup = site.building_id in seen_ids
        seen_ids.add(site.building_id)
        checks.append(
            VerificationCheck(
                check_name=f"unique_site:{site.building_id}",
                passed=not dup,
                detail="No duplicate building ID." if not dup else "Duplicate building ID detected.",
            )
        )

        # 2. Grounding & exact coordinate verification against DuckDB
        row = conn.execute(
            "SELECT latitude, longitude FROM buildings WHERE building_id = ?",
            [site.building_id],
        ).fetchone()
        if row is None:
            checks.append(
                VerificationCheck(
                    check_name=f"coordinate_grounding:{site.building_id}",
                    passed=False,
                    detail=f"Hallucinated or unknown building_id '{site.building_id}'.",
                )
            )
            continue

        db_lat, db_lon = float(row[0]), float(row[1])
        lat_err = abs(db_lat - site.latitude)
        lon_err = abs(db_lon - site.longitude)
        coords_ok = lat_err <= coord_tol_deg and lon_err <= coord_tol_deg
        checks.append(
            VerificationCheck(
                check_name=f"coordinate_grounding:{site.building_id}",
                passed=coords_ok,
                detail=(
                    f"Matches DuckDB ({db_lat:.6f}, {db_lon:.6f})."
                    if coords_ok
                    else f"Coordinate mismatch: delta=({lat_err:.6f}, {lon_err:.6f}) deg."
                ),
            )
        )

        # 3. Independent transit distance check
        nearest = conn.execute(
            f"SELECT min({dist_expr}) FROM transit_stops t",
            {"b_lat": db_lat, "b_lon": db_lon},
        ).fetchone()
        true_dist = float(nearest[0]) if nearest and nearest[0] is not None else float("inf")
        dist_ok = true_dist <= max_transit_distance_m + 0.5
        checks.append(
            VerificationCheck(
                check_name=f"transit_radius:{site.building_id}",
                passed=dist_ok,
                detail=(
                    f"True nearest transit stop is {true_dist:.1f}m (limit {max_transit_distance_m:.1f}m)."
                ),
            )
        )

        # 4. ROI threshold check (when specified)
        if min_roi_pct is not None:
            roi_ok = site.horizon_roi_pct >= min_roi_pct - 1e-6
            checks.append(
                VerificationCheck(
                    check_name=f"min_roi:{site.building_id}",
                    passed=roi_ok,
                    detail=f"Site ROI {site.horizon_roi_pct:.2f}% vs floor {min_roi_pct:.2f}%.",
                )
            )

    # 5. Hard budget compliance
    budget_ok = recomputed_capex <= plan.budget_cad + 0.01
    checks.append(
        VerificationCheck(
            check_name="budget_compliance",
            passed=budget_ok,
            detail=(
                f"Recomputed CapEx ${recomputed_capex:,.2f} vs budget ${plan.budget_cad:,.2f}."
            ),
        )
    )

    # 6. Arithmetic consistency check
    capex_match = abs(recomputed_capex - plan.total_capex_cad) <= 0.05
    ports_match = recomputed_ports == plan.total_ports_allocated
    checks.append(
        VerificationCheck(
            check_name="arithmetic_consistency",
            passed=capex_match and ports_match,
            detail=(
                f"CapEx delta ${abs(recomputed_capex - plan.total_capex_cad):.2f}; "
                f"ports recomputed={recomputed_ports} vs reported={plan.total_ports_allocated}."
            ),
        )
    )

    # 7. Provenance tag check
    has_provenance = bool(plan.provenance.dataset_sources)
    checks.append(
        VerificationCheck(
            check_name="provenance_present",
            passed=has_provenance,
            severity="WARNING",
            detail=(
                f"Mode={plan.provenance.data_mode}, sources={plan.provenance.dataset_sources}."
                if has_provenance
                else "Missing dataset provenance metadata."
            ),
        )
    )

    errors = sum(1 for c in checks if not c.passed and c.severity == "ERROR")
    warnings = sum(1 for c in checks if not c.passed and c.severity == "WARNING")
    ds_summary = get_dataset_summary(conn)
    provenance = Provenance(
        data_mode=ds_summary["data_mode"],
        dataset_sources=[d["dataset_name"] for d in ds_summary["datasets"]],
        tariff_profile_id=plan.provenance.tariff_profile_id,
        tariff_effective_date=plan.provenance.tariff_effective_date,
        query_timestamp_utc=datetime.now(UTC).isoformat(),
    )

    return VerificationReport(
        overall_passed=errors == 0,
        error_count=errors,
        warning_count=warnings,
        checks=checks,
        recomputed_total_capex_cad=round(recomputed_capex, 2),
        recomputed_total_ports=recomputed_ports,
        provenance=provenance,
    )
