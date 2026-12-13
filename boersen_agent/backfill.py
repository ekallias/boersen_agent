"""History backfill and the no-data list (#154).

The backfill list holds the stocks that get the full history from Market.start:
  - the universe rows of the latest newsletter issue (matched by name: the table has no ISIN),
  - current stock holdings,
  - stocks added with `watchlist add` (table watchlist),
  - [[market.stocks]] in config.toml (read only; the tool never writes config.toml).
Funds are not on the list. A run that asks for a fund still records its outcome, so a fund can show on the
no-data list. Owner actions: `symbols set`, `history drop` (off the list and off the file), `history accept`
(never retried).

Everything here is store-only unless `lookup=True`: a dry run never calls the provider.
"""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from .isin import is_valid_isin
from .marketdata import NO_DATA, RATE_SOURCES
from .newsletter import name_key
from .portfolio import holdings

ISIN_RE = re.compile(r"^[A-Z]{2}[A-Z0-9]{9}[0-9]$")
NO_SYMBOL = "no symbol set"
FILE_NAME = "no-price-data.md"


@dataclass(frozen=True)
class Item:
    name: str
    isin: str | None
    kind: str                 # stock | fund
    source: str               # config | watchlist | holding | universe | fund
    symbol: str | None = None

    @property
    def ident(self) -> str:
        """What the owner types for drop and accept: the ISIN, or 'name:<name key>' when there is none."""
        return self.isin or f"name:{name_key(self.name)}"


def is_isin(text: str) -> bool:
    return bool(ISIN_RE.match(text.strip().upper()))


def _matches(item: Item, text: str) -> bool:
    text = text.strip()
    return (item.isin is not None and is_isin(text) and item.isin == text.upper()) or \
        name_key(item.name) == name_key(text)


def _dropped(item: Item, dropped: set[str]) -> bool:
    return (item.isin is not None and item.isin in dropped) or f"name:{name_key(item.name)}" in dropped


def _series(market, item: Item) -> str:
    return market.series_key(item.symbol) if item.symbol else f"nosymbol:{item.ident}"


def _candidates(agent, lookup: bool) -> list[Item]:
    """Every stock that has a claim on the list, before drops are applied."""
    store, cfg = agent.store, agent.cfg
    out: list[Item] = []
    seen_isin: set[str] = set()
    seen_names: set[str] = set()

    def add(item: Item) -> None:
        if item.isin and item.isin in seen_isin:
            return
        if name_key(item.name) in seen_names:
            return
        if item.isin:
            seen_isin.add(item.isin)
        seen_names.add(name_key(item.name))
        out.append(item)

    for s in getattr(cfg, "market_stocks", []) or []:
        add(Item(s.get("name") or s["symbol"], s["isin"], "stock", "config", s["symbol"]))
    for w in store.watchlist():
        add(Item(w["name"] or w["symbol"], w["isin"], "stock", "watchlist", w["symbol"]))
    for h in holdings(store):
        if h.asset == "stock" and not h.cash_like:
            symbol, _ = agent._resolve_holding(h, lookup)
            add(Item(h.name, h.isin, "stock", "holding", symbol))
    latest = store.latest_issue()
    if latest:
        for u in store.rows("universe", latest["issue_key"]):
            symbol, _ = agent.symbol_for(None, u["name"], lookup)
            add(Item(u["name"], None, "stock", "universe", symbol))
    return out


def _fund_items(agent, lookup: bool) -> list[Item]:
    out = []
    for h in holdings(agent.store):
        if h.asset == "fund":
            symbol, _ = agent._resolve_holding(h, lookup)
            out.append(Item(h.name, h.isin, "fund", "fund", symbol))
    return out


def backfill_items(agent, lookup: bool) -> list[Item]:
    """The backfill list (stocks, drops applied)."""
    dropped = agent.store.history_drops()
    return [i for i in _candidates(agent, lookup) if not _dropped(i, dropped)]


def tracked_items(agent, lookup: bool) -> list[Item]:
    """Everything the no-data list may show: the backfill list plus the funds in the portfolio."""
    dropped = agent.store.history_drops()
    return [i for i in backfill_items(agent, lookup) + _fund_items(agent, lookup) if not _dropped(i, dropped)]


# ---------------------------------------------------------------- commands
def dry_run(agent) -> dict:
    """Counts only. No provider call, no write (criterion 2)."""
    market, store = agent.market, agent.store
    counts = Counter()
    for item in backfill_items(agent, lookup=False):
        if not item.symbol:
            counts["no symbol"] += 1
        elif store.price_status_accepted(market.series_key(item.symbol)):
            counts["accepted"] += 1
        elif market.has_full_history(item.symbol):
            counts["complete"] += 1
        else:
            counts["would fetch"] += 1
    return dict(counts)


