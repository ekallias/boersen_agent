"""Shared fixtures for the rules-only day tests (#177): a later daily run without AI on top of the seeded AI day.
Generated data only. The market strip never reaches a provider: the fetch is replaced by an empty stub."""
from contextlib import contextmanager
from unittest import mock

from boersen_agent.store import Store
from tests import web_support as ws

RULES_DATE = "2026-11-09"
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
