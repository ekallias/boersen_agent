"""Generated stocks for the price-flag tests (#155): one stock per case of the ticket's test plan, on top of the browser
seed (tests/browser_support.seed_all). Generated data only: no real database, no provider, no network.

Cases: A has no symbol (flagged: "no symbol set"); B has a symbol and the provider returned no data (flagged); C has
a symbol and a provider error (flagged); D has full history (not flagged); E has a first stored date later than the
requested start (flagged: history); F has no stored series and no price_status row (not flagged: not yet checked).
"""
import re
import sqlite3
from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace

from boersen_agent.store import Store
from boersen_agent.web import pages
from tests import web_support as ws
from tests.browser_support import STOCK_ISIN, seed_all, seed_lists

PROVIDER = "test"  # web_support.make_cfg: provider
HISTORY_YEARS = 1  # web_support.make_cfg: history_years
PICK_SERIES = "nosymbol:name:testpick"  # the test issue's newsletter pick "Testpick" (no symbol, no ISIN)

CASES = [
    {"case": "A", "isin": "DE0000000011", "name": "Alpha AG", "symbol": None, "status": "no symbol set"},
    {"case": "B", "isin": "DE0000000021", "name": "Bravo AG", "symbol": "BRV.DE",
     "status": "provider returned no data"},
    {"case": "C", "isin": "DE0000000031", "name": "Charlie AG", "symbol": "CHA.DE",
     "status": "provider error: timeout"},
    {"case": "D", "isin": "DE0000000041", "name": "Delta AG", "symbol": "DEL.DE", "history": "full"},
    {"case": "E", "isin": "DE0000000051", "name": "Echo AG", "symbol": "ECH.DE", "history": "late"},
    {"case": "F", "isin": "DE0000000061", "name": "Foxtrot AG", "symbol": None},
]
FLAGGED = {"A", "B", "C", "E"}
UNFLAGGED = {"D", "F"}

# A name that follows the stock name in the HTML when the flag is right after it: the flag sits after the name's
# link, its closing tags, or (on a heading) on its own line.
FLAG_FOLLOWS = (r"(?:\s*</(?:a|strong|span|h1|h2)>)*\s*(?:<div class=\"price-flag-line\">\s*)?"
                r"<(?:details class=\"price-flag\"|span class=\"price-flag-static\")")


def today() -> date:
    return pages._today()


def start_date(now: date | None = None) -> date:
    """Market.start for the test config: today - (365 x history years + 30) days (marketdata.Market.__init__)."""
    return (now or today()) - timedelta(days=365 * HISTORY_YEARS + 30)


def series_of(case: dict) -> str:
    """The pipeline's series key: 'provider:SYMBOL' with a symbol, else 'nosymbol:<ISIN>'."""
    return f"{PROVIDER}:{case['symbol']}" if case["symbol"] else f"nosymbol:{case['isin']}"


def flag_after(html: str, name: str) -> int:
    """How often the stock name is directly followed by its price flag (the icon, or the reason line of a heading)."""
    return len(re.findall(re.escape(name) + FLAG_FOLLOWS, html))


def seed_flag_stocks(root: Path) -> None:
    seed_all(root)
    now = today()
    store = Store(root / "data" / "agent.db")
    try:
        _issue(store)
        db = store.db
        with db:
            _symbols_and_prices(db, now)
            _status(db, now)
        _positions(store)
        _daily(store)
        _issue_ideas(store)
    finally:
        store.close()


def drop_price_status(root: Path) -> None:
    """An agent.db older than #154: no price_status table."""
    db = sqlite3.connect(root / "data" / "agent.db")
    try:
        db.execute("DROP TABLE price_status")
        db.commit()
    finally:
        db.close()


def _issue(store: Store) -> None:
    """The test issue's dispo and universe lists hold the six stocks (the stock list and the stock pages read them).
    The browser seed's two stocks stay in the lists: a stock that is held but not in the latest issue has no page."""
    dispo, universe = seed_lists()
    dispo += [{"isin": c["isin"], "name": c["name"], "list": "Dispo", "sector": "Testsektor",
               "rec_date": "2026-11-20", "rec_price": 10.0, "price_today": 11.0, "kgv": 10.0,
               "stop_9m": 9.0, "rec": "K"} for c in CASES]
    universe += [{"list": "700er-Liste", "list_rank": i + 3, "name": c["name"], "rs": 50.0 - i, "ht": "",
                  "kuv": 1.0, "kbv": 1.0} for i, c in enumerate(CASES)]
    issue = SimpleNamespace(
        key=ws.ISSUE_KEY, date="2026-05-29", dashboard={}, depot={}, warnings=[], sectors=[], calls={},
        dispo=dispo, universe=universe,
    )
    store.save_issue(issue, None, "2026-05-30T08:00:00+02:00")


def _symbols_and_prices(db, now: date) -> None:
    start = start_date(now)
    for c in CASES:
        if c["symbol"]:
            db.execute("INSERT INTO symbols (isin, name, symbol, currency, source, verified) VALUES (?,?,?,?,?,?)",
                       (c["isin"], c["name"], c["symbol"], "EUR", "lookup", 0))
        first = {"full": start, "late": start + timedelta(days=60)}.get(c.get("history"))
        if first is None:
            continue
        day = first
        while day <= now:
            db.execute("INSERT INTO prices (series, date, close) VALUES (?,?,?)",
                       (series_of(c), day.isoformat(), 10.0))
            day += timedelta(days=1)


