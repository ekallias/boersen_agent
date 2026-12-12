"""The market strip on the Overview page (#146).

On each Overview load the web view fetches the last daily closes of every row of [[brief.market_items]] from the
market-data provider, then shows the value (last close) and the change (last close against the close before) the
way the daily brief does (brief.market_quotes). Nothing is written to agent.db: the provider's history() is an HTTP
call only, and the web view opens the database read-only.

Every fetch is bounded: one call per row, each cut at CALL_TIMEOUT_S from the start of its own call, and the whole
strip at most TOTAL_TIMEOUT_S. A call still running after that is abandoned; its result is dropped.
"""
from __future__ import annotations

import concurrent.futures as futures
import threading
import time
from datetime import date, datetime, timedelta
from typing import Callable

from .. import marketdata

CALL_TIMEOUT_S = 5.0    # one symbol's fetch
TOTAL_TIMEOUT_S = 10.0  # the whole strip
LOOKBACK_DAYS = 14      # calendar days back; enough to hold the last two closes over weekends and holidays

TITLE = {"en": "Markets today", "de": "Märkte heute"}  # the brief's title (brief.market_quotes)
DASH = "–"

Fetch = Callable[[str], list[tuple[str, float]]]


def provider_closes(cfg) -> Fetch:
    """Fetch function for the configured provider: the daily closes since LOOKBACK_DAYS ago, oldest first.
    The provider is built on each call, so a missing EODHD token shows as a failed row, not an error page."""
    start = date.today() - timedelta(days=LOOKBACK_DAYS)

    def fetch(symbol: str) -> list[tuple[str, float]]:
        return marketdata.make_provider(cfg).history(symbol, start)
    return fetch


class _Call:
    """One symbol's fetch. Its time limit starts when its own call starts, not when the collecting loop reaches it."""

    def __init__(self, pool: futures.ThreadPoolExecutor, fetch: Fetch, symbol: str):
        self._started = threading.Event()
        self._t0 = 0.0
        self._job = pool.submit(self._run, fetch, symbol)

    def _run(self, fetch: Fetch, symbol: str):
        self._t0 = time.monotonic()
        self._started.set()
        return fetch(symbol)

    def result(self, total_deadline: float):
        if not self._started.wait(max(0.0, total_deadline - time.monotonic())):
            raise TimeoutError("the call did not start in time")
        limit = min(self._t0 + CALL_TIMEOUT_S, total_deadline)
        return self._job.result(timeout=max(0.0, limit - time.monotonic()))


def _fetch_rows(items: list[dict], fetch: Fetch) -> list[list[tuple[str, float]]]:
    """One fetch per row, in parallel, within the time limits. A row that fails or times out gets []."""
    results: list[list[tuple[str, float]]] = [[] for _ in items]
    if not items:
        return results
    deadline = time.monotonic() + TOTAL_TIMEOUT_S
    # One worker per row, so every call starts at once and none waits behind another.
    pool = futures.ThreadPoolExecutor(max_workers=len(items))
    try:
        calls = [_Call(pool, fetch, row["symbol"]) for row in items]
        for i, call in enumerate(calls):
            try:
                results[i] = sorted(call.result(deadline))
            except Exception:  # noqa: BLE001 - a failed or late row shows a dash; the page must still load
                results[i] = []
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
    return results


def _num(v: float, nd: int, suffix: str, de: bool) -> str:
    """The same text as i18n.num for the given language (no global language is changed here)."""
    s = f"{v:,.{nd}f}"
    if de:
        s = s.replace(",", "X").replace(".", ",").replace("X", ".")
        if suffix == "%":
            suffix = " %"
    else:
        s = s.replace(",", " ")
    return s + suffix


def _value(price: float, kind: str, de: bool) -> str:
    # The suffix is added outside _num, as brief.market_quotes does: no space before "%" in the value.
    if kind == "index":
        return _num(price, 0, "", de)
    if kind == "fx":
        return _num(price, 4, "", de)
    if kind == "yield":
        return _num(price, 2, "", de) + "%"
    return _num(price, 2, "", de) + " $"


def _cell(row: dict, closes: list[tuple[str, float]], de: bool) -> dict:
    """One cell, with the arithmetic and formats of brief.market_quotes."""
    if not closes or not closes[-1][1]:
        return {"label": row["label"], "value": DASH, "chg": DASH, "dir": None}
    price = closes[-1][1]
    previous = closes[-2][1] if len(closes) > 1 else None
    value = _value(price, row["kind"], de)
    change = (price / previous - 1) * 100 if previous else None
    if change is None:
        return {"label": row["label"], "value": value, "chg": DASH, "dir": None}
    sign = "+" if change >= 0 else "−"
    return {"label": row["label"], "value": value, "chg": sign + _num(abs(change), 2, "%", de),
            "dir": "up" if change >= 0 else "down"}


def overview_strip(items: list[dict], fetch: Fetch, lang: str = "en", now: datetime | None = None) -> dict:
    """The strip for one Overview load. `unavailable` is True when no row came back with closes; the page then
    shows one line in place of the cells."""
    de = lang == "de"
    closes = _fetch_rows(items, fetch)
    unavailable = not any(closes)
    cells = [] if unavailable else [_cell(row, series, de) for row, series in zip(items, closes)]
    now = now or datetime.now()
    return {"title": TITLE["de" if de else "en"], "note": f"{now:%d.%m.%Y %H:%M}",
            "unavailable": unavailable, "items": cells}
