"""Hybrid natural-language siting query parser (OpenAI-compatible LLM + deterministic fallback)."""

from __future__ import annotations

import json
import os
import re
from typing import Literal

import httpx
from pydantic import BaseModel, Field


class SitingQueryParams(BaseModel):
    """Structured parameters extracted from a plain-English EV siting query."""

    budget_cad: float = Field(default=150_000.0, gt=0)
    max_sites: int = Field(default=5, ge=1, le=25)
    max_transit_distance_m: float = Field(default=500.0, gt=0)
    min_units: int = Field(default=10, ge=0)
    tariff_plan: Literal["ulo", "tou_winter", "tiered_winter"] = "ulo"
    min_roi_pct: float | None = None
    fsas: list[str] = Field(default_factory=list)
    ward: str | None = None
    parser_mode: str = "deterministic_fallback"
    model_used: str | None = None


_KNOWN_WARDS = [
    ("spadina", "Spadina"),
    ("willowdale", "Willowdale"),
    ("rosedale", "University-Rosedale"),
    ("eglinton", "Eglinton"),
    ("high park", "Parkdale-High Park"),
    ("danforth", "Toronto-Danforth"),
    ("scarborough", "Scarborough"),
    ("etobicoke", "Etobicoke"),
    ("st. paul", "St. Paul"),
]


def parse_query_deterministic(query: str) -> SitingQueryParams:
    """Extract structured siting constraints from plain English without any LLM API key."""
    text = query.lower()

    budget = 150_000.0
    m_budget = re.search(r"\$\s*([\d,]+(?:\.\d+)?)\s*([km])?", text)
    if m_budget:
        raw = float(m_budget.group(1).replace(",", ""))
        suffix = m_budget.group(2)
        if suffix == "k":
            raw *= 1_000.0
        elif suffix == "m":
            raw *= 1_000_000.0
        if raw > 0:
            budget = raw

    max_sites = 5
    m_sites = re.search(r"(?:top|best|max(?:imum)?|up to)\s+(\d{1,2})\b", text)
    if m_sites:
        max_sites = max(1, min(25, int(m_sites.group(1))))
    else:
        m_sites2 = re.search(r"\b(\d{1,2})\s+(?:apartment|building|site|block)", text)
        if m_sites2:
            max_sites = max(1, min(25, int(m_sites2.group(1))))

    transit_m = 500.0
    m_km = re.search(r"(?:within|under|<|<=)\s*(\d+(?:\.\d+)?)\s*km\b", text)
    m_m = re.search(r"(?:within|under|<|<=)\s*(\d{2,4})\s*m(?:eters?|etres?)?\b", text)
    if m_km:
        transit_m = float(m_km.group(1)) * 1000.0
    elif m_m:
        transit_m = float(m_m.group(1))

    min_units = 10
    m_units = re.search(r"(?:>=|at least|over|min(?:imum)?)\s*(\d{2,4})\s*units?\b", text)
    if m_units:
        min_units = int(m_units.group(1))

    tariff_plan: Literal["ulo", "tou_winter", "tiered_winter"] = "ulo"
    if "tou" in text or "time-of-use" in text or "time of use" in text:
        tariff_plan = "tou_winter"
    elif "tier" in text:
        tariff_plan = "tiered_winter"
    elif "ulo" in text or "overnight" in text:
        tariff_plan = "ulo"

    min_roi_pct: float | None = None
    m_roi_after = re.search(r"(?:roi|return)[^\d%]{0,20}(\d{1,3}(?:\.\d+)?)\s*%", text)
    m_roi_before = re.search(r"(?:min(?:imum)?|at least|>=|>)?\s*(\d{1,3}(?:\.\d+)?)\s*%\s*(?:\d+[-\s]*yr\s*)?(?:roi|return)", text)
    if m_roi_after:
        min_roi_pct = float(m_roi_after.group(1))
    elif m_roi_before:
        min_roi_pct = float(m_roi_before.group(1))
    elif "positive roi" in text or "profitable" in text:
        min_roi_pct = 0.0

    # Match Canadian 3-char FSAs (e.g., M2N, M4W, M5S)
    fsas = sorted(
        {tok.upper() for tok in re.findall(r"\b[mM]\d[a-zA-Z]\b", query)}
    )

    ward: str | None = None
    for needle, label in _KNOWN_WARDS:
        if needle in text:
            ward = label
            break

    return SitingQueryParams(
        budget_cad=budget,
        max_sites=max_sites,
        max_transit_distance_m=transit_m,
        min_units=min_units,
        tariff_plan=tariff_plan,
        min_roi_pct=min_roi_pct,
        fsas=fsas,
        ward=ward,
        parser_mode="deterministic_fallback",
    )


def parse_siting_query(
    query: str,
    api_key: str | None = None,
    base_url: str | None = None,
    model: str | None = None,
) -> SitingQueryParams:
    """Parse a plain-English siting query via any OpenAI-compatible LLM or fallback regex.

    Supports OpenRouter, Ollama (`http://localhost:11434/v1`), Groq, OpenAI, and vLLM.
    Falls back safely to `parse_query_deterministic` if no key is configured or parsing fails.
    """
    key = api_key or os.getenv("LLM_API_KEY") or os.getenv("OPENAI_API_KEY")
    url_base = (base_url or os.getenv("LLM_BASE_URL") or "https://api.openai.com/v1").rstrip("/")
    chosen_model = model or os.getenv("LLM_MODEL") or "gpt-4o-mini"

    if not key and "localhost" not in url_base and "127.0.0.1" not in url_base:
        return parse_query_deterministic(query)

    system_prompt = (
        "Extract EV charging siting constraints as STRICT JSON with keys: "
        "budget_cad (number), max_sites (int 1-25), max_transit_distance_m (number), "
        "min_units (int), tariff_plan ('ulo'|'tou_winter'|'tiered_winter'), "
        "min_roi_pct (number|null), fsas (list of 3-char strings like 'M2N'), ward (string|null). "
        "Output ONLY valid JSON."
    )
    headers = {"Content-Type": "application/json"}
    if key:
        headers["Authorization"] = f"Bearer {key}"

    payload = {
        "model": chosen_model,
        "temperature": 0.0,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": query},
        ],
    }

    try:
        with httpx.Client(timeout=20.0) as client:
            resp = client.post(f"{url_base}/chat/completions", headers=headers, json=payload)
            resp.raise_for_status()
            content = resp.json()["choices"][0]["message"]["content"].strip()
        # Strip optional markdown code fences returned by open models.
        content = re.sub(r"^```(?:json)?\s*|\s*```$", "", content, flags=re.IGNORECASE).strip()
        data = json.loads(content)
        data["parser_mode"] = "llm_structured"
        data["model_used"] = chosen_model
        return SitingQueryParams.model_validate(data)
    except Exception:
        return parse_query_deterministic(query)
