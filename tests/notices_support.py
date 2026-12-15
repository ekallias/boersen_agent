"""Generated data for the notice pop-up tests (#269): the seeded daily run (Thursday 5 Nov 2026) with held securities
near their stop. "Today" is patched to the run day, so the stale-data notice is not part of the batch."""
from datetime import date
from unittest import mock

from boersen_agent.store import Store
from tests import web_support as ws

RUN_DAY = date(2026, 11, 5)


def today():
    return mock.patch("boersen_agent.web.pages._today", return_value=RUN_DAY)


def held(key, name, **live):
    base = {"price": 100.0, "stop": 99.0, "dist_to_stop_pct": 1.0}
    base.update(live)
    return {"key": key, "name": name, "action": "HOLD", "confidence": 50, "isin": None, "symbol": None,
            "in_portfolio": True, "live": base}


def seed_notices(root, names=("Alpha", "Beta", "Gamma")):
    """The web seed plus one near-stop notice per name (ids near-stop:N<i>:2026-W45, in the order of the names)."""
    ws.seed(root)
    store = Store(root / "data" / "agent.db")
    try:
        store.save_suggestions(ws.DAILY_DATE, "daily", [held(f"N{i:02d}", name) for i, name in enumerate(names)])
    finally:
        store.close()
