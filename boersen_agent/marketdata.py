"""Market data providers and interest-rate sources, with a SQLite cache.

Providers implement history(), quote() and search(). Pick one in config.toml:
  yahoo  free, unofficial endpoint; can rate-limit or change without notice
  eodhd  paid (EODHD), API token in $EODHD_API_TOKEN; symbols like SAP.XETRA, GDAXI.INDX
  csv    offline: one CSV per symbol (date,close) in a folder; used by the tests
Quotes from both online providers are typically delayed (about 15 minutes, exchange-dependent).
"""
from __future__ import annotations

import csv
import io
import json
import time
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib import error, parse, request

from . import splits
from .rules import Series

USER_AGENT = "boersen-agent/0.1"  # FRED stalls on longer UA strings with parentheses
NO_DATA = "provider returned no data"  # the reason the no-data list shows (#154)
SPLIT_TOLERANCE = 0.01  # a stored close that moves by more than 1% on the same date means a split or similar (#162)
FULL_REFETCH_SLACK = timedelta(days=10)  # a full re-fetch may start this much later than the first stored date (#162)


def closes_changed(stored: Series, fetched: Series) -> bool:
    """True when a freshly fetched close differs by more than SPLIT_TOLERANCE from the stored close on the same date.
    The newest stored date is left out: it may be an intraday price (#162)."""
    if not stored:
        return False
    old, newest = dict(stored), stored[-1][0]
    for day, close in fetched:
        if day == newest or day not in old or not old[day]:
            continue
        if abs(close - old[day]) / abs(old[day]) > SPLIT_TOLERANCE:
            return True
    return False


class DataError(RuntimeError):
    pass


def http_get(url: str, timeout: float = 45, retries: int = 2, headers: dict | None = None) -> bytes:
    # No default Accept header: FRED stalls on this UA combined with "Accept: */*".
    hdrs = {"User-Agent": USER_AGENT, **(headers or {})}
    for attempt in range(retries + 1):
        try:
            with request.urlopen(request.Request(url, headers=hdrs), timeout=timeout) as r:
                return r.read()
        except error.HTTPError as e:
            if e.code in (429, 500, 502, 503, 504) and attempt < retries:
                time.sleep(2 ** (attempt + 1))
                continue
            raise DataError(f"HTTP {e.code} for {url.split('?')[0]}") from None
        except (error.URLError, TimeoutError, OSError) as e:
            if attempt < retries:
                time.sleep(2 ** (attempt + 1))
                continue
            raise DataError(f"{url.split('?')[0]}: {getattr(e, 'reason', e)}") from None
    raise DataError(f"giving up on {url.split('?')[0]}")


@dataclass
class Quote:
    symbol: str
    price: float
    time: str             # ISO timestamp (UTC)
    previous_close: float | None = None
    currency: str | None = None


@dataclass
class Match:
    symbol: str
    name: str
    exchange: str
    currency: str | None = None
    isin: str | None = None


class Provider:
    name = "base"

    def history(self, symbol: str, start: date) -> Series:
        raise NotImplementedError

    def quote(self, symbol: str) -> Quote:
        raise NotImplementedError

    def search(self, query: str) -> list[Match]:
        return []

    def asset_allocation(self, symbol: str) -> dict[str, float] | None:
        return None


