"""Headless-browser checks of the market strip on the Overview (#146) at 1280 and 390 px. Generated data only: the
provider's fetch is replaced by a fake, so the browser never reaches a market-data source."""
from unittest import mock

from boersen_agent.web import market_strip
from tests import overview_support
from tests.test_browser import DESKTOP_HEIGHT, DESKTOP_WIDTH, PHONE_HEIGHT, PHONE_WIDTH, BrowserTestCase

CELL_TOPS_JS = ("Array.from(document.querySelectorAll('.market-cell')).map(c => "
                "Math.round(c.getBoundingClientRect().top))")
CELL_LEFTS_JS = ("Array.from(document.querySelectorAll('.market-cell')).map(c => "
                 "Math.round(c.getBoundingClientRect().left))")
CELL_OVERFLOW_JS = ("Array.from(document.querySelectorAll('.market-cell')).map(c => "
                    "c.scrollWidth <= c.clientWidth)")


def fake_fetch(symbol):
    """Made-up closes for any symbol; the browser test does not care which symbol."""
    return [("2026-12-10", 100.0), ("2026-12-11", 101.0)]


class OverviewMarketBrowserTests(BrowserTestCase):
    @classmethod
    def seed(cls, root):
        overview_support.seed_overview(root)

    @classmethod
    def setUpClass(cls):
        super().setUpClass()  # skips with the reason when Playwright or Chromium is missing
        cls._patch = mock.patch.object(market_strip, "provider_closes", return_value=fake_fetch)
        cls._patch.start()

    @classmethod
    def tearDownClass(cls):
        if hasattr(cls, "_patch"):
            cls._patch.stop()
        super().tearDownClass()

    def open_overview(self, width, height):
        context, seen = self.open_context(width, height)
        page = context.new_page()
        self.watch(page, seen)
        self.sign_in(page)
        page.goto(self.server.url + "/")
        page.wait_for_load_state("networkidle")
        return page, seen

    def test_six_cells_sit_in_one_row_at_1280(self):
        page, seen = self.open_overview(DESKTOP_WIDTH, DESKTOP_HEIGHT)
        self.assertEqual(page.locator(".market-cell").count(), 6)
        tops = page.evaluate(CELL_TOPS_JS)
        self.assertEqual(len(set(tops)), 1, f"cells are on rows with tops {tops}")
        self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth"), DESKTOP_WIDTH)
        self.assertTrue(all(page.evaluate(CELL_OVERFLOW_JS)))
        self.assertEqual(seen["errors"], [])
        self.assertEqual(seen["external"], [])

    def test_cells_wrap_into_two_columns_at_390(self):
        page, seen = self.open_overview(PHONE_WIDTH, PHONE_HEIGHT)
        self.assertEqual(page.locator(".market-cell").count(), 6)
        self.assertEqual(len(set(page.evaluate(CELL_LEFTS_JS))), 2)
        self.assertEqual(len(set(page.evaluate(CELL_TOPS_JS))), 3)
        self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth"), PHONE_WIDTH)
        self.assertTrue(all(page.evaluate(CELL_OVERFLOW_JS)), "a cell's text runs outside its cell")
        self.assertEqual(seen["errors"], [])
        self.assertEqual(seen["external"], [])
