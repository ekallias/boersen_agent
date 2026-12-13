"""Headless-browser checks of the narrow and touch layouts (issue 70), with generated data only.

At 767 px and below the nine stacked tables show one block per row with each value's column name above it; no page
is wider than the screen from 390 px up; on a touch screen every link, button, field and summary is 44 px high at
768 and 1024 px; a mouse at 1280 px keeps the desktop sizes. The data is seeded with long generated text: multi-word
names, one long word, two-sentence rationales with an override reason, every market regime label, a recorded buy and
a security with history. Run in English and in German (the subclass below).

Set NARROW_SCREENSHOTS to a folder to also write full-page screenshots there (daily, issue, trades at 390, 768 and
1280 px); without it the screenshot test is skipped.
"""
import os
from datetime import date
from types import SimpleNamespace

from boersen_agent.portfolio import record_trade
from boersen_agent.store import Store
from tests import web_support as ws
from tests.browser_support import LONG_ISIN, LONG_NAME, SIGNED_IN_PAGES, STOCK_ISIN, seed_all
from tests.test_browser import (NOT_FOUND_PAGE, SMALL_TARGETS_JS, TAP_EXEMPT_LINKS, TAP_MIN, BrowserTestCase,
                                open_details)
from tests.test_web_charts import brief_action

PHONE = 390
TABLET_WIDTHS = (641, 720, 768)
TOUCH_SIZES = ((768, 1024), (1024, 768))
DESKTOP = (1280, 800)
CHART_DATES = ["2026-10-02", "2026-10-09", "2026-10-16"]
CHART_AVERAGES = {"ma10": [None, 10.2, 10.4], "ma39": [10.1, 10.2, 10.3]}
PHRASE_NAME = "Beispiel Aktiengesellschaft für Chemie und Holding Deutschland"
LONG_WORD = "Wachstumsaussichten"
# The nine tables of issue 70, by page: the count of stacked tables each page has at 390 px.
STACKED_PER_PAGE = {"daily": 2, "issue": 3, "security": 1, "settings": 1, "trades": 2}
# Every market regime label the computation can give (signals.compute_market), with a state and a source.
REGIME = [
    {"key": "zinsstruktur", "label": "Zinsstruktur", "now": 1, "newsletter": 1, "source": "computed",
     "marker": "V", "detail": "", "diverges": False},
    {"key": "index_trend", "label": "Index-Trend", "now": -1, "newsletter": 1, "source": "computed",
     "marker": "I", "detail": "", "diverges": True},
    {"key": "anleihezinsen", "label": "Anleihezinsen", "now": 0, "newsletter": None, "source": "computed",
     "marker": "V", "detail": "", "diverges": False},
    {"key": "oel", "label": "Ölpreis", "now": None, "newsletter": 1, "source": "missing", "marker": "U",
     "detail": "data missing or no breakout yet", "diverges": False},
    {"key": "crb", "label": "CRB-Index", "now": None, "newsletter": None, "source": "missing", "marker": "V",
     "detail": "no free CRB data; rule needs the index", "diverges": False},
    {"key": "dollar", "label": "US-Dollar-Euro", "now": 1, "newsletter": -1, "source": "newsletter",
     "marker": "U", "detail": "", "diverges": False},
    {"key": "saison", "label": "Saisonfaktor", "now": -1, "newsletter": None, "source": "computed", "marker": "V",
     "detail": "", "diverges": False},
    {"key": "sicherheit", "label": "Sicherheitssystem (2 of 3)", "now": 1, "newsletter": 1, "source": "computed",
     "marker": "V", "detail": "", "diverges": False},
    {"key": "short_term", "label": "Kurzfristige Trend-Methoden", "now": 0, "newsletter": 0, "source": "newsletter",
     "marker": "I", "detail": "uses their stock universe", "diverges": False},
]

# Each page's table rows with the title (first) cell not labelled; every other value has its column name above it.
STACK_CELLS_JS = """() => Array.from(document.querySelectorAll('table.stack')).map(t => {
  const head = Array.from(t.querySelectorAll('tr:first-child th')).map(th => th.textContent.trim());
  const rows = Array.from(t.querySelectorAll('tr:not(:first-child)')).map(tr => Array.from(tr.children).map(td => {
    const r = td.getBoundingClientRect();
    return { title: td.classList.contains('row-title'), label: td.dataset.label || null,
             before: getComputedStyle(td, '::before').content, action: !!td.querySelector('a, button, form'),
             text: td.textContent.trim().slice(0, 40), left: r.left, right: r.right, lines: td.getClientRects().length,
             scrollWide: td.scrollWidth > td.clientWidth + 1 };
  }));
  return { head, rows, display: getComputedStyle(t).display };
})"""


