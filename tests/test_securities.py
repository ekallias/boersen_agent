"""Security detail (phase 3b): /api/securities/{key}, the /securities/{key} page, and links from positions."""
import unittest

from fastapi.testclient import TestClient

from boersen_agent.store import Store
from tests import web_support as ws

KEY = "DE0000000001"


class SecurityTestCase(unittest.TestCase):
    def setUp(self):
        self.root = ws.make_root()
        self.addCleanup(ws.cleanup, self.root)
        self.client = TestClient(ws.make_app(self.root))
        ws.seed(self.root)
        self.store_path = self.root / "data" / "agent.db"
        self.client.post("/login", data={"password": ws.PASSWORD})

    def save_daily_suggestion(self, detail_extra):
        store = Store(self.store_path)
        store.save_suggestions(ws.DAILY_DATE, "daily", [{
            "key": KEY, "name": "Beispiel AG", "action": "SELL", "confidence": 70,
            "isin": "DE0000000001", "symbol": None, **detail_extra}])
        store.close()


class SecurityApiTests(SecurityTestCase):
    def test_requires_a_session(self):
        fresh = TestClient(ws.make_app(self.root))
        self.assertEqual(fresh.get(f"/api/securities/{KEY}").status_code, 401)

    def test_unknown_key_is_404(self):
        r = self.client.get("/api/securities/NOPE")
        self.assertEqual(r.status_code, 404)
        self.assertEqual(r.json()["error"], "not_found")

    def test_call_history_and_empty_reasons_from_seed(self):
        body = self.client.get(f"/api/securities/{KEY}").json()
        self.assertEqual(body["call"]["name"], "Beispiel AG")
        self.assertEqual(body["call"]["action"], "SELL")
        self.assertEqual(body["run"], {"run_date": ws.DAILY_DATE, "scope": "daily"})
        self.assertEqual(body["history"], [{"run_date": ws.DAILY_DATE, "scope": "daily", "action": "SELL",
                                             "confidence": 70, "source": "ai", "rules_action": "SELL",
                                             "rules_confidence": 70, "label": ""}])
        self.assertEqual(body["rule_reasons"], [])
        self.assertIsNone(body["universe"])

    def test_reasons_and_universe_come_from_the_stored_detail(self):
        self.save_daily_suggestion({
            "reasons": [{"text": "Testgrund", "marker": "V", "pts": 5}],
            "universe": {"rs": 1.2, "kuv": 3.0, "kbv": 0.8, "list": "DAX", "extra": "dropped"}})
        body = self.client.get(f"/api/securities/{KEY}").json()
        self.assertEqual(body["rule_reasons"], [{"text": "Testgrund"}])
        self.assertEqual(body["universe"], {"rs": 1.2, "kuv": 3.0, "kbv": 0.8, "list": "DAX"})


class SecurityPageTests(SecurityTestCase):
    def test_page_renders_call_and_reasons(self):
        self.save_daily_suggestion({"reasons": [{"text": "Testgrund", "marker": "V", "pts": 5}]})
        r = self.client.get(f"/securities/{KEY}")
        self.assertEqual(r.status_code, 200)
        self.assertIn("Beispiel AG", r.text)
        self.assertIn("Testgrund", r.text)

    def test_unknown_security_page_is_404(self):
        self.assertEqual(self.client.get("/securities/NOPE").status_code, 404)

    def test_page_redirects_without_session(self):
        fresh = TestClient(ws.make_app(self.root))
        r = fresh.get(f"/securities/{KEY}", follow_redirects=False)
        self.assertEqual(r.status_code, 303)

    def test_positions_rows_link_to_the_security(self):
        store = Store(self.store_path)
        store.save_snapshot(ws.DAILY_DATE, 1000.0, {"rows": [{
            "key": KEY, "name": "Beispiel AG", "asset": "stock", "value_eur": 1000.0,
            "exposure_eur": {"stocks": 1000.0}}]})
        store.close()
        self.assertIn(f'href="/securities/{KEY}"', self.client.get("/positions").text)


if __name__ == "__main__":
    unittest.main()
