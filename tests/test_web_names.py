"""Broker-style security names read as the report prints them (issue #45). Synthetic data only."""
from types import SimpleNamespace

from boersen_agent.store import Store
from tests import web_support as ws
from tests.test_api import ApiTestCase

BROKER = "MUSTERWERK AG NAMENS-AKTIEN O.N."   # nice_name() -> "Musterwerk AG"
TIDY = "Musterwerk AG"
PLAIN = "Beispiel AG"                          # nice_name() leaves it unchanged
HOLDING_KEY = "DE0000000001"
PLAIN_KEY = "DE0000000009"
PICK_KEY = "name:testpick"


def holding(key, name, value):
    return {"key": key, "name": name, "cash": False, "asset": "stock", "symbol": None, "quantity": 10,
            "price": value / 10, "currency": "EUR", "value_eur": value, "pnl_pct": 0.0,
            "exposure_eur": {"high_risk": 0.0, "stocks": value, "diversified": 0.0, "safe": 0.0,
                             "unclassified": 0.0}}


class BrokerNameTests(ApiTestCase):
    def setUp(self):
        super().setUp()
        ws.seed(self.root)
        store = Store(self.root / "data" / "agent.db")
        daily = {"headline": "Testlauf Tagesbericht", "summary": "Synthetische Zusammenfassung.",
                 "position_calls": [{"key": HOLDING_KEY, "name": BROKER, "action": "SELL", "confidence": 70,
                                     "rationale": "Testbegründung", "rule_action": "SELL",
                                     "rule_agreement": "agrees", "override_reason": ""}]}
        store.save_analysis(ws.DAILY_DATE, "daily", SimpleNamespace(model="test-model", data=daily, usage={}),
                            "2026-11-05T08:00:00+01:00")
        store.save_suggestions(ws.DAILY_DATE, "daily", [
            {"key": HOLDING_KEY, "name": BROKER, "action": "SELL", "confidence": 70,
             "isin": "DE0000000001", "symbol": None},
            {"key": PLAIN_KEY, "name": PLAIN, "action": "SELL", "confidence": 55,
             "isin": "DE0000000009", "symbol": None}])
        store.save_snapshot(ws.DAILY_DATE, 1000.0, {"rows": [
            holding(HOLDING_KEY, BROKER, 500.0), holding(PLAIN_KEY, PLAIN, 500.0)]})
        issue = {"headline": "Testausgabe", "summary": "Synthetische Ausgabe.", "position_calls": [],
                 "new_ideas": [],
                 "newsletter_picks": [{"key": PICK_KEY, "name": BROKER, "action": "SELL", "confidence": 60,
                                       "rationale": "Testpick-Begründung", "verdict": "confirmed"}]}
        store.save_analysis(ws.ISSUE_RUN, f"issue:{ws.ISSUE_KEY}",
                            SimpleNamespace(model="test-model", data=issue, usage={}), "2026-05-30T09:00:00+02:00")
        store.save_suggestions(ws.ISSUE_RUN, f"issue:{ws.ISSUE_KEY}", [
            {"key": PICK_KEY, "name": BROKER, "action": "SELL", "confidence": 60, "isin": None, "symbol": None}])
        store.close()

    def stored_name(self, run_date, scope, key):
        store = Store(self.root / "data" / "agent.db")
        try:
            return store.db.execute("SELECT name FROM suggestions WHERE run_date=? AND scope=? AND key=?",
                                    (run_date, scope, key)).fetchone()[0]
        finally:
            store.close()

    def test_positions_rows_and_overview_attention_show_the_tidy_name(self):
        self.login()
        rows = {r["key"]: r for r in self.client.get("/api/positions").json()["rows"]}
        self.assertEqual(rows[HOLDING_KEY]["name"], TIDY)
        self.assertEqual(rows[PLAIN_KEY]["name"], PLAIN)
        self.assertEqual(rows[HOLDING_KEY]["key"], HOLDING_KEY)
        attention = {a["key"]: a["name"] for a in self.client.get("/api/overview").json()["attention"]}
        self.assertEqual(attention[HOLDING_KEY], TIDY)

    def test_calls_of_daily_issue_and_security_show_the_tidy_name(self):
        self.login()
        calls = {c["key"]: c["name"] for c in self.client.get(f"/api/daily/{ws.DAILY_DATE}").json()["calls"]}
        self.assertEqual(calls[HOLDING_KEY], TIDY)
        picks = self.client.get(f"/api/issues/{ws.ISSUE_KEY}").json()["newsletter_picks"]
        self.assertEqual(picks[0]["name"], TIDY)
        self.assertEqual(picks[0]["key"], PICK_KEY)
        security = self.client.get(f"/api/securities/{HOLDING_KEY}").json()
        self.assertEqual(security["call"]["name"], TIDY)
        self.assertEqual(security["call"]["key"], HOLDING_KEY)

    def test_pages_show_the_tidy_name_and_keep_the_links(self):
        self.login()
        pages = {
            "/positions": TIDY, "/": TIDY, f"/daily/{ws.DAILY_DATE}": TIDY,
            f"/issues/{ws.ISSUE_KEY}": TIDY, f"/securities/{HOLDING_KEY}": TIDY,
        }
        for path, expected in pages.items():
            text = self.client.get(path).text
            self.assertIn(expected, text, path)
            self.assertNotIn(BROKER, text, path)
        positions = self.client.get("/positions").text
        self.assertIn(f'href="/securities/{HOLDING_KEY}"', positions)
        self.assertIn(PLAIN, positions)

    def test_stored_names_are_not_rewritten(self):
        self.login()
        self.client.get("/api/positions")
        self.client.get(f"/api/daily/{ws.DAILY_DATE}")
        self.client.get(f"/api/issues/{ws.ISSUE_KEY}")
        self.assertEqual(self.stored_name(ws.DAILY_DATE, "daily", HOLDING_KEY), BROKER)
        self.assertEqual(self.stored_name(ws.ISSUE_RUN, f"issue:{ws.ISSUE_KEY}", PICK_KEY), BROKER)


if __name__ == "__main__":
    import unittest
    unittest.main()
