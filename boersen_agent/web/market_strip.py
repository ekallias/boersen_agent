"""The market strip on the Overview page (#146, reuse #190).

On an Overview load the web view fetches the daily closes of every row of [[brief.market_items]] from the
market-data provider, then shows the value (last close) and the change (last close against the close before) the
way the daily brief does (brief.market_quotes). Nothing is written to agent.db or to disk: the provider's history()
is an HTTP call only, and the web view opens the database read-only.

Reuse (#190): the closes of one configured row (symbol, label and kind) are kept in this web process for REUSE_S
seconds, so loads close together share them. A row whose fetch failed, came back empty or malformed, or timed out is
not asked again for RETRY_S seconds counted from its first failure. A row that is changed or removed in Settings is
dropped from the cache, so a new or changed row is fetched on the next load. A restart empties the cache. Only
finished days count: a close dated today (Berlin date) or later is dropped when it is fetched.

Every fetch is bounded: one call per row, each cut at CALL_TIMEOUT_S from its own start, and the whole strip at most
TOTAL_TIMEOUT_S. A call still running after its limit is not waited for, and no second call for that row is started
while it runs, even if the row was removed or changed meanwhile. A call that finishes within its own limit is kept for
reuse unless its row was removed or changed while it ran; a later one is dropped.
"""
from __future__ import annotations

import math
import threading
import time
from datetime import date, datetime, timedelta
from typing import Callable

from .. import marketdata

CALL_TIMEOUT_S = 5.0    # one row's fetch
TOTAL_TIMEOUT_S = 10.0  # the whole strip
LOOKBACK_DAYS = 14      # calendar days back; enough to hold the last two closes over weekends and holidays
REUSE_S = 15 * 60       # how long fetched closes are reused in this process
RETRY_S = 60            # how long a failed, empty, malformed or timed-out row waits before it is asked again

TITLE = {"en": "Markets", "de": "Märkte"}
NOTE = {"en": "Closes of {closes} · fetched {fetched}", "de": "Schlusskurse vom {closes} · abgerufen {fetched}"}
DASH = "–"

Fetch = Callable[[str], list[tuple[str, float]]]
Closes = list[tuple[str, float]]
RowKey = tuple[str, str, str]  # symbol, label, kind: a change to any of them is a changed row


def row_key(row: dict) -> RowKey:
    return (row["symbol"], row["label"], row["kind"])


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


def _checked(series, day: str) -> Closes:
    """The finished days of one fetch, oldest first. Raises ValueError for malformed data, for no finished day, or
    when the newest close is zero: the row then counts as failed and shows a dash (#190)."""
    rows: Closes = []
    for d, c in series:
        if not isinstance(d, str) or isinstance(c, bool) or not isinstance(c, (int, float)) or not math.isfinite(c):
            raise ValueError("malformed close row")
        date.fromisoformat(d)  # raises ValueError for a malformed date
        if d < day:  # only finished days (#190)
            rows.append((d, float(c)))
    rows.sort()
    if not rows or not rows[-1][1]:
        raise ValueError("no usable close")
    return rows


class _Job:
    """One row's fetch in flight. Its time limit starts when the job starts; `finished` is set under the cache lock
    together with its result, so a waiter that gives up can never miss a result that was already published."""

    def __init__(self, gen: int):
        self.t0 = time.monotonic()
        self.gen = gen  # the row's generation when the call started; a removal or change bumps it (#190 round 2)
        self.finished = False
        self.result: tuple[Closes, datetime] | None = None  # closes, and the load time they were fetched at


