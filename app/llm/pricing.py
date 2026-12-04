"""Estimated money cost of a prompt, from the per-call token counts the usage report already holds."""
from __future__ import annotations

import json
import logging
import os
from typing import Any

logger = logging.getLogger("research_agent.pricing")

# USD per 1M tokens. Verified against the providers' published list prices in Nov 2026.
DEFAULT_PRICES: dict[str, dict[str, float]] = {
    "gemini-3.5-flash-lite": {"input": 0.30, "output": 2.50},
    "groq/openai/gpt-oss-120b": {"input": 0.15, "output": 0.60},
}


def _normalize(model: str | None) -> str:
    name = str(model or "").strip().lower()
    return name.removeprefix("models/")


def price_table() -> dict[str, dict[str, float]]:
    """Built-in prices, overridden/extended by MODEL_PRICING_JSON (read on every call: no restart needed)."""
    table = {name: dict(price) for name, price in DEFAULT_PRICES.items()}
    raw = os.getenv("MODEL_PRICING_JSON", "").strip()
    if not raw:
        return table
    try:
        extra = json.loads(raw)
        for name, price in (extra or {}).items():
            inp, out = float(price["input"]), float(price["output"])
            if inp < 0 or out < 0:
                raise ValueError("negative price")
            table[_normalize(name)] = {"input": inp, "output": out}
    except Exception:  # noqa: BLE001 - a bad override must never break a request
        logger.warning("MODEL_PRICING_JSON is invalid; using the built-in prices only")
    return table


def call_cost(call: dict[str, Any], table: dict[str, dict[str, float]] | None = None) -> float | None:
    """USD for one call, or None when the model is unpriced or the provider gave no token counts."""
    prices = (table if table is not None else price_table()).get(_normalize(call.get("model")))
    if prices is None:
        return None
    if call.get("input_tokens") is None or call.get("output_tokens") is None:
        return None
    cost = (max(0, int(call["input_tokens"])) * prices["input"] + max(0, int(call["output_tokens"])) * prices["output"]) / 1_000_000
    return round(cost, 8)


def annotate_cost(report: dict[str, Any], *, force: bool = False) -> dict[str, Any]:
    """Add cost_usd to every call and cost_usd / cost_complete / cost_unpriced_models to the report (in place)."""
    if not isinstance(report, dict):
        return report
    if not force and "cost_usd" in report and "cost_complete" in report:
        return report
    table = price_table()
    total = 0.0
    complete = True
    unpriced: list[str] = []
    for call in report.get("calls") or []:
        if not isinstance(call, dict):
            continue
        cost = call_cost(call, table)
        call["cost_usd"] = cost
        if cost is not None:
            total += cost
        elif call.get("status", "success") == "success":
            # A failed attempt returns no usage and is not guessed; a successful one we cannot price is a gap.
            complete = False
            model = str(call.get("model") or "unknown")
            if _normalize(model) not in table and model not in unpriced:
                unpriced.append(model)
    report["cost_usd"] = round(total, 8)
    report["cost_complete"] = complete
    report["cost_unpriced_models"] = unpriced
    return report
