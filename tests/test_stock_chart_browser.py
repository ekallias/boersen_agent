"""Headless-browser checks of the stock page's price-history chart (#160) at 390 and 1280 px, with generated data only:
the stock has 40 stored closes. The page must not scroll sideways on a phone; the chart keeps its drawn size there, so
its labels stay readable, and its own box scrolls. Set STOCK_CHART_SCREENSHOTS to a folder to also write
stock-chart-390.png and stock-chart-1280.png there.
"""
import os
import sqlite3
from datetime import timedelta
from pathlib import Path

from tests import web_support as ws
from tests.browser_support import STOCK_ISIN, seed_all
from tests.price_flag_support import start_date
from tests.test_browser import DESKTOP_HEIGHT, DESKTOP_WIDTH, PHONE_HEIGHT, PHONE_WIDTH, BrowserTestCase

SYMBOL = "BSP.DE"
SERIES = f"test:{SYMBOL}"  # web_support.make_cfg provider 'test'
STOCK_PATH = f"/stocks/{STOCK_ISIN}"


def db_file(root):
    return root / "data" / "agent.db"


class StockChartBrowserTests(BrowserTestCase):
    @classmethod
    def seed(cls, root):
        seed_all(root)
        db = sqlite3.connect(db_file(root))
        with db:  # the ISIN row makes stored_symbol() return the symbol; 40 weekly closes from Market.start
            db.execute("INSERT INTO symbols (isin, name, symbol, currency, source, verified) VALUES (?,?,?,?,?,?)",
                       (STOCK_ISIN, "Beispiel AG", SYMBOL, "EUR", "lookup", 0))
            day = start_date()
            for i in range(40):
                db.execute("INSERT INTO prices (series, date, close) VALUES (?,?,?)",
                           (SERIES, (day + timedelta(weeks=i)).isoformat(), 10.0 + (i % 9) * 0.7 + i * 0.05))
        db.close()

    def open_stock(self, width, height):
        context, seen = self.open_context(width, height)
        page = context.new_page()
        self.watch(page, seen)
        self.sign_in(page)
        page.goto(self.server.url + STOCK_PATH)
        page.wait_for_load_state("networkidle")
        return page, seen

    def chart_metrics(self, page):
        """The chart's drawn width and its box's scroll width and visible width, in px."""
        return page.evaluate("""() => {
            const box = document.querySelector('.stock-chart');
            const svg = box && box.querySelector('svg');
            return box && svg ? { svg: svg.getBoundingClientRect().width, box: box.clientWidth,
                                  boxScroll: box.scrollWidth } : null;
        }""")

    def test_phone_and_desktop_pages_do_not_scroll_sideways_and_log_no_errors(self):
        for width, height in [(PHONE_WIDTH, PHONE_HEIGHT), (DESKTOP_WIDTH, DESKTOP_HEIGHT)]:
            with self.subTest(width=width):
                page, seen = self.open_stock(width, height)
                scroll = page.evaluate("document.documentElement.scrollWidth")
                self.assertLessEqual(scroll, width, f"the stock page is {scroll} px wide at {width}")
                self.assertEqual(seen["errors"], [])
                self.assertEqual(seen["external"], [])
                page.close()

    def test_phone_chart_keeps_its_drawn_size_and_scrolls_in_its_own_box(self):
        page, _ = self.open_stock(PHONE_WIDTH, PHONE_HEIGHT)
        m = self.chart_metrics(page)
        self.assertIsNotNone(m, "no chart box on the stock page")
        # 720 px drawn: the labels are the SVG's own 9 px text at this size, not shrunk to about 4 px
        self.assertGreaterEqual(m["svg"], 715, f"the chart is drawn {m['svg']} px wide on a phone")
        self.assertGreater(m["boxScroll"], m["box"], "the chart box does not scroll on a phone")
        page.close()

    def test_desktop_chart_fits_its_card_at_full_size(self):
        page, _ = self.open_stock(DESKTOP_WIDTH, DESKTOP_HEIGHT)
        m = self.chart_metrics(page)
        self.assertIsNotNone(m, "no chart box on the stock page")
        self.assertLessEqual(m["svg"], m["box"] + 1)
        self.assertLessEqual(m["boxScroll"], m["box"] + 1)  # no scroll on the desktop
        page.close()

    def test_write_screenshots_when_a_folder_is_set(self):
        folder = os.environ.get("STOCK_CHART_SCREENSHOTS")
        if not folder:
            self.skipTest("set STOCK_CHART_SCREENSHOTS to a folder to write the stock chart screenshots")
        out = Path(folder)
        out.mkdir(parents=True, exist_ok=True)
        for width, height in [(PHONE_WIDTH, PHONE_HEIGHT), (DESKTOP_WIDTH, DESKTOP_HEIGHT)]:
            page, _ = self.open_stock(width, height)
            page.locator(".stock-chart").screenshot(path=str(out / f"stock-chart-{width}.png"))
            page.close()
        self.assertTrue((out / f"stock-chart-{PHONE_WIDTH}.png").exists())
