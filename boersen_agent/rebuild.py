"""Rebuild the chart inputs of an earlier issue run from the database only.

Nothing is downloaded and nothing is analysed again: the saved suggestions and analysis of the run, the
issue tables and the cached prices and rates are enough. The market-regime rows were not saved by such a
run, so they are computed again by the rules from the cached data up to the run date.
"""
from __future__ import annotations

import json
from dataclasses import fields
from datetime import date, datetime

from . import chart_data
from .agent import Agent, Context
from .analyst import Analysis
from .marketdata import Market, Provider
from .portfolio import stock_share
from .rules import week_complete
from .signals import compute_market
from .suggest import Suggestion


class CachedMarket(Market):
    """Reads the price cache as of one day. It never writes to the cache and cannot download: it keeps only
    the provider's name (part of the cache keys), and every inherited way to the provider is overridden."""

    def __init__(self, store, provider_name: str, history_years: int, day: date, last_points: dict):
        provider = Provider()
        provider.name = provider_name
        super().__init__(store, provider, history_years, today=day)
        self.last_points = last_points  # symbol -> (date, price): the last point the original run saw

    def _refresh(self, series: str, fetch, track: bool = False, split_check: bool = False) -> None:
        pass  # no split check either: a rebuild never fetches, so it never re-fetches a series (#162)

    def backfill(self, symbol: str) -> str:
        # #154: the full-history backfill fetches and writes; a rebuild must do neither, and nothing calls it here
        raise RuntimeError("CachedMarket cannot backfill: a rebuild reads the price cache only")

    def refetch(self, symbol: str) -> str:
        # #162: the owner's full re-fetch fetches and writes; a rebuild must do neither
        raise RuntimeError("CachedMarket cannot re-fetch: a rebuild reads the price cache only")

    def quote(self, symbol: str):
        return None

    def asset_allocation(self, symbol: str):
        return None

    def _until_today(self, points):
        return [p for p in points if p[0] <= self.today.isoformat()]

    def history(self, symbol: str):
        return self._until_today(super().history(symbol))

    def rate(self, series: str):
        return self._until_today(super().rate(series))

    def daily_with_quote(self, symbol: str):
        h = self.history(symbol)
        if h and symbol in self.last_points:
            day, price = self.last_points[symbol]
            h = [p for p in h if p[0] < day] + [(day, price)]
        return h


def _charts_in(items: list[dict]) -> set[tuple[str, str]]:
    """The items that draw something: a price series without closes does not."""
    return {(it["kind"], str(it["key"])) for it in items
            if it["kind"] not in chart_data.SERIES_KINDS or it["data"].get("closes")}


def rebuild_issue_charts(cfg, store, market_provider, issue_key: str | None = None, force: bool = False) -> dict:
    """Store the chart inputs of the issue's latest run under that run's date, where the web view looks.
    `force` replaces stored inputs only for an issue given by key, and never with fewer charts."""
    named = issue_key is not None
    if not named:
        issue_key = (store.latest_issue() or {}).get("issue_key")
    if not issue_key or not store.has_issue(issue_key):
        raise ValueError(f"unknown issue: {issue_key}" if issue_key else "no newsletter ingested yet")
    scope = "issue:" + issue_key
    run_date = store.latest_suggestion_run(scope)
    if not run_date:
        raise ValueError(f"issue {issue_key} has no run to rebuild; use `report {issue_key}`")
    stored = store.chart_inputs(run_date, scope)
    if stored and not (force and named):
        raise ValueError(f"chart inputs of {issue_key} ({run_date}) are already stored. To replace them, back up "
                         f"the database file, then run `rebuild-charts {issue_key} --force`")

    # The issue's own analysis (#179), or the old single-issue row when this issue is the only one on the date. On a
    # shared date with no own analysis nothing is used, its run time included, as on the issue page (#103).
    shared = any(s != scope for s in store.issue_scopes_on(run_date))
    saved = store.issue_analysis(run_date, issue_key)
    analysis = Analysis(saved["data"], saved["model"], {}) if saved else None
    if saved:
        asof = datetime.fromisoformat(saved["created_at"])
    else:
        asof = datetime.fromisoformat(run_date + "T23:59:59")
        # the run time is unknown; refuse where it decides whether that day's week had already closed
        if week_complete(asof.date(), asof) != week_complete(asof.date(), asof.replace(hour=0)):
            raise ValueError(f"nothing rebuilt: the run of {issue_key} on {run_date} (a Friday) has no saved "
                             "analysis, so its time is unknown and the week may not have closed yet")
    names = {f.name for f in fields(Suggestion)}
    suggestions = [Suggestion(**{k: v for k, v in d.items() if k in names})
                   for d in store.suggestion_details(run_date, scope)]
    last_points = {s.symbol: (s.live["quote_time"], s.live["price"]) for s in suggestions
                   if s.symbol and s.live and s.live.get("quote_time") and s.live.get("price") is not None}

    market = CachedMarket(store, market_provider.name, cfg.history_years, date.fromisoformat(run_date), last_points)
    agent = Agent(cfg, store, market, now=asof)
    issue = next(dict(r) for r in store.db.execute("SELECT * FROM issues WHERE issue_key=?", (issue_key,)))
    rows = {t: store.rows(t, issue_key) for t in ("dispo", "universe", "sectors", "calls")}
    state = compute_market(market, cfg, json.loads(issue["dashboard"]), asof, issue["issue_date"])
    share = stock_share(store.snapshot_rows(run_date), float(cfg.diversified_weight))
    portfolio = {"strategy": {"actual_pct": {"stocks": share}}}
    ctx = Context(issue, json.loads(issue["dashboard"]), state, suggestions, portfolio, {}, [], rows)

    figs = agent._issue_chart_data(ctx, ingested_until=asof.isoformat(timespec="seconds"))
    figs["stock_series"] = agent._stock_series(ctx, analysis)
    figs["idea_series"] = agent._idea_series(ctx, analysis)
    notes = agent.notes + market.errors + state.notes
    notes += [f"no cached prices for {s.name} ({s.symbol})" for s in suggestions
              if s.symbol and not market.history(s.symbol)]
    if shared and saved is None:
        notes.append(f"another issue was analysed on {run_date}: its analysis is not used, "
                     "charts follow the rule labels only")
    elif saved is None:
        notes.append("no saved analysis for this run: charts follow the rule labels only")
    if share is None:
        notes.append("no portfolio snapshot of the run date: the charts carry no stock share")
    regime = chart_data.regime_rows(state)
    lost = _charts_in(stored) - _charts_in(chart_data.collect(figs, regime))
    if lost:
        raise ValueError(f"nothing replaced: the rebuild would lose {len(lost)} stored chart(s), for example "
                         + ", ".join(f"{kind} {key}" for kind, key in sorted(lost)[:3]))
    count = chart_data.save(store, run_date, scope, figs, regime)
    return {"issue": issue_key, "run_date": run_date, "items": count,
            "stock_charts": len(figs["stock_series"]),
            "idea_charts": sum(1 for s in figs["idea_series"] if s["closes"]),
            "notes": list(dict.fromkeys(notes))}
