"""Versioned public utility tariff loader and blended rate calculator."""

from __future__ import annotations

import json
from pathlib import Path

from gridscout.config import DEFAULT_TARIFF_FILE
from gridscout.models import TariffSummary


def load_tariff_document(tariff_file: Path | str | None = None) -> dict:
    """Read a versioned tariff schedule JSON file."""
    path = Path(tariff_file) if tariff_file is not None else DEFAULT_TARIFF_FILE
    with path.open("r", encoding="utf-8") as fp:
        return json.load(fp)


def get_tariff_profile(
    plan_id: str = "ulo",
    tariff_file: Path | str | None = None,
    include_delivery_adder: bool = True,
    apply_oer_rebate: bool = False,
    custom_mix: dict[str, float] | None = None,
) -> TariffSummary:
    """Compute a transparent blended electricity rate (CAD/kWh) for EV charging."""
    doc = load_tariff_document(tariff_file)
    plans = doc["plans"]
    if plan_id not in plans:
        valid = ", ".join(sorted(plans.keys()))
        raise ValueError(f"Unknown tariff plan '{plan_id}'. Valid options: {valid}")

    plan = plans[plan_id]
    period_rates: dict[str, float] = {k: float(v) for k, v in plan["periods_cad_per_kwh"].items()}
    mix = custom_mix if custom_mix is not None else doc["default_charging_mix"][plan_id]

    weight_sum = sum(mix.values())
    if abs(weight_sum - 1.0) > 1e-3:
        raise ValueError(f"Charging mix weights must sum to 1.0 (got {weight_sum:.4f}).")
    missing = set(mix.keys()) - set(period_rates.keys())
    if missing:
        raise ValueError(f"Charging mix contains unknown period(s): {sorted(missing)}")

    commodity = sum(float(mix[k]) * period_rates[k] for k in mix)
    delivery = float(doc.get("delivery_adder_cad_per_kwh", 0.0)) if include_delivery_adder else 0.0
    rebate_pct = float(doc.get("ontario_electricity_rebate_pct", 0.0)) if apply_oer_rebate else 0.0
    all_in = (commodity + delivery) * (1.0 - rebate_pct / 100.0)

    return TariffSummary(
        profile_id=doc["profile_id"],
        plan_id=plan_id,
        plan_label=plan["label"],
        utility=doc["utility"],
        currency=doc["currency"],
        effective_date=doc["effective_date"],
        source_url=doc["source_url"],
        commodity_blended_cad_per_kwh=round(commodity, 4),
        delivery_adder_cad_per_kwh=round(delivery, 4),
        all_in_electricity_cad_per_kwh=round(all_in, 4),
        rebate_applied_pct=rebate_pct,
        period_rates_cad_per_kwh=period_rates,
        assumed_charging_mix={k: round(float(v), 4) for k, v in mix.items()},
        notes=f"{plan['schedule_notes']} {doc['notes']}".strip(),
    )
