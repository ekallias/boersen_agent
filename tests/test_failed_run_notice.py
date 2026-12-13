"""The 'Latest run failed' notice (#83) on the Overview and Positions pages, with generated data only. The seeded
daily run is 5 Nov 2026; the run records are written straight into the test database, as the CLI would write them."""
import sqlite3
import unittest

from fastapi.testclient import TestClient

from boersen_agent.web.store_ro import ReadOnlyStore
from tests import rules_only_support as rs
from tests import web_support as ws

NOTICE = "Latest run failed. The run on 10 Dec 2026 did not finish. Showing results from 5 Nov 2026."
PAGES = ["/", "/positions"]


class FailedRunNoticeTests(unittest.TestCase):
    def setUp(self):
        self.root = ws.make_root()
        self.addCleanup(ws.cleanup, self.root)
        ws.seed(self.root)
        self.db = self.root / "data" / "agent.db"
        self.client = TestClient(ws.make_app(self.root))
        r = self.client.post("/api/login", json={"password": ws.PASSWORD})
        self.assertEqual(r.status_code, 200)

    def record(self, command, started, finished, ok):
        con = sqlite3.connect(self.db)
        try:
            con.execute("INSERT INTO runs (command, started_at, finished_at, ok) VALUES (?,?,?,?)",
                        (command, started, finished, ok))
            con.commit()
        finally:
            con.close()

    def failed_run(self):  # not 'fail': that would shadow unittest's TestCase.fail
        self.record("run", "2026-12-10T08:00:00", "2026-12-10T08:03:00", 0)

    def succeed(self):
        self.record("run", "2026-12-11T08:00:00", "2026-12-11T08:04:00", 1)

    def get(self, path):
        r = self.client.get(path)
        self.assertEqual(r.status_code, 200, path)
        return r.text

    def test_failed_latest_run_shows_the_notice_on_both_pages(self):
        self.failed_run()
        for path in PAGES:
            with self.subTest(path=path):
                html = self.get(path)
                self.assertIn(NOTICE, html)
                self.assertIn('class="notice error"', html)

    def test_notice_keeps_the_results_on_the_page(self):
        self.failed_run()
        self.assertIn("Testlauf Tagesbericht", self.get("/"))
        self.assertIn("Snapshot", self.get("/positions"))

    def test_success_after_a_failure_clears_the_notice(self):
        self.failed_run()
        self.succeed()
        for path in PAGES:
            with self.subTest(path=path):
                self.assertNotIn("Latest run failed", self.get(path))

    def test_failure_after_a_success_shows_the_notice(self):
        self.succeed()
        self.failed_run()
        for path in PAGES:
            with self.subTest(path=path):
                self.assertIn(NOTICE, self.get(path))

    def test_no_recorded_run_shows_no_notice(self):
        for path in PAGES:
            with self.subTest(path=path):
                self.assertNotIn("Latest run failed", self.get(path))

    def test_failed_run_without_daily_results_leaves_out_the_second_sentence(self):
        self.failed_run()
        con = sqlite3.connect(self.db)
        try:
            con.execute("DELETE FROM analyses WHERE scope='daily'")
            con.execute("DELETE FROM suggestions WHERE scope='daily'")  # no daily results at all (#177)
            con.commit()
        finally:
            con.close()
        html = self.get("/")
        self.assertIn("Latest run failed. The run on 10 Dec 2026 did not finish.", html)
        self.assertNotIn("Showing results from", html)

    def test_database_without_the_runs_table_shows_no_notice_and_no_error(self):
        con = sqlite3.connect(self.db)
        try:
            con.execute("DROP TABLE runs")
            con.commit()
        finally:
            con.close()
        for path in PAGES:
            with self.subTest(path=path):
                html = self.get(path)
                self.assertNotIn("Latest run failed", html)
                self.assertIn("Testlauf Tagesbericht" if path == "/" else "Snapshot", html)

    def test_missing_database_shows_no_notice(self):
        root = ws.make_root()
        self.addCleanup(ws.cleanup, root)
        client = TestClient(ws.make_app(root))
        client.post("/api/login", json={"password": ws.PASSWORD})
        for path in PAGES:
            with self.subTest(path=path):
                r = client.get(path)
                self.assertEqual(r.status_code, 200)
                self.assertNotIn("Latest run failed", r.text)

    def test_read_only_store_reads_the_newest_record(self):
        self.failed_run()
        self.succeed()
        store = ReadOnlyStore.open(self.db)
        self.addCleanup(store.close)
        self.assertEqual(store.latest_run()["ok"], 1)


class FailedRunAfterRulesDayTests(unittest.TestCase):
    """After a rules-only day (Mon 9 Nov) the results on the page are from 9 Nov, so the notice names that date."""

    def setUp(self):
        self.root = ws.make_root()
        self.addCleanup(ws.cleanup, self.root)
        ws.seed(self.root)
        rs.add_rules_day(self.root)
        self.client = TestClient(ws.make_app(self.root))
        self.assertEqual(self.client.post("/api/login", json={"password": ws.PASSWORD}).status_code, 200)

    def test_notice_names_the_rules_day(self):
        con = sqlite3.connect(self.root / "data" / "agent.db")
        try:
            con.execute("INSERT INTO runs (command, started_at, finished_at, ok) VALUES (?,?,?,?)",
                        ("run", "2026-12-10T08:00:00", "2026-12-10T08:03:00", 0))
            con.commit()
        finally:
            con.close()
        for path in PAGES:
            with self.subTest(path=path):
                with rs.no_provider():
                    r = self.client.get(path)
                self.assertEqual(r.status_code, 200, path)
                self.assertIn("Latest run failed. The run on 10 Dec 2026 did not finish. "
                              "Showing results from 9 Nov 2026.", r.text)


if __name__ == "__main__":
    unittest.main()