def _allow_lookups(agent) -> None:
    """The backfill gets its own search allowance (#154 review): a name without a stored symbol gets one search
    (and a holding with an ISIN up to two), so the daily cap never leaves a name unsearched."""
    agent.allow_lookups(2 * len(_candidates(agent, lookup=False)))


def apply(agent) -> dict:
    """Fetch the full history for every stock on the backfill list, then rewrite the no-data file."""
    counts: Counter = Counter()
    _allow_lookups(agent)
    for item in backfill_items(agent, lookup=True):
        if not item.symbol:
            counts["no symbol"] += 1  # recorded on the no-data list by write_no_data
            continue
        counts[agent.market.backfill(item.symbol)] += 1
    path = write_no_data(agent)
    return {"counts": dict(counts), "path": str(path)}


def auto_backfill(agent) -> None:
    """Called by the daily run after it ingests a newer issue (criterion 11). Only stocks with no stored
    prices yet are fetched; a stock that already has prices is left to the normal forward-only refresh."""
    _allow_lookups(agent)
    for item in backfill_items(agent, lookup=True):
        if not item.symbol or agent.store.prices(agent.market.series_key(item.symbol)):
            continue
        agent.market.backfill(item.symbol)
    write_no_data(agent)


def refresh_daily(agent) -> None:
    """Owner decision for #154: the daily run refreshes every stock on the backfill list, not only the ones a
    run asks for. Same forward window and same-day skip as every other series (Market._refresh). A stock with
    no symbol yet is skipped (its lookup belongs to the normal path). One provider error does not stop the rest;
    it is recorded on the no-data list."""
    market, store = agent.market, agent.store
    for item in backfill_items(agent, lookup=False):
        if not item.symbol:
            continue
        try:
            market.history(item.symbol)  # records a provider error in price_status itself (track=True)
        except Exception as e:  # noqa: BLE001 - one bad series must not stop the daily run (#154)
            msg = str(e) or type(e).__name__
            market.errors.append(f"daily refresh {item.symbol}: {msg}")
            store.price_status_set(market.series_key(item.symbol), f"provider error: {msg}", agent.today.isoformat())


def drop(agent, text: str) -> str:
    matches = [i for i in _candidates(agent, lookup=False) if _matches(i, text)]
    if not matches:
        raise ValueError(f"no stock with ISIN or name {text!r} on the backfill list or in the portfolio")
    ident = text.strip().upper() if is_isin(text) else f"name:{name_key(text)}"
    agent.store.history_drop(ident, agent.today.isoformat())
    write_no_data(agent)
    return matches[0].name


def accept(agent, text: str) -> str:
    matches = [i for i in tracked_items(agent, lookup=False) if _matches(i, text)]
    if not matches:
        raise ValueError(f"no stock or fund with ISIN or name {text!r} on the no-data list")
    today = agent.today.isoformat()
    for item in matches:
        series = _series(agent.market, item)
        reason = NO_SYMBOL if not item.symbol else NO_DATA
        agent.store.price_status_accept(series, reason, today)
    write_no_data(agent)
    return matches[0].name


def refetch(agent, text: str, apply: bool = False) -> tuple[str, str]:
    """Owner command `history refetch <ISIN or name>` (#162): re-fetch one stock's or fund's full history, with the
    split-check rules of Market.refetch. Only symbols already stored are used: no search, no lookup.
    Without apply it makes no provider call and no write, the same as `--all`."""
    matches = [i for i in tracked_items(agent, lookup=False) if _matches(i, text)]
    if not matches:
        raise ValueError(f"no stock or fund with ISIN or name {text!r} on the backfill list, "
                         "the no-data list or in the portfolio")
    item = matches[0]
    if not item.symbol:
        raise ValueError(f"{item.name} has no market symbol yet, so there is no history to re-fetch")
    if not apply:  # the same skips as Market.refetch, named now so the dry run does not list them as would-fetch
        series = agent.market.series_key(item.symbol)
        if agent.store.price_status_accepted(series):
            return item.name, "skipped: the owner accepted that it has no data, so it is never re-fetched"
        if not agent.store.prices(series):
            return item.name, "skipped: no stored prices to re-fetch"
        return item.name, "dry run: would re-fetch; nothing fetched or written, add --apply to fetch"
    outcome = agent.market.refetch(item.symbol)
    write_no_data(agent)
    return item.name, outcome