class YahooProvider(Provider):
    name = "yahoo"
    BASE = "https://query1.finance.yahoo.com/v8/finance/chart/"

    def _chart(self, symbol: str, params: dict) -> dict:
        url = self.BASE + parse.quote(symbol, safe="") + "?" + parse.urlencode(params)
        data = json.loads(http_get(url))
        res = (data.get("chart") or {}).get("result")
        if not res:
            err = (data.get("chart") or {}).get("error") or {}
            raise DataError(f"yahoo: no data for {symbol}: {err.get('description', 'empty result')}")
        return res[0]

    def history(self, symbol: str, start: date) -> Series:
        p1 = int(datetime(start.year, start.month, start.day, tzinfo=timezone.utc).timestamp())
        r = self._chart(symbol, {"period1": p1, "period2": int(time.time()), "interval": "1d"})
        ts = r.get("timestamp") or []
        closes = ((r.get("indicators") or {}).get("quote") or [{}])[0].get("close") or []
        out = [(datetime.fromtimestamp(t, timezone.utc).date().isoformat(), c)
               for t, c in zip(ts, closes) if c is not None]
        return sorted(dict(out).items())

    def quote(self, symbol: str) -> Quote:
        m = self._chart(symbol, {"range": "1d", "interval": "5m"}).get("meta", {})
        if m.get("regularMarketPrice") is None:
            raise DataError(f"yahoo: no quote for {symbol}")
        t = m.get("regularMarketTime")
        return Quote(symbol, float(m["regularMarketPrice"]),
                     datetime.fromtimestamp(t, timezone.utc).isoformat() if t else "",
                     m.get("chartPreviousClose") or m.get("previousClose"), m.get("currency"))

    def search(self, query: str) -> list[Match]:
        url = "https://query2.finance.yahoo.com/v1/finance/search?" + parse.urlencode(
            {"q": query, "quotesCount": 6, "newsCount": 0})
        data = json.loads(http_get(url))
        return [Match(q["symbol"], q.get("shortname") or q.get("longname") or "", q.get("exchange", ""))
                for q in data.get("quotes", []) if q.get("quoteType") in ("EQUITY", "ETF", None)]


class EODHDProvider(Provider):
    """EODHD (eodhd.com). Endpoints per their public docs: /eod, /real-time, /search."""
    name = "eodhd"
    BASE = "https://eodhd.com/api"

    def __init__(self, token: str | None):
        if not token:
            raise DataError("EODHD needs an API token in $EODHD_API_TOKEN")
        self.token = token

    def _get(self, path: str, **params):
        params.update({"api_token": self.token, "fmt": "json"})
        return json.loads(http_get(f"{self.BASE}/{path}?{parse.urlencode(params)}"))

    def history(self, symbol: str, start: date) -> Series:
        rows = self._get(f"eod/{parse.quote(symbol)}", **{"from": start.isoformat(), "period": "d"})
        if not isinstance(rows, list):
            raise DataError(f"eodhd: unexpected history response for {symbol}")
        return [(r["date"], float(r["close"])) for r in rows if r.get("close") not in (None, "NA")]

    def quote(self, symbol: str) -> Quote:
        r = self._get(f"real-time/{parse.quote(symbol)}")
        if not isinstance(r, dict) or r.get("close") in (None, "NA"):
            raise DataError(f"eodhd: no quote for {symbol}")
        ts = r.get("timestamp")
        prev = r.get("previousClose")
        return Quote(symbol, float(r["close"]),
                     datetime.fromtimestamp(int(ts), timezone.utc).isoformat() if ts else "",
                     float(prev) if prev not in (None, "NA") else None)

    def search(self, query: str) -> list[Match]:
        rows = self._get(f"search/{parse.quote(query)}", limit=6)
        return [Match(f"{r['Code']}.{r['Exchange']}", r.get("Name", ""), r.get("Exchange", ""),
                      r.get("Currency"), r.get("ISIN")) for r in rows if isinstance(r, dict)]

    def asset_allocation(self, symbol: str) -> dict[str, float] | None:
        data = self._get(f"v1.1/fundamentals/{parse.quote(symbol, safe='')}",
                         filter="ETF_Data::Asset_Allocation")
        source = data.get("ETF_Data", {}).get("Asset_Allocation") if isinstance(data, dict) else None
        if not isinstance(source, dict):
            return None
        result = {"stock": 0.0, "bond": 0.0, "cash": 0.0, "other": 0.0}
        aliases = {
            "stock": "stock", "stocks": "stock", "equity": "stock", "equities": "stock",
            "stock us": "stock", "stock non-us": "stock",
            "bond": "bond", "bonds": "bond", "fixed income": "bond",
            "cash": "cash", "other": "other", "notclassified": "other",
        }
        for label, raw in source.items():
            try:
                percent = float(raw["Net_Assets_%"] if isinstance(raw, dict) else raw)
            except (TypeError, ValueError):
                return None
            if not 0 <= percent <= 100:
                return None
            bucket = aliases.get(str(label).strip().lower(), "other")
            result[bucket] += percent
        total = sum(result.values())
        if not 90 <= total <= 110:
            return None
        return {key: value / total for key, value in result.items()}


