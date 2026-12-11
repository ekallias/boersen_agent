"""Issue #101: /api/runs sorts newest first by run date, then by time. On a shared date the issues sort by the time of
the date's stored analysis, but that time is never returned. Equal times go by issue date, then issue key. Synthetic
data only: no live run, no real database."""
import json
import unittest
from types import SimpleNamespace

from fastapi.testclient import TestClient

from boersen_agent.store import Store
from tests import web_support as ws

SHARED_RUN = "2026-12-02"
FIRST, SECOND, THIRD = "2026-22", "2026-23", "2026-24"  # issue dates 2026-05-29, 2026-06-06, 2026-06-06
SHARED_ANALYSIS_AT = "2026-12-02T09:00:00+01:00"
SHARED_HEADLINE = "Geteilte Analyse Text"
SHARED_MODEL = "shared-test-model"


def suggestion(key):
    return {"key": key, "name": "Testwert", "action": "WATCH", "confidence": 55,
            "isin": None, "symbol": None, "in_portfolio": False, "newsletter_rec": None}


class RunsSortOrderTests(unittest.TestCase):
    def setUp(self):
        self.root = ws.make_root()
        self.addCleanup(ws.cleanup, self.root)
        ws.seed(self.root)  # issue 2026-22 with its own analysis on 2026-05-30, daily run 2026-11-05
        self.store = Store(self.root / "data" / "agent.db")
        self.addCleanup(self.store.close)
        with self.store.db:  # a second issue on the same printed date as THIRD, and one newer than FIRST
            self.store.db.execute("INSERT INTO issues VALUES (?,?,?,?,?,?,?)",
                                  (SECOND, "2026-06-06", None, "2026-06-06T08:00:00+02:00", "{}", "{}", "[]"))
        self.store.save_suggestions(SHARED_RUN, f"issue:{FIRST}", [suggestion("name:a")])
        self.store.save_suggestions(SHARED_RUN, f"issue:{SECOND}", [suggestion("name:b")])
        self.store.save_analysis(SHARED_RUN, "issue", SimpleNamespace(model=SHARED_MODEL, usage={}, data={
            "headline": SHARED_HEADLINE, "summary": "Synthetisch.", "position_calls": []}), SHARED_ANALYSIS_AT)
        self.client = TestClient(ws.make_app(self.root))
        r = self.client.post("/api/login", json={"password": ws.PASSWORD})
        self.assertEqual(r.status_code, 200, r.text)

    def save_daily(self, created_at):
        self.store.save_analysis(SHARED_RUN, "daily", SimpleNamespace(
            model="daily-test-model", usage={}, data={"headline": "Taeglicher Lauf", "position_calls": []}), created_at)

    def runs(self, query=""):
        return self.client.get(f"/api/runs{query}").json()["runs"]

    def shared_order(self, runs):
        """(scope, issue_key) of the entries on the shared date, in the order returned."""
        return [(r["scope"], r["issue_key"]) for r in runs if r["run_date"] == SHARED_RUN]

    def test_issues_come_first_when_their_stored_analysis_is_later_than_the_daily_run(self):
        self.save_daily("2026-12-02T07:00:00+01:00")
        self.assertEqual(self.shared_order(self.runs()),
                         [("issue", SECOND), ("issue", FIRST), ("daily", None)])

    def test_a_small_limit_no_longer_cuts_the_issues_before_the_daily_run(self):
        self.save_daily("2026-12-02T07:00:00+01:00")
        runs = self.runs("?limit=2")
        self.assertEqual(self.shared_order(runs), [("issue", SECOND), ("issue", FIRST)])

    def test_daily_run_stays_first_when_it_is_later_than_the_stored_analysis(self):
        self.save_daily("2026-12-02T10:00:00+01:00")
        self.assertEqual(self.shared_order(self.runs()),
                         [("daily", None), ("issue", SECOND), ("issue", FIRST)])

    def test_equal_times_go_by_issue_date_then_issue_key_newest_first(self):
        self.save_daily("2026-12-02T07:00:00+01:00")
        with self.store.db:
            self.store.db.execute("INSERT INTO issues VALUES (?,?,?,?,?,?,?)",
                                  (THIRD, "2026-06-06", None, "2026-06-06T08:00:00+02:00", "{}", "{}", "[]"))
        self.store.save_suggestions(SHARED_RUN, f"issue:{THIRD}", [suggestion("name:c")])
        # SECOND and THIRD share the issue date; THIRD has the larger key, so it comes first.
        self.assertEqual(self.shared_order(self.runs()),
                         [("issue", THIRD), ("issue", SECOND), ("issue", FIRST), ("daily", None)])

    def test_shared_date_issues_keep_null_fields_and_the_stored_time_never_appears(self):
        self.save_daily("2026-12-02T07:00:00+01:00")
        runs = [r for r in self.runs() if r["scope"] == "issue" and r["run_date"] == SHARED_RUN]
        self.assertEqual(len(runs), 2)
        for r in runs:
            self.assertEqual(r["headline"], "")
            self.assertIsNone(r["model"])
            self.assertIsNone(r["created_at"])
        text = json.dumps(self.runs(), ensure_ascii=False)
        self.assertNotIn(SHARED_ANALYSIS_AT, text)
        self.assertNotIn(SHARED_HEADLINE, text)
        self.assertNotIn(SHARED_MODEL, text)

    def test_dates_without_a_shared_issue_keep_their_order(self):
        self.save_daily("2026-12-02T07:00:00+01:00")
        run_dates = [r["run_date"] for r in self.runs()]
        self.assertEqual(run_dates, sorted(run_dates, reverse=True))
        self.assertEqual(run_dates[-1], ws.DAILY_DATE)  # the older daily run comes last


if __name__ == "__main__":
    unittest.main()
