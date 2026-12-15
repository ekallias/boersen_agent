"""Time-weighted performance of the portfolio against a benchmark, both lines indexed to 100 (#206).

A pure module: plain data in, series and summary out. It opens no database and fetches nothing.

Inputs
  snapshots     [(date, total_eur or None)], any order. A snapshot with an unknown total gives no point.
  transactions  dicts as stored: date, kind (initial | buy | sell | cash), quantity, price, currency, fee, isin,
                symbol, name, asset. Only buy, sell and cash can be an outside flow.
  benchmark     [(date, close)] stored closes of the benchmark, any order.
  rate          units of a currency per 1 EUR (the stored EUR{cur}=X close): a function (currency, date) -> float or
                None, or a dict {currency: [(date, close)]}. The latest close on or before the date is used.

Method
  The first snapshot with a known total is the start (index 100); the benchmark is 100 on the same date. For two
  neighbouring known snapshots V0 and V1 and the net outside flow F (in EUR) dated after V0's date up to and
  including V1's date, the interval return is r = (V1 - F) / V0 - 1; the index is the running product of (1 + r).
"""
from __future__ import annotations

from datetime import date as _date

BENCHMARK_MAX_AGE_DAYS = 4   # a benchmark close older than this is no value for the date


def _day(value: str) -> int:
    return _date.fromisoformat(str(value)[:10]).toordinal()


def _latest_on_or_before(closes: list[tuple[str, float]], day: str):
    """(date, close) of the latest close dated on or before `day`; None when there is none. `closes` is sorted."""
    found = None
    for d, c in closes:
        if d > day:
            break
        found = (d, c)
    return found


def benchmark_value(closes: list[tuple[str, float]], day: str, max_age: int = BENCHMARK_MAX_AGE_DAYS):
    """The benchmark's value on `day`: the latest close on or before it, at most `max_age` calendar days old."""
    hit = _latest_on_or_before(closes, day)
    if hit is None or hit[1] is None or _day(day) - _day(hit[0]) > max_age:
        return None
    return hit[1]


def _rate_function(rate):
    if callable(rate):
        return rate
    table = {str(k).upper(): sorted((d, c) for d, c in v if c is not None) for k, v in (rate or {}).items()}

    def lookup(currency: str, day: str):
        hit = _latest_on_or_before(table.get(currency.upper(), []), day)
        return hit[1] if hit else None
    return lookup


def _security_key(t: dict) -> str:
    return str(t.get("isin") or t.get("symbol") or t.get("name") or "")


def _flows(transactions: list[dict], rate) -> list[tuple[str, float | None, str | None]]:
    """Every outside flow as (date, amount in EUR or None, currency of a missing rate). Walked in ledger order so a
    buy or sell knows whether a cash row in its currency came before it."""
    lookup = _rate_function(rate)
    ordered = sorted(enumerate(transactions), key=lambda p: (p[1].get("date") or "", p[0]))
    asset_of: dict[str, str | None] = {}
    for _, t in ordered:
        asset_of.setdefault(_security_key(t), t.get("asset"))
    has_cash: set[str] = set()
    out = []
    for _, t in ordered:
        kind, currency = t.get("kind"), (t.get("currency") or "EUR")
        if kind == "cash":
            has_cash.add(currency)
            amount = float(t.get("quantity") or 0.0)
        elif kind in ("buy", "sell"):
            if currency in has_cash:
                continue   # paid from or into the cash holding: no outside flow
            unit = 0.01 if asset_of.get(_security_key(t)) == "bond" else 1.0
            gross = float(t.get("quantity") or 0.0) * float(t.get("price") or 0.0) * unit
            fee = float(t.get("fee") or 0.0)
            amount = gross + fee if kind == "buy" else -(gross - fee)
        else:
            continue
        if amount == 0:
            continue
        if currency.upper() == "EUR":
            out.append((t["date"], amount, None))
            continue
        cur, scale = (("GBP", 100.0) if currency in ("GBp", "GBX") else (currency.upper(), 1.0))
        r = lookup(cur, t["date"])
        out.append((t["date"], amount / (r * scale) if r else None, None if r else cur))
    return out


def _round(value, nd: int):
    return None if value is None else round(value, nd) + 0.0


def compute(snapshots, transactions, benchmark, rate) -> dict | None:
    """The result, or None with fewer than two snapshots of a known total.

    {start_date, points: [{date, portfolio, benchmark}], portfolio_return_pct, benchmark_return_pct, difference_pp,
     note}. `note` is None, or {"kind": "missing_rate", "currency", "date"} / {"kind": "no_base", "date"} when the
     line ends before an interval whose return is unknown. Numbers are rounded as the page shows them: index values
     to 2 places, the returns and their difference to 1 place (the difference of the rounded returns).
    """
    known = sorted((str(d)[:10], float(v)) for d, v in snapshots if v is not None)
    if len(known) < 2:
        return None
    closes = sorted((str(d)[:10], float(c)) for d, c in benchmark if c is not None)
    flows = _flows(list(transactions), rate)
    start = known[0][0]
    base = benchmark_value(closes, start)

    def bench(day: str):
        v = benchmark_value(closes, day)
        return None if base is None or v is None else v / base * 100.0

    index, note = 100.0, None
    points = [{"date": start, "portfolio": 100.0, "benchmark": bench(start)}]
    for (d0, v0), (d1, v1) in zip(known, known[1:]):
        inside = [f for f in flows if d0 < f[0] <= d1]
        missing = next((f for f in inside if f[1] is None), None)
        if missing is not None:
            note = {"kind": "missing_rate", "currency": missing[2], "date": missing[0]}
            break
        if v0 <= 0:
            note = {"kind": "no_base", "date": d0}
            break
        index *= 1.0 + ((v1 - sum(f[1] for f in inside)) / v0 - 1.0)
        points.append({"date": d1, "portfolio": index, "benchmark": bench(d1)})

    last_p = points[-1]["portfolio"]
    last_b = next((p["benchmark"] for p in reversed(points) if p["benchmark"] is not None), None)
    p_ret = _round(last_p - 100.0, 1)
    b_ret = _round(last_b - 100.0, 1) if last_b is not None else None
    diff = _round(p_ret - b_ret, 1) if b_ret is not None else None
    for p in points:
        p["portfolio"], p["benchmark"] = _round(p["portfolio"], 2), _round(p["benchmark"], 2)
    return {"start_date": start, "points": points, "portfolio_return_pct": p_ret,
            "benchmark_return_pct": b_ret, "difference_pp": diff, "note": note}
