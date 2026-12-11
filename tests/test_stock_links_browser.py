"""Headless-browser checks of the stock name links (#95) at 1280 and 390 px, with generated data only: the links
are there, they open the security page, and the pages do not scroll sideways."""
from tests import web_support as ws
from tests.test_browser import DESKTOP_HEIGHT, DESKTOP_WIDTH, PHONE_HEIGHT, PHONE_WIDTH, BrowserTestCase

TESTPICK = "/securities/name%3Atestpick"


class StockLinkBrowserTests(BrowserTestCase):
    @classmethod
    def seed(cls, root):
        ws.seed(root)
        ws.write_reports(root)

    def open_page(self, path, width, height):
        context, seen = self.open_context(width, height)
        page = context.new_page()
        self.watch(page, seen)
        self.sign_in(page)
        page.goto(self.server.url + path)
        page.wait_for_load_state("networkidle")
        return page, seen

    def test_issue_page_links_open_the_security_page_and_do_not_scroll_sideways(self):
        for width, height in [(DESKTOP_WIDTH, DESKTOP_HEIGHT), (PHONE_WIDTH, PHONE_HEIGHT)]:
            with self.subTest(width=width):
                page, seen = self.open_page(f"/issues/{ws.ISSUE_KEY}", width, height)
                scroll = page.evaluate("document.documentElement.scrollWidth")
                self.assertLessEqual(scroll, width, f"the issue page is {scroll} px wide at {width}")
                self.assertEqual(seen["errors"], [])
                self.assertEqual(seen["external"], [])
                link = page.locator(f'a[href="{TESTPICK}"]').first
                self.assertEqual(link.inner_text(), "Testpick")
                link.click()
                page.wait_for_url(f"**{TESTPICK}", timeout=10000)
                self.assertEqual(page.locator("h1").first.inner_text(), "Testpick")
                page.close()

    def test_daily_chart_heading_link_opens_the_security_page_on_a_phone(self):
        from boersen_agent.store import Store
        from tests.test_stock_links import chart_for

        store = Store(self.root / "data" / "agent.db")
        store.save_chart_inputs(ws.DAILY_DATE, "daily", [chart_for("DE0000000001", "Beispiel AG")])
        store.close()
        page, seen = self.open_page(f"/daily/{ws.DAILY_DATE}", PHONE_WIDTH, PHONE_HEIGHT)
        scroll = page.evaluate("document.documentElement.scrollWidth")
        self.assertLessEqual(scroll, PHONE_WIDTH, f"the daily page is {scroll} px wide at {PHONE_WIDTH}")
        self.assertEqual(seen["errors"], [])
        page.locator('strong a[href="/securities/DE0000000001"]').first.click()
        page.wait_for_url("**/securities/DE0000000001", timeout=10000)
        self.assertEqual(page.locator("h1").first.inner_text(), "Beispiel AG")
        page.close()


if __name__ == "__main__":
    import unittest

    unittest.main()
