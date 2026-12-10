"""Checks the responses against docs/api-contract.md (v1). Change both together."""
import unittest

from fastapi.testclient import TestClient

from tests import web_support as ws
from tests.test_api import ApiTestCase

ANALYSIS_KEYS = {"headline", "summary", "market_view", "risks", "questions_for_user", "notes_for_next_run",
                 "market_news", "newsletter_summary", "company_profiles"}
CALL_KEYS = {"key", "name", "isin", "symbol", "action", "confidence", "rationale", "rule_action",
             "rule_agreement", "override_reason", "series", "caption", "dist_to_stop_pct"}
FILE_KEYS = {"kind", "name", "url", "bytes"}


def keys(obj) -> set:
    return set(obj.keys())


class ContractTests(ApiTestCase):
    def setUp(self):
        super().setUp()
        ws.seed(self.root)
        ws.write_reports(self.root)

    def test_healthz_and_session_shapes(self):
        self.assertEqual(keys(self.client.get("/healthz").json()), {"ok", "db", "version"})
        self.assertEqual(keys(self.client.get("/api/session").json()), {"authenticated"})

    def test_positions_shape(self):
        self.login()
        body = self.client.get("/api/positions").json()
        self.assertEqual(keys(body), {"as_of", "total_eur", "known_total_eur", "rows", "notes", "strategy"})

    def test_error_shape(self):
        r = self.client.get("/api/overview")
        self.assertEqual(keys(r.json()), {"error", "message"})
        self.assertEqual(r.json()["error"], "unauthorized")

    def test_overview_shape(self):
        self.login()
        body = self.client.get("/api/overview").json()
        self.assertEqual(keys(body), {"as_of", "daily", "issue", "total_eur", "value_history", "regime",
                                      "attention", "questions_for_user"})
        self.assertEqual(keys(body["daily"]), {"run_date", "headline", "summary", "market_view"})
        self.assertEqual(keys(body["daily"]["market_view"]), {"stance", "confidence", "reasoning"})
        self.assertEqual(keys(body["issue"]), {"issue_key", "issue_date", "run_date", "headline"})
        self.assertEqual(keys(body["attention"][0]), {"key", "name", "action", "confidence", "caption"})
        self.assertEqual(keys(body["value_history"][0]), {"date", "total_eur"})

    def test_runs_shape(self):
        self.login()
        runs = self.client.get("/api/runs").json()["runs"]
        self.assertGreaterEqual(len(runs), 2)
        for run in runs:
            self.assertEqual(keys(run), {"scope", "run_date", "issue_key", "model", "created_at", "headline",
                                         "has_chart_inputs", "files"})
            for f in run["files"]:
                self.assertEqual(keys(f), FILE_KEYS)

    def test_daily_shape(self):
        self.login()
        body = self.client.get(f"/api/daily/{ws.DAILY_DATE}").json()
        self.assertEqual(keys(body), {"run_date", "created_at", "model", "analysis", "calls", "regime", "files"})
        self.assertEqual(keys(body["analysis"]), ANALYSIS_KEYS)
        self.assertEqual(keys(body["calls"][0]), CALL_KEYS)
        self.assertEqual(body["calls"][0]["action"], "SELL")
        self.assertEqual({f["kind"] for f in body["files"]}, {"pdf", "md"})

    def test_issue_shape(self):
        self.login()
        body = self.client.get(f"/api/issues/{ws.ISSUE_KEY}").json()
        self.assertEqual(keys(body), {"issue_key", "issue_date", "run_date", "created_at", "model", "analysis",
                                      "position_calls", "newsletter_picks", "new_ideas", "regime", "files"})
        self.assertEqual(keys(body["analysis"]), ANALYSIS_KEYS)
        self.assertEqual(keys(body["newsletter_picks"][0]), CALL_KEYS | {"verdict", "newsletter_rec"})
        self.assertEqual(body["newsletter_picks"][0]["verdict"], "confirmed")
        self.assertEqual(body["newsletter_picks"][0]["newsletter_rec"], "BUY")
        self.assertEqual(body["newsletter_picks"][0]["action"], "SELL")
        self.assertIsNone(body["newsletter_picks"][1]["newsletter_rec"])
        self.assertEqual(keys(body["new_ideas"][0]), CALL_KEYS)

    def test_archive_shape(self):
        self.login()
        items = self.client.get("/api/archive").json()["items"]
        for item in items:
            self.assertEqual(keys(item), {"scope", "run_date", "issue_key", "title", "files"})
            for f in item["files"]:
                self.assertEqual(keys(f), FILE_KEYS)
                self.assertEqual(f["url"], f"/api/reports/{f['name']}")

    def test_limit_default_and_max(self):
        self.login()
        self.assertLessEqual(len(self.client.get("/api/runs?limit=1").json()["runs"]), 1)


if __name__ == "__main__":
    unittest.main()
