"""Checks the responses against docs/api-contract.md (v1). Change both together."""
import unittest

from fastapi.testclient import TestClient

from boersen_agent.web.stocks import rs_key
from tests import rules_only_support as rs
from tests import web_support as ws
from tests.test_api import ApiTestCase
from tests.test_stocks import DISPO_LIST, LIST_700, NEW_DATE, NEW_KEY, seed_stocks

ANALYSIS_KEYS = {"headline", "summary", "market_view", "risks", "questions_for_user", "notes_for_next_run",
                 "market_news", "newsletter_summary", "company_profiles"}
CALL_KEYS = {"key", "name", "isin", "symbol", "action", "confidence", "source", "rationale", "rule_action",
             "rule_agreement", "override_reason", "series", "caption", "dist_to_stop_pct", "stop_broken", "breach_weeks_ago"}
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
        self.assertEqual(keys(body), {"as_of", "total_eur", "known_total_eur", "calls_run_date", "rules_only", "rows",
                                      "notes", "counts", "summary", "strategy", "concentration"})
        self.assertEqual(keys(body["counts"]), {"all", "stock", "fund", "bond", "cash"})
        self.assertEqual(keys(body["summary"]), {"positions", "largest_weight", "nearest_stop", "stops_all_broken", "calls_open"})
        self.assertEqual(keys(body["summary"]["calls_open"]), {"SELL", "REDUCE", "REVIEW", "BUY"})

    def test_security_has_the_newsletter_stock_field_null_without_a_certain_match(self):
        # #95: additive `stock` field, { key, name } or null.
        self.login()
        body = self.client.get("/api/securities/DE0000000001").json()
        self.assertIn("stock", body)
        self.assertIsNone(body["stock"])

    def test_error_shape(self):
        r = self.client.get("/api/overview")
        self.assertEqual(keys(r.json()), {"error", "message"})
        self.assertEqual(r.json()["error"], "unauthorized")

    def test_overview_shape(self):
        self.login()
        body = self.client.get("/api/overview").json()
        self.assertEqual(keys(body), {"as_of", "latest_run", "daily", "issue", "total_eur", "value_history", "regime",
                                      "attention", "questions_for_user", "incomplete", "previous_total", "change",
                                      "needs_action", "regime_summary", "value_history_summary",
                                      "changes", "changes_since", "performance"})
        self.assertEqual(keys(body["needs_action"]), {"count", "by_action"})
        self.assertEqual(keys(body["regime_summary"]), {"positive", "total", "differing"})
        self.assertEqual(keys(body["daily"]), {"run_date", "headline", "summary", "market_view"})
        self.assertEqual(keys(body["daily"]["market_view"]), {"stance", "confidence", "reasoning"})
        self.assertEqual(keys(body["issue"]), {"issue_key", "issue_date", "run_date", "headline"})
        self.assertEqual(keys(body["attention"][0]), {"key", "name", "action", "confidence", "source", "caption",
                                                      "price", "stop", "dist_to_stop_pct", "stop_broken", "breach_weeks_ago"})
        self.assertEqual(keys(body["value_history"][0]), {"date", "total_eur"})

    def test_latest_run_shape_on_a_rules_only_day(self):  # #177
        rs.add_rules_day(self.root, runs=[("run", "2026-11-09T08:00:00", "2026-11-09T08:04:00", 1)])
        self.login()
        body = self.client.get("/api/overview").json()
        self.assertEqual(keys(body["latest_run"]), {"run_date", "run_at", "rules_only"})
        self.assertIs(body["latest_run"]["rules_only"], True)
        positions = self.client.get("/api/positions").json()
        self.assertIs(positions["rules_only"], True)
        self.assertEqual(positions["calls_run_date"], "2026-11-09")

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
                                      "rules_only", "position_calls", "newsletter_picks", "new_ideas", "regime",
                                      "charts", "files"})
        self.assertFalse(body["rules_only"])  # one issue scope on the date: the analysis is its own (#87)
        self.assertEqual(keys(body["charts"]), {"gesamt", "zins", "scatter"})  # no chart data seeded: empty (#66)
        self.assertEqual(body["charts"], {"gesamt": [], "zins": [], "scatter": None})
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
            want = {"scope", "run_date", "issue_key", "title", "files"}
            self.assertEqual(keys(item), want | {"page"} if item["scope"] == "daily" else want)  # #224
            for f in item["files"]:
                self.assertEqual(keys(f), FILE_KEYS)
                self.assertEqual(f["url"], f"/api/reports/{f['name']}")

    def test_limit_default_and_max(self):
        self.login()
        self.assertLessEqual(len(self.client.get("/api/runs?limit=1").json()["runs"]), 1)


