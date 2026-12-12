"""The price-data flag on a phone (#155): tapping the warning icon of a flagged stock shows its reason, with no
JavaScript. Generated data only (tests/price_flag_support.py); touch gestures as in test_chart_touch_browser."""
from boersen_agent import i18n
from tests import price_flag_support as pfs
from tests.browser_support import SIGNED_IN_PAGES
from tests.test_browser import (PHONE_HEIGHT, PHONE_WIDTH, SMALL_TARGETS_JS, TAP_EXEMPT_LINKS, TAP_MIN,
                                BrowserTestCase, open_details)
from tests.test_chart_touch_browser import tap

STOCK = next(c for c in pfs.CASES if c["case"] == "A")  # flagged: no symbol set
REASON = i18n.price_reason("no symbol set")


class PriceFlagBrowserTests(BrowserTestCase):
    @classmethod
    def seed(cls, root):
        pfs.seed_flag_stocks(root)

    def open(self, path):
        context, seen = self.open_context(PHONE_WIDTH, PHONE_HEIGHT, touch=True)
        page = context.new_page()
        self.watch(page, seen)
        self.sign_in(page)
        page.goto(self.server.url + path)
        page.wait_for_load_state("networkidle")
        return context, page, seen

    def test_tapping_the_icon_shows_the_reason_on_a_phone(self):
        context, page, seen = self.open("/stocks")
        cell = page.locator("td.c-name", has_text=STOCK["name"]).first
        reason = cell.locator(".price-flag-reason")
        self.assertEqual(cell.locator("details.price-flag").count(), 1, "the flagged stock has no icon")
        self.assertFalse(reason.is_visible(), "the reason is shown before the icon is tapped")

        summary = cell.locator("details.price-flag > summary")
        summary.scroll_into_view_if_needed()  # a tap lands only on what is in the viewport
        icon = summary.bounding_box()
        cdp = context.new_cdp_session(page)
        tap(page, cdp, (icon["x"] + icon["width"] / 2, icon["y"] + icon["height"] / 2))

        self.assertTrue(page.url.endswith("/stocks"), "the tap followed the name link instead of the icon")
        self.assertTrue(reason.is_visible(), "the reason is not shown after the tap")
        self.assertEqual(reason.inner_text().strip(), REASON)
        self.assertEqual(seen["errors"], [])

    def test_tapping_the_icon_on_the_overview_shows_the_reason_and_stays_on_the_page(self):
        """#155 review B1: an overview row is a list row. Its icon is a tap target and tapping it does not follow
        the row's link."""
        context, page, seen = self.open("/")
        row = page.locator(".attn", has=page.locator("a.attn-link", has_text=STOCK["name"]))
        reason = row.locator(".price-flag-reason")
        self.assertEqual(row.locator("details.price-flag").count(), 1, "the flagged row has no icon")
        self.assertFalse(reason.is_visible(), "the reason is shown before the icon is tapped")

        summary = row.locator("details.price-flag > summary")
        summary.scroll_into_view_if_needed()
        icon = summary.bounding_box()
        cdp = context.new_cdp_session(page)
        tap(page, cdp, (icon["x"] + icon["width"] / 2, icon["y"] + icon["height"] / 2))

        self.assertEqual(page.url, self.server.url + "/", "the tap followed the row's link instead of the icon")
        self.assertTrue(reason.is_visible(), "the reason is not shown after the tap")
        self.assertEqual(reason.inner_text().strip(), REASON)
        self.assertEqual(seen["errors"], [])

    def test_the_rest_of_an_overview_row_still_opens_the_security_page(self):
        context, page, seen = self.open("/")
        row = page.locator(".attn", has=page.locator("a.attn-link", has_text=STOCK["name"]))
        # The name link covers the row (a stretched link), so a tap on the price text lands on that link.
        price = row.locator(".attn-price")
        price.scroll_into_view_if_needed()
        box = price.bounding_box()
        cdp = context.new_cdp_session(page)
        tap(page, cdp, (box["x"] + box["width"] / 2, box["y"] + box["height"] / 2))
        page.wait_for_url("**/securities/**")
        self.assertEqual(seen["errors"], [])

    def test_the_stock_page_shows_the_reason_line_without_a_tap(self):
        context, page, seen = self.open(f"/stocks/{STOCK['isin']}")
        line = page.locator("div.price-flag-line")
        self.assertTrue(line.is_visible())
        self.assertIn(REASON, line.inner_text())
        self.assertEqual(seen["errors"], [])

    def test_flagged_pages_have_44_px_tap_targets_on_a_phone(self):
        """With flagged stocks on every page, the icon (a summary) and the chart-title links keep the 44 px
        tap targets of #132, as on the unflagged pages in test_browser."""
        context, seen = self.open_context(PHONE_WIDTH, PHONE_HEIGHT, touch=True)
        page = context.new_page()
        self.watch(page, seen)
        self.sign_in(page)
        for name, path in SIGNED_IN_PAGES:
            with self.subTest(page=name):
                page.goto(self.server.url + path)
                page.wait_for_load_state("networkidle")
                if page.locator(".chart").count():
                    page.wait_for_selector(".chart .main-svg", timeout=20000)
                open_details(page)
                small = page.evaluate(SMALL_TARGETS_JS, TAP_EXEMPT_LINKS)
                self.assertEqual(small, [], f"{name}: tap targets under {TAP_MIN} px")
        self.assertEqual(seen["errors"], [])
