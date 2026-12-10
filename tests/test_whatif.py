"""Strategy what-if (phase 3c): display only, checked against the latest snapshot."""
import unittest

from fastapi.testclient import TestClient

from boersen_agent.store import Store
from tests import web_support as ws
from tests.test_positions import ROWS, all_unpriced_rows, unpriced_bond_rows


class WhatIfTestCase(unittest.TestCase):
    def setUp(self):
        self.root = ws.make_root()
        self.addCleanup(ws.cleanup, self.root)
        self.client = TestClient(ws.make_app(self.root))
        ws.seed(self.root)
        store = Store(self.root / "data" / "agent.db")
        store.save_snapshot(ws.DAILY_DATE, 1000.0, {"rows": ROWS, "equity_share": 0.5})
        store.close()
        self.client.post("/login", data={"password": ws.PASSWORD})


class WhatIfApiTests(WhatIfTestCase):
    def test_requires_a_session(self):
        fresh = TestClient(ws.make_app(self.root))
        self.assertEqual(fresh.get("/api/strategy/whatif?stocks=50&bonds=30&cash=20").status_code, 401)

    def test_compares_targets_with_actual_asset_classes(self):
        body = self.client.get("/api/strategy/whatif?stocks=50&bonds=20&cash=30").json()
        self.assertEqual(body["as_of"], ws.DAILY_DATE)
        self.assertEqual(body["actual_pct"], {"stocks": 50.0, "bonds": 20.0, "cash": 10.0, "funds": 20.0})
        self.assertEqual(body["delta_pct"], {"stocks": 0.0, "bonds": 0.0, "cash": 20.0})
        self.assertEqual(body["target_pct"], {"stocks": 50.0, "bonds": 20.0, "cash": 30.0})

    def test_targets_must_add_up_to_100(self):
        r = self.client.get("/api/strategy/whatif?stocks=50&bonds=30&cash=10")
        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.json()["error"], "bad_request")

    def test_negative_targets_are_400(self):
        r = self.client.get("/api/strategy/whatif?stocks=120&bonds=-10&cash=-10")
        self.assertEqual(r.status_code, 400)

    def test_missing_or_non_numeric_inputs_are_400(self):
        self.assertEqual(self.client.get("/api/strategy/whatif?stocks=50&bonds=50").status_code, 400)
        self.assertEqual(self.client.get("/api/strategy/whatif?stocks=x&bonds=50&cash=50").status_code, 400)

    def test_no_snapshot_gives_no_actual_shares(self):
        fresh_root = ws.make_root()
        self.addCleanup(ws.cleanup, fresh_root)
        Store(fresh_root / "data" / "agent.db").close()
        fresh = TestClient(ws.make_app(fresh_root))
        fresh.post("/login", data={"password": ws.PASSWORD})
        body = fresh.get("/api/strategy/whatif?stocks=50&bonds=30&cash=20").json()
        self.assertIsNone(body["as_of"])
        self.assertIsNone(body["delta_pct"]["stocks"])


class WhatIfIncompleteTests(WhatIfTestCase):
    def save_rows(self, rows, total):
        store = Store(self.root / "data" / "agent.db")
        store.save_snapshot(ws.DAILY_DATE, total, {"rows": rows, "equity_share": 0.5})
        store.close()

    def test_shares_use_the_priced_sum_and_say_so(self):
        self.save_rows(unpriced_bond_rows(), None)
        body = self.client.get("/api/strategy/whatif?stocks=50&bonds=20&cash=30").json()
        self.assertEqual(body["actual_pct"], {"stocks": 62.5, "bonds": 0.0, "cash": 12.5, "funds": 25.0})
        self.assertEqual(body["notes"][0], "Incomplete: no price for Testanleihe. "
                                           "The total and the shares cover the priced holdings only.")

    def test_no_priced_holding_gives_no_shares_and_no_error(self):
        self.save_rows(all_unpriced_rows(), None)
        r = self.client.get("/api/strategy/whatif?stocks=50&bonds=20&cash=30")
        self.assertEqual(r.status_code, 200)
        self.assertTrue(all(v is None for v in r.json()["actual_pct"].values()))


class WhatIfPageTests(WhatIfTestCase):
    def test_form_shows_the_comparison(self):
        r = self.client.get("/positions?stocks=50&bonds=20&cash=30")
        self.assertEqual(r.status_code, 200)
        self.assertIn("What-if", r.text)
        self.assertIn("+20.0 pts", r.text)

    def test_invalid_inputs_show_a_message(self):
        r = self.client.get("/positions?stocks=50&bonds=30&cash=5")
        self.assertIn("must add up to 100", r.text)
        r = self.client.get("/positions?stocks=abc&bonds=30&cash=70")
        self.assertIn("Enter numbers for all three.", r.text)

    def test_page_without_inputs_has_no_comparison(self):
        self.assertNotIn("+", self.client.get("/positions").text.split("Strategy what-if")[1].split("</form>")[1])


if __name__ == "__main__":
    unittest.main()
