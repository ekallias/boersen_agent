"""Chart inputs of one run, stored so the web view can redraw the report charts with the same numbers."""
from __future__ import annotations

SERIES_KINDS = ("stock_series", "idea_series", "brief_action")
KINDS = SERIES_KINDS + ("gesamt", "zins", "scatter", "regime")


def regime_rows(market_state) -> list[dict]:
    """One row per market-regime component, untranslated (labels and sources are i18n keys)."""
    return [{"key": c.key, "label": c.label, "now": c.state, "newsletter": c.newsletter, "source": c.source,
             "marker": c.marker, "detail": c.detail, "diverges": c.diverges}
            for c in market_state.components.values()]


def collect(figs: dict, regime: list[dict] | None = None, brief_actions: list[dict] | None = None) -> list[dict]:
    """Turn the figs dict of the agent into storable items. PNG paths in figs are ignored.

    `figs` keys used: stock_series, idea_series, gesamt_rows, zins_rows, scatter.
    `brief_actions` are the daily brief's action cards (with closes and stops).
    """
    items: list[dict] = []
    for kind, rows in (("stock_series", figs.get("stock_series")), ("idea_series", figs.get("idea_series")),
                       ("brief_action", brief_actions)):
        for s in rows or []:
            items.append({"kind": kind, "key": s.get("key") or s["name"], "data": s})
    if figs.get("gesamt_rows"):
        items.append({"kind": "gesamt", "key": "all", "data": figs["gesamt_rows"]})
    if figs.get("zins_rows"):
        items.append({"kind": "zins", "key": "all", "data": [list(r) for r in figs["zins_rows"]]})
    if figs.get("scatter"):
        items.append({"kind": "scatter", "key": "all", "data": figs["scatter"]})
    if regime:
        items.append({"kind": "regime", "key": "all", "data": regime})
    return items


def save(store, run_date: str, scope: str, figs: dict, regime: list[dict] | None = None,
         brief_actions: list[dict] | None = None) -> int:
    items = collect(figs, regime, brief_actions)
    store.save_chart_inputs(run_date, scope, items)
    return len(items)


def load(store, run_date: str, scope: str) -> dict:
    """The stored inputs in the shape the report renderers take: stock_series, idea_series, brief_actions,
    gesamt_rows, zins_rows (tuples), scatter, regime. Missing parts are empty."""
    out: dict = {"stock_series": [], "idea_series": [], "brief_actions": [], "gesamt_rows": [],
                 "zins_rows": [], "scatter": None, "regime": []}
    for it in store.chart_inputs(run_date, scope):
        kind, data = it["kind"], it["data"]
        if kind == "stock_series":
            out["stock_series"].append(data)
        elif kind == "idea_series":
            out["idea_series"].append(data)
        elif kind == "brief_action":
            out["brief_actions"].append(data)
        elif kind == "gesamt":
            out["gesamt_rows"] = data
        elif kind == "zins":
            out["zins_rows"] = [tuple(r) for r in data]
        elif kind == "scatter":
            out["scatter"] = data
        elif kind == "regime":
            out["regime"] = data
    return out
