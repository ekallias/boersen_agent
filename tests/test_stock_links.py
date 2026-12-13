"""Stock names link to their security page (#95): the daily and issue pages, the security page's Newsletter data
link, and the additive `stock` field of the security API. Generated data only (tests/web_support)."""
import re
import unittest
from unittest import mock

from fastapi.testclient import TestClient

from boersen_agent.store import Store
from boersen_agent.web.stocks import newsletter_stock
from tests import web_support as ws

ENTRIES = "boersen_agent.web.stocks._entries"
LATEST_ISSUE = "boersen_agent.web.stocks._issue"


def chart_for(key: str, name: str) -> dict:
    data = {"key": key, "name": name, "closes": [10.0, 10.5, 11.0], "stops": [9.0, 9.0, 9.5],
            "dates": [ws.DAILY_DATE, "2026-11-04", "2026-11-03"], "today": 11.2, "caption": "Testbeschriftung"}
    return {"kind": "brief_action", "key": key, "position": 0, "data": data}


class StockLinkTestCase(unittest.TestCase):
    def setUp(self):
        self.root = ws.make_root()
        self.addCleanup(ws.cleanup, self.root)
        ws.seed(self.root)
        ws.write_reports(self.root)
        self.client = TestClient(ws.make_app(self.root))
        self.client.post("/login", data={"password": ws.PASSWORD})

    def store(self):
        return Store(self.root / "data" / "agent.db")

    def newsletter_entry(self, key: str, name: str, isin: str | None = None) -> dict:
        return {"key": key, "name": name, "isin": isin, "sector": None, "lists": ["700er-Liste"],
                "dispo": None, "rs": None}


class DailyAndIssueLinkTests(StockLinkTestCase):
    def test_daily_name_links_to_its_security_page(self):
        text = self.client.get(f"/daily/{ws.DAILY_DATE}").text
        self.assertIn('<a href="/securities/DE0000000001">Beispiel AG</a>', text)

    def test_daily_chart_heading_links_to_the_security_page(self):
        store = self.store()
        store.save_chart_inputs(ws.DAILY_DATE, "daily", [chart_for("DE0000000001", "Beispiel AG")])
        store.close()
        text = self.client.get(f"/daily/{ws.DAILY_DATE}").text
        self.assertIn('<strong><a href="/securities/DE0000000001">Beispiel AG</a></strong>', text)

    def test_issue_names_link_to_their_security_pages_with_the_key_url_encoded(self):
        text = self.client.get(f"/issues/{ws.ISSUE_KEY}").text
        for key, name in [("name:testwert", "Testwert"), ("name:testpick", "Testpick"), ("name:norec", "Ohneempfehlung")]:
            with self.subTest(name=name):
                self.assertIn(f'<a href="/securities/{key.replace(":", "%3A")}">{name}</a>', text)

    def test_a_name_without_a_stored_call_is_plain_text(self):
        store = self.store()
        with store.db:
            store.db.execute("DELETE FROM suggestions WHERE key=?", ("name:norec",))
        store.close()
        text = self.client.get(f"/issues/{ws.ISSUE_KEY}").text
        self.assertRegex(text, r"<td[^>]*>Ohneempfehlung</td>")
        self.assertNotIn('href="/securities/name%3Anorec"', text)

    def test_every_stock_link_on_the_daily_and_issue_pages_opens(self):
        store = self.store()
        store.save_chart_inputs(ws.DAILY_DATE, "daily", [chart_for("DE0000000001", "Beispiel AG")])
        store.close()
        hrefs = set()
        for path in [f"/daily/{ws.DAILY_DATE}", f"/issues/{ws.ISSUE_KEY}"]:
            hrefs |= set(re.findall(r'href="(/securities/[^"]+)"', self.client.get(path).text))
        self.assertTrue(hrefs)
        for href in sorted(hrefs):
            with self.subTest(href=href):
                self.assertNotIn(":", href)  # the key is URL-encoded
                self.assertEqual(self.client.get(href).status_code, 200)


class SecurityNewsletterLinkTests(StockLinkTestCase):
    def test_security_page_links_to_the_newsletter_stock_when_the_match_is_certain(self):
        entries = [self.newsletter_entry("rs-testpick", "Testpick")]
        with mock.patch(ENTRIES, return_value=entries):
            text = self.client.get("/securities/name%3Atestpick").text
            api = self.client.get("/api/securities/name%3Atestpick").json()
        self.assertIn('<a href="/stocks/rs-testpick">Newsletter data</a>', text)
        self.assertEqual(api["stock"], {"key": "rs-testpick", "name": "Testpick"})

    def test_two_candidates_give_no_newsletter_link(self):
        entries = [self.newsletter_entry("rs-a", "Testpick"), self.newsletter_entry("rs-b", "Testpick")]
        with mock.patch(ENTRIES, return_value=entries):
            text = self.client.get("/securities/name%3Atestpick").text
            api = self.client.get("/api/securities/name%3Atestpick").json()
        self.assertNotIn("Newsletter data", text)
        self.assertIsNone(api["stock"])

    def test_a_security_not_in_the_latest_issue_has_no_newsletter_link(self):
        with mock.patch(ENTRIES, return_value=[]):
            text = self.client.get("/securities/DE0000000001").text
            api = self.client.get("/api/securities/DE0000000001").json()
        self.assertNotIn("Newsletter data", text)
        self.assertIn("stock", api)  # the field is always there, null when there is no match
        self.assertIsNone(api["stock"])

    def test_the_stock_page_the_link_points_to_opens(self):
        with mock.patch(ENTRIES, return_value=[self.newsletter_entry("rs-testpick", "Testpick")]):
            self.assertEqual(self.client.get("/api/stocks/rs-testpick").status_code, 200)


class NewsletterStockMatchTests(unittest.TestCase):
    """The match rule on its own, with generated entries: same ISIN, else exact name; only one candidate."""

    def entry(self, key, name, isin=None):
        return {"key": key, "name": name, "isin": isin}

    def match(self, entries, isin, name):
        with mock.patch(LATEST_ISSUE, return_value={"issue_key": "2026-22"}), \
                mock.patch(ENTRIES, return_value=entries):
            return newsletter_stock(None, isin, name)

    def test_the_same_isin_is_the_match(self):
        entries = [self.entry("DE0000000001", "Beispiel AG", "DE0000000001"), self.entry("rs-x", "Andere AG")]
        self.assertEqual(self.match(entries, "DE0000000001", "Beispiel AG")["key"], "DE0000000001")

    def test_without_an_isin_match_an_exact_name_is_the_match(self):
        entries = [self.entry("rs-x", "Testpick")]
        self.assertEqual(self.match(entries, "DE0000000099", "  testpick ")["key"], "rs-x")

    def test_two_entries_with_the_same_isin_give_no_match(self):
        entries = [self.entry("a", "Beispiel AG", "DE0000000001"), self.entry("b", "Beispiel AG", "DE0000000001")]
        self.assertIsNone(self.match(entries, "DE0000000001", "Beispiel AG"))

    def test_two_entries_with_the_same_name_give_no_match(self):
        entries = [self.entry("a", "Testpick"), self.entry("b", "Testpick")]
        self.assertIsNone(self.match(entries, None, "Testpick"))

    def test_no_entries_give_no_match(self):
        self.assertIsNone(self.match([], "DE0000000001", "Beispiel AG"))

    def test_no_issue_gives_no_match(self):
        with mock.patch(LATEST_ISSUE, return_value=None):
            self.assertIsNone(newsletter_stock(None, "DE0000000001", "Beispiel AG"))


if __name__ == "__main__":
    unittest.main()
