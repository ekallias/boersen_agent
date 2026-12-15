"""Concentration warning (#209): the holdings whose weight is above a set share of the portfolio.

Pure: it takes plain rows and numbers. It opens no database and reads no config. The Positions page
(web/api.py positions_payload) and the daily brief (brief.daily_data) both call holdings_above with the same
rows, so they name the same holdings.

A row is a dict with key, name, asset ("stock", "bond", "fund", "cash", ...), value_eur, exposure_eur (the
valuation buckets high_risk, stocks, diversified, safe, unclassified) and split (True when a fund has a split
in [fund_allocations]). Cash rows are never returned.
"""
from __future__ import annotations

from typing import Any, Iterable

LIMIT_KEY = "max_position_weight_pct"


def known_total(rows: Iterable[dict], stored_total: float | None) -> float | None:
    """The total that weights use. The stored total when every row has a value; otherwise (a holding or cash
    without a value) the sum of the priced rows, as the report computes it. None when nothing is priced."""
    rows = list(rows)
    if stored_total is not None and not any(r.get("value_eur") is None for r in rows):
        return stored_total
    priced = [r["value_eur"] for r in rows if r.get("value_eur") is not None]
    return sum(priced) if priced else None


def _is_cash(row: dict) -> bool:
    return row.get("asset") == "cash" or bool(row.get("cash"))


def _lookthrough(row: dict, value: float) -> dict | None:
    """What is inside a fund: stocks, bonds and cash, other (EUR and percent of the holding). A fund without a
    split says so; other assets have no look-through."""
    if row.get("asset") != "fund":
        return None
    if not row.get("split"):
        return {"unknown": True}
    exposure = row.get("exposure_eur") or {}
    stocks = float(exposure.get("diversified") or 0.0)
    safe = float(exposure.get("safe") or 0.0)
    other = float(exposure.get("unclassified") or 0.0)
    return {
        "stocks_eur": stocks, "stocks_pct": stocks / value * 100,
        "safe_eur": safe, "safe_pct": safe / value * 100,
        "other_eur": other, "other_pct": other / value * 100,
    }


def holdings_above(rows: Iterable[dict], total: float | None, limit: float) -> list[dict]:
    """Non-cash holdings with weight_pct strictly above limit, largest first. Empty when there is no total,
    the total is 0, or the limit is 0 (the check is off)."""
    if not total or not limit:
        return []
    found = []
    for row in rows:
        if _is_cash(row):
            continue
        value = row.get("value_eur")
        if value is None:
            continue
        weight = value / total * 100
        if weight <= limit:
            continue
        found.append({
            "key": row["key"], "name": row.get("name"), "value_eur": value,
            "weight_pct": weight, "limit_pct": limit,
            "lookthrough": _lookthrough(row, value),
        })
    found.sort(key=lambda item: item["value_eur"], reverse=True)
    return found


def limit_from(rules: dict[str, Any]) -> float:
    """The configured limit (0 = off). A missing key counts as off."""
    return float(rules.get(LIMIT_KEY, 0.0) or 0.0)
