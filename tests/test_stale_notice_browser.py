"""Headless-browser checks of the stale-data notice (#81) on the Overview and Positions pages at 1280 and 390 px,
with generated data only. The daily run is Thursday 5 Nov 2026; "today" is patched to Tuesday 10 Nov 2026.

Set STALE_SCREENSHOTS to a folder to also write full-page screenshots there (stale-<page>-<width>.png)."""
import os
from datetime import date
from pathlib import Path
from unittest import mock

from tests import web_support as ws
from tests.test_browser import DESKTOP_HEIGHT, DESKTOP_WIDTH, PHONE_HEIGHT, PHONE_WIDTH, BrowserTestCase

PAGES = [("/", "overview"), ("/positions", "positions")]
NOTICE_JS = ("(() => { const n = document.querySelector('p.notice.stale'); if (!n) return null;"
             " const r = n.getBoundingClientRect(); return { text: n.textContent.trim(), right: r.right,"
             " left: r.left, borderWidth: getComputedStyle(n).borderLeftWidth }; })()")


class StaleNoticeBrowserTests(BrowserTestCase):
    @classmethod
    def seed(cls, root):
        ws.seed(root)

    def open_page(self, path, width, height):
        context, seen = self.open_context(width, height)
        page = context.new_page()
        self.watch(page, seen)
        self.sign_in(page)
        with mock.patch("boersen_agent.web.pages._today", return_value=date(2026, 11, 10)):
            page.goto(self.server.url + path)
            page.wait_for_load_state("networkidle")
        return page, seen

    def test_notice_is_shown_without_sideways_scroll_errors_or_other_hosts(self):
        for path, name in PAGES:
            for width, height in [(DESKTOP_WIDTH, DESKTOP_HEIGHT), (PHONE_WIDTH, PHONE_HEIGHT)]:
                with self.subTest(page=name, width=width):
                    page, seen = self.open_page(path, width, height)
                    scroll = page.evaluate("document.documentElement.scrollWidth")
                    self.assertLessEqual(scroll, width, f"the {name} page is {scroll} px wide at {width}")
                    notice = page.evaluate(NOTICE_JS)
                    self.assertIsNotNone(notice, f"no stale notice on {name} at {width}")
                    self.assertIn("Figures may be out of date.", notice["text"])
                    self.assertLessEqual(notice["right"], width)
                    self.assertGreaterEqual(notice["left"], 0)
                    self.assertEqual(notice["borderWidth"], "3px")
                    self.assertEqual(seen["errors"], [])
                    self.assertEqual(seen["external"], [])
                    page.close()

    def test_screenshots(self):
        folder = os.environ.get("STALE_SCREENSHOTS")
        if not folder:
            self.skipTest("set STALE_SCREENSHOTS to a folder to write the screenshots")
        out = Path(folder)
        out.mkdir(parents=True, exist_ok=True)
        for path, name in PAGES:
            for width, height in [(DESKTOP_WIDTH, DESKTOP_HEIGHT), (PHONE_WIDTH, PHONE_HEIGHT)]:
                page, _ = self.open_page(path, width, height)
                page.screenshot(path=str(out / f"stale-{name}-{width}.png"), full_page=True)
                page.close()


if __name__ == "__main__":
    import unittest
    unittest.main()
