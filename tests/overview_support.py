"""Generated data for the overview tests (#75): a throwaway data folder with several calls, stops in each distance
band, an unpriced holding, several snapshots and a regime. Every name, price and total here is made up."""
from types import SimpleNamespace

from boersen_agent.store import Store
from tests import web_support as ws

DAY1, DAY2, DAY3 = "2026-11-01", "2026-11-05", "2026-11-09"
UNPRICED_DETAIL = {"rows": [{"key": "CASH:CHF", "name": "Testkonto", "value_eur": None}], "equity_share": 0.0}
MARKET_VIEW = {"stance": "risk_off", "confidence": 35, "reasoning": "Synthetische Begründung."}
# Attention order is SELL, REDUCE, REVIEW, BUY, then confidence. Distances: Alpha 3.0 % (near), Gamma 7.5 %
# (caution), Beta 12.0 % (plain); Delta has no live numbers, Epsilon a stop without a price.
def live(price=None, stop=None, dist=None):
    """The live numbers a daily suggestion keeps (suggest.Live); only the ones the overview reads."""
    return {"price": price, "stop": stop, "dist_to_stop_pct": dist}


def regime_row(key, now, newsletter=0, diverges=False):
    return {"key": key, "label": f"Testkomponente {key}", "now": now, "newsletter": newsletter, "source": "test",
            "marker": None, "detail": "", "diverges": diverges}


CALLS = [("A", "Alpha", "SELL", 70, live(10.5, 9.0, 3.0)),
         ("B", "Beta", "BUY", 60, live(20.0, 18.0, 12.0)),
         ("C", "Gamma", "REVIEW", 55, live(30.0, 27.0, 7.5)),
         ("D", "Delta", "REDUCE", 80, None),
         ("E", "Epsilon", "REVIEW", 65, live(None, None, None))]


def save_snapshots(root, rows):
    """rows: (date, total_eur, unpriced)."""
    store = Store(root / "data" / "agent.db")
    for date, total, unpriced in rows:
        store.save_snapshot(date, total, UNPRICED_DETAIL if unpriced else {})
    store.close()


def save_daily(root, calls, regime=None, questions=(), run_date=ws.DAILY_DATE):
    """calls: (key, name, action, confidence, live dict or None). regime: list of regime_row dicts or None."""
    store = Store(root / "data" / "agent.db")
    data = {"headline": "Synthetische Schlagzeile", "summary": "Synthetische Zusammenfassung.",
            "market_view": MARKET_VIEW, "risks": [], "questions_for_user": list(questions),
            "position_calls": [{"key": k, "name": n, "action": a, "confidence": c, "rationale": "Test",
                                "rule_action": a, "rule_agreement": "agrees", "override_reason": ""}
                               for k, n, a, c, _ in calls]}
    store.save_analysis(run_date, "daily", SimpleNamespace(model="test-model", data=data, usage={}),
                        f"{run_date}T08:00:00+01:00")
    store.save_suggestions(run_date, "daily", [
        {"key": k, "name": n, "action": a, "confidence": c, "isin": None, "symbol": None, "live": lv}
        for k, n, a, c, lv in calls])
    if regime is not None:
        store.save_chart_inputs(run_date, "daily", [{"kind": "regime", "key": "all", "data": regime}])
    store.close()


def seed_overview(root) -> None:
    """The full picture: three snapshots, a run with every call and a live number, questions, and a regime.
    Live numbers: Alpha 10.50 price, stop 9.00 (3.0 % above); Gamma 30.00, stop 27.00 (7.5 %); Beta 12.0 %."""
    save_snapshots(root, [(DAY1, 1000.0, False), (DAY2, 1150.0, False), (DAY3, 1150.0, False)])
    save_daily(root, CALLS,
               regime=[regime_row("r1", 1, newsletter=1), regime_row("r2", -1, newsletter=1, diverges=True),
                       regime_row("r3", 0), regime_row("r4", 1)],
               questions=["Testfrage eins?"])


def save_prices(root, series: str, closes) -> None:
    """Stored closes of one series, e.g. 'test:^GSPC' or 'test:EURUSD=X' (#206). closes: [(date, close)]."""
    store = Store(root / "data" / "agent.db")
    store.save_prices(series, list(closes), "2026-11-09")
    store.close()


def save_transactions(root, rows) -> None:
    """rows: dicts with kind, date and the fields Store.add_transaction takes (#206)."""
    store = Store(root / "data" / "agent.db")
    for row in rows:
        store.add_transaction(**{"isin": None, "symbol": None, "name": None, "quantity": None, "price": 0.0,
                                 "currency": "EUR", "fee": 0.0, "note": None, "asset": "stock", **row})
    store.close()
