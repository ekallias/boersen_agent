"""The main navigation (#294): the Trades item between Stocks and Archive, its current state on the trade pages, the
other items' current state unchanged, and the navy left border of the rules-only notice in the stylesheet.
Generated data only, in throwaway folders; nothing touches data/agent.db.
"""
import re
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

from boersen_agent.portfolio import record_trade
from boersen_agent.store import Store
from boersen_agent.web import market_strip, pages
from tests import web_support as ws

ISIN = "DE0000000001"
TODAY = date(2026, 11, 12)
NEW_BUY = {"kind": "buy", "security": "new", "isin": "DE0000000009", "symbol": "NEU.DE", "name": "Neuwert",
           "quantity": "3", "price": "10", "currency": "EUR", "fee": "1", "date": "2026-10-02"}
CSS = Path(__file__).resolve().parent.parent / "boersen_agent" / "web" / "static" / "app.css"
ITEMS = ["Overview", "Positions", "Recommendations", "Stocks", "Trades", "Archive", "Track record", "Settings"]
PAGES_WITH_NAV = ["/", "/positions", "/recommendations", "/stocks", "/trades", "/archive", "/track-record", "/settings"]


def nav_links(html: str) -> list[tuple[str, str, str]]:
    """(href, attributes, label) of each item in the main navigation."""
    nav = re.search(r"<nav aria-label=\"[^\"]*\">(.*?)</nav>", html, re.S).group(1)
    return re.findall(r'<a href="([^"]+)"([^>]*)>([^<]+)</a>', nav)


def current_labels(html: str) -> list[str]:
    return [label for _, attrs, label in nav_links(html) if "aria-current" in attrs]


def rules_for(css: str, selector: str) -> str:
    """The declarations of the first rule whose selector is exactly `selector`."""
    match = re.search(re.escape(selector) + r"\s*\{([^}]*)\}", css)
    return match.group(1) if match else ""


class NavTests(unittest.TestCase):
    def setUp(self):
        self.root = ws.make_root()
        self.addCleanup(ws.cleanup, self.root)
        ws.seed(self.root)
        store = Store(self.root / "data" / "agent.db")
        record_trade(store, "buy", 10, 5, "EUR", date(2026, 11, 5), isin=ISIN, symbol="TST.DE", name="Testwert",
                     when="2026-10-01")
        store.close()
        # the Overview renders the market strip: a made-up fetch, never a provider
        patches = [mock.patch.object(pages, "_today", return_value=TODAY),
                   mock.patch.object(market_strip, "provider_closes",
                                     lambda cfg: (lambda symbol: [("2026-11-09", 100.0), ("2026-11-10", 101.0)]))]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)
        self.client = TestClient(ws.make_app(self.root))
        self.client.post("/login", data={"password": ws.PASSWORD})

    def edit_path(self) -> str:
        """The edit link of the generated buy, read from the trades list."""
        return re.search(r'href="(/trades/edit/\d+)"', self.client.get("/trades").text).group(1)

    def test_trades_sits_between_stocks_and_archive_on_every_page(self):
        for path in PAGES_WITH_NAV:
            with self.subTest(path=path):
                links = nav_links(self.client.get(path).text)
                self.assertEqual([label for _, _, label in links], ITEMS)
                href = [h for h, _, label in links if label == "Trades"]
                self.assertEqual(href, ["/trades"])

    def test_trades_is_current_on_the_trade_pages_and_on_no_other_item(self):
        paths = ["/trades", "/trades/record", self.edit_path()]
        for path in paths:
            with self.subTest(path=path):
                self.assertEqual(current_labels(self.client.get(path).text), ["Trades"])

    def test_trades_is_current_on_the_review_page(self):
        csrf = re.search(r'name="csrf" value="([^"]*)"', self.client.get("/trades/record").text).group(1)
        review = self.client.post("/trades/record/review", data=dict(NEW_BUY, csrf=csrf))
        self.assertEqual(review.status_code, 200)
        self.assertIn("Save trade", review.text)
        self.assertEqual(current_labels(review.text), ["Trades"])

    def test_the_other_items_keep_their_current_state(self):
        expected = {"/": "Overview", "/positions": "Positions", "/recommendations": "Recommendations",
                    "/stocks": "Stocks", f"/stocks/{ISIN}": "Stocks", "/archive": "Archive",
                    "/settings": "Settings"}
        for path, label in expected.items():
            with self.subTest(path=path):
                self.assertEqual(current_labels(self.client.get(path).text), [label])

    def test_the_positions_link_is_unchanged(self):
        html = self.client.get("/positions").text
        self.assertIn('<a href="/trades">Record or correct a trade</a>', html)


class NoticeStyleTests(unittest.TestCase):
    def setUp(self):
        self.css = CSS.read_text(encoding="utf-8")

    def test_rules_only_notice_has_the_navy_link_colour_as_its_left_border(self):
        self.assertIn("border-left-color: var(--link)", rules_for(self.css, ".notice.rules-only"))
        self.assertIn("--link: #1F3A5F", self.css)

    def test_rules_only_notice_keeps_the_body_text_colour(self):
        self.assertIn("color: var(--body)", rules_for(self.css, ".notice.rules-only"))

    def test_the_other_notice_kinds_keep_their_border_colours(self):
        self.assertIn("border-left-color: var(--amber)", rules_for(self.css, ".notice.stale"))
        self.assertIn("border-left-color: var(--red)", rules_for(self.css, ".notice.error"))
        self.assertIn("border-left-color: var(--green)", rules_for(self.css, ".notice.ok"))
        self.assertIn("border-left: 3px solid var(--rule)", rules_for(self.css, ".notice"))


if __name__ == "__main__":
    unittest.main()
