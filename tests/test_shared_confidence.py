"""One action and confidence per security and run (issue #71): the AI call when the run has one, else the rules
value of that run. Overview, Positions, the security card and its History, and the daily page all show it.
Synthetic data only: the rules value and the AI value differ on purpose."""
import unittest
from types import SimpleNamespace

from fastapi.testclient import TestClient

from boersen_agent.store import Store
from boersen_agent.web.api import picked
from tests import web_support as ws

AI_KEY = "DE0000000001"      # daily run: AI SELL 70, rules REVIEW 40
RULES_KEY = "LU0000000002"   # daily run: no AI call, rules SELL 55
NEWER_ISSUE = "2026-12-01"   # newsletter issue run, newer than the daily run: AI BUY 65, rules HOLD 50
OLDER_DAILY = "2026-11-04"   # older daily run with no AI call: rules REVIEW 30
ISSUE_SCOPE = f"issue:{ws.ISSUE_KEY}"

ROWS = [
    {"key": AI_KEY, "name": "Beispiel AG", "cash": False, "asset": "stock", "symbol": "BSP.DE",
     "quantity": 10, "price": 50.0, "currency": "EUR", "value_eur": 500.0, "pnl_pct": 1.0,
     "exposure_eur": {"high_risk": 0.0, "stocks": 500.0, "diversified": 0.0, "safe": 0.0, "unclassified": 0.0}},
    {"key": RULES_KEY, "name": "Testfonds", "cash": False, "asset": "fund", "symbol": None,
     "quantity": 4, "price": 50.0, "currency": "EUR", "value_eur": 200.0, "pnl_pct": -3.0,
     "exposure_eur": {"high_risk": 0.0, "stocks": 0.0, "diversified": 0.0, "safe": 0.0, "unclassified": 200.0}},
]


def suggestion(key, name, action, confidence):
    return {"key": key, "name": name, "action": action, "confidence": confidence, "isin": None, "symbol": None}


class PickedRuleTests(unittest.TestCase):
    def test_ai_call_wins_over_the_rules_value(self):
        self.assertEqual(picked({"action": "SELL", "confidence": 70}, {"action": "REVIEW", "confidence": 40}),
                         {"action": "SELL", "confidence": 70, "source": "ai"})

    def test_no_ai_call_gives_the_rules_value(self):
        self.assertEqual(picked(None, {"action": "REVIEW", "confidence": 40}),
                         {"action": "REVIEW", "confidence": 40, "source": "rules"})

    def test_neither_gives_nothing(self):
        self.assertEqual(picked(None, None), {"action": None, "confidence": None, "source": None})


