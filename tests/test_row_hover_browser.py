"""Headless-browser checks of the hover tint (#136) at 1280 px, with generated data only.

A data row of positions, daily, issue, archive and trades tints as a whole with --hover (ink at 4 %). A link in the
page content tints too. On positions the whole-row link keeps no tint of its own, so the row's tint is the only one.
"""
from datetime import date

from boersen_agent.portfolio import record_trade
from boersen_agent.store import Store
from tests import browser_support
from tests import web_support as ws
from tests.test_browser import DESKTOP_HEIGHT, DESKTOP_WIDTH, BrowserTestCase

HOVER = "rgba(20, 23, 28, 0.04)"  # --hover
CLEAR = "rgba(0, 0, 0, 0)"
BG_JS = "(el) => getComputedStyle(el).backgroundColor"
DATA_ROWS = "table.data-rows tr:has(> td)"
# The five pages with a data row, and the selector of their rows.
PAGES = [("positions", "/positions", "table.positions tbody tr"),
         ("daily", f"/daily/{ws.DAILY_DATE}", DATA_ROWS),
         ("issue", f"/issues/{ws.ISSUE_KEY}", DATA_ROWS),
         ("archive", "/archive", DATA_ROWS),
         ("trades", "/trades", DATA_ROWS)]


class RowHoverBrowserTests(BrowserTestCase):
    @classmethod
    def seed(cls, root):
        browser_support.seed_all(root)
        store = Store(root / "data" / "agent.db")
        try:  # a recorded buy, so the trades page has a holding and a buy row
            record_trade(store, "buy", 10, 5, "EUR", date(2026, 11, 5), isin="DE0000000009", symbol="TST.DE",
                         name="Testwert", when="2026-10-01")
        finally:
            store.close()

    def open(self, path):
        context, seen = self.open_context(DESKTOP_WIDTH, DESKTOP_HEIGHT)
        page = context.new_page()
        self.watch(page, seen)
        self.sign_in(page)
        page.goto(self.server.url + path)
        page.wait_for_load_state("networkidle")
        return page, seen

    def test_hovering_a_data_row_tints_the_whole_row_and_no_other(self):
        for name, path, selector in PAGES:
            with self.subTest(page=name):
                page, seen = self.open(path)
                rows = page.locator(selector)
                self.assertGreaterEqual(rows.count(), 1, f"the {name} page has no data row")
                row = rows.nth(0)
                self.assertEqual(row.evaluate(BG_JS), CLEAR)
                row.hover()
                self.assertEqual(row.evaluate(BG_JS), HOVER)
                page.mouse.move(1, 1)  # off the table: the tint goes again
                self.assertEqual(row.evaluate(BG_JS), CLEAR)
                self.assertEqual(seen["errors"], [])
                page.close()

    def test_the_header_row_does_not_tint_on_hover(self):
        page, seen = self.open("/daily/" + ws.DAILY_DATE)
        header = page.locator("table.data-rows tr:has(> th)").first
        header.hover()
        self.assertEqual(header.evaluate(BG_JS), CLEAR)
        page.close()

    def test_hovering_a_content_link_tints_it_and_a_whole_row_link_does_not(self):
        page, seen = self.open("/positions")
        link = page.locator("main p a", has_text="Record or correct a trade")
        self.assertEqual(link.evaluate(BG_JS), CLEAR)
        link.hover()
        self.assertEqual(link.evaluate(BG_JS), HOVER)
        name_link = page.locator("table.positions td.c-security a").first
        name_link.hover()
        self.assertEqual(name_link.evaluate(BG_JS), CLEAR)
        self.assertEqual(page.locator("table.positions tbody tr").first.evaluate(BG_JS), HOVER)
        self.assertEqual(seen["errors"], [])
        page.close()
