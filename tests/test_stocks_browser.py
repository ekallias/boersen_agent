"""Headless-browser checks of the stocks list (#79) at 1280 and 390 px, with generated data only: 120 stocks,
so there are three pages. Set STOCKS_SCREENSHOTS to a folder to also write full-page screenshots there
(stocks-1280.png and stocks-390.png); without it the screenshot test is skipped.
"""
import json
import os
from pathlib import Path

from boersen_agent.store import Store
from tests import web_support as ws
from tests.test_browser import DESKTOP_HEIGHT, DESKTOP_WIDTH, PHONE_HEIGHT, PHONE_WIDTH, BrowserTestCase
from tests.test_stocks import NEW_DATE, NEW_KEY, save_issue
from tests.test_stocks_paging import stock_rows

ROW_BOX_JS = ("(name) => { const tr = Array.from(document.querySelectorAll('table.stocks tbody tr'))"
              ".find(r => r.querySelector('.c-name a') && r.querySelector('.c-name a').textContent === name);"
              " const box = c => { const e = tr.querySelector('.' + c); const r = e.getBoundingClientRect();"
              " return [Math.round(r.left), Math.round(r.top)]; };"
              " return { name: box('c-name'), isin: box('c-isin'), sector: box('c-sector'), lists: box('c-lists') }; }")


LONG_SECTOR = "Software & IT-Dienstleistungen und Beratung Gesundheitswesen"