class SharedConfidenceTests(unittest.TestCase):
    def setUp(self):
        self.root = ws.make_root()
        self.addCleanup(ws.cleanup, self.root)
        ws.seed(self.root)  # daily run with an AI SELL 70 for AI_KEY; issue run from 2026-05-30
        store = Store(self.root / "data" / "agent.db")
        # Daily run: rules disagree with the AI call for AI_KEY; RULES_KEY has no AI call in this run.
        store.save_suggestions(ws.DAILY_DATE, "daily", [
            suggestion(AI_KEY, "Beispiel AG", "REVIEW", 40),
            suggestion(RULES_KEY, "Testfonds", "SELL", 55)])
        store.save_snapshot(ws.DAILY_DATE, 1000.0, {"rows": ROWS, "equity_share": 0.5})
        # Older daily run with rules only (no analysis stored for it).
        store.save_suggestions(OLDER_DAILY, "daily", [suggestion(AI_KEY, "Beispiel AG", "REVIEW", 30)])
        # Newsletter issue run newer than the daily run.
        store.save_analysis(NEWER_ISSUE, "issue", SimpleNamespace(model="test-model", usage={}, data={
            "headline": "Neue Testausgabe", "summary": "Synthetisch.",
            "position_calls": [{"key": AI_KEY, "name": "Beispiel AG", "action": "BUY", "confidence": 65,
                                "rationale": "Testbegründung", "rule_action": "HOLD"}]}),
            "2026-12-01T09:00:00+01:00")
        store.save_suggestions(NEWER_ISSUE, ISSUE_SCOPE, [suggestion(AI_KEY, "Beispiel AG", "HOLD", 50)])
        store.close()
        self.client = TestClient(ws.make_app(self.root))
        r = self.client.post("/api/login", json={"password": ws.PASSWORD})
        self.assertEqual(r.status_code, 200, r.text)

    def test_overview_attention_shows_the_ai_value_and_the_rules_value_without_an_ai_call(self):
        attention = {a["key"]: a for a in self.client.get("/api/overview").json()["attention"]}
        self.assertEqual(set(attention), {AI_KEY, RULES_KEY})  # which securities are listed is unchanged
        self.assertEqual((attention[AI_KEY]["action"], attention[AI_KEY]["confidence"], attention[AI_KEY]["source"]),
                         ("SELL", 70, "ai"))
        self.assertEqual((attention[RULES_KEY]["action"], attention[RULES_KEY]["confidence"],
                          attention[RULES_KEY]["source"]), ("SELL", 55, "rules"))

    def test_positions_shows_the_ai_value_and_names_the_daily_date_of_its_calls(self):
        body = self.client.get("/api/positions").json()
        rows = {r["key"]: r for r in body["rows"]}
        self.assertEqual((rows[AI_KEY]["action"], rows[AI_KEY]["confidence"], rows[AI_KEY]["source"]),
                         ("SELL", 70, "ai"))
        self.assertEqual((rows[RULES_KEY]["action"], rows[RULES_KEY]["confidence"], rows[RULES_KEY]["source"]),
                         ("SELL", 55, "rules"))
        self.assertEqual(body["calls_run_date"], ws.DAILY_DATE)
        self.assertIn(f"Calls from the daily brief of {ws.DAILY_DATE}.", body["notes"])
        self.assertIn(f"Calls from the daily brief of {ws.DAILY_DATE}", self.client.get("/positions").text)

    def test_security_card_uses_the_newest_run_and_names_it(self):
        body = self.client.get(f"/api/securities/{AI_KEY}").json()
        self.assertEqual(body["run"], {"run_date": NEWER_ISSUE, "scope": ISSUE_SCOPE})
        self.assertEqual((body["call"]["action"], body["call"]["confidence"], body["call"]["source"]),
                         ("BUY", 65, "ai"))
        self.assertIn(f"Latest run {NEWER_ISSUE} ({ISSUE_SCOPE})", self.client.get(f"/securities/{AI_KEY}").text)

    def test_history_gives_the_picked_call_per_run_with_the_rules_value_beside_it(self):
        history = self.client.get(f"/api/securities/{AI_KEY}").json()["history"]
        self.assertEqual([(h["run_date"], h["scope"]) for h in history],
                         [(NEWER_ISSUE, ISSUE_SCOPE), (ws.DAILY_DATE, "daily"), (OLDER_DAILY, "daily")])
        newest, daily, older = history
        self.assertEqual(set(newest), {"run_date", "scope", "action", "confidence", "source",
                                       "rules_action", "rules_confidence", "label"})
        self.assertEqual((newest["action"], newest["confidence"], newest["rules_action"],
                          newest["rules_confidence"], newest["label"]), ("BUY", 65, "HOLD", 50, ""))
        self.assertEqual((daily["action"], daily["confidence"], daily["source"], daily["rules_action"],
                          daily["rules_confidence"], daily["label"]), ("SELL", 70, "ai", "REVIEW", 40, ""))
        self.assertEqual((older["action"], older["confidence"], older["source"], older["label"]),
                         ("REVIEW", 30, "rules", "rules only"))

    def test_security_page_has_the_rules_column_and_marks_the_rules_only_run(self):
        html = self.client.get(f"/securities/{AI_KEY}").text
        self.assertIn("<th>Rules said</th>", html)
        self.assertIn("rules only", html)

    def test_daily_page_card_uses_the_ai_value(self):
        calls = self.client.get(f"/api/daily/{ws.DAILY_DATE}").json()["calls"]
        call = next(c for c in calls if c["key"] == AI_KEY)
        self.assertEqual((call["action"], call["confidence"], call["source"]), ("SELL", 70, "ai"))
        self.assertEqual(call["rule_action"], "SELL")  # the stored AI call's own rule_action, unchanged


