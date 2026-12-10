"""Positions table (phase 3a): /api/positions, the /positions page, and the strategy shares."""
import unittest

from fastapi.testclient import TestClient

from boersen_agent.store import Store
from tests import web_support as ws

ROWS = [
    {"key": "isin:DE0000000001", "name": "Beispiel AG", "cash": False, "asset": "stock", "symbol": "BSP.DE",
     "quantity": 10, "price": 50.0, "currency": "EUR", "value_eur": 500.0, "pnl_pct": 12.5,
     "exposure_eur": {"high_risk": 0.0, "stocks": 500.0, "diversified": 0.0, "safe": 0.0, "unclassified": 0.0}},
    {"key": "isin:LU0000000002", "name": "Testfonds", "cash": False, "asset": "fund", "symbol": None,
     "quantity": 4, "price": 50.0, "currency": "EUR", "value_eur": 200.0, "pnl_pct": -3.0,
     "exposure_eur": {"high_risk": 0.0, "stocks": 0.0, "diversified": 0.0, "safe": 0.0, "unclassified": 200.0}},
    {"key": "isin:DE0000000003", "name": "Testanleihe", "cash": False, "asset": "bond", "symbol": None,
     "quantity": 2, "price": 100.0, "currency": "EUR", "value_eur": 200.0, "pnl_pct": 0.0,
     "exposure_eur": {"high_risk": 0.0, "stocks": 0.0, "diversified": 0.0, "safe": 200.0, "unclassified": 0.0}},
    {"key": "cash:eur", "name": "Cash EUR", "cash": True, "asset": "cash", "value_eur": 100.0,
     "currency": "EUR", "quantity": 100},
]


class PositionsTestCase(unittest.TestCase):
    def setUp(self):
        self.root = ws.make_root()
        self.addCleanup(ws.cleanup, self.root)
        self.client = TestClient(ws.make_app(self.root))

    def seed_snapshot(self, rows=ROWS, total=1000.0):
        ws.seed(self.root)
        store = Store(self.root / "data" / "agent.db")
        store.save_snapshot(ws.DAILY_DATE, total, {"rows": rows, "equity_share": 0.5})
        store.close()
        self.client.post("/login", data={"password": ws.PASSWORD})


class PositionsApiTests(PositionsTestCase):
    def test_requires_a_session(self):
        self.seed_snapshot()
        fresh = TestClient(ws.make_app(self.root))
        self.assertEqual(fresh.get("/api/positions").status_code, 401)

    def test_rows_carry_weight_call_and_isin(self):
        self.seed_snapshot()
        body = self.client.get("/api/positions").json()
        self.assertEqual(body["as_of"], ws.DAILY_DATE)
        self.assertEqual(body["total_eur"], 1000.0)
        by_name = {r["name"]: r for r in body["rows"]}
        self.assertEqual(by_name["Beispiel AG"]["weight_pct"], 50.0)
        self.assertEqual(by_name["Beispiel AG"]["isin"], "DE0000000001")
        self.assertEqual(by_name["Beispiel AG"]["action"], "SELL")
        self.assertEqual(by_name["Beispiel AG"]["confidence"], 70)
        self.assertIsNone(by_name["Testfonds"]["action"])
        self.assertEqual(by_name["Cash EUR"]["asset"], "cash")

    def test_asset_filter_narrows_rows_but_keeps_weights(self):
        self.seed_snapshot()
        body = self.client.get("/api/positions?asset=bond").json()
        self.assertEqual([r["name"] for r in body["rows"]], ["Testanleihe"])
        self.assertEqual(body["rows"][0]["weight_pct"], 20.0)

    def test_unknown_asset_is_400(self):
        self.seed_snapshot()
        r = self.client.get("/api/positions?asset=gold")
        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.json()["error"], "bad_request")

    def test_strategy_shares_sum_exposures_and_show_targets(self):
        self.seed_snapshot()
        strategy = self.client.get("/api/positions").json()["strategy"]
        actual = strategy["actual_pct"]
        self.assertEqual(actual["stocks"], 50.0)
        self.assertEqual(actual["unclassified"], 20.0)
        self.assertEqual(actual["safe"], 30.0)   # bond 200 + cash 100
        self.assertEqual(actual["high_risk"], 0.0)
        self.assertEqual(strategy["target_pct"], {"high_risk": 10.0, "stocks": 40.0, "diversified": 0.0,
                                                  "safe": 50.0, "unclassified": 0.0})

    def test_no_snapshot_gives_an_empty_table(self):
        Store(self.root / "data" / "agent.db").close()  # schema only: no snapshot, no analysis
        fresh = TestClient(ws.make_app(self.root))
        fresh.post("/login", data={"password": ws.PASSWORD})
        body = fresh.get("/api/positions").json()
        self.assertEqual(body["rows"], [])
        self.assertIsNone(body["as_of"])

    def test_snapshot_without_rows_says_so(self):
        self.seed_snapshot(rows=[])
        body = self.client.get("/api/positions").json()
        self.assertEqual(body["rows"], [])
        self.assertIn("no position rows", " ".join(body["notes"]))


class PositionsPageTests(PositionsTestCase):
    def test_page_redirects_without_session(self):
        self.seed_snapshot()
        fresh = TestClient(ws.make_app(self.root))
        r = fresh.get("/positions", follow_redirects=False)
        self.assertEqual(r.status_code, 303)
        self.assertEqual(r.headers["location"], "/login")

    def test_page_lists_positions_and_strategy(self):
        self.seed_snapshot()
        r = self.client.get("/positions")
        self.assertEqual(r.status_code, 200)
        self.assertIn("Beispiel AG", r.text)
        self.assertIn("Strategy", r.text)

    def test_asset_page_filters_and_unknown_value_shows_all(self):
        self.seed_snapshot()
        only_bonds = self.client.get("/positions?asset=bond").text
        self.assertIn("Testanleihe", only_bonds)
        self.assertNotIn("Beispiel AG", only_bonds)
        everything = self.client.get("/positions?asset=gold").text
        self.assertIn("Beispiel AG", everything)

    def test_nav_links_to_positions(self):
        self.seed_snapshot()
        self.assertIn('href="/positions"', self.client.get("/").text)


if __name__ == "__main__":
    unittest.main()
