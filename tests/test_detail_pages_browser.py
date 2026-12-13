"""Headless-browser checks of the detail pages in the #82 styles, at 1280 and 390 px, with generated data only.

The price chart is drawn at its fixed height. A chart that cannot be drawn (Plotly blocked, or JavaScript off) says
"Chart unavailable." and its caption stays readable. Missing data is an empty-state box. The archive file buttons
are small and show a focus ring. No page shows a raw ISO timestamp. Set DETAIL_SCREENSHOTS to a folder to write a
screenshot of every page at both widths.
"""
import os
import re
import sqlite3
from datetime import date, timedelta

from tests import web_support as ws
from tests.browser_support import NOT_FOUND_PAGE, SIGNED_IN_PAGES, STOCK_ISIN, seed_all
from tests.test_browser import DESKTOP_HEIGHT, DESKTOP_WIDTH, PHONE_HEIGHT, PHONE_WIDTH, BrowserTestCase
from tests.test_web_relative_strength import WINDOW, closes_between, db_file
from tests.test_web_relative_strength import make_app as make_three_year_app

WIDTHS = [(DESKTOP_WIDTH, DESKTOP_HEIGHT), (PHONE_WIDTH, PHONE_HEIGHT)]
CHART_HEIGHT = 320  # charts.js and _charts.html: the price chart box is 320 px high
FILE_BUTTON_HEIGHT = {DESKTOP_WIDTH: 32, PHONE_WIDTH: 44}  # app.css: small secondary button; 44 px on a phone
ISO_TIMESTAMP = re.compile(r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}")


class DetailPageBrowserTests(BrowserTestCase):
    def open_page(self, path, width, height):
        context, seen = self.open_context(width, height)
        page = context.new_page()
        self.watch(page, seen)
        self.sign_in(page)
        page.goto(self.server.url + path)
        page.wait_for_load_state("networkidle")
        return page, seen

    def test_every_page_is_clean_fits_the_width_and_has_no_raw_timestamp(self):
        out = os.environ.get("DETAIL_SCREENSHOTS")
        if out:
            os.makedirs(out, exist_ok=True)
        for name, path in SIGNED_IN_PAGES:
            for width, height in WIDTHS:
                with self.subTest(page=name, width=width):
                    page, seen = self.open_page(path, width, height)
                    self.assertEqual(seen["errors"], [], f"{name} at {width}: console or network errors")
                    self.assertEqual(seen["external"], [], f"{name}: requests to another host")
                    scroll = page.evaluate("document.documentElement.scrollWidth")
                    self.assertLessEqual(scroll, width, f"{name} is {scroll} px wide at {width}")
                    self.assertIsNone(ISO_TIMESTAMP.search(page.content()), f"{name} shows a raw ISO timestamp")
                    if out:
                        page.screenshot(path=os.path.join(out, f"{name}-{width}.png"), full_page=True)
                    page.close()

        # The missing page answers 404 by design, so its HTTP 404 is not an error here; it must still fit.
        name, path = NOT_FOUND_PAGE
        for width, height in WIDTHS:
            with self.subTest(page=name, width=width):
                page, seen = self.open_page(path, width, height)
                self.assertEqual(seen["external"], [])
                self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth"), width)
                if out:
                    page.screenshot(path=os.path.join(out, f"{name}-{width}.png"), full_page=True)
                page.close()

    def test_price_chart_is_drawn_at_its_fixed_height(self):
        for width, height in WIDTHS:
            with self.subTest(width=width):
                page, seen = self.open_page(f"/daily/{ws.DAILY_DATE}", width, height)
                page.wait_for_selector(".chart .main-svg", timeout=20000)
                self.assertEqual(page.locator(".chart-loading").count(), 0, "the loading text is still there")
                box_height = page.evaluate("document.querySelector('.chart').getBoundingClientRect().height")
                self.assertLessEqual(abs(box_height - CHART_HEIGHT), 1, f"the chart box is {box_height} px high")
                self.assertEqual(seen["errors"], [])

    def test_chart_says_unavailable_when_plotly_cannot_load(self):
        for width, height in WIDTHS:
            with self.subTest(width=width):
                context, seen = self.open_context(width, height)
                # Registered after open_context's guard, so Playwright tries it first: Plotly never loads.
                context.route("**/static/plotly.min.js", lambda route: route.abort())
                page = context.new_page()
                self.watch(page, seen)
                self.sign_in(page)
                page.goto(f"{self.server.url}/daily/{ws.DAILY_DATE}")
                page.wait_for_load_state("networkidle")
                box = page.locator(".chart").first
                self.assertEqual(box.inner_text().strip(), "Chart unavailable.")
                caption = box.locator("xpath=preceding-sibling::div[contains(@class, 'chart-title')][1]")
                self.assertTrue(caption.is_visible(), "the caption beside the chart is not visible")
                self.assertTrue(caption.inner_text().strip(), "the caption beside the chart is empty")
                other_errors = [e for e in seen["errors"] if "Failed to load resource" not in e]
                self.assertEqual(other_errors, [], "errors other than the blocked Plotly file")
                self.assertEqual(seen["external"], [])

    def test_chart_says_unavailable_with_javascript_off(self):
        context, _seen = self.open_context()
        page = context.new_page()
        self.sign_in(page)
        cookies = context.cookies()
        page.close()
        # A fresh context without JavaScript, signed in with the same cookie.
        off = self.browser.new_context(viewport={"width": DESKTOP_WIDTH, "height": DESKTOP_HEIGHT},
                                       java_script_enabled=False)
        self.addCleanup(off.close)
        off.add_cookies(cookies)
        page = off.new_page()
        page.goto(f"{self.server.url}/daily/{ws.DAILY_DATE}")
        self.assertEqual(page.evaluate("document.documentElement.className"), "no-js")
        self.assertEqual(page.locator(".chart .chart-nojs").first.inner_text().strip(), "Chart unavailable.")
        self.assertFalse(page.locator(".chart .chart-loading").first.is_visible(),
                         "the loading text shows with JavaScript off")
        caption = page.locator(".chart").first.locator("xpath=preceding-sibling::div[contains(@class, 'chart-title')][1]")
        self.assertTrue(caption.is_visible())

    def test_missing_data_shows_an_empty_state_box(self):
        cases = [
            (f"/securities/{STOCK_ISIN}", ["No universe data", "No rule reasons"]),
            (f"/issues/{ws.ISSUE_KEY}", ["No position calls"]),
        ]
        for path, titles in cases:
            for width, height in WIDTHS:
                with self.subTest(path=path, width=width):
                    page, seen = self.open_page(path, width, height)
                    shown = page.locator(".empty .title").all_inner_texts()
                    for title in titles:
                        self.assertIn(title, shown)
                    box = page.locator(".empty").first
                    self.assertTrue(box.is_visible())
                    self.assertEqual(seen["errors"], [])

    def test_file_buttons_are_small_and_show_a_focus_ring(self):
        for width, height in WIDTHS:
            with self.subTest(width=width):
                page, seen = self.open_page("/archive", width, height)
                button = page.locator("a.button").first
                button.focus()
                outline_style, outline_width = button.evaluate(
                    "el => { const s = getComputedStyle(el); return [s.outlineStyle, parseFloat(s.outlineWidth)]; }")
                self.assertNotEqual(outline_style, "none", "the file button has no focus ring")
                self.assertGreaterEqual(outline_width, 2, "the focus ring is thinner than 2 px")
                box_height = button.evaluate("el => el.getBoundingClientRect().height")
                self.assertLessEqual(abs(box_height - FILE_BUTTON_HEIGHT[width]), 1,
                                     f"the file button is {box_height} px high at {width}")
                self.assertEqual(seen["errors"], [])


