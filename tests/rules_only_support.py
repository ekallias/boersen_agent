"""Shared fixtures for the rules-only day tests (#177): a later daily run without AI on top of the seeded AI day.
Generated data only. The market strip never reaches a provider: the fetch is replaced by an empty stub."""
from contextlib import contextmanager
from datetime import date
from unittest import mock

from fastapi.testclient import TestClient

from boersen_agent.store import Store
from tests import web_support as ws

RULES_DATE = "2026-11-09"
RULES_RUN = [("run", "2026-11-09T08:00:00", "2026-11-09T08:04:00", 1)]
KEY = "DE0000000001"


def add_rules_day(root, run_date: str = RULES_DATE, action: str = "REVIEW", confidence: int = 40,
                  runs: list[tuple] | None = None) -> None:
    """Save one daily run's suggestions and snapshot, with no analysis: what daily() writes without AI.
    runs: optional (command, started_at, finished_at, ok) rows, as the CLI records them."""
    store = Store(root / "data" / "agent.db")
    try:
        store.save_suggestions(run_date, "daily", [{
            "key": KEY, "name": "Beispiel AG", "action": action, "confidence": confidence, "isin": KEY,
            "symbol": None, "live": {"price": 9.5, "stop": 9.0, "dist_to_stop_pct": 5.5, "stop_broken": False},
        }])
        rows = [{"key": KEY, "name": "Beispiel AG", "asset": "stock", "symbol": None, "quantity": 10.0,
                 "price": 9.5, "currency": "EUR", "value_eur": 95.0, "pnl_pct": 1.0, "exposure_eur": {}}]
        store.save_snapshot(run_date, 1000.0, {"rows": rows})
        for command, started, finished, ok in runs or []:
            store.record_run(command, started, finished, bool(ok))
    finally:
        store.close()


def login(client) -> None:
    r = client.post("/api/login", json={"password": ws.PASSWORD})
    assert r.status_code == 200


@contextmanager
def no_provider():
    """The Overview's market strip gets an empty fetch: no network, no provider."""
    with mock.patch("boersen_agent.web.market_strip.provider_closes", return_value=lambda symbol: []):
        yield


@contextmanager
def fixed_today(day: str = RULES_DATE):
    """The clock of the stale-data notice (pages._today) fixed to one day, so what a page shows does not depend on
    the day the tests run (#225). Default: the rules-only day, 9 Nov 2026."""
    with mock.patch("boersen_agent.web.pages._today", return_value=date.fromisoformat(day)):
        yield


@contextmanager
def rendering(day: str = RULES_DATE):
    """Fixed clock and no provider: what every page or API call of these tests runs inside."""
    with fixed_today(day), no_provider():
        yield


class Site:
    """A throwaway site for one test: generated data, a signed-in client, pages rendered under `rendering()`.
    ai: seed the AI day (Thu 5 Nov 2026). rules: add the rules-only day (Mon 9 Nov 2026) with `action` and `runs`.
    lang: "en" or "de" (the web view's language comes from the config's report language)."""

    def __init__(self, case, *, ai=True, rules=True, action="REVIEW", runs=RULES_RUN, lang="en"):
        from boersen_agent import i18n
        self.root = ws.make_root()
        case.addCleanup(ws.cleanup, self.root)
        case.addCleanup(i18n.set_lang, "en")
        self.case = case
        if ai:
            ws.seed(self.root)
        if rules:
            add_rules_day(self.root, action=action, runs=runs)
        app = ws.make_app(self.root)
        app.state.cfg.report_language = lang
        self.client = TestClient(app)
        login(self.client)

    def get(self, path, day: str = RULES_DATE, status: int = 200):
        with rendering(day):
            r = self.client.get(path)
        self.case.assertEqual(r.status_code, status, path)
        return r

    def page(self, path, day: str = RULES_DATE) -> str:
        return self.get(path, day).text

    def api(self, path, day: str = RULES_DATE):
        return self.get(path, day).json()
