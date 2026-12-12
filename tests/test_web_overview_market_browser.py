"""Headless-browser checks of the market strip on the Overview (#146) at 1280 and 390 px. Generated data only: the
provider's fetch is replaced by a fake, so the browser never reaches a market-data source."""
from unittest import mock

from boersen_agent import config
from boersen_agent.web import market_strip
from tests import overview_support
from tests.test_browser import DESKTOP_HEIGHT, DESKTOP_WIDTH, PHONE_HEIGHT, PHONE_WIDTH, BrowserTestCase

CELL_TOPS_JS = ("Array.from(document.querySelectorAll('.market-cell')).map(c => "
                "Math.round(c.getBoundingClientRect().top))")
CELL_LEFTS_JS = ("Array.from(document.querySelectorAll('.market-cell')).map(c => "
                 "Math.round(c.getBoundingClientRect().left))")
CELL_OVERFLOW_JS = ("Array.from(document.querySelectorAll('.market-cell')).map(c => "
                    "c.scrollWidth <= c.clientWidth)")
# Left edge and width of every cell, and of the strip's list: used to see whether a lone last cell spans the row.
CELL_BOXES_JS = ("(() => { const box = document.querySelector('.market-cells').getBoundingClientRect();"
                 " return {list: [Math.round(box.left), Math.round(box.width)],"
                 " cells: Array.from(document.querySelectorAll('.market-cell')).map(c => {"
                 " const r = c.getBoundingClientRect(); return [Math.round(r.left), Math.round(r.width)]; })}; })()")

FIVE_ITEMS = [  # five rows: the default six without the last one (an odd count leaves a lone last cell on phones)
    {"label": "Index A", "symbol": "^AAA", "kind": "index"},
    {"label": "Index B", "symbol": "^BBB", "kind": "index"},
    {"label": "Commodity", "symbol": "CC=F", "kind": "usd"},
    {"label": "Currency", "symbol": "XX=X", "kind": "fx"},
    {"label": "Yield", "symbol": "^YYY", "kind": "yield"},
]


def fake_fetch(symbol):
    """Made-up closes for any symbol; the browser test does not care which symbol."""
    return [("2026-12-10", 100.0), ("2026-12-11", 101.0)]


def open_overview(case, width, height):
    context, seen = case.open_context(width, height)
    page = context.new_page()
    case.watch(page, seen)
    case.sign_in(page)
    page.goto(case.server.url + "/")
    page.wait_for_load_state("networkidle")
    return page, seen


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
        return open_overview(self, width, height)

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


class FiveRowsMarketBrowserTests(BrowserTestCase):
    """Five rows: the last cell is alone on its row at phone width, so it must take the full row."""

    @classmethod
    def seed(cls, root):
        overview_support.seed_overview(root)

    @classmethod
    def setUpClass(cls):
        # The app's config takes its default items from this list when it is built (see config.Config).
        cls._items = mock.patch.object(config, "DEFAULT_MARKET_ITEMS", FIVE_ITEMS)
        cls._items.start()
        try:
            super().setUpClass()
        except BaseException:
            cls._items.stop()
            raise
        cls._patch = mock.patch.object(market_strip, "provider_closes", return_value=fake_fetch)
        cls._patch.start()

    @classmethod
    def tearDownClass(cls):
        if hasattr(cls, "_patch"):
            cls._patch.stop()
        if hasattr(cls, "_items"):
            cls._items.stop()
        super().tearDownClass()

    def test_the_lone_last_cell_takes_the_full_row_at_390(self):
        page, seen = open_overview(self, PHONE_WIDTH, PHONE_HEIGHT)
        self.assertEqual(page.locator(".market-cell").count(), 5)
        boxes = page.evaluate(CELL_BOXES_JS)
        list_left, list_width = boxes["list"]
        cells = boxes["cells"]
        self.assertEqual(len({left for left, _ in cells[:4]}), 2)  # the first four still pair up in two columns
        last_left, last_width = cells[4]
        self.assertEqual(last_left, list_left, "the lone last cell does not start at the row's left edge")
        self.assertGreaterEqual(last_width, list_width - 1, f"the lone last cell is {last_width} px of {list_width}")
        self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth"), PHONE_WIDTH)
        self.assertTrue(all(page.evaluate(CELL_OVERFLOW_JS)), "a cell's text runs outside its cell")
        self.assertEqual(seen["errors"], [])
        self.assertEqual(seen["external"], [])