if __name__ == "__main__":
    import unittest

    unittest.main()


class StockRsNoteBrowserTests(BrowserTestCase):
    """The calculated relative strength under the newsletter RS (#161) at 390 and 1280 px: the stock has a symbol and
    60 stored closes ending today, so the note shows a value. The page must not scroll sideways on a phone."""

    @classmethod
    def make_app(cls, root):
        return make_three_year_app(root)  # Market.start 3 years back, as the default config (the window is 15 months)

    @classmethod
    def seed(cls, root):
        seed_all(root)
        db = sqlite3.connect(db_file(root))
        with db:  # the ISIN row makes stored_symbol() return the symbol
            db.execute("INSERT INTO symbols (isin, name, symbol, currency, source, verified) VALUES (?,?,?,?,?,?)",
                       (STOCK_ISIN, "Beispiel AG", "BSP.DE", "EUR", "lookup", 0))
            today = date.today()
            for day, close in closes_between(today - timedelta(days=WINDOW), today, 60):
                db.execute("INSERT INTO prices (series, date, close) VALUES (?,?,?)",
                           ("test:BSP.DE", day.isoformat(), close))
        db.close()

    def test_calculated_note_fits_the_phone_width_and_the_page_does_not_scroll_sideways(self):
        for width, height in WIDTHS:
            with self.subTest(width=width):
                context, seen = self.open_context(width, height)
                page = context.new_page()
                self.watch(page, seen)
                self.sign_in(page)
                page.goto(self.server.url + f"/stocks/{STOCK_ISIN}")
                page.wait_for_load_state("networkidle")
                self.assertEqual(seen["errors"], [], f"console or network errors at {width}")
                note = page.locator(".rs-calc").first
                self.assertIn("Calculated: 120.00 (BSP.DE,", note.inner_text())
                self.assertTrue(note.is_visible())
                box = note.bounding_box()
                self.assertLessEqual(box["x"] + box["width"], width, "the note runs past the right edge")
                scroll = page.evaluate("document.documentElement.scrollWidth")
                self.assertLessEqual(scroll, width, f"the stock page is {scroll} px wide at {width}")
                page.close()

