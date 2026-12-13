"""Suspected unrecorded stock splits (#168). Findings are stored by the daily run (and by a re-fetch that changed the
stored closes); the web view only reads them. A finding changes no holding: it is a warning, shown on the price-data
flag, until the split is recorded with `portfolio split` or dismissed with `portfolio split --dismiss`.

Two signals:
  jump:    two stored closes at most MAX_GAP_DAYS apart, and their ratio is within JUMP_TOLERANCE of a common split
           factor (2, 3, 4, 5, 6, 7, 8, 10, 15, 20, 25, 50), in either direction (1:10 reverse splits too).
  refetch: a successful re-fetch changed at least two stored closes, all by the same factor within REFETCH_TOLERANCE,
           and the factor is at least REFETCH_MIN_FACTOR up or down.
"""
from __future__ import annotations

from datetime import date, timedelta
from statistics import median

from . import i18n
from .portfolio import ratio_text

FACTORS = (2, 3, 4, 5, 6, 7, 8, 10, 15, 20, 25, 50)
JUMP_TOLERANCE = 0.05
MAX_GAP_DAYS = 10
CHANGE_TOLERANCE = 0.01   # a close that moved by more than this is changed (same value as marketdata.SPLIT_TOLERANCE)
REFETCH_TOLERANCE = 0.01
REFETCH_MIN_FACTOR = 1.2


def near_split_factor(ratio: float) -> bool:
    """True when the price ratio (bigger over smaller) is within JUMP_TOLERANCE of a common split factor."""
    big = ratio if ratio >= 1 else 1 / ratio
    return any(abs(big - f) / f <= JUMP_TOLERANCE for f in FACTORS)


def jump_findings(series: list[tuple[str, float]]) -> list[tuple[str, float]]:
    """(date, old/new ratio) for each close that jumps like a split. `series` is (date, close), in date order."""
    out = []
    for (d0, c0), (d1, c1) in zip(series, series[1:]):
        if not c0 or not c1:
            continue
        if (date.fromisoformat(d1) - date.fromisoformat(d0)).days > MAX_GAP_DAYS:
            continue
        ratio = c0 / c1
        if near_split_factor(ratio):
            out.append((d1, ratio))
    return out


def refetch_finding(stored: list[tuple[str, float]], fetched: list[tuple[str, float]]) -> tuple[str, float] | None:
    """(first date on the new share count, old/new ratio) when a re-fetch changed the stored closes like a split, else
    None. The newest stored date is left out (it may be intraday), as in marketdata.closes_changed."""
    if not stored:
        return None
    old, newest = dict(stored), stored[-1][0]
    pairs = [(day, old[day] / close) for day, close in fetched
             if day != newest and day in old and old[day] and close]
    changed = [(day, r) for day, r in pairs if abs(r - 1) > CHANGE_TOLERANCE]
    if len(changed) < 2:
        return None
    factor = median(r for _, r in changed)
    if any(abs(r - factor) / factor > REFETCH_TOLERANCE for _, r in changed):
        return None
    if REFETCH_MIN_FACTOR > factor > 1 / REFETCH_MIN_FACTOR:
        return None
    last_changed = max(day for day, _ in changed)
    after = [day for day, r in pairs if day > last_changed and abs(r - 1) <= CHANGE_TOLERANCE]
    if not after:
        return None
    return min(after), factor


def _identity(store, symbol: str) -> dict:
    """ISIN and name of a market symbol, from the symbol map (name only when only the name map knows it)."""
    r = store.db.execute("SELECT isin, name FROM symbols WHERE symbol=? ORDER BY verified DESC LIMIT 1",
                         (symbol,)).fetchone()
    if r:
        return {"isin": r[0], "symbol": symbol, "name": r[1] or symbol}
    r = store.db.execute("SELECT name FROM name_symbols WHERE symbol=? ORDER BY verified DESC LIMIT 1",
                         (symbol,)).fetchone()
    return {"isin": None, "symbol": symbol, "name": (r[0] if r else None) or symbol}


def record_refetch(store, series: str, day: str, ratio: float, today: date) -> bool:
    symbol = series.split(":", 1)[1] if ":" in series else series
    ident = _identity(store, symbol)
    return store.add_split_finding(series=series, isin=ident["isin"], symbol=symbol, name=ident["name"], date=day,
                                   ratio=ratio, source="refetch", found=today.isoformat())


def scan(store, provider: str, today: date) -> int:
    """Store jump findings for every stock and fund series with a symbol. Returns the number of new findings."""
    symbols = {r[0] for r in store.db.execute("SELECT symbol FROM symbols UNION SELECT symbol FROM name_symbols")}
    new = 0
    for symbol in sorted(symbols):
        series = f"{provider}:{symbol}"
        for day, ratio in jump_findings(store.prices(series)):
            ident = _identity(store, symbol)
            if store.add_split_finding(series=series, isin=ident["isin"], symbol=symbol, name=ident["name"],
                                       date=day, ratio=ratio, source="jump", found=today.isoformat()):
                new += 1
    return new


def warning_text(finding: dict) -> str:
    """The price-data flag text for an open suspected split (English, or German when the report language is German)."""
    ratio = ratio_text(finding["ratio"])  # old/new price = new shares per old share
    return i18n._("Suspected unrecorded split: about {ratio} on {date} ({symbol}). Prices before that date are on "
                  "the old share count.").format(ratio=ratio, date=finding["date"],
                                                 symbol=finding.get("symbol") or finding.get("name") or "")