class Cache:
    """Per web process: the closes fetched for each configured row, reused for REUSE_S; a failure waits RETRY_S from
    its first failure; a call still running is shared by every load that needs it and never repeated. Nothing here
    is saved (#190)."""

    def __init__(self):
        self._cond = threading.Condition(threading.Lock())
        self._values: dict[RowKey, tuple[Closes, datetime, float]] = {}  # row -> closes, fetched at, reuse until
        self._failed: dict[RowKey, float] = {}  # row -> clock time of its first failure in the current attempt
        self._jobs: dict[RowKey, _Job] = {}     # row -> call still running; never dropped by eviction
        self._gen: dict[RowKey, int] = {}       # row -> generation, bumped each time the row is removed or changed

    def retain(self, rows: list[dict]) -> None:
        """Drop everything kept for rows that are not in `rows` any more: a removed or changed row is fetched again
        when it is next shown. Called by Settings when it saves, and by each Overview load."""
        with self._cond:
            self._retain_locked({row_key(row) for row in rows})

    def _retain_locked(self, keys: set[RowKey]) -> None:
        # A call still running stays registered (_jobs), so no second call starts for the row while it runs. Its
        # generation is bumped, so its result is not kept when it finishes.
        for key in {k for k in (*self._values, *self._failed, *self._jobs) if k not in keys}:
            self._values.pop(key, None)
            self._failed.pop(key, None)
            self._gen[key] = self._gen.get(key, 0) + 1

    def collect(self, rows: list[dict], fetch: Fetch, now: datetime) -> dict[RowKey, tuple[Closes, datetime] | None]:
        """For each row: its reused or newly fetched closes with the load time they were fetched at, or None.
        Every needed row is started at once; each waits only up to its own limit and the strip's total limit."""
        deadline = time.monotonic() + TOTAL_TIMEOUT_S
        out: dict[RowKey, tuple[Closes, datetime] | None] = {}
        waiting: dict[RowKey, _Job] = {}
        with self._cond:
            self._retain_locked({row_key(row) for row in rows})
            for row in rows:
                key = row_key(row)
                if key in out or key in waiting:
                    continue
                value = self._values.get(key)
                if value is not None and _clock() < value[2]:
                    out[key] = (value[0], value[1])
                    continue
                job = self._jobs.get(key)
                if job is None:
                    failed = self._failed.get(key)
                    if failed is not None and _clock() - failed < RETRY_S:
                        out[key] = None
                        continue
                    job = self._start_locked(key, row["symbol"], fetch, now)
                waiting[key] = job
        for key, job in waiting.items():
            out[key] = self._await(key, job, deadline)
        return out

    def _await(self, key: RowKey, job: _Job, deadline: float):
        limit = min(job.t0 + CALL_TIMEOUT_S, deadline)
        with self._cond:
            self._cond.wait_for(lambda: job.finished, timeout=max(0.0, limit - time.monotonic()))
            if job.finished:  # decided under the lock: a result published in time is kept, never erased
                return job.result
            # Still running: a dash now, and not waited for. The first failure time stays; no call is repeated.
            if self._gen.get(key, 0) == job.gen:  # a row removed meanwhile has no failure to keep
                self._failed.setdefault(key, _clock())
                self._values.pop(key, None)
            return None

    def _start_locked(self, key: RowKey, symbol: str, fetch: Fetch, now: datetime) -> _Job:
        job = _Job(self._gen.get(key, 0))
        self._jobs[key] = job
        self._failed.pop(key, None)  # a new attempt: its failure time is its own
        threading.Thread(target=self._run, args=(key, job, symbol, fetch, now), daemon=True).start()
        return job

    def _run(self, key: RowKey, job: _Job, symbol: str, fetch: Fetch, now: datetime) -> None:
        closes = None
        try:
            closes = _checked(fetch(symbol), now.date().isoformat())
        except Exception:  # noqa: BLE001 - a failed, empty or malformed row shows a dash; the page must still load
            closes = None
        finally:
            with self._cond:
                in_time = bool(closes) and time.monotonic() <= job.t0 + CALL_TIMEOUT_S
                if self._jobs.get(key) is job:
                    del self._jobs[key]
                # False when the row was removed or changed while the call ran: its result is then not reused (#190 round 2)
                current = self._gen.get(key, 0) == job.gen
                if in_time and current:
                    job.result = (closes, now)
                    self._values[key] = (closes, now, _clock() + REUSE_S)
                    self._failed.pop(key, None)
                elif not in_time and current:  # failed or too late: dropped, and the first failure time is kept
                    self._values.pop(key, None)
                    self._failed.setdefault(key, _clock())
                # in time but stale: nothing is kept and its waiters show a dash; the next load fetches again
                job.finished = True
                self._cond.notify_all()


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
    closing day carries its own date (DD.MM.); the others carry none. Closes here are always checked (see _checked),
    so the last close is never zero; a row without closes shows a dash."""
    if not closes:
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
    the web view passes its process cache. The heading and the unavailable state come only from the rows whose
    values are actually shown: `unavailable` is True when none is, and the page then shows the heading and one
    line in place of the cells."""
    de = lang == "de"
    lang_key = "de" if de else "en"
    now = now or datetime.now()
    cache = cache if cache is not None else Cache()
    got = cache.collect(items, fetch, now)
    shown = {key: value for key, value in got.items() if value}
    if not shown:
        return {"title": TITLE[lang_key], "note": "", "unavailable": True, "items": []}
    closes_day = max(date.fromisoformat(closes[-1][0]) for closes, _ in shown.values())
    fetched = min(at for _, at in shown.values())
    note = NOTE[lang_key].format(closes=f"{closes_day:%d.%m.%Y}", fetched=f"{fetched:%d.%m.%Y %H:%M}")
    cells = []
    for row in items:
        value = got.get(row_key(row))
        cells.append(_cell(row, value[0] if value else [], de, closes_day))
    return {"title": TITLE[lang_key], "note": note, "unavailable": False, "items": cells}
