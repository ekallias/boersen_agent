"""Headless-browser checks of the chart toolbar (#149), with generated data only.

No chart on the daily, issue or security page may offer a button that sends it to another host: "Share chart..."
uploads the chart to Plotly Cloud, and "Edit in Chart Studio" opens it on Chart Studio. The other toolbar buttons stay.
The charts are drawn at phone and desktop width. The test also checks that a toolbar was found for every chart, so an
empty list cannot pass.
"""
from tests import web_support as ws
from tests.browser_support import STOCK_ISIN, seed_all
from tests.test_browser import DESKTOP_HEIGHT, DESKTOP_WIDTH, PHONE_HEIGHT, PHONE_WIDTH, BrowserTestCase

# The pages with charts: daily and security draw price charts, issue draws the three weekly charts and price charts.
PAGES = [("daily", f"/daily/{ws.DAILY_DATE}"),
         ("issue", f"/issues/{ws.ISSUE_KEY}"),
         ("security", f"/securities/{STOCK_ISIN}")]
WIDTHS = [("desktop", DESKTOP_WIDTH, DESKTOP_HEIGHT), ("phone", PHONE_WIDTH, PHONE_HEIGHT)]
# Toolbar buttons that send a chart to another host, by the title Plotly gives them.
SENDING_BUTTONS = ("Share chart...", "Edit in Chart Studio")
# Buttons that stay: a sample of the toolbar, so that the list cannot be empty or cut down by mistake.
KEPT_BUTTONS = ("Download plot as a PNG", "Zoom", "Reset axes")
# For each chart on the page: whether Plotly drew it, and the titles of its toolbar buttons.
CHARTS_JS = """() => Array.from(document.querySelectorAll('div.chart')).map(c => ({
  drawn: !!c.querySelector('.modebar'),
  titles: Array.from(c.querySelectorAll('.modebar-btn')).map(b => b.getAttribute('data-title') || '')
}))"""


class ChartToolbarBrowserTests(BrowserTestCase):
    @classmethod
    def seed(cls, root):
        seed_all(root)

    def charts_of(self, path, width, height):
        context, seen = self.open_context(width, height)
        page = context.new_page()
        self.watch(page, seen)
        self.sign_in(page)
        page.goto(self.server.url + path)
        page.wait_for_load_state("networkidle")
        page.wait_for_selector("div.chart .modebar", timeout=15000)  # the charts are drawn
        charts = page.evaluate(CHARTS_JS)
        page.close()
        return charts, seen

    def test_no_chart_has_a_button_that_sends_it_to_another_host(self):
        for width_name, width, height in WIDTHS:
            for name, path in PAGES:
                with self.subTest(page=name, width=width_name):
                    charts, seen = self.charts_of(path, width, height)
                    self.assertGreaterEqual(len(charts), 1, f"the {name} page has no chart")
                    for number, chart in enumerate(charts, start=1):
                        with self.subTest(chart=number):
                            self.assertTrue(chart["drawn"], "the chart was not drawn")
                            self.assertGreaterEqual(len(chart["titles"]), 1, "no toolbar was found for the chart")
                            for kept in KEPT_BUTTONS:
                                self.assertIn(kept, chart["titles"], f"the toolbar lost the '{kept}' button")
                            for sending in SENDING_BUTTONS:
                                self.assertNotIn(sending, chart["titles"],
                                                 f"the toolbar has a '{sending}' button that sends the chart elsewhere")
                    self.assertEqual(seen["external"], [], "the page asked for a host other than this one")
                    self.assertEqual(seen["errors"], [])
