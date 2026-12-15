"""Shared by the browser tests and tools/screenshots.py: the web view on 127.0.0.1 with generated data (#37).

Synthetic data only. Needs uvicorn (requirements.txt); the browser itself comes from Playwright
(requirements-dev.txt), which is imported only by the callers.
"""
import socket
import threading
import time
from types import SimpleNamespace

import uvicorn

from boersen_agent import chart_data
from boersen_agent.store import Store
from tests import web_support as ws
from tests.test_web_charts import brief_action

CHART_DATES = ["2026-10-02", "2026-10-09", "2026-10-16"]
# Generated averages of the daily chart: as long as its closes, the first 10-week point is a gap (#67).
CHART_AVERAGES = {"ma10": [None, 10.2, 10.4], "ma39": [10.1, 10.2, 10.3]}
STOCK_ISIN = "DE0000000001"
# A long one-word name, so that the layout tests see a heading and a table cell that cannot wrap at a space.
LONG_ISIN = "DE0000000005"
LONG_NAME = "Donaudampfschifffahrtsgesellschaftskapitaen AG"
WHATIF_PATH = "/positions?stocks=60&bonds=30&cash=10"
# Every page of the web view that a signed-in user can open, with the path to use for it.
SIGNED_IN_PAGES = [
    ("overview", "/"),
    ("daily", f"/daily/{ws.DAILY_DATE}"),
    ("issue", f"/issues/{ws.ISSUE_KEY}"),
    ("archive", "/archive"),
    ("track-record", "/track-record"),
    ("positions", "/positions"),
    ("positions-whatif", WHATIF_PATH),
    ("security", f"/securities/{STOCK_ISIN}"),
    ("recommendations", "/recommendations"),
    ("stocks", "/stocks"),
    ("stock", f"/stocks/{STOCK_ISIN}"),
    ("stock-long-name", f"/stocks/{LONG_ISIN}"),
    ("settings", "/settings"),  # #132: checked at phone width like the other pages
]
NOT_FOUND_PATH = "/stocks/NOT-A-STOCK"
# The not-found page answers 404 by design, so it is listed apart from SIGNED_IN_PAGES.
NOT_FOUND_PAGE = ("not-found", NOT_FOUND_PATH)
# Position rows in the same shape as the daily snapshot stores them (generated values; they add up to the total).
POSITION_TOTAL = 1150.0
POSITION_ROWS = [
    {"key": STOCK_ISIN, "name": "Beispiel AG", "cash": False, "asset": "stock", "symbol": "BSP.DE",
     "quantity": 10, "price": 50.0, "currency": "EUR", "value_eur": 500.0, "pnl_pct": 12.5,
     "exposure_eur": {"high_risk": 0.0, "stocks": 500.0, "diversified": 0.0, "safe": 0.0, "unclassified": 0.0}},
    {"key": LONG_ISIN, "name": LONG_NAME, "cash": False, "asset": "stock", "symbol": None,
     "quantity": 3, "price": 50.0, "currency": "EUR", "value_eur": 150.0, "pnl_pct": -1.0,
     "exposure_eur": {"high_risk": 0.0, "stocks": 150.0, "diversified": 0.0, "safe": 0.0, "unclassified": 0.0}},
    {"key": "LU0000000002", "name": "Testfonds", "cash": False, "asset": "fund", "symbol": None,
     "quantity": 4, "price": 50.0, "currency": "EUR", "value_eur": 200.0, "pnl_pct": -3.0,
     "exposure_eur": {"high_risk": 0.0, "stocks": 0.0, "diversified": 0.0, "safe": 0.0, "unclassified": 200.0}},
    {"key": "DE0000000003", "name": "Testanleihe", "cash": False, "asset": "bond", "symbol": None,
     "quantity": 2, "price": 100.0, "currency": "EUR", "value_eur": 200.0, "pnl_pct": 0.0,
     "exposure_eur": {"high_risk": 0.0, "stocks": 0.0, "diversified": 0.0, "safe": 200.0, "unclassified": 0.0}},
    {"key": "CASH:EUR", "name": "Cash EUR", "cash": True, "asset": "cash", "value_eur": 100.0,
     "currency": "EUR", "quantity": 100},
]


