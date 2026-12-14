"""The market strip on the Overview page (#146, reuse #190).

On an Overview load the web view fetches the daily closes of every row of [[brief.market_items]] from the
market-data provider, then shows the value (last close) and the change (last close against the close before) the
way the daily brief does (brief.market_quotes). Nothing is written to agent.db or to disk: the provider's history()
is an HTTP call only, and the web view opens the database read-only.

Reuse (#190): the closes of one symbol are kept in this web process for REUSE_S seconds, so loads close together
share them. A failed, empty or timed-out symbol is not asked again for RETRY_S seconds. A restart empties the cache.
Only finished days count: a close dated today (Berlin date) or later is dropped when it is fetched.

Every fetch is bounded: one call per symbol, each cut at CALL_TIMEOUT_S from its own start, and the whole strip at
most TOTAL_TIMEOUT_S. A call still running after its limit is not waited for, its result is dropped, and no second
call for that symbol is started while it runs.
"""
from __future__ import annotations

import threading
import time
from datetime import date, datetime, timedelta
from typing import Callable

from .. import marketdata

CALL_TIMEOUT_S = 5.0    # one symbol's fetch
TOTAL_TIMEOUT_S = 10.0  # the whole strip
LOOKBACK_DAYS = 14      # calendar days back; enough to hold the last two closes over weekends and holidays
REUSE_S = 15 * 60       # how long fetched closes are reused in this process
RETRY_S = 60            # how long a failed, empty or timed-out symbol waits before it is asked again

TITLE = {"en": "Markets", "de": "Märkte"}
NOTE = {"en": "Closes of {closes} · fetched {fetched}", "de": "Schlusskurse vom {closes} · abgerufen {fetched}"}
DASH = "–"

Fetch = Callable[[str], list[tuple[str, float]]]
Closes = list[tuple[str, float]]


def provider_closes(cfg) -> Fetch:
    """Fetch function for the configured provider: the daily closes since LOOKBACK_DAYS ago, oldest first.
    The provider is built on each call, so a missing EODHD token shows as a failed row, not an error page."""
    start = date.today() - timedelta(days=LOOKBACK_DAYS)

    def fetch(symbol: str) -> Closes:
        return marketdata.make_provider(cfg).history(symbol, start)
    return fetch


def _clock() -> float:
    """Seconds for the reuse and retry windows. A function, so a test can move it forward."""
    return time.monotonic()


class _Job:
    """One symbol's fetch in flight. Its time limit starts when the job starts."""

    def __init__(self):
        self.t0 = time.monotonic()
        self.done = threading.Event()
        self.result: tuple[Closes, datetime] | None = None  # closes, and the load time they were fetched at