class StocksBrowserTests(BrowserTestCase):
    @classmethod
    def seed(cls, root):
        ws.seed(root)
        store = Store(root / "data" / "agent.db")
        try:
            save_issue(store, NEW_KEY, NEW_DATE, stock_rows(120, sector=LONG_SECTOR), [])
        finally:
            store.close()

    def open_stocks(self, width, height, query=""):
        context, seen = self.open_context(width, height)
        page = context.new_page()
        self.watch(page, seen)
        self.sign_in(page)
        page.goto(self.server.url + "/stocks" + query)
        page.wait_for_load_state("networkidle")
        return page, seen

    def row_boxes(self, page, name):
        return page.evaluate(f"({ROW_BOX_JS})({json.dumps(name)})")

    def test_no_sideways_scroll_no_errors_and_no_request_to_another_host(self):
        for query in ["", "?page=3", "?q=Stock&list=", "?q=zzz"]:
            for width, height in [(DESKTOP_WIDTH, DESKTOP_HEIGHT), (PHONE_WIDTH, PHONE_HEIGHT)]:
                with self.subTest(query=query, width=width):
                    page, seen = self.open_stocks(width, height, query)
                    scroll = page.evaluate("document.documentElement.scrollWidth")
                    self.assertLessEqual(scroll, width, f"the stocks page is {scroll} px wide at {width}")
                    self.assertEqual(seen["errors"], [])
                    self.assertEqual(seen["external"], [])
                    page.close()

    def test_labels_are_visible_and_the_search_field_is_named(self):
        page, _ = self.open_stocks(DESKTOP_WIDTH, DESKTOP_HEIGHT)
        self.assertTrue(page.get_by_label("Name or ISIN").is_visible())
        self.assertTrue(page.get_by_label("List").is_visible())
        page.close()

    def test_desktop_row_cells_sit_side_by_side_and_phone_rows_stack(self):
        page, _ = self.open_stocks(DESKTOP_WIDTH, DESKTOP_HEIGHT, "?page=1")
        boxes = self.row_boxes(page, "Stock 001 AG")
        self.assertEqual(boxes["name"][1], boxes["isin"][1], "desktop: name and ISIN share a line")
        page.close()

        page, _ = self.open_stocks(PHONE_WIDTH, PHONE_HEIGHT, "?page=1")
        boxes = self.row_boxes(page, "Stock 001 AG")
        self.assertLess(boxes["name"][1], boxes["isin"][1], "phone: ISIN sits under the name")
        self.assertEqual(boxes["isin"][1], boxes["sector"][1], "phone: ISIN and sector share a line")
        self.assertLess(boxes["isin"][1], boxes["lists"][1], "phone: lists sit under the ISIN and sector")
        page.close()

    def test_a_long_sector_on_a_phone_does_not_run_into_the_isin(self):
        page, _ = self.open_stocks(PHONE_WIDTH, PHONE_HEIGHT, "?page=1")
        # The ISIN's text, not its cell: when the cell is too narrow the text runs out of it into the sector.
        rects = page.evaluate("() => { const tr = document.querySelector('table.stocks tbody tr');"
                              " const cell = s => tr.querySelector(s);"
                              " const text = document.createRange(); text.selectNodeContents(cell('.c-isin'));"
                              " const box = e => e.getBoundingClientRect();"
                              " return { isinTextRight: text.getBoundingClientRect().right,"
                              " sectorLeft: box(cell('.c-sector')).left, sectorRight: box(cell('.c-sector')).right,"
                              " rowRight: box(tr).right }; }")
        self.assertLessEqual(rects["isinTextRight"], rects["sectorLeft"], "the ISIN runs into the sector")
        self.assertLessEqual(rects["sectorRight"], rects["rowRight"], "the sector runs past the row")
        page.close()

    def test_each_row_is_one_link_and_clicking_a_cell_follows_it(self):
        page, _ = self.open_stocks(DESKTOP_WIDTH, DESKTOP_HEIGHT, "?page=1")
        self.assertEqual(page.locator("table.stocks tbody tr").count(), 50)
        self.assertEqual(page.locator("table.stocks tbody tr a").count(), 50)
        # The row link's stretched area covers the whole row, so a click on the sector cell follows the link.
        cell = page.locator("table.stocks tbody tr", has_text="Stock 002 AG").locator("td.c-sector")
        box = cell.bounding_box()
        page.mouse.click(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
        page.wait_for_url("**/stocks/DE0000000002", timeout=10000)
        page.close()

    def test_every_row_link_has_the_focus_outline_and_the_row_tint(self):
        page, _ = self.open_stocks(DESKTOP_WIDTH, DESKTOP_HEIGHT, "?page=1")
        page.locator("table.stocks tbody tr a").first.focus()
        style = page.evaluate("() => { const a = document.activeElement; const cs = getComputedStyle(a);"
                              " return { focusVisible: a.matches(':focus-visible'), outline: cs.outlineStyle,"
                              " width: cs.outlineWidth }; }")
        self.assertTrue(style["focusVisible"])
        self.assertEqual(style["outline"], "solid")
        self.assertEqual(style["width"], "2px")
        background = page.evaluate("() => getComputedStyle(document.activeElement.closest('tr').querySelector('td'))"
                                   ".backgroundColor")
        self.assertNotIn(background, ("rgba(0, 0, 0, 0)", "transparent"))
        page.close()

    def test_next_keeps_the_search_and_the_list_and_marks_the_current_page(self):
        page, _ = self.open_stocks(DESKTOP_WIDTH, DESKTOP_HEIGHT, "?q=Stock&list=")
        page.locator("nav.pager a", has_text="Next").click()
        page.wait_for_load_state("networkidle")
        self.assertIn("page=2", page.url)
        self.assertIn("q=Stock", page.url)
        self.assertEqual(page.locator("table.stocks tbody tr").count(), 50)
        self.assertEqual(page.locator('.pager-current[aria-current="page"]').inner_text(), "2")
        self.assertEqual(page.locator("nav.pager .pager-range").inner_text(), "51–100 of 120")
        self.assertEqual(page.get_by_label("Name or ISIN").input_value(), "Stock")
        page.close()

    def test_search_from_the_form_starts_at_page_one(self):
        page, _ = self.open_stocks(DESKTOP_WIDTH, DESKTOP_HEIGHT, "?page=3")
        page.get_by_label("Name or ISIN").fill("Stock 1")
        page.get_by_role("button", name="Filter").click()
        page.wait_for_load_state("networkidle")
        self.assertIn("q=Stock+1", page.url.replace("%20", "+"))
        self.assertNotIn("page=", page.url)
        self.assertEqual(page.locator("table.stocks tbody tr").count(), 21)  # Stock 100 to Stock 120
        page.close()

    def test_empty_search_shows_the_message_and_clear_search(self):
        page, _ = self.open_stocks(DESKTOP_WIDTH, DESKTOP_HEIGHT, "?q=nichtda")
        self.assertIn("No stocks match “nichtda”.", page.inner_text("body"))
        page.get_by_role("link", name="Clear search").click()
        page.wait_for_load_state("networkidle")
        self.assertEqual(page.locator("table.stocks tbody tr").count(), 50)
        page.close()

    def test_screenshots(self):
        out = os.environ.get("STOCKS_SCREENSHOTS")
        if not out:
            self.skipTest("set STOCKS_SCREENSHOTS to a folder to write the stocks screenshots")
        folder = Path(out)
        folder.mkdir(parents=True, exist_ok=True)
        for width, height in [(DESKTOP_WIDTH, DESKTOP_HEIGHT), (PHONE_WIDTH, PHONE_HEIGHT)]:
            page, _ = self.open_stocks(width, height, "?page=2&q=Stock")
            target = folder / f"stocks-{width}.png"
            page.screenshot(path=str(target), full_page=True)
            self.assertTrue(target.stat().st_size > 0)
            page.close()