def _status(db, now: date) -> None:
    checked = now.isoformat()
    for c in CASES:
        if c.get("status"):
            db.execute("INSERT INTO price_status (series, reason, checked, accepted) VALUES (?,?,?,0)",
                       (series_of(c), c["status"], checked))
    db.execute("INSERT INTO price_status (series, reason, checked, accepted) VALUES (?,?,?,0)",
               (PICK_SERIES, "provider returned no data", checked))


def _positions(store: Store) -> None:
    rows = [{"key": c["isin"], "name": c["name"], "cash": False, "asset": "stock", "symbol": c["symbol"],
             "quantity": 10, "price": 5.0, "currency": "EUR", "value_eur": 50.0, "pnl_pct": 0.0,
             "exposure_eur": {"high_risk": 0.0, "stocks": 50.0, "diversified": 0.0, "safe": 0.0,
                              "unclassified": 0.0}} for c in CASES]
    store.save_snapshot(ws.DAILY_DATE, 50.0 * len(CASES), {"rows": rows, "equity_share": 0.5})
    for c in CASES:
        store.add_transaction(date="2026-01-10", kind="buy", isin=c["isin"], symbol=c["symbol"], name=c["name"],
                              quantity=10, price=5.0, currency="EUR", asset="stock")


def _daily(store: Store) -> None:
    """Every stock is a SELL call of the test daily run, so the overview, daily and security pages show them. The
    daily page's cards follow the brief_action chart inputs, so those hold the six stocks too."""
    # The browser seed's stock keeps its call and suggestion: its security page needs the latest suggestion, and
    # save_suggestions replaces the scope's rows.
    seed_call = {"key": STOCK_ISIN, "name": "Beispiel AG", "action": "SELL", "confidence": 70,
                 "rationale": "Testbegründung", "rule_action": "SELL", "rule_agreement": "agrees",
                 "override_reason": ""}
    calls = [seed_call] + [{"key": c["isin"], "name": c["name"], "action": "SELL", "confidence": 70,
                            "rationale": "Testbegründung", "rule_action": "SELL", "rule_agreement": "agrees",
                            "override_reason": ""} for c in CASES]
    daily = {
        "headline": "Testlauf Tagesbericht", "summary": "Synthetische Zusammenfassung.",
        "market_view": {"stance": "neutral", "confidence": 50, "reasoning": "Testwerte."},
        "risks": ["Testrisiko"], "questions_for_user": ["Testfrage?"], "position_calls": calls,
    }
    store.save_analysis(ws.DAILY_DATE, "daily", SimpleNamespace(model="test-model", data=daily, usage={}),
                        "2026-11-05T08:00:00+01:00")
    store.save_suggestions(ws.DAILY_DATE, "daily", [
        {"key": STOCK_ISIN, "name": "Beispiel AG", "action": "SELL", "confidence": 70, "isin": STOCK_ISIN,
         "symbol": None}] + [
        {"key": c["isin"], "name": c["name"], "action": "SELL", "confidence": 70, "isin": c["isin"],
         "symbol": c["symbol"]} for c in CASES])
    chart_inputs = [{"kind": "brief_action", "key": c["isin"], "position": i,
                     "data": {"key": c["isin"], "name": c["name"], "closes": [10.0, 10.5, 11.0],
                              "stops": [9.0, 9.0, 9.5], "dates": ["2026-11-03", "2026-11-04", "2026-11-05"],
                              "today": 11.0, "caption": "Testbeschriftung"}}
                    for i, c in enumerate(CASES)]
    store.save_chart_inputs(ws.DAILY_DATE, "daily", chart_inputs)


def _issue_ideas(store: Store) -> None:
    """The issue page lists its newsletter picks, new ideas and position calls, not the dispo list: the six stocks
    are new ideas of the test issue, and the test issue's pick "Testpick" stays as it is in the seed."""
    data = {
        "headline": "Testausgabe", "summary": "Synthetische Ausgabe.", "newsletter_summary": ["Punkt eins"],
        "market_view": {"stance": "cautious", "confidence": 40, "reasoning": "Test."}, "position_calls": [],
        "new_ideas": [{"key": c["isin"], "name": c["name"], "action": "WATCH", "confidence": 55,
                       "rationale": "Testidee"} for c in CASES],
        "newsletter_picks": [{"key": "name:testpick", "name": "Testpick", "action": "SELL", "confidence": 60,
                              "rationale": "Testpick-Begründung", "verdict": "confirmed"}],
    }
    store.save_analysis(ws.ISSUE_RUN, "issue", SimpleNamespace(model="test-model", data=data, usage={}),
                        "2026-05-30T09:00:00+02:00")
    items = [{"key": c["isin"], "name": c["name"], "action": "WATCH", "confidence": 55, "isin": c["isin"],
              "symbol": c["symbol"]} for c in CASES]
    items.append({"key": "name:testpick", "name": "Testpick", "action": "SELL", "confidence": 60,
                  "isin": None, "symbol": None, "newsletter_rec": "K"})
    store.save_suggestions(ws.ISSUE_RUN, f"issue:{ws.ISSUE_KEY}", items)
