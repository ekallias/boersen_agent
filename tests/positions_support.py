"""Generated data for the positions tests (#76): every asset class, a SELL, a HOLD, a row with no call, an unpriced
holding, and a stop in each distance band. Every name, price and number here is made up.

Weights use the priced sum 1100 EUR (the unpriced stock is left out of it):
  Alpha 400 (36.4 %, SELL, stop 3.0 % away: near), Beta 300 (27.3 %, HOLD, 7.5 %: caution),
  Gamma 200 (18.2 %, REVIEW, 12.0 %: plain), Delta 100 (9.1 %, no call, no live numbers),
  Epsilon unpriced (BUY, no live price), Cash EUR 100 (9.1 %).
"""
from types import SimpleNamespace

from boersen_agent.store import Store
from tests import web_support as ws

ALPHA, BETA, GAMMA, DELTA, EPSILON = "DE0000000011", "DE0000000012", "LU0000000013", "DE0000000014", "DE0000000015"
CASH = "CASH:EUR"
PRICED_TOTAL = 1100.0
MARKET_VIEW = {"stance": "neutral", "confidence": 50, "reasoning": "Synthetische Begründung."}


def _exposure(bucket, amount):
    base = {"high_risk": 0.0, "stocks": 0.0, "diversified": 0.0, "safe": 0.0, "unclassified": 0.0}
    base[bucket] = amount
    return base


ROWS = [
    {"key": ALPHA, "name": "Alpha AG", "cash": False, "asset": "stock", "symbol": "ALP.DE", "quantity": 40,
     "price": 10.0, "currency": "EUR", "value_eur": 400.0, "pnl_pct": 20.0,
     "exposure_eur": _exposure("stocks", 400.0)},
    {"key": BETA, "name": "Beta AG", "cash": False, "asset": "stock", "symbol": "BET.DE", "quantity": 10,
     "price": 30.0, "currency": "EUR", "value_eur": 300.0, "pnl_pct": -5.0,
     "exposure_eur": _exposure("stocks", 300.0)},
    {"key": GAMMA, "name": "Gamma Fonds", "cash": False, "asset": "fund", "symbol": None, "quantity": 4,
     "price": 50.0, "currency": "EUR", "value_eur": 200.0, "pnl_pct": 2.0,
     "exposure_eur": _exposure("unclassified", 200.0)},
    {"key": DELTA, "name": "Delta Anleihe", "cash": False, "asset": "bond", "symbol": None, "quantity": 1,
     "price": 100.0, "currency": "EUR", "value_eur": 100.0, "pnl_pct": 0.0,
     "exposure_eur": _exposure("safe", 100.0)},
    {"key": EPSILON, "name": "Epsilon AG", "cash": False, "asset": "stock", "symbol": "EPS.DE", "quantity": 5,
     "price": None, "currency": "EUR", "value_eur": None, "pnl_pct": None, "exposure_eur": None},
    {"key": CASH, "name": "Cash EUR", "cash": True, "asset": "cash", "value_eur": 100.0, "currency": "EUR",
     "quantity": 100},
]

# (key, name, action, confidence, live). Delta has no call and no suggestion at all.
CALLS = [(ALPHA, "Alpha AG", "SELL", 70, {"price": 10.5, "stop": 9.0, "dist_to_stop_pct": 3.0}),
         (BETA, "Beta AG", "HOLD", 55, {"price": 30.0, "stop": 27.75, "dist_to_stop_pct": 7.5}),
         (GAMMA, "Gamma Fonds", "REVIEW", 55, {"price": 50.0, "stop": 44.0, "dist_to_stop_pct": 12.0}),
         (EPSILON, "Epsilon AG", "BUY", 60, None)]


def seed_positions(root, rows=None, total=None, live=True, calls=None) -> None:
    """The latest snapshot with ROWS (or the given rows), a daily run with the CALLS (or the given calls), and a
    stored total. total None means an incomplete snapshot, as the daily job stores it while a holding has no price.
    live False stores no stop price or distance for any call."""
    rows = ROWS if rows is None else rows
    calls = CALLS if calls is None else calls
    if total is None:
        total = None if any(r.get("value_eur") is None for r in rows) else PRICED_TOTAL
    store = Store(root / "data" / "agent.db")
    store.save_snapshot(ws.DAILY_DATE, total, {"rows": rows, "equity_share": 0.5})
    data = {"headline": "Synthetische Schlagzeile", "summary": "Synthetische Zusammenfassung.",
            "market_view": MARKET_VIEW, "risks": [], "questions_for_user": [],
            "position_calls": [{"key": k, "name": n, "action": a, "confidence": c, "rationale": "Test",
                                "rule_action": a, "rule_agreement": "agrees", "override_reason": ""}
                               for k, n, a, c, _ in calls]}
    store.save_analysis(ws.DAILY_DATE, "daily", SimpleNamespace(model="test-model", data=data, usage={}),
                        f"{ws.DAILY_DATE}T08:00:00+01:00")
    store.save_suggestions(ws.DAILY_DATE, "daily", [
        {"key": k, "name": n, "action": a, "confidence": c, "isin": None, "symbol": None,
         "live": lv if live else None}
        for k, n, a, c, lv in calls])
    store.close()


def seed_without_cash(root) -> None:
    """The same portfolio with no cash row, so the Cash filter is empty; the total stays the priced sum."""
    seed_positions(root, rows=[r for r in ROWS if r["key"] != CASH], total=None)