def seed_lists() -> tuple[list[dict], list[dict]]:
    """The Dispo and RS lists of the test issue: two stocks, the second one with the long name (generated data).
    Returned as new lists, so a caller can add stocks to them before it saves the issue."""
    dispo = [{"isin": STOCK_ISIN, "name": "Beispiel AG", "list": "Dispo", "sector": "Chemie",
              "rec_date": "2026-11-20", "rec_price": 40.5, "price_today": 45.0, "kgv": 12.3,
              "stop_9m": 38.0, "rec": "K"},
             {"isin": LONG_ISIN, "name": LONG_NAME, "list": "Dispo", "sector": "Schifffahrt",
              "rec_date": "2026-11-21", "rec_price": 48.0, "price_today": 50.0, "kgv": 9.1,
              "stop_9m": 44.0, "rec": "H"}]
    universe = [{"list": "700er-Liste", "list_rank": 1, "name": "Beispiel AG", "rs": 88.0, "ht": "H",
                 "kuv": 1.2, "kbv": 2.1},
                {"list": "700er-Liste", "list_rank": 2, "name": LONG_NAME, "rs": 61.0, "ht": "",
                 "kuv": 0.9, "kbv": 1.1}]
    return dispo, universe


def seed_stock(root) -> None:
    """Two stocks of the test issue, in Dispo and in the RS list, so the stock pages have rows (generated data).
    The second one has the long name."""
    dispo, universe = seed_lists()
    issue = SimpleNamespace(
        key=ws.ISSUE_KEY, date="2026-05-29", dashboard={}, depot={}, warnings=[], sectors=[], calls={},
        dispo=dispo, universe=universe,
    )
    store = Store(root / "data" / "agent.db")
    try:
        store.save_issue(issue, None, "2026-05-30T08:00:00+02:00")
    finally:
        store.close()


def seed_all(root) -> None:
    """Generated data for every page: the web_support seed, its reports, two stocks, position rows with
    a total, one price chart (daily) and one on the test issue, and the three charts of the test issue."""
    ws.seed(root)
    ws.write_reports(root)
    seed_stock(root)
    store = Store(root / "data" / "agent.db")
    try:
        # Replaces the empty snapshot of ws.seed for the same day: the positions page then has rows.
        store.save_snapshot(ws.DAILY_DATE, POSITION_TOTAL, {"rows": POSITION_ROWS, "equity_share": 0.5})
        store.save_chart_inputs(ws.DAILY_DATE, "daily", [brief_action(CHART_DATES, CHART_AVERAGES)])
        # The test issue's newsletter pick "Testpick" also gets a price chart on the issue page (#100).
        pick = dict(brief_action(CHART_DATES, CHART_AVERAGES)["data"], key="name:testpick", name="Testpick")
        issue_figs = dict(ws.issue_chart_figs(), stock_series=[pick])
        chart_data.save(store, ws.ISSUE_RUN, f"issue:{ws.ISSUE_KEY}", issue_figs)
    finally:
        store.close()


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class LiveServer:
    """The app served by uvicorn on 127.0.0.1 in a background thread, for the length of a with-block."""

    def __init__(self, app):
        self.port = free_port()
        self.url = f"http://127.0.0.1:{self.port}"
        config = uvicorn.Config(app, host="127.0.0.1", port=self.port, log_level="warning", access_log=False)
        self._server = uvicorn.Server(config)
        self._thread = threading.Thread(target=self._server.run, daemon=True)

    def __enter__(self):
        self._thread.start()
        deadline = time.monotonic() + 15
        while not self._server.started:
            if time.monotonic() > deadline or not self._thread.is_alive():
                raise RuntimeError("the web view did not start on 127.0.0.1")
            time.sleep(0.05)
        return self

    def __exit__(self, *exc):
        self._server.should_exit = True
        self._thread.join(15)
