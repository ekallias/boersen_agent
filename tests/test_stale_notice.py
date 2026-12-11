"""The stale-data notice on the Overview and Positions pages (#81) with generated data only. The seeded daily run
is Thursday 5 Nov 2026 at 08:00; "today" is patched so the page sees a fixed day."""
import unittest
from datetime import date
from unittest import mock

from fastapi.testclient import TestClient

from tests import web_support as ws

NOTICE_OLD = "Data is 5 days old. The latest run is from 5 Nov 2026, 08:00. Figures may be out of date."


def on(day: date):
    return mock.patch("boersen_agent.web.pages._today", return_value=day)


class StaleNoticePageTests(unittest.TestCase):
    def setUp(self):
        self.root = ws.make_root()
        self.addCleanup(ws.cleanup, self.root)
        ws.seed(self.root)
        self.client = TestClient(ws.make_app(self.root))
        r = self.client.post("/api/login", json={"password": ws.PASSWORD})
        self.assertEqual(r.status_code, 200)

    def get(self, path, day):
        with on(day):
            r = self.client.get(path)
        self.assertEqual(r.status_code, 200, path)
        return r.text

    def test_old_run_shows_the_notice_under_the_title_on_both_pages(self):
        for path, title in [("/", "<h1>Overview</h1>"), ("/positions", "<h1>Positions</h1>")]:
            with self.subTest(path=path):
                html = self.get(path, date(2026, 11, 10))  # Tuesday: Fri, Mon, Tue are three trading days
                self.assertIn(NOTICE_OLD, html)
                self.assertIn('class="notice stale"', html)
                self.assertLess(html.index(title), html.index(NOTICE_OLD))

    def test_old_run_keeps_the_data_on_the_page(self):
        html = self.get("/", date(2026, 11, 10))
        self.assertIn("Testlauf Tagesbericht", html)
        self.assertIn("Beispiel AG", html)
        html = self.get("/positions", date(2026, 11, 10))
        self.assertIn("Snapshot", html)

    def test_fresh_run_shows_no_notice(self):
        for path in ["/", "/positions"]:
            with self.subTest(path=path):
                html = self.get(path, date(2026, 11, 6))  # Friday: no trading day after the Thursday run yet
                self.assertNotIn("Figures may be out of date", html)
                self.assertNotIn("notice stale", html)

    def test_thursday_run_is_stale_from_monday(self):
        html = self.get("/", date(2026, 11, 9))  # Friday and Monday are two trading days after Thursday
        self.assertIn("Data is 4 days old.", html)

    def test_no_daily_run_shows_no_notice(self):
        root = ws.make_root()
        self.addCleanup(ws.cleanup, root)
        client = TestClient(ws.make_app(root))
        client.post("/api/login", json={"password": ws.PASSWORD})
        with on(date(2026, 11, 10)):
            html = client.get("/").text
        self.assertNotIn("Figures may be out of date", html)


if __name__ == "__main__":
    unittest.main()