def seed_long_text(root):
    """Generated data with long text on the daily, issue, security, settings and trades pages (on top of seed_all)."""
    store = Store(root / "data" / "agent.db")
    try:
        daily = {
            "headline": "Testlauf mit langem Text", "summary": "Synthetische Zusammenfassung.",
            "market_view": {"stance": "neutral", "confidence": 50, "reasoning": "Testwerte."},
            "risks": ["Testrisiko"], "questions_for_user": [],
            "position_calls": [
                {"key": STOCK_ISIN, "name": PHRASE_NAME, "action": "SELL", "confidence": 70,
                 "rationale": f"Der Kurs liegt unter dem Stopp. {LONG_WORD} sind schwach, daher wird die Position "
                              "reduziert.", "rule_action": "HOLD", "rule_agreement": "disagrees",
                 "override_reason": LONG_WORD},
                {"key": LONG_ISIN, "name": LONG_NAME, "action": "HOLD", "confidence": 55,
                 "rationale": "Erster Satz mit Bindestrich: Hoch-Qualität. Zweiter Satz ohne Umbruchhilfe.",
                 "rule_action": "BUY", "rule_agreement": "disagrees", "override_reason": ""},
            ],
        }
        store.save_analysis(ws.DAILY_DATE, "daily", SimpleNamespace(model="test-model", data=daily, usage={}),
                            "2026-11-05T08:00:00+01:00")
        store.save_chart_inputs(ws.DAILY_DATE, "daily", [brief_action(CHART_DATES, CHART_AVERAGES),
                                                         {"kind": "regime", "key": "all", "data": REGIME}])
        issue = {
            "headline": "Testausgabe mit langem Text", "summary": "Synthetische Ausgabe.",
            "newsletter_summary": ["Ein Punkt mit einigen Wörtern über Zinsen und Anleihen."],
            "market_view": {"stance": "cautious", "confidence": 40, "reasoning": "Test."},
            "position_calls": [
                {"key": STOCK_ISIN, "name": PHRASE_NAME, "action": "HOLD", "confidence": 61,
                 "rationale": f"Erster Satz. Zweiter Satz mit {LONG_WORD} und einem Bindestrich: Wert-Anlage.",
                 "rule_action": "SELL", "rule_agreement": "disagrees", "override_reason": LONG_WORD}],
            "new_ideas": [{"key": "name:testwert", "name": "Testwert Holding Donaudampfschifffahrt AG",
                           "action": "WATCH", "confidence": 55,
                           "rationale": f"Idee mit {LONG_WORD}, Qualität und Bindestrich-Wörtern."}],
            "newsletter_picks": [{"key": "name:testpick", "name": "Testpick Gesellschaft Mit Sehr Langem Namen",
                                  "action": "SELL", "confidence": 60,
                                  "rationale": "Pick mit einem langen Satz. Noch ein Satz über den Kurs.",
                                  "verdict": "questionable"}],
        }
        store.save_analysis(ws.ISSUE_RUN, "issue", SimpleNamespace(model="test-model", data=issue, usage={}),
                            "2026-05-30T09:00:00+02:00")
        record_trade(store, "buy", 4, 20, "EUR", date(2026, 11, 5), isin=LONG_ISIN, symbol=None,
                     name=f"{LONG_WORD} Donaudampfschifffahrt AG", when="2026-10-01")
        record_trade(store, "buy", 10, 5, "EUR", date(2026, 11, 5), isin=STOCK_ISIN, symbol="BSP.DE",
                     name=PHRASE_NAME, when="2026-10-02")
    finally:
        store.close()