class CSVProvider(Provider):
    """Offline provider: <dir>/<symbol>.csv with 'date,close' rows; quote = last row."""
    name = "csv"

    def __init__(self, folder: Path):
        self.folder = Path(folder)

    def _file(self, symbol: str) -> Path:
        return self.folder / (symbol.replace("^", "_").replace("/", "_") + ".csv")

    def history(self, symbol: str, start: date) -> Series:
        f = self._file(symbol)
        if not f.exists():
            raise DataError(f"csv: no file for {symbol}")
        with f.open(newline="") as fh:
            return [(r["date"], float(r["close"])) for r in csv.DictReader(fh) if r["date"] >= start.isoformat()]

    def quote(self, symbol: str) -> Quote:
        h = self.history(symbol, date(1900, 1, 1))
        if not h:
            raise DataError(f"csv: empty file for {symbol}")
        prev = h[-2][1] if len(h) > 1 else None
        return Quote(symbol, h[-1][1], h[-1][0] + "T17:30:00+00:00", prev)

    def search(self, query: str) -> list[Match]:
        idx = self.folder / "_search.csv"   # optional: query,symbol,name
        if not idx.exists():
            return []
        with idx.open(newline="") as fh:
            return [Match(r["symbol"], r["name"], "csv") for r in csv.DictReader(fh) if r["query"] == query]


def make_provider(cfg) -> Provider:
    if cfg.provider == "eodhd":
        return EODHDProvider(cfg.provider_token)
    if cfg.provider == "csv":
        return CSVProvider(cfg.data_dir / "csv")
    return YahooProvider()


# ------------------------------------------------------------------ interest rates (free sources)
def fred(series_id: str, start: date) -> Series:
    url = "https://fred.stlouisfed.org/graph/fredgraph.csv?" + parse.urlencode(
        {"id": series_id, "cosd": start.isoformat()})
    # FRED stalls on the agent's own User-Agent (measured: timeout), but answers the default urllib client
    rows = csv.reader(io.StringIO(http_get(url, headers={"User-Agent": "Python-urllib"}).decode()))
    next(rows, None)
    return [(r[0], float(r[1])) for r in rows if len(r) == 2 and r[1] not in ("", ".")]


def bundesbank_umlaufrendite(start: date) -> Series:
    url = ("https://api.statistiken.bundesbank.de/rest/data/BBSIS/D.I.UMR.RD.EUR.A.B.A.A.R.A.A._Z._Z.A?"
           + parse.urlencode({"format": "csv", "startPeriod": start.isoformat()}))
    out = []
    for line in http_get(url).decode("utf-8-sig").splitlines():
        parts = line.split(";")
        if len(parts) >= 2 and len(parts[0]) == 10 and parts[0][4] == "-" and parts[1] not in ("", "."):
            out.append((parts[0], float(parts[1].replace(",", "."))))
    return out


def ecb_euribor_12m(start: date) -> Series:
    """Monthly average of Euribor 12M, dated at the first day of the month after (no look-ahead)."""
    url = ("https://data-api.ecb.europa.eu/service/data/FM/M.U2.EUR.RT.MM.EURIBOR1YD_.HSTA?"
           + parse.urlencode({"format": "csvdata", "startPeriod": f"{start.year}-{start.month:02d}"}))
    out = []
    for r in csv.DictReader(io.StringIO(http_get(url).decode())):
        y, m = map(int, r["TIME_PERIOD"].split("-"))
        nxt = date(y + (m == 12), m % 12 + 1, 1)
        out.append((nxt.isoformat(), float(r["OBS_VALUE"])))
    return out


RATE_SOURCES = {
    "FRED:DGS10": lambda s: fred("DGS10", s),
    "FRED:DGS1": lambda s: fred("DGS1", s),
    "BBK:UMLAUFRENDITE": bundesbank_umlaufrendite,
    "ECB:EURIBOR12M": ecb_euribor_12m,
}


