"""Headless-browser check of the web view in German (issue #148): with the report language set to de, the
Overview, Positions, Stocks and Settings pages, the navigation and a price chart show German. Generated data only.
"""
import dataclasses

from boersen_agent import i18n
from tests import web_support as ws
from tests.test_browser import BrowserTestCase

NAV_DE = ["Übersicht", "Positionen", "Aktien", "Archiv", "Einstellungen"]


class GermanWebBrowserTests(BrowserTestCase):
    @classmethod
    def make_app(cls, root):
        app = ws.make_app(root)
        app.state.cfg = dataclasses.replace(app.state.cfg, report_language="de")
        return app

    def test_overview_positions_stocks_and_settings_are_german(self):
        context, seen = self.open_context()
        page = context.new_page()
        self.watch(page, seen)
        self.sign_in(page)
        checks = [
            ("/", None),
            ("/positions", i18n.DE["Positions"]),
            ("/stocks", i18n.DE["Stocks"]),
            ("/settings", i18n.DE["Settings"]),
        ]
        for path, heading in checks:
            with self.subTest(path=path):
                page.goto(self.server.url + path)
                self.assertEqual(page.evaluate("document.documentElement.lang"), "de")
                # The nav text is uppercased by CSS, so read the DOM text, not the rendered text.
                nav = page.locator("nav").first.text_content()
                for label in NAV_DE:
                    self.assertIn(label, nav)
                self.assertNotIn("Overview", nav)
                if heading:
                    self.assertEqual(page.locator("h1").first.inner_text().strip(), heading)
        page.goto(self.server.url + "/settings")
        self.assertIn(i18n.DE["Save settings"], page.content())
        self.assertEqual(seen["errors"], [], "console or network errors")

    def test_price_chart_caption_and_axis_are_german(self):
        context, seen = self.open_context()
        page = context.new_page()
        self.watch(page, seen)
        self.sign_in(page)
        page.goto(f"{self.server.url}/daily/{ws.DAILY_DATE}")
        page.wait_for_selector(".chart .main-svg", timeout=20000)
        caption = page.locator("h2", has_text=i18n.DE["Price charts"])
        self.assertGreaterEqual(caption.count(), 1)
        # Plotly's tick labels: day.month.year dates and a decimal comma (the report formats), not "Oct 4" or "1.5".
        svg_text = page.evaluate("document.querySelector('.chart .main-svg').textContent")
        self.assertRegex(svg_text, r"\d{2}\.\d{2}\.\d{4}")
        self.assertRegex(svg_text, r"\d+,\d")
        self.assertNotRegex(svg_text, r"[A-Z][a-z]{2} \d")
        self.assertEqual(seen["errors"], [], "console or network errors")