class NarrowLayoutBrowserTests(BrowserTestCase):
    """Issue 70: the narrow and touch layouts. Subclasses run the same tests in German."""

    @classmethod
    def seed(cls, root):
        seed_all(root)
        seed_long_text(root)

    def pages(self):
        return SIGNED_IN_PAGES + [("trades", "/trades"), ("trades-record", "/trades/record")]

    def signed_in(self, width, height=800, touch=False):
        context, seen = self.open_context(width, height, touch=touch)
        page = context.new_page()
        self.watch(page, seen)
        self.sign_in(page)
        return context, page, seen

    def test_no_page_is_wider_than_the_screen_from_390_to_768_px(self):
        for width in (PHONE,) + TABLET_WIDTHS:
            context, page, seen = self.signed_in(width)
            for name, path in self.pages():
                with self.subTest(width=width, page=name):
                    page.goto(self.server.url + path)
                    page.wait_for_load_state("networkidle")
                    scroll = page.evaluate("document.documentElement.scrollWidth")
                    self.assertLessEqual(scroll, width, f"{name} at {width} px is {scroll} px wide")
            self.assertEqual(seen["errors"], [], f"console or network errors at {width} px")
            context.close()

    def test_at_390_px_every_scroll_box_fits_its_table(self):
        context, page, _seen = self.signed_in(PHONE)
        for name, path in self.pages():
            with self.subTest(page=name):
                page.goto(self.server.url + path)
                page.wait_for_load_state("networkidle")
                boxes = page.evaluate("Array.from(document.querySelectorAll('.table-wrap')).map(w => "
                                      "({ scroll: w.scrollWidth, client: w.clientWidth }))")
                for box in boxes:
                    self.assertLessEqual(box["scroll"], box["client"] + 1,
                                         f"{name}: a table box is {box['scroll']} px wide in {box['client']} px")
        context.close()

    def test_at_641_to_768_px_no_table_box_scrolls_sideways(self):
        for width in TABLET_WIDTHS:
            context, page, _seen = self.signed_in(width)
            for name, path in self.pages():
                with self.subTest(width=width, page=name):
                    page.goto(self.server.url + path)
                    page.wait_for_load_state("networkidle")
                    boxes = page.evaluate("Array.from(document.querySelectorAll('.table-wrap')).map(w => "
                                          "({ scroll: w.scrollWidth, client: w.clientWidth }))")
                    for box in boxes:
                        self.assertLessEqual(box["scroll"], box["client"] + 1,
                                             f"{name} at {width} px: a table box is {box['scroll']} px in "
                                             f"{box['client']} px")
            context.close()

    def test_the_nine_tables_stack_at_390_px_with_each_value_named(self):
        context, page, _seen = self.signed_in(PHONE)
        for name, expected in STACKED_PER_PAGE.items():
            path = {"daily": f"/daily/{ws.DAILY_DATE}", "issue": f"/issues/{ws.ISSUE_KEY}",
                    "security": f"/securities/{STOCK_ISIN}", "settings": "/settings", "trades": "/trades"}[name]
            with self.subTest(page=name):
                page.goto(self.server.url + path)
                page.wait_for_load_state("networkidle")
                tables = page.evaluate(STACK_CELLS_JS)
                self.assertEqual(len(tables), expected, f"{name}: stacked tables")
                for table in tables:
                    self.assertEqual(table["display"], "block", f"{name}: a table is not stacked")
                    self.assertTrue(table["head"], f"{name}: the header row is missing from the page")
                    for row in table["rows"]:
                        self.assertEqual(len(row), len(table["head"]), f"{name}: a row has a different cell count")
                        for head, cell in zip(table["head"], row):
                            where = f"{name}: cell under '{head}' ({cell['text']!r})"
                            self.assertLessEqual(cell["left"], PHONE, where)
                            self.assertLessEqual(cell["right"], PHONE, where)
                            self.assertFalse(cell["scrollWide"], where + " is cut off")
                            if cell["title"] or not head:
                                continue  # the row title, or a column with no name (Edit, Reset) and a link or button
                            if cell["label"] is None:
                                self.assertTrue(cell["action"], where + " has no column name")
                                continue
                            self.assertEqual(cell["before"], f'"{cell["label"]}"', where + " is not named above")
        context.close()

    def test_long_text_wraps_at_spaces_inside_the_screen(self):
        context, page, _seen = self.signed_in(PHONE)
        page.goto(f"{self.server.url}/daily/{ws.DAILY_DATE}")
        page.wait_for_load_state("networkidle")
        title = page.evaluate("(() => { const td = document.querySelector('table.stack td.row-title');"
                              " const r = document.createRange(); r.selectNodeContents(td.querySelector('a'));"
                              " return { lines: new Set(Array.from(r.getClientRects()).map(b => Math.round(b.top))).size,"
                              " text: td.textContent.trim() }; })()")
        self.assertGreaterEqual(title["lines"], 2, "a long security name does not wrap onto a second line")
        self.assertIn(PHRASE_NAME, title["text"])
        context.close()

    def test_touch_screens_have_44_px_tap_targets_on_every_page(self):
        for width, height in TOUCH_SIZES:
            context, page, seen = self.signed_in(width, height, touch=True)
            self.assertTrue(page.evaluate("matchMedia('(pointer: coarse)').matches"),
                            "the touch context does not report a coarse pointer")
            pages = [("sign-in", "/login")] + self.pages() + [NOT_FOUND_PAGE]
            for name, path in pages:
                with self.subTest(width=width, page=name):
                    if name == "sign-in":
                        context.clear_cookies()
                    page.goto(self.server.url + path)
                    page.wait_for_load_state("networkidle")
                    if page.locator(".chart").count():
                        page.wait_for_selector(".chart .main-svg", timeout=20000)
                    open_details(page)
                    scroll = page.evaluate("document.documentElement.scrollWidth")
                    self.assertLessEqual(scroll, width, f"{name} at {width} px is {scroll} px wide")
                    small = page.evaluate(SMALL_TARGETS_JS, TAP_EXEMPT_LINKS)
                    self.assertEqual(small, [], f"{name} at {width}x{height}: tap targets under {TAP_MIN} px")
                    if name != NOT_FOUND_PAGE[0]:  # the not-found page answers 404 by design
                        self.assertEqual(seen["errors"], [], f"{name}: console or network errors")
                    seen["errors"].clear()
                    if name == "sign-in":
                        self.sign_in(page)
            context.close()

    def test_the_review_page_has_44_px_tap_targets_on_touch(self):
        context, page, _seen = self.signed_in(768, 1024, touch=True)
        page.goto(self.server.url + "/trades/record")
        page.wait_for_load_state("networkidle")
        page.fill("#isin", LONG_ISIN)
        page.fill("#quantity", "2")
        page.fill("#price", "21")
        page.fill("#date", "2026-10-03")
        page.locator("main form.trade-form button[type=submit]").click()
        page.wait_for_load_state("networkidle")
        self.assertIn("/review", page.url)
        open_details(page)
        small = page.evaluate(SMALL_TARGETS_JS, TAP_EXEMPT_LINKS)
        self.assertEqual(small, [], f"the review page at 768x1024: tap targets under {TAP_MIN} px")
        context.close()

    def test_a_mouse_at_1280_px_keeps_the_desktop_sizes_and_table_headers(self):
        context, page, seen = self.signed_in(*DESKTOP)
        page.goto(f"{self.server.url}/daily/{ws.DAILY_DATE}")
        page.wait_for_load_state("networkidle")
        # Checks the tables by element, not by the stack class, so the same test runs on the old code.
        tables = page.evaluate("Array.from(document.querySelectorAll('main table')).map(t => ({"
                               "display: getComputedStyle(t).display,"
                               "heads: Array.from(t.querySelectorAll('th')).map(th => th.getBoundingClientRect().height)}))")
        self.assertEqual(len(tables), STACKED_PER_PAGE["daily"])
        for table in tables:
            self.assertEqual(table["display"], "table", "a daily table is not a table on the desktop")
            self.assertTrue(table["heads"] and all(h > 0 for h in table["heads"]),
                            "a desktop table header is not shown")
        page.goto(self.server.url + "/settings")
        page.wait_for_load_state("networkidle")
        button = page.locator("main button[type=submit]").first.bounding_box()
        self.assertEqual(round(button["height"]), 40, "the desktop button height changed")
        field = page.locator("input.input").first.bounding_box()
        self.assertEqual(round(field["height"]), 40, "the desktop field height changed")
        self.assertEqual(seen["errors"], [])
        context.close()

    def test_screenshots(self):
        out = os.environ.get("NARROW_SCREENSHOTS")
        if not out:
            self.skipTest("set NARROW_SCREENSHOTS to a folder to write the narrow-layout screenshots")
        for width, height in ((PHONE, 844), (768, 1024), DESKTOP):
            context, page, _seen = self.signed_in(width, height)
            for name, path in (("daily", f"/daily/{ws.DAILY_DATE}"), ("issue", f"/issues/{ws.ISSUE_KEY}"),
                               ("trades", "/trades")):
                page.goto(self.server.url + path)
                page.wait_for_load_state("networkidle")
                page.screenshot(path=os.path.join(out, f"{name}-{width}.png"), full_page=True)
            context.close()


class NarrowLayoutGermanBrowserTests(NarrowLayoutBrowserTests):
    """The same checks with the report language set to German."""

    @classmethod
    def make_app(cls, root):
        import dataclasses
        app = ws.make_app(root)
        app.state.cfg = dataclasses.replace(app.state.cfg, report_language="de")
        return app


if __name__ == "__main__":
    import unittest
    unittest.main()
