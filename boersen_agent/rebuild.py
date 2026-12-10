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
from .marketdata import Market
from .portfolio import stock_share
from .signals import compute_market
from .suggest import Suggestion


class CachedMarket(Market):
    """Reads the price cache as of one day. It never calls the provider and never writes to the cache."""

    def __init__(self, store, provider, history_years: int, day: date, last_points: dict):
        super().__init__(store, provider, history_years, today=day)
        self.last_points = last_points  # symbol -> (date, price): the last point the original run saw

    def _refresh(self, series: str, fetch) -> None:
        pass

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


def rebuild_issue_charts(cfg, store, market_provider, issue_key: str | None = None, force: bool = False) -> dict:
    """Store the chart inputs of the issue's latest run under that run's date, where the web view looks."""
    if issue_key is None:
        issue_key = (store.latest_issue() or {}).get("issue_key")
    if not issue_key or not store.has_issue(issue_key):
        raise ValueError(f"unknown issue: {issue_key}" if issue_key else "no newsletter ingested yet")
    scope = "issue:" + issue_key
    run_date = store.latest_suggestion_run(scope)
    if not run_date:
        raise ValueError(f"issue {issue_key} has no run to rebuild; use `report {issue_key}`")
    if store.chart_inputs(run_date, scope) and not force:
        raise ValueError(f"chart inputs of {issue_key} ({run_date}) are already stored; use --force to replace them")

    saved = store.analysis(run_date, "issue")
    analysis = Analysis(saved["data"], saved["model"], {}) if saved else None
    asof = (datetime.fromisoformat(saved["created_at"]) if saved
            else datetime.fromisoformat(run_date + "T23:59:59"))
    names = {f.name for f in fields(Suggestion)}
    suggestions = [Suggestion(**{k: v for k, v in d.items() if k in names})
                   for d in store.suggestion_details(run_date, scope)]
    last_points = {s.symbol: (s.live["quote_time"], s.live["price"]) for s in suggestions
                   if s.symbol and s.live and s.live.get("quote_time") and s.live.get("price") is not None}

    market = CachedMarket(store, market_provider, cfg.history_years, date.fromisoformat(run_date), last_points)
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
    if saved is None:
        notes.append("no saved analysis for this run: charts follow the rule labels only")
    if share is None:
        notes.append("no portfolio snapshot of the run date: the charts carry no stock share")
    count = chart_data.save(store, run_date, scope, figs, chart_data.regime_rows(state))
    return {"issue": issue_key, "run_date": run_date, "items": count,
            "stock_charts": len(figs["stock_series"]),
            "idea_charts": sum(1 for s in figs["idea_series"] if s["closes"]),
            "notes": list(dict.fromkeys(notes))}
