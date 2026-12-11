"""Headless-browser checks of the overview page (#75) at 1280 and 390 px, with generated data only.

Set OVERVIEW_SCREENSHOTS to a folder to also write full-page screenshots there (overview-1280.png and
overview-390.png); without it the screenshot test is skipped.
"""
import os
from pathlib import Path

from tests import overview_support
from tests.test_browser import DESKTOP_HEIGHT, DESKTOP_WIDTH, PHONE_HEIGHT, PHONE_WIDTH, BrowserTestCase

RED = "rgb(179, 38, 30)"       # --red
AMBER_INK = "rgb(94, 60, 0)"  # --amber-ink

ROW_CHILDREN_LEFT_JS = (
    "Array.from(document.querySelectorAll('.attn')).map(a => Array.from(a.children)"
    ".map(c => Math.round(c.getBoundingClientRect().left)))")
FIG_BOXES_JS = (
    "Array.from(document.querySelectorAll('.figures .fig')).filter(e => getComputedStyle(e).display !== 'none')"
    ".map(e => { const r = e.getBoundingClientRect(); return [Math.round(r.left), Math.round(r.top)]; })")


class OverviewBrowserTests(BrowserTestCase):
    @classmethod
    def seed(cls, root):
        overview_support.seed_overview(root)

    def open_overview(self, width, height):
        context, seen = self.open_context(width, height)
        page = context.new_page()
        self.watch(page, seen)
        self.sign_in(page)
        page.goto(self.server.url + "/")
        page.wait_for_load_state("networkidle")
        return page, seen

    def test_no_sideways_scroll_no_errors_and_no_request_to_another_host(self):
        for width, height in [(DESKTOP_WIDTH, DESKTOP_HEIGHT), (PHONE_WIDTH, PHONE_HEIGHT)]:
            with self.subTest(width=width):
                page, seen = self.open_overview(width, height)
                scroll = page.evaluate("document.documentElement.scrollWidth")
                self.assertLessEqual(scroll, width, f"the overview is {scroll} px wide at {width}")
                self.assertEqual(seen["errors"], [])
                self.assertEqual(seen["external"], [])

    def test_every_link_on_the_overview_has_the_focus_outline(self):
        page, seen = self.open_overview(DESKTOP_WIDTH, DESKTOP_HEIGHT)
        links = page.locator("main a")
        self.assertGreaterEqual(links.count(), 5)
        for i in range(links.count()):
            with self.subTest(link=i):
                link = links.nth(i)
                href = link.get_attribute("href")
                link.focus()
                page.keyboard.press("Shift+Tab")
                page.keyboard.press("Tab")
                self.assertEqual(page.evaluate("document.activeElement.getAttribute('href')"), href)
                outline = page.evaluate(
                    "(() => { const s = getComputedStyle(document.activeElement);"
                    " return [s.outlineStyle, s.outlineWidth, s.outlineOffset]; })()")
                self.assertEqual(outline, ["solid", "2px", "2px"], href)

    def test_each_attention_row_is_one_link_to_its_security(self):
        page, seen = self.open_overview(DESKTOP_WIDTH, DESKTOP_HEIGHT)
        rows = page.locator("ul.attention > li")
        self.assertEqual(rows.count(), 5)
        for i in range(rows.count()):
            with self.subTest(row=i):
                self.assertEqual(rows.nth(i).locator("a").count(), 1)
                self.assertTrue(rows.nth(i).locator("a").get_attribute("href").startswith("/securities/"))

    def test_desktop_attention_row_is_a_grid_and_phone_stacks_it_in_one_column(self):
        page, seen = self.open_overview(DESKTOP_WIDTH, DESKTOP_HEIGHT)
        first_row = page.evaluate(ROW_CHILDREN_LEFT_JS)[0]
        self.assertEqual(len(set(first_row)), len(first_row), f"desktop row columns: {first_row}")
        page.close()
        page, seen = self.open_overview(PHONE_WIDTH, PHONE_HEIGHT)
        for lefts in page.evaluate(ROW_CHILDREN_LEFT_JS):
            self.assertEqual(len(set(lefts)), 1, f"phone row children do not share one column: {lefts}")

    def test_phone_figures_are_a_two_by_two_grid_and_regime_leaves_the_strip(self):
        page, seen = self.open_overview(PHONE_WIDTH, PHONE_HEIGHT)
        boxes = page.evaluate(FIG_BOXES_JS)
        self.assertEqual(len(boxes), 3)  # regime hidden on the phone
        self.assertEqual(boxes[0][1], boxes[1][1])  # first two side by side
        self.assertNotEqual(boxes[0][0], boxes[1][0])
        self.assertGreater(boxes[2][1], boxes[0][1])  # the third below them
        page.close()
        page, seen = self.open_overview(DESKTOP_WIDTH, DESKTOP_HEIGHT)
        self.assertEqual(len(page.evaluate(FIG_BOXES_JS)), 4)

    def test_distance_colours_follow_the_bands(self):
        page, seen = self.open_overview(DESKTOP_WIDTH, DESKTOP_HEIGHT)
        near = page.locator(".attn-dist.stop-near")
        self.assertEqual(near.count(), 1)
        self.assertIn("Near", near.inner_text())
        self.assertEqual(page.evaluate("getComputedStyle(document.querySelector('.attn-dist.stop-near')).color"), RED)
        caution = page.locator(".attn-dist.stop-caution")
        self.assertEqual(caution.count(), 1)
        self.assertNotIn("Near", caution.inner_text())
        self.assertEqual(page.evaluate(
            "getComputedStyle(document.querySelector('.attn-dist.stop-caution')).color"), AMBER_INK)

    def test_screenshots(self):
        out = os.environ.get("OVERVIEW_SCREENSHOTS")
        if not out:
            self.skipTest("set OVERVIEW_SCREENSHOTS to a folder to write the overview screenshots")
        folder = Path(out)
        folder.mkdir(parents=True, exist_ok=True)
        for width, height in [(DESKTOP_WIDTH, DESKTOP_HEIGHT), (PHONE_WIDTH, PHONE_HEIGHT)]:
            page, seen = self.open_overview(width, height)
            page.screenshot(path=str(folder / f"overview-{width}.png"), full_page=True)
            self.assertTrue((folder / f"overview-{width}.png").stat().st_size > 0)
            page.close()