class StocksContractTests(ApiTestCase):
    """Stock view (#30): GET /api/stocks and GET /api/stocks/{key}, shapes as in docs/api-contract.md."""
    ITEM_KEYS = {"key", "name", "isin", "sector", "lists"}
    DETAIL_KEYS = {"key", "issue_key", "issue_date", "name", "isin", "dispo", "universe", "call", "calculated_rs"}
    DISPO_KEYS = {"list", "sector", "rec", "rec_date", "rec_price", "price_in_issue", "kgv", "stop_9m"}
    UNIVERSE_KEYS = {"list", "list_rank", "rs", "ht", "kuv", "kbv"}
    CALCULATED_RS_KEYS = {"value", "as_of", "symbol", "reason"}  # #161

    def setUp(self):
        super().setUp()
        seed_stocks(self.root)

    def test_stocks_list_shape(self):
        self.login()
        body = self.client.get("/api/stocks").json()
        self.assertEqual(keys(body), {"issue_key", "issue_date", "q", "list", "list_options", "items"})
        self.assertEqual(body["issue_key"], NEW_KEY)
        self.assertEqual(body["issue_date"], NEW_DATE)
        self.assertEqual(keys(body["list_options"][0]), {"value", "label"})
        self.assertGreater(len(body["items"]), 0)
        for item in body["items"]:
            self.assertEqual(keys(item), self.ITEM_KEYS)
            self.assertIsInstance(item["lists"], list)

    def test_stocks_filter_params_are_echoed(self):
        self.login()
        body = self.client.get(f"/api/stocks?q=beispiel&list={DISPO_LIST}").json()
        self.assertEqual(body["q"], "beispiel")
        self.assertEqual(body["list"], DISPO_LIST)
        self.assertEqual([i["key"] for i in body["items"]], ["DE0000000001"])

    def test_stock_detail_shape_for_dispo_stock(self):
        self.login()
        body = self.client.get("/api/stocks/DE0000000001").json()
        self.assertEqual(keys(body), self.DETAIL_KEYS)
        self.assertEqual(keys(body["dispo"]), self.DISPO_KEYS)
        self.assertEqual(keys(body["universe"]), self.UNIVERSE_KEYS)
        self.assertEqual(keys(body["calculated_rs"]), self.CALCULATED_RS_KEYS)
        # #161: no stored symbol for this stock, so no value and a reason; value is null whenever reason is set
        self.assertEqual(body["calculated_rs"], {"value": None, "as_of": None, "symbol": None,
                                                 "reason": "short_history"})

    def test_stock_detail_shape_for_rs_only_stock(self):
        self.login()
        key = rs_key(LIST_700, "Nur RS SE")
        body = self.client.get(f"/api/stocks/{key}").json()
        self.assertEqual(keys(body), self.DETAIL_KEYS)
        self.assertIsNone(body["isin"])
        self.assertIsNone(body["dispo"])
        self.assertEqual(keys(body["universe"]), self.UNIVERSE_KEYS)
        self.assertEqual(keys(body["calculated_rs"]), self.CALCULATED_RS_KEYS)

    def test_stock_detail_unknown_key_is_not_found(self):
        self.login()
        r = self.client.get("/api/stocks/DE9999999999")
        self.assert_error(r, 404, "not_found")

    def test_stocks_require_session(self):
        self.assert_error(self.client.get("/api/stocks"), 401, "unauthorized")
        self.assert_error(self.client.get("/api/stocks/DE0000000001"), 401, "unauthorized")


if __name__ == "__main__":
    unittest.main()