class Cache:
    """Per web process: the closes fetched for each symbol, reused for REUSE_S; a failure waits RETRY_S; a call
    still running is shared by every load that needs it and never repeated. Nothing here is saved (#190)."""

    def __init__(self):
        self._lock = threading.Lock()
        self._values: dict[str, tuple[Closes, datetime, float]] = {}  # symbol -> closes, fetched at, reuse until
        self._failed: dict[str, float] = {}  # symbol -> clock time of its last failure
        self._jobs: dict[str, _Job] = {}     # symbol -> call still running

    def collect(self, symbols: list[str], fetch: Fetch, now: datetime) -> dict[str, tuple[Closes, datetime] | None]:
        """For each symbol: its reused or newly fetched closes with the load time they were fetched at, or None.
        Every symbol is started at once; each waits only up to its own limit and the strip's total limit."""
        deadline = time.monotonic() + TOTAL_TIMEOUT_S
        out: dict[str, tuple[Closes, datetime] | None] = {}
        waiting: dict[str, _Job] = {}
        with self._lock:
            for symbol in dict.fromkeys(symbols):
                value = self._values.get(symbol)
                if value is not None and _clock() < value[2]:
                    out[symbol] = (value[0], value[1])
                    continue
                job = self._jobs.get(symbol)
                if job is None:
                    failed = self._failed.get(symbol)
                    if failed is not None and _clock() - failed < RETRY_S:
                        out[symbol] = None
                        continue
                    job = self._start(symbol, fetch, now)
                waiting[symbol] = job
        for symbol, job in waiting.items():
            job.done.wait(max(0.0, min(job.t0 + CALL_TIMEOUT_S, deadline) - time.monotonic()))
            if job.done.is_set():
                out[symbol] = job.result
            else:  # still running: shown as a dash, not waited for; the running call is not repeated
                with self._lock:
                    self._failed[symbol] = _clock()
                    self._values.pop(symbol, None)
                out[symbol] = None
        return out

    def _start(self, symbol: str, fetch: Fetch, now: datetime) -> _Job:
        job = _Job()
        self._jobs[symbol] = job
        threading.Thread(target=self._run, args=(job, symbol, fetch, now), daemon=True).start()
        return job

    def _run(self, job: _Job, symbol: str, fetch: Fetch, now: datetime) -> None:
        try:
            series = sorted(fetch(symbol))
        except Exception:  # noqa: BLE001 - a failed row shows a dash; the page must still load
            series = []
        day = now.date().isoformat()
        closes = [(d, c) for d, c in series if d < day]  # only finished days (#190)
        with self._lock:
            if self._jobs.get(symbol) is job:
                del self._jobs[symbol]
            if closes and time.monotonic() <= job.t0 + CALL_TIMEOUT_S:
                job.result = (closes, now)
                self._values[symbol] = (closes, now, _clock() + REUSE_S)
                self._failed.pop(symbol, None)
            else:  # empty, failed, or too late: dropped, and not asked again for RETRY_S
                self._values.pop(symbol, None)
                self._failed[symbol] = _clock()
        job.done.set()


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
        return _num(price, 2, "%", de)
    return _num(price, 2, "", de) + " $"


def _cell(row: dict, closes: Closes, de: bool, closes_day: date) -> dict:
    """One cell, with the arithmetic and formats of brief.market_quotes. A last close older than the strip's
    closing day carries its own date (DD.MM.); the others carry none."""
    if not closes or not closes[-1][1]:
        return {"label": row["label"], "value": DASH, "chg": DASH, "dir": None}
    last_day, price = closes[-1]
    previous = closes[-2][1] if len(closes) > 1 else None
    cell = {"label": row["label"], "value": _value(price, row["kind"], de), "chg": DASH, "dir": None}
    if previous:
        change = (price / previous - 1) * 100
        sign = "+" if change >= 0 else "−"
        cell["chg"] = sign + _num(abs(change), 2, "%", de)
        cell["dir"] = "up" if change >= 0 else "down"
    day = date.fromisoformat(last_day)
    if day < closes_day:
        cell["date"] = f"{day:%d.%m.}"
    return cell


def overview_strip(items: list[dict], fetch: Fetch, lang: str = "en", now: datetime | None = None,
                   cache: Cache | None = None) -> dict:
    """The strip for one Overview load. Without a cache every load fetches afresh (for tests and one-off calls);
    the web view passes its process cache. `unavailable` is True when no row came back with closes; the page then
    shows the heading and one line in place of the cells."""
    de = lang == "de"
    lang_key = "de" if de else "en"
    now = now or datetime.now()
    cache = cache if cache is not None else Cache()
    got = cache.collect([row["symbol"] for row in items], fetch, now)
    shown = [value for value in got.values() if value]
    if not shown:
        return {"title": TITLE[lang_key], "note": "", "unavailable": True, "items": []}
    closes_day = max(date.fromisoformat(closes[-1][0]) for closes, _ in shown)
    fetched = min(at for _, at in shown)
    note = NOTE[lang_key].format(closes=f"{closes_day:%d.%m.%Y}", fetched=f"{fetched:%d.%m.%Y %H:%M}")
    cells = []
    for row in items:
        value = got.get(row["symbol"])
        cells.append(_cell(row, value[0] if value else [], de, closes_day))
    return {"title": TITLE[lang_key], "note": note, "unavailable": False, "items": cells}