class SharedIssueDateTests(unittest.TestCase):
    """Two newsletter issues analysed on one date share one stored analysis (it is stored per date). The AI call
    in it cannot be tied to one issue, so neither issue row may show it: both show their own rules value."""
    SHARED_DATE = "2026-12-02"
    FIRST = "issue:2026-22"
    SECOND = "issue:2026-23"

    def setUp(self):
        self.root = ws.make_root()
        self.addCleanup(ws.cleanup, self.root)
        ws.seed(self.root)
        store = Store(self.root / "data" / "agent.db")
        store.save_analysis(self.SHARED_DATE, "issue", SimpleNamespace(model="test-model", usage={}, data={
            "headline": "Geteilte Analyse", "summary": "Synthetisch.",
            "position_calls": [{"key": AI_KEY, "name": "Beispiel AG", "action": "BUY", "confidence": 65,
                                "rationale": "Testbegründung", "rule_action": "HOLD"}]}),
            "2026-12-02T09:00:00+01:00")
        store.save_suggestions(self.SHARED_DATE, self.FIRST, [suggestion(AI_KEY, "Beispiel AG", "HOLD", 50)])
        store.save_suggestions(self.SHARED_DATE, self.SECOND, [suggestion(AI_KEY, "Beispiel AG", "SELL", 45)])
        store.close()
        self.client = TestClient(ws.make_app(self.root))
        r = self.client.post("/api/login", json={"password": ws.PASSWORD})
        self.assertEqual(r.status_code, 200, r.text)

    def test_issue_rows_sharing_a_date_show_their_rules_value_and_not_the_shared_ai_call(self):
        history = self.client.get(f"/api/securities/{AI_KEY}").json()["history"]
        shared = {h["scope"]: h for h in history if h["run_date"] == self.SHARED_DATE}
        self.assertEqual(set(shared), {self.FIRST, self.SECOND})
        self.assertEqual((shared[self.FIRST]["action"], shared[self.FIRST]["confidence"],
                          shared[self.FIRST]["source"], shared[self.FIRST]["label"]), ("HOLD", 50, "rules", "rules only"))
        self.assertEqual((shared[self.SECOND]["action"], shared[self.SECOND]["confidence"],
                          shared[self.SECOND]["source"], shared[self.SECOND]["label"]), ("SELL", 45, "rules", "rules only"))

    def test_a_date_with_one_issue_scope_keeps_its_ai_call(self):
        store = Store(self.root / "data" / "agent.db")
        store.save_analysis(ws.DAILY_DATE, "issue", SimpleNamespace(model="test-model", usage={}, data={
            "position_calls": [{"key": AI_KEY, "name": "Beispiel AG", "action": "BUY", "confidence": 60,
                                "rationale": "Test", "rule_action": "HOLD"}]}), "2026-11-05T09:00:00+01:00")
        store.save_suggestions(ws.DAILY_DATE, ISSUE_SCOPE, [suggestion(AI_KEY, "Beispiel AG", "HOLD", 50)])
        store.close()
        history = self.client.get(f"/api/securities/{AI_KEY}").json()["history"]
        row = next(h for h in history if h["run_date"] == ws.DAILY_DATE and h["scope"] == f"issue:{ws.ISSUE_KEY}")
        self.assertEqual((row["action"], row["confidence"], row["source"], row["label"]), ("BUY", 60, "ai", ""))


if __name__ == "__main__":
    unittest.main()
