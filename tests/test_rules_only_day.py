"""A rules-only day (#177): the latest daily run has no AI analysis. The seeded AI day is Thursday 5 Nov 2026; the
rules-only run is Monday 9 Nov 2026 with a different rules call (REVIEW, not SELL). Generated data only; the
market strip gets an empty stub, so nothing touches the network."""
import unittest
from types import SimpleNamespace

from fastapi.testclient import TestClient

from boersen_agent.store import Store
from tests import rules_only_support as rs
from tests import web_support as ws

BANNER = "Rules only today."
RULES_RUN = [("run", "2026-11-09T08:00:00", "2026-11-09T08:04:00", 1)]
AI_DAY_LABEL = "5 Nov 2026"
RULES_DAY_LABEL = "9 Nov 2026"


class RulesOnlyDayTests(unittest.TestCase):
    def setUp(self):
        self.root = ws.make_root()
        self.addCleanup(ws.cleanup, self.root)
        ws.seed(self.root)
        rs.add_rules_day(self.root, runs=RULES_RUN)
        self.client = TestClient(ws.make_app(self.root))
        rs.login(self.client)

    def api(self, path):
        with rs.no_provider():
            r = self.client.get(path)
        self.assertEqual(r.status_code, 200, path)
        return r.json()

    def page(self, path):
        with rs.no_provider():
            r = self.client.get(path)
        self.assertEqual(r.status_code, 200, path)
        return r.text

    def test_latest_run_is_the_rules_day_with_its_recorded_start(self):
        self.assertEqual(self.api("/api/overview")["latest_run"],
                         {"run_date": "2026-11-09", "run_at": "2026-11-09T08:00:00", "rules_only": True})

    def test_attention_shows_the_rules_call_not_the_older_ai_call(self):
        attention = self.api("/api/overview")["attention"]
        self.assertEqual(len(attention), 1)
        self.assertEqual(attention[0]["action"], "REVIEW")
        self.assertEqual(attention[0]["source"], "rules")
        self.assertEqual(attention[0]["confidence"], 40)

    def test_daily_brief_and_questions_stay_on_the_ai_day(self):
        body = self.api("/api/overview")
        self.assertEqual(body["daily"]["run_date"], "2026-11-05")
        self.assertEqual(body["daily"]["headline"], "Testlauf Tagesbericht")
        self.assertEqual(body["questions_for_user"], ["Testfrage?"])

    def test_positions_show_the_rules_run_with_the_rules_call(self):
        body = self.api("/api/positions")
        self.assertTrue(body["rules_only"])
        self.assertEqual(body["calls_run_date"], "2026-11-09")
        row = body["rows"][0]
        self.assertEqual((row["action"], row["source"]), ("REVIEW", "rules"))

    def test_overview_page_shows_the_banner_and_the_ai_day_for_the_brief(self):
        html = self.page("/")
        self.assertIn(BANNER, html)
        self.assertIn('class="notice rules-only"', html)
        self.assertIn(RULES_DAY_LABEL, html)
        self.assertIn(f"AI analysis of {AI_DAY_LABEL}", html)
        self.assertIn("Testlauf Tagesbericht", html)

    def test_positions_page_shows_the_banner(self):
        html = self.page("/positions")
        self.assertIn('class="notice rules-only"', html)
        self.assertIn("has no AI analysis", html)

    def test_same_day_ai_analysis_clears_the_banner(self):
        store = Store(self.root / "data" / "agent.db")
        store.save_analysis("2026-11-09", "daily", SimpleNamespace(
            model="test-model", data={"headline": "KI am Montag", "summary": "", "market_view": {},
                                      "questions_for_user": [], "position_calls": [{
                                          "key": rs.KEY, "name": "Beispiel AG", "action": "HOLD",
                                          "confidence": 60, "rationale": "Test", "rule_action": "REVIEW",
                                          "rule_agreement": "differs", "override_reason": "Test"}]},
            usage={}), "2026-11-09T09:00:00+01:00")
        store.close()
        latest = self.api("/api/overview")["latest_run"]
        self.assertEqual(latest, {"run_date": "2026-11-09", "run_at": "2026-11-09T09:00:00+01:00",
                                  "rules_only": False})
        self.assertNotIn(BANNER, self.page("/"))


class SameDateRerunTests(unittest.TestCase):
    """A rerun without AI on the AI day keeps the analysis, so the day is not rules-only."""

    def setUp(self):
        self.root = ws.make_root()
        self.addCleanup(ws.cleanup, self.root)
        ws.seed(self.root)
        rs.add_rules_day(self.root, run_date=ws.DAILY_DATE, action="REVIEW", confidence=40)
        self.client = TestClient(ws.make_app(self.root))
        rs.login(self.client)

    def test_rerun_on_the_ai_day_shows_no_banner_and_keeps_the_ai_call(self):
        with rs.no_provider():
            body = self.client.get("/api/overview").json()
            html = self.client.get("/").text
        self.assertFalse(body["latest_run"]["rules_only"])
        self.assertEqual(body["attention"][0]["source"], "ai")
        self.assertEqual(body["attention"][0]["action"], "SELL")
        self.assertNotIn(BANNER, html)


class NoAiAtAllTests(unittest.TestCase):
    """The database has only rules-only runs: no analysis anywhere."""

    def setUp(self):
        self.root = ws.make_root()
        self.addCleanup(ws.cleanup, self.root)
        rs.add_rules_day(self.root, runs=RULES_RUN)
        self.client = TestClient(ws.make_app(self.root))
        rs.login(self.client)

    def test_overview_has_no_brief_and_no_questions(self):
        with rs.no_provider():
            body = self.client.get("/api/overview").json()
            html = self.client.get("/").text
        self.assertIsNone(body["daily"])
        self.assertEqual(body["questions_for_user"], [])
        self.assertTrue(body["latest_run"]["rules_only"])
        self.assertEqual(body["attention"][0]["source"], "rules")
        self.assertIn(BANNER, html)
        self.assertIn("No AI analysis yet.", html)
        self.assertNotIn("No run yet", html)

    def test_run_time_comes_from_the_runs_table(self):
        with rs.no_provider():
            latest = self.client.get("/api/overview").json()["latest_run"]
        self.assertEqual(latest["run_at"], "2026-11-09T08:00:00")


class RunTimeWithoutRecordTests(unittest.TestCase):
    """No runs row for the rules-only day: the run time is the date alone, never a guessed time."""

    def setUp(self):
        self.root = ws.make_root()
        self.addCleanup(ws.cleanup, self.root)
        rs.add_rules_day(self.root)
        self.client = TestClient(ws.make_app(self.root))
        rs.login(self.client)

    def test_run_at_is_none_and_the_page_shows_the_date_only(self):
        with rs.no_provider():
            latest = self.client.get("/api/overview").json()["latest_run"]
            html = self.client.get("/").text
        self.assertEqual(latest, {"run_date": "2026-11-09", "run_at": None, "rules_only": True})
        self.assertIn(RULES_DAY_LABEL, html)
        self.assertNotIn("08:00", html)


if __name__ == "__main__":
    unittest.main()
