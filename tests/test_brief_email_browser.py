"""The e-mail brief in Chromium at desktop (600 px) and phone (375 px) width: the target tick and the bar (#187).

For each allocation row: one 2 px tick centred on the target (within 2 px), reaching above and below the 8 px
bar, the filled part ending at the share, no bar wider than the column. Generated data, network blocked.
"""
import copy
import tempfile
import unittest
from pathlib import Path

from boersen_agent import brief, brief_email
from tests.test_brief_email import DATA

try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright = None

# Below, equal, above the target; target 0 and 100 at the ends; no share; a row with no target (no tick).
ROWS = [
    {"label": "Stocks", "actual": 44.0, "target": 50},
    {"label": "High risk", "actual": 50.0, "target": 50},
    {"label": "Safe", "actual": 70.0, "target": 50},
    {"label": "Edge zero", "actual": 30.0, "target": 0},
    {"label": "Edge hundred", "actual": 30.0, "target": 100},
    {"label": "No share", "actual": None, "target": 40},
    {"label": "Diversified (funds)", "actual": 20.0, "target": None},
]
WIDTHS = (600, 375)
TOLERANCE_PX = 2.0

# Each bar table, with its label and its cells: the rectangle of the cell, its own background, and the
# background and rectangle of the 8 px band inside it (the tick cell has no band).
MEASURE = """() => Array.from(document.querySelectorAll('table.bar')).map(t => {
  const bar = t.getBoundingClientRect();
  return {
    label: t.parentElement.parentElement.querySelector('td').textContent.trim(),
    left: bar.left, right: bar.right, width: bar.width,
    cells: Array.from(t.rows[0].cells).map(td => {
      const r = td.getBoundingClientRect();
      const band = td.querySelector('div');
      const b = band ? band.getBoundingClientRect() : null;
      return {
        left: r.left, right: r.right, top: r.top, bottom: r.bottom,
        bg: getComputedStyle(td).backgroundColor,
        fill: band ? getComputedStyle(band).backgroundColor : null,
        bandTop: b ? b.top : null, bandBottom: b ? b.bottom : null,
      };
    }),
  };
})"""


def rgb(hex_colour: str) -> str:
    """#1F3A5F -> rgb(31, 58, 95), the form that getComputedStyle reports."""
    r, g, b = (int(hex_colour[i:i + 2], 16) for i in (1, 3, 5))
    return f"rgb({r}, {g}, {b})"


class BriefEmailTickInBrowserTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if sync_playwright is None:
            raise unittest.SkipTest("the Playwright package is not installed (pip install -r requirements-dev.txt)")
        cls._playwright = sync_playwright().start()
        try:
            cls.browser = cls._playwright.chromium.launch()
        except Exception as e:  # missing browser binary, or one that cannot start here
            cls._playwright.stop()
            raise unittest.SkipTest(f"Chromium for Playwright is not available "
                                    f"(python -m playwright install chromium): {e}") from e

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls._playwright.stop()

    def measure(self, width: int) -> list[dict]:
        data = copy.deepcopy(DATA)
        data["allocation"]["rows"] = ROWS
        blocked = []
        with tempfile.TemporaryDirectory() as tmp:
            page_file = Path(tmp) / "brief-email.html"
            page_file.write_text(brief_email.render_email(data), encoding="utf-8")
            context = self.browser.new_context(viewport={"width": width, "height": 900})

            def block_remote(route):
                if route.request.url.startswith(("http://", "https://")):
                    blocked.append(route.request.url)
                    route.abort()
                else:
                    route.continue_()

            context.route("**/*", block_remote)
            try:
                page = context.new_page()
                page.goto(page_file.as_uri())
                bars = page.evaluate(MEASURE)
            finally:
                context.close()
        self.assertEqual(blocked, [], "the e-mail asked for a remote address")
        return bars

    def test_tick_and_fill_for_every_row_at_phone_and_desktop_width(self):
        ink, navy, grey = rgb(brief.INK), rgb(brief.NAVY), rgb(brief.STOP_GREY)
        self.assertEqual(len({ink, navy, grey}), 3, "the tick must not look like a fill")
        for width in WIDTHS:
            bars = self.measure(width)
            self.assertEqual([b["label"] for b in bars], [r["label"] for r in ROWS])
            for bar, row in zip(bars, ROWS):
                share, target = row["actual"] or 0.0, row["target"]
                with self.subTest(width=width, label=row["label"]):
                    cells = bar["cells"]
                    bar_width = bar["right"] - bar["left"]
                    self.assertGreater(bar_width, 150)
                    self.assertLessEqual(bar["right"], width + 0.5)  # stays inside the viewport
                    self.assertLessEqual(bar_width, min(width, brief_email.MAX_W) + 0.5)

                    ticks = [c for c in cells if c["bg"] == ink]
                    self.assertEqual(len(ticks), 0 if target is None else 1)
                    bands = [c for c in cells if c["fill"] is not None]
                    self.assertTrue(bands, "the bar has no band")

                    filled = [c for c in cells if c["fill"] in (navy, grey)]
                    if share > 0:
                        fill_end = max(c["right"] for c in filled)
                        self.assertAlmostEqual(fill_end, bar["left"] + share / 100 * bar_width,
                                               delta=TOLERANCE_PX)
                    else:
                        self.assertEqual(filled, [])

                    if target is None:
                        continue
                    tick = ticks[0]
                    centre = (tick["left"] + tick["right"]) / 2
                    self.assertAlmostEqual(centre, bar["left"] + target / 100 * bar_width, delta=TOLERANCE_PX)
                    self.assertAlmostEqual(tick["bottom"] - tick["top"], 16, delta=1)
                    band = bands[0]
                    self.assertLessEqual(tick["top"], band["bandTop"] - 3)     # reaches above the bar
                    self.assertGreaterEqual(tick["bottom"], band["bandBottom"] + 3)  # and below it

    def test_the_todo_box_and_the_web_button_fit_at_phone_and_desktop_width(self):  # #198
        data = copy.deepcopy(DATA)
        data["actions"] = [dict(data["actions"][0], action=c) for c in ("SELL", "REDUCE", "REVIEW", "BUY", "ADD")]
        for width in (390, 800):
            with tempfile.TemporaryDirectory() as tmp:
                page_file = Path(tmp) / "brief-email.html"
                page_file.write_text(brief_email.render_email(data, web_url="https://b.example.com", run_date="2026-12-11"),
                                     encoding="utf-8")
                context = self.browser.new_context(viewport={"width": width, "height": 900})
                try:
                    page = context.new_page()
                    page.goto(page_file.as_uri())
                    got = page.evaluate("""() => {
                        const b = document.querySelector('.web-button a').getBoundingClientRect();
                        const box = document.querySelector('.todo').getBoundingClientRect();
                        const column = document.querySelector('table.wrap').getBoundingClientRect();
                        return {scroll: document.documentElement.scrollWidth, button: [b.left, b.right, b.height],
                                box: [box.left, box.right], column: [column.left, column.right]};
                    }""")
                finally:
                    context.close()
            with self.subTest(width=width):
                self.assertLessEqual(got["scroll"], width)
                self.assertGreaterEqual(got["button"][2], 44)
                for edge in (got["button"][0], got["box"][0]):
                    self.assertGreaterEqual(edge, got["column"][0] - 0.5)
                for edge in (got["button"][1], got["box"][1]):
                    self.assertLessEqual(edge, got["column"][1] + 0.5)


if __name__ == "__main__":
    unittest.main()