def refetch_all_plan(agent) -> tuple[list[str], list[str]]:
    """Stored provider price series that `history refetch --all` would re-fetch, and the ones skipped because the
    owner accepted them. Store reads only: no provider call, no write (#162)."""
    market, store = agent.market, agent.store
    prefix = f"{market.provider.name}:"
    todo, accepted = [], []
    for series in store.price_series():
        if not series.startswith(prefix) or series in RATE_SOURCES:
            continue  # other providers' series, and interest-rate series are never re-fetched (#162)
        (accepted if store.price_status_accepted(series) else todo).append(series[len(prefix):])
    return todo, accepted


def refetch_all(agent, apply: bool) -> dict:
    """`history refetch --all` (#162). Without apply it only lists what it would fetch."""
    todo, accepted = refetch_all_plan(agent)
    if not apply:
        return {"dry_run": True, "would_fetch": todo, "accepted": accepted}
    counts: Counter = Counter()
    kept_symbols = []
    for symbol in todo:
        outcome = agent.market.refetch(symbol)
        counts[outcome] += 1
        if outcome == "kept":
            kept_symbols.append(symbol)
    write_no_data(agent)
    status = agent.store.price_status_rows()  # read after the writes: the reasons the kept series were flagged with
    kept = {s: status.get(agent.market.series_key(s), {}).get("reason", "") for s in kept_symbols}
    return {"dry_run": False, "counts": dict(counts), "accepted": accepted, "kept": kept}


def watchlist_add(store, isin: str, symbol: str, name: str | None, today) -> None:
    isin = isin.strip().upper()
    if not is_valid_isin(isin):
        raise ValueError(f"not a valid ISIN (check the 12 characters): {isin!r}")
    if not symbol.strip():
        raise ValueError("the symbol must not be empty")
    store.watchlist_add(isin, symbol.strip(), (name or "").strip() or None, today.isoformat())


# ---------------------------------------------------------------- the no-data list
def _rows(agent, items: list[Item]) -> list[dict]:
    status = agent.store.price_status_rows()
    out = []
    for item in items:
        row = status.get(_series(agent.market, item))
        if row is None:
            continue
        out.append({"name": item.name, "id": item.isin or item.symbol or "no ISIN", "kind": item.kind,
                    "reason": row["reason"], "accepted": bool(row["accepted"])})
    return out


def _cell(text: str) -> str:
    return str(text).replace("|", "\\|").replace("\n", " ")


def _table(rows: list[dict]) -> list[str]:
    if not rows:
        return ["None.", ""]
    lines = ["| Name | ISIN or symbol | Reason |", "|---|---|---|"]
    lines += [f"| {_cell(r['name'])} | {_cell(r['id'])} | {_cell(r['reason'])} |" for r in rows]
    return lines + [""]


def render(rows: list[dict], today: str) -> str:
    stocks = [r for r in rows if not r["accepted"] and r["kind"] == "stock"]
    funds = [r for r in rows if not r["accepted"] and r["kind"] == "fund"]
    accepted = [r for r in rows if r["accepted"]]
    lines = ["# Stocks and funds without price data", "",
             f"Checked {today}. Each row is a stock or fund the runs could not price.", "",
             "## Stocks", ""] + _table(stocks) + ["## Funds", ""] + _table(funds) + ["## Accepted", ""] + \
        _table(accepted) + [
            "## What to do", "",
            "- Set a symbol: `symbols set <ISIN> <symbol>`. With no ISIN, use the name: "
            "`symbols set \"<name>\" <symbol>`. The next run clears the row.",
            "- Drop it: `history drop <ISIN or name>`. It leaves the backfill list and this file.",
            "- Accept it: `history accept <ISIN or name>`. It moves to Accepted and is not retried.",
            ""]
    return "\n".join(lines)


def write_no_data(agent) -> Path:
    """Record the no-symbol rows, prune the rows that no longer apply, and rewrite no-price-data.md."""
    market, store = agent.market, agent.store
    today = agent.today.isoformat()
    items = tracked_items(agent, lookup=False)
    keep: set[str] = set()
    # A series whose full re-fetch failed keeps its split-check flag even when it is not on the list (#162).
    keep.update(s for s, row in store.price_status_rows().items() if row["reason"].startswith("split check:"))
    for item in items:
        series = _series(market, item)
        keep.add(series)
        # A fund without a symbol is not recorded here: it shows only when a run asks for its price (funds are
        # out of scope for the backfill, #154).
        if not item.symbol and item.kind == "stock" and not store.price_status_accepted(series):
            store.price_status_set(series, NO_SYMBOL, today)
    store.price_status_prune(keep)
    path = agent.cfg.reports_dir / FILE_NAME
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(render(_rows(agent, items), today), encoding="utf-8")
    return path