# ------------------------------------------------------------------ cached access
class Market:
    """Cached access to price histories, quotes and rates. Errors are collected, not raised, so one
    missing symbol never stops a report."""

    def __init__(self, store, provider: Provider, history_years: int = 3, today: date | None = None,
                 live: bool = False, refresh: bool = False):
        self.store, self.provider = store, provider
        self.today = today or date.today()
        # live: use the provider's live quote (default: the last cached daily close, so the morning reports
        # match the previous close). refresh: download again even if this series was already tried today.
        self.live, self.refresh = live, refresh
        self.start = self.today - timedelta(days=365 * history_years + 30)
        self.errors: list[str] = []
        self.notes: list[str] = []  # re-fetches, named for the run notes (#162)
        self._quotes: dict[str, Quote | None] = {}
        self._allocations: dict[str, dict[str, float] | None] = {}

    def asset_allocation(self, symbol: str) -> dict[str, float] | None:
        if symbol not in self._allocations:
            try:
                self._allocations[symbol] = self.provider.asset_allocation(symbol)
            except DataError as e:
                self.errors.append(str(e))
                self._allocations[symbol] = None
        return self._allocations[symbol]

    def series_key(self, symbol: str) -> str:
        return f"{self.provider.name}:{symbol}"

    def _refresh(self, series: str, fetch, track: bool = False, split_check: bool = False) -> None:
        """Forward-only daily refresh of one series. track=True also records the outcome in price_status (#154).
        split_check=True (stock histories only, #162) compares the overlap with the stored closes; a change above
        SPLIT_TOLERANCE starts a full re-fetch instead of a plain save."""
        if self.store.price_status_accepted(series):
            return  # the owner accepted that this series has no data: never retried (#154)
        if not self.refresh and self.store.fetched_on(series) == self.today.isoformat():
            return  # already tried today (successfully or not)
        have = self.store.prices(series)
        start = self.start if not have else date.fromisoformat(have[-1][0]) - timedelta(days=10)
        try:
            pts = fetch(start)
        except DataError as e:
            self.errors.append(str(e))
            # remember the failure for today, so the next run does not wait for the same timeout again
            self.store.save_prices(series, [], self.today.isoformat())
            if track:
                self.store.price_status_set(series, f"provider error: {e}", self.today.isoformat())
            return
        if split_check and closes_changed(have, pts):
            self._full_refetch(series, fetch, have, "stored closes changed: split or similar")
            return
        self.store.save_prices(series, pts, self.today.isoformat())
        if track:
            self._record_outcome(series)

    def _full_refetch(self, series: str, fetch, have: Series, reason: str) -> bool:
        """Re-fetch the whole series and replace the stored rows (#162). Starts at the earlier of Market.start and
        the first stored date. If the result is missing, empty or starts more than 10 days after that first date,
        the stored rows stay exactly as they were and the reason is recorded in price_status."""
        today = self.today.isoformat()
        first = date.fromisoformat(have[0][0])
        self.notes.append(f"full re-fetch of {series} ({reason})")
        try:
            full = fetch(min(self.start, first))
        except DataError as e:
            return self._keep_rows(series, f"full re-fetch failed: {e}")
        except Exception as e:  # noqa: BLE001 - any other failure still leaves a reason on the series (#162)
            return self._keep_rows(series, f"full re-fetch failed: {type(e).__name__}: {e}")
        if not full:
            return self._keep_rows(series, "full re-fetch returned no data")
        if date.fromisoformat(full[0][0]) > first + FULL_REFETCH_SLACK:
            return self._keep_rows(series, f"full re-fetch starts {full[0][0]}, after the first stored date {first}")
        found = splits.refetch_finding(have, full)  # closes that moved like a split: a suspected split (#168)
        if found:
            splits.record_refetch(self.store, series, found[0], found[1], self.today)
        self.store.replace_prices(series, full, today)
        self._record_outcome(series)
        return True

    def _keep_rows(self, series: str, why: str) -> bool:
        self.errors.append(f"{series}: {why}; stored prices kept")
        self.store.save_prices(series, [], self.today.isoformat())  # remembers the attempt for today
        self.store.price_status_set(series, f"split check: {why}", self.today.isoformat())
        return False

    def refetch(self, symbol: str) -> str:
        """Owner-requested full re-fetch of one stock or fund (#162, `history refetch`). Same rules as the split check.
        Returns 'accepted' | 'no stored prices' | 'fetched' | 'kept' (the stored rows stayed as they were)."""
        series = self.series_key(symbol)
        if self.store.price_status_accepted(series):
            return "accepted"
        have = self.store.prices(series)
        if not have:
            return "no stored prices"
        ok = self._full_refetch(series, lambda s: self.provider.history(symbol, s), have, "owner requested")
        return "fetched" if ok else "kept"

    def _record_outcome(self, series: str) -> None:
        if self.store.prices(series):
            self.store.price_status_clear(series)
        else:
            self.store.price_status_set(series, NO_DATA, self.today.isoformat())

    def has_full_history(self, symbol: str) -> bool:
        """Stored prices that start near Market.start and end within 10 days of today (#154)."""
        have = self.store.prices(self.series_key(symbol))
        # A provider's first day is the first trading day on or after the start, so a 10-day window stands in for
        # "at or before the start" (the literal test refetches nearly every series on each run). (#154)
        first_ok = (self.start + timedelta(days=10)).isoformat()
        recent = (self.today - timedelta(days=10)).isoformat()
        return bool(have) and have[0][0] <= first_ok and have[-1][0] >= recent

    def backfill(self, symbol: str) -> str:
        """One-time or automatic full history (#154): fetch from self.start even when the series has stored prices.
        Returns 'accepted' | 'complete' (no call made) | 'fetched' | 'no data' | 'error'. Never raises."""
        series = self.series_key(symbol)
        if self.store.price_status_accepted(series):
            return "accepted"
        if self.has_full_history(symbol):
            return "complete"
        try:
            pts = self.provider.history(symbol, self.start)
        except Exception as e:  # noqa: BLE001 - one bad series must not stop the others (#154)
            msg = str(e) or type(e).__name__
            self.errors.append(f"backfill {symbol}: {msg}")
            self.store.save_prices(series, [], self.today.isoformat())
            self.store.price_status_set(series, f"provider error: {msg}", self.today.isoformat())
            return "error"
        self.store.save_prices(series, pts, self.today.isoformat())
        self._record_outcome(series)
        return "fetched" if pts else "no data"

    def history(self, symbol: str) -> Series:
        key = self.series_key(symbol)
        self._refresh(key, lambda s: self.provider.history(symbol, s), track=True, split_check=True)
        return self.store.prices(key, self.start.isoformat())

    def rate(self, series: str) -> Series:
        self._refresh(series, RATE_SOURCES[series])
        return self.store.prices(series, self.start.isoformat())

    def quote(self, symbol: str) -> Quote | None:
        """Live quote; if the provider fails (e.g. rate limit), the last cached daily close is used
        instead and the fallback is noted."""
        if symbol not in self._quotes and not self.live:
            h = self.history(symbol)  # fills the daily cache if needed
            if h:
                key = f"{self.provider.name}:{symbol}"
                currency = self.store.quote_currency(key)
                if currency is None:  # the currency is needed to convert the price; ask once and keep it
                    try:
                        currency = self.provider.quote(symbol).currency or ""
                    except DataError as e:
                        self.errors.append(f"currency unknown for {symbol}: {e}")  # not saved: retried next run
                        currency = None
                    else:
                        self.store.save_quote_currency(key, currency)
                prev = h[-2][1] if len(h) > 1 else None
                self._quotes[symbol] = Quote(symbol, h[-1][1], h[-1][0] + "T00:00:00+00:00", prev, currency)
            else:
                self._quotes[symbol] = None
        if symbol not in self._quotes:
            try:
                self._quotes[symbol] = self.provider.quote(symbol)
            except DataError as e:
                h = self.store.prices(f"{self.provider.name}:{symbol}")
                if h:
                    prev = h[-2][1] if len(h) > 1 else None
                    self._quotes[symbol] = Quote(symbol, h[-1][1], h[-1][0] + "T00:00:00+00:00", prev)
                    self.errors.append(f"{e}; used last close of {h[-1][0]} for {symbol}")
                else:
                    self.errors.append(str(e))
                    self._quotes[symbol] = None
        return self._quotes[symbol]

    def daily_with_quote(self, symbol: str) -> Series:
        """Daily history with today's live quote appended (or replacing today's row)."""
        h = list(self.history(symbol))
        q = self.quote(symbol)
        if q:
            day = (q.time[:10] or self.today.isoformat())
            if h and h[-1][0] == day:
                h[-1] = (day, q.price)
            elif not h or h[-1][0] < day:
                h.append((day, q.price))
        return h
