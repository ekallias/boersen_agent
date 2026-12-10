"""Shared by the browser tests and tools/screenshots.py: the web view on 127.0.0.1 with generated data (#37).

Synthetic data only. Needs uvicorn (requirements.txt); the browser itself comes from Playwright
(requirements-dev.txt), which is imported only by the callers.
"""
import socket
import threading
import time

import uvicorn

from boersen_agent.store import Store
from tests import web_support as ws
from tests.test_web_charts import brief_action

CHART_DATES = ["2026-10-02", "2026-10-09", "2026-10-16"]
# Every page of the web view that a signed-in user can open, with the path to use for it.
SIGNED_IN_PAGES = [
    ("overview", "/"),
    ("daily", f"/daily/{ws.DAILY_DATE}"),
    ("issue", f"/issues/{ws.ISSUE_KEY}"),
    ("archive", "/archive"),
    ("positions", "/positions"),
    ("security", "/securities/DE0000000001"),
    ("stocks", "/stocks"),
]


def seed_all(root) -> None:
    """Generated data for every page: the web_support seed, its reports, and one price chart."""
    ws.seed(root)
    ws.write_reports(root)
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
