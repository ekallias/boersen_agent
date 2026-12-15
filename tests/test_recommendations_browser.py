"""Headless-browser checks of the Recommendations page (#284) at 390, 768 and 1280 px, with generated data only."""
from boersen_agent.store import Store
from tests.test_browser import (DESKTOP_HEIGHT, DESKTOP_WIDTH, PHONE_HEIGHT, PHONE_WIDTH, TAP_MIN,
                                BrowserTestCase)
from tests.test_recommendations import call, seed

TABLET_WIDTH, TABLET_HEIGHT = 768, 1024
SIZES = [(PHONE_WIDTH, PHONE_HEIGHT), (641, 900), (TABLET_WIDTH, TABLET_HEIGHT), (DESKTOP_WIDTH, DESKTOP_HEIGHT)]
PATHS = ["/recommendations", "/recommendations?show=strong", "/recommendations?sort=rs",
         "/recommendations?sector=Nope"]


class RecommendationsBrowserTests(BrowserTestCase):
    @classmethod
    def seed(cls, root):
        data = root / "data"
        data.mkdir(exist_ok=True)
        seed(data)
        store = Store(data / "agent.db")
        try:  # enough rows for a second page, and a rise for the first agent stock
            store.save_suggestions("2026-12-05", "issue:2026-30",
                                   [call(f"name:s{i:02d}", f"Stock {i:02d} AG", "BUY", 90 - i) for i in range(1, 31)])
        finally:
            store.close()

    def open(self, width, height, path="/recommendations", touch=False):
        context, seen = self.open_context(width, height, touch=touch)
        page = context.new_page()
        self.watch(page, seen)
        self.sign_in(page)
        page.goto(self.server.url + path)
        page.wait_for_load_state("networkidle")
        return page, seen

    def test_no_sideways_scroll_no_errors_no_other_host(self):
        for width, height in SIZES:
            for path in PATHS + ["/recommendations?page=2"]:
                with self.subTest(width=width, path=path):
                    page, seen = self.open(width, height, path)
                    scroll = page.evaluate("document.documentElement.scrollWidth")
                    self.assertLessEqual(scroll, width, f"{path} is {scroll} px wide at {width}")
                    self.assertEqual(seen["errors"], [])
                    self.assertEqual(seen["external"], [])
                    page.close()

    def test_tap_targets_on_a_touch_screen(self):
        for width, height in [(PHONE_WIDTH, PHONE_HEIGHT), (TABLET_WIDTH, TABLET_HEIGHT)]:
            with self.subTest(width=width):
                page, _ = self.open(width, height, "/recommendations", touch=True)
                small = page.evaluate(
                    "() => Array.from(document.querySelectorAll('main a, main button, main select'))"
                    ".filter(e => e.getBoundingClientRect().width > 0)"
                    ".map(e => [e.textContent.trim().slice(0, 30), e.getBoundingClientRect().height])"
                    f".filter(x => x[1] < {TAP_MIN})")
                self.assertEqual(small, [], "tap targets under 44 px")
                page.close()

    def test_phone_cards_hide_the_isin_and_the_strength_word(self):
        page, _ = self.open(PHONE_WIDTH, PHONE_HEIGHT)
        self.assertFalse(page.locator(".rec > li .isin").first.is_visible())
        self.assertFalse(page.locator(".rec > li .sc .w").first.is_visible())
        page.close()
        page, _ = self.open(DESKTOP_WIDTH, DESKTOP_HEIGHT)
        self.assertTrue(page.locator(".rec > li .isin").first.is_visible())
        page.close()

    def test_lead_entries_are_three_columns_on_desktop_and_one_on_a_phone(self):
        for width, height, columns in [(DESKTOP_WIDTH, DESKTOP_HEIGHT, 3), (PHONE_WIDTH, PHONE_HEIGHT, 1)]:
            page, _ = self.open(width, height)
            lefts = page.evaluate("() => Array.from(document.querySelectorAll('.lead article'))"
                                  ".map(e => Math.round(e.getBoundingClientRect().left))")
            self.assertEqual(len(lefts), 3)
            self.assertEqual(len(set(lefts)), columns, f"{width}px: {lefts}")
            page.close()

    def test_one_tab_stop_per_row_with_a_visible_ring(self):
        page, _ = self.open(DESKTOP_WIDTH, DESKTOP_HEIGHT, "/recommendations?sort=rs")
        stops = page.evaluate("() => Array.from(document.querySelectorAll('ol.rec > li'))"
                              ".map(li => li.querySelectorAll('a, button, [tabindex]').length)")
        self.assertTrue(stops)
        self.assertTrue(all(n <= 1 for n in stops), stops)
        page.locator("ol.rec > li a.name").first.focus()
        page.keyboard.press("Shift+Tab")
        page.keyboard.press("Tab")
        outline = page.evaluate("() => getComputedStyle(document.activeElement.closest('li')).outlineStyle")
        self.assertEqual(outline, "solid")
        page.close()
