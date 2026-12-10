"""Shared by the browser tests and tools/screenshots.py: the web view on 127.0.0.1 with generated data (#37).

Synthetic data only. Needs uvicorn (requirements.txt); the browser itself comes from Playwright
(requirements-dev.txt), which is imported only by the callers.
"""
import socket
import threading
import time
from types import SimpleNamespace

import uvicorn

from boersen_agent.store import Store
from tests import web_support as ws
from tests.test_web_charts import brief_action

CHART_DATES = ["2026-10-02", "2026-10-09", "2026-10-16"]
STOCK_ISIN = "DE0000000001"
# Every page of the web view that a signed-in user can open, with the path to use for it.
SIGNED_IN_PAGES = [
    ("overview", "/"),
    ("daily", f"/daily/{ws.DAILY_DATE}"),
    ("issue", f"/issues/{ws.ISSUE_KEY}"),
    ("archive", "/archive"),
    ("positions", "/positions"),
    ("security", f"/securities/{STOCK_ISIN}"),
    ("stocks", "/stocks"),
    ("stock", f"/stocks/{STOCK_ISIN}"),
]


def seed_stock(root) -> None:
    """One stock of the test issue, in Dispo and in the RS list, so the stock pages have a row (generated data)."""
    issue = SimpleNamespace(
        key=ws.ISSUE_KEY, date="2026-05-29", dashboard={}, depot={}, warnings=[], sectors=[], calls={},
        dispo=[{"isin": STOCK_ISIN, "name": "Beispiel AG", "list": "Dispo", "sector": "Chemie",
                "rec_date": "2026-11-20", "rec_price": 40.5, "price_today": 45.0, "kgv": 12.3,
                "stop_9m": 38.0, "rec": "K"}],
        universe=[{"list": "700er-Liste", "list_rank": 1, "name": "Beispiel AG", "rs": 88.0, "ht": "H",
                   "kuv": 1.2, "kbv": 2.1}],
    )
    store = Store(root / "data" / "agent.db")
    try:
        store.save_issue(issue, None, "2026-05-30T08:00:00+02:00")
    finally:
        store.close()


def seed_all(root) -> None:
    """Generated data for every page: the web_support seed, its reports, a stock, and one price chart."""
    ws.seed(root)
    ws.write_reports(root)
    seed_stock(root)
    store = Store(root / "data" / "agent.db")
    try:
        store.save_chart_inputs(ws.DAILY_DATE, "daily", [brief_action(CHART_DATES)])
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
