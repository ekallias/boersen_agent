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
    """Only an old single-date row (scope `issue`) is stored on the shared date: no issue on it may use it (#179)."""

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


OWN_FIRST = ("Erste Analyse", "first-model", "2026-12-02T09:00:00+01:00")    # headline, model, created_at
OWN_SECOND = ("Zweite Analyse", "second-model", "2026-12-02T10:00:00+01:00")


class OwnRowsBase(unittest.TestCase):
    """Two issues on one date, each with the suggestions of its own run. `own` lists the issues that have their own
    stored analysis (#179); the others have none."""
    own = {}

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
        for key, (headline, model, created_at) in ((FIRST, OWN_FIRST), (SECOND, OWN_SECOND)):
            if key in self.own:
                store.save_analysis(SHARED_RUN, f"issue:{key}", SimpleNamespace(
                    model=model, usage={}, data={"headline": headline, "summary": "Synthetisch.",
                                                 "position_calls": []}), created_at)
        store.close()
        ws.write_reports(self.root)
        self.client = TestClient(ws.make_app(self.root))
        r = self.client.post("/api/login", json={"password": ws.PASSWORD})
        self.assertEqual(r.status_code, 200, r.text)


class SharedDateOwnRows(OwnRowsBase):
    own = {FIRST, SECOND}

    def test_overview_shows_the_latest_issue_with_its_own_headline(self):
        issue = self.client.get("/api/overview").json()["issue"]
        self.assertEqual((issue["issue_key"], issue["headline"]), (SECOND, OWN_SECOND[0]))
        self.assertEqual(issue["run_date"], SHARED_RUN)

    def test_runs_show_each_issue_with_its_own_headline_model_and_time(self):
        runs = {r["issue_key"]: r for r in self.client.get("/api/runs?scope=issue").json()["runs"]}
        self.assertEqual(set(runs), {FIRST, SECOND})
        for key, own, other in ((FIRST, OWN_FIRST, OWN_SECOND), (SECOND, OWN_SECOND, OWN_FIRST)):
            self.assertEqual((runs[key]["headline"], runs[key]["model"], runs[key]["created_at"]), own)
            self.assertEqual(runs[key]["run_date"], SHARED_RUN)
            self.assertNotIn(other[0], json.dumps(runs[key], ensure_ascii=False))

    def test_runs_list_the_newer_analysis_first(self):
        keys = [r["issue_key"] for r in self.client.get("/api/runs?scope=issue").json()["runs"]]
        self.assertEqual(keys, [SECOND, FIRST])


class SharedDateOneOwnRow(OwnRowsBase):
    """FIRST has its own analysis on the shared date, SECOND has none (its run had no AI text or was never analysed)."""
    own = {FIRST}

    def test_overview_latest_issue_without_its_own_analysis_has_no_headline(self):
        issue = self.client.get("/api/overview").json()["issue"]
        self.assertEqual((issue["issue_key"], issue["headline"]), (SECOND, None))
        self.assertNotIn(OWN_FIRST[0], json.dumps(issue, ensure_ascii=False))

    def test_runs_keep_the_issue_without_its_own_analysis_with_a_small_limit(self):
        runs = self.client.get("/api/runs?scope=issue&limit=2").json()["runs"]
        by_key = {r["issue_key"]: r for r in runs}
        self.assertEqual(set(by_key), {FIRST, SECOND})
        self.assertEqual((by_key[FIRST]["headline"], by_key[FIRST]["model"]), (OWN_FIRST[0], OWN_FIRST[1]))
        self.assertEqual((by_key[SECOND]["headline"], by_key[SECOND]["model"], by_key[SECOND]["created_at"]),
                         ("", None, None))
        self.assertEqual(by_key[SECOND]["run_date"], SHARED_RUN)

    def test_a_limit_of_one_keeps_the_issue_without_its_own_analysis(self):
        # sorted by the date's newest issue analysis time, ties by issue date (newer first): SECOND comes first
        runs = self.client.get("/api/runs?scope=issue&limit=1").json()["runs"]
        self.assertEqual([r["issue_key"] for r in runs], [SECOND])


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
