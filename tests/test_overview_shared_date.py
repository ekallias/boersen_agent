"""Issue #93: the overview headline and the run list follow the same shared-date rule as the issue page (#87).
Two newsletter issues analysed on one date share one stored analysis, so neither may show its headline or model
there. One issue on a date keeps both as today. Synthetic data only: no live run, no real database."""
import json
import unittest
from types import SimpleNamespace

from fastapi.testclient import TestClient

from boersen_agent.store import Store
from tests import web_support as ws

SHARED_RUN = "2026-12-02"
FIRST, SECOND = "2026-22", "2026-23"
SHARED_HEADLINE = "Geteilte Analyse Text"
SHARED_MODEL = "shared-test-model"


def suggestion(key, name, action, confidence):
    return {"key": key, "name": name, "action": action, "confidence": confidence,
            "isin": None, "symbol": None, "in_portfolio": False, "newsletter_rec": None}


class SharedDateOverviewAndRuns(unittest.TestCase):
    def setUp(self):
        self.root = ws.make_root()
        self.addCleanup(ws.cleanup, self.root)
        ws.seed(self.root)  # issue 2026-22 with its own analysis on 2026-05-30 ("Testausgabe")
        store = Store(self.root / "data" / "agent.db")
        with store.db:  # a second issue, newer than the first, so the overview's latest issue is this one
            store.db.execute("INSERT INTO issues VALUES (?,?,?,?,?,?,?)",
                             (SECOND, "2026-06-06", None, "2026-06-06T08:00:00+02:00", "{}", "{}", "[]"))
        store.save_suggestions(SHARED_RUN, f"issue:{FIRST}", [suggestion("name:a", "Testwert", "WATCH", 55)])
        store.save_suggestions(SHARED_RUN, f"issue:{SECOND}", [suggestion("name:b", "Testpick", "SELL", 60)])
        store.save_analysis(SHARED_RUN, "issue", SimpleNamespace(model=SHARED_MODEL, usage={}, data={
            "headline": SHARED_HEADLINE, "summary": "Synthetisch.", "position_calls": []}),
            "2026-12-02T09:00:00+01:00")
        store.close()
        ws.write_reports(self.root)  # files of issue 2026-22 (its report pdf)
        self.client = TestClient(ws.make_app(self.root))
        r = self.client.post("/api/login", json={"password": ws.PASSWORD})
        self.assertEqual(r.status_code, 200, r.text)

    def test_overview_shows_no_headline_for_an_issue_on_a_shared_date(self):
        body = self.client.get("/api/overview").json()
        self.assertEqual(body["issue"]["issue_key"], SECOND)
        self.assertIsNone(body["issue"]["headline"])
        self.assertNotIn(SHARED_HEADLINE, json.dumps(body, ensure_ascii=False))

    def test_overview_page_shows_the_issue_and_its_link_without_a_headline(self):
        html = self.client.get("/").text
        self.assertIn(f"Issue {SECOND}", html)
        self.assertIn(f'href="/issues/{SECOND}"', html)
        self.assertNotIn(SHARED_HEADLINE, html)

    def test_runs_list_each_shared_date_issue_with_no_headline_or_model(self):
        runs = self.client.get("/api/runs?scope=issue").json()["runs"]
        by_key = {r["issue_key"]: r for r in runs}
        self.assertEqual(set(by_key), {FIRST, SECOND})
        for key in (FIRST, SECOND):
            self.assertEqual(by_key[key]["headline"], "")
            self.assertIsNone(by_key[key]["model"])
            self.assertIsNone(by_key[key]["created_at"])
            self.assertEqual(by_key[key]["run_date"], SHARED_RUN)
        self.assertNotIn(SHARED_HEADLINE, json.dumps(runs, ensure_ascii=False))
        self.assertNotIn(SHARED_MODEL, json.dumps(runs, ensure_ascii=False))
        first_files = [f["name"] for f in by_key[FIRST]["files"]]
        self.assertIn(f"{FIRST}_newsletter-report.pdf", first_files)

    def test_runs_list_of_all_scopes_keeps_the_daily_run(self):
        runs = self.client.get("/api/runs").json()["runs"]
        self.assertTrue(any(r["scope"] == "daily" for r in runs))
        self.assertTrue(all(r["headline"] == "" for r in runs if r["scope"] == "issue"))


class SingleIssueOverviewAndRunsUnchanged(unittest.TestCase):
    def setUp(self):
        self.root = ws.make_root()
        self.addCleanup(ws.cleanup, self.root)
        ws.seed(self.root)  # one issue scope on its date: the analysis is its own
        self.client = TestClient(ws.make_app(self.root))
        r = self.client.post("/api/login", json={"password": ws.PASSWORD})
        self.assertEqual(r.status_code, 200, r.text)

    def test_overview_keeps_the_headline_of_the_only_issue_on_its_date(self):
        issue = self.client.get("/api/overview").json()["issue"]
        self.assertEqual((issue["issue_key"], issue["headline"]), (ws.ISSUE_KEY, "Testausgabe"))
        self.assertEqual(issue["run_date"], ws.ISSUE_RUN)

    def test_runs_keep_the_headline_and_model_of_the_only_issue_on_its_date(self):
        runs = {r["issue_key"]: r for r in self.client.get("/api/runs?scope=issue").json()["runs"]}
        self.assertEqual(set(runs), {ws.ISSUE_KEY})
        self.assertEqual((runs[ws.ISSUE_KEY]["headline"], runs[ws.ISSUE_KEY]["model"],
                          runs[ws.ISSUE_KEY]["created_at"]),
                         ("Testausgabe", "test-model", "2026-05-30T09:00:00+02:00"))


if __name__ == "__main__":
    unittest.main()
