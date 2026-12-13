"""Headless-browser checks of the narrow and touch layouts (issue 70), with generated data only.

At 767 px and below the stacked tables show one block per row with each value's column name above it; no page is
wider than the screen from 390 px up; the daily and issue tables stay real tables from 768 px; on a touch screen every
link, button, field and summary is 44 px high at 768 and 1024 px; a mouse at 1280 px keeps the desktop sizes. The
data is seeded with long generated text: multi-word names, one long word, two-sentence rationales with an override
reason, every market regime label, a recorded buy and a security with history. The two trade review pages (record
and edit) are reached by submitting the trade form. Run in English and in German (the subclass below).

Set NARROW_SCREENSHOTS to a folder to also write full-page screenshots there (daily, issue, trades at 390, 768 and
1280 px); without it the screenshot test is skipped.
"""
import os
from datetime import date
from types import SimpleNamespace

from boersen_agent.portfolio import record_split, record_trade
from boersen_agent.store import Store
from tests import web_support as ws
from tests.browser_support import LONG_ISIN, LONG_NAME, SIGNED_IN_PAGES, STOCK_ISIN, seed_all
from tests.test_browser import (NOT_FOUND_PAGE, SMALL_TARGETS_JS, TAP_EXEMPT_LINKS, TAP_MIN, BrowserTestCase,
                                open_details)
from tests.test_web_charts import brief_action

PHONE = 390
STACKED_WIDTHS = (PHONE, 641, 720, 767)
TABLET_WIDTHS = (641, 720, 768)
TOUCH_SIZES = ((768, 1024), (1024, 768))
WIDE_WIDTHS = (768, 1024)
DESKTOP = (1280, 800)
CHART_DATES = ["2026-10-02", "2026-10-09", "2026-10-16"]
CHART_AVERAGES = {"ma10": [None, 10.2, 10.4], "ma39": [10.1, 10.2, 10.3]}
PHRASE_NAME = "Beispiel Aktiengesellschaft für Chemie und Holding Deutschland"
LONG_WORD = "Wachstumsaussichten"
# The stacked tables of issue 70, by page: how many each page has (the review pages depend on the trade).
STACKED_PER_PAGE = {"daily": 2, "issue": 3, "security": 1, "settings": 1, "trades": 3,
                    "trade-review": 1, "trade-edit-review": 2}
# Where each page lives; None means the page is reached by submitting the trade form (see open_page).
STACK_PATHS = {"daily": f"/daily/{ws.DAILY_DATE}", "issue": f"/issues/{ws.ISSUE_KEY}",
               "security": f"/securities/{STOCK_ISIN}", "settings": "/settings", "trades": "/trades",
               "trade-review": None, "trade-edit-review": None}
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

# Each stacked table: its header names, and each row with its width and cells. The title cell (row-title) is not
# labelled; every other value has its column name above it (the ::before content).
STACK_CELLS_JS = """() => Array.from(document.querySelectorAll('table.stack')).map(t => {
  const head = Array.from(t.querySelectorAll('tr:first-child th')).map(th => th.textContent.trim());
  const rows = Array.from(t.querySelectorAll('tr:not(:first-child)')).map(tr => ({
    width: tr.getBoundingClientRect().width,
    cells: Array.from(tr.children).map(td => {
      const r = td.getBoundingClientRect();
      return { title: td.classList.contains('row-title'), label: td.dataset.label || null,
               before: getComputedStyle(td, '::before').content, action: !!td.querySelector('a, button, form'),
               text: td.textContent.trim().slice(0, 40), left: r.left, right: r.right, width: r.width,
               scrollWide: td.scrollWidth > td.clientWidth + 1, transform: getComputedStyle(td).textTransform,
               fontSize: getComputedStyle(td).fontSize, spacing: getComputedStyle(td).letterSpacing };
    })}));
  return { head, rows, display: getComputedStyle(t).display };
})"""

# Each table in the main content: its display and the heights of its first (header) row's cells.
TABLE_HEADS_JS = """() => Array.from(document.querySelectorAll('main table')).map(t => ({
  display: getComputedStyle(t).display,
  heads: t.rows.length ? Array.from(t.rows[0].cells).map(c => c.getBoundingClientRect().height) : []}))"""

# Every word of the cells matched by the selector that is split across lines. A word with a hyphen may break at the
# hyphen, so it is skipped; any other split word must be wider than its row (the table row, or the stacked block),
# or it broke inside the word.
SPLIT_WORDS_JS = """(selector) => {
  const out = [];
  document.querySelectorAll(selector).forEach(cell => {
    const rowWidth = cell.parentElement.getBoundingClientRect().width;
    const walker = document.createTreeWalker(cell, NodeFilter.SHOW_TEXT);
    let node;
    while ((node = walker.nextNode())) {
      const re = /\\S+/g;
      let m;
      while ((m = re.exec(node.textContent))) {
        if (m[0].includes('-')) continue;
        const range = document.createRange();
        range.setStart(node, m.index);
        range.setEnd(node, m.index + m[0].length);
        if (range.getClientRects().length < 2) continue;
        const cs = getComputedStyle(cell);
        const probe = document.createElement('span');
        probe.textContent = m[0];
        probe.style.cssText = 'position:absolute;left:0;top:0;white-space:nowrap;font-family:' + cs.fontFamily +
          ';font-size:' + cs.fontSize + ';font-weight:' + cs.fontWeight + ';letter-spacing:' + cs.letterSpacing +
          ';text-transform:' + cs.textTransform;
        document.body.appendChild(probe);
        const wordWidth = probe.getBoundingClientRect().width;
        probe.remove();
        out.push({ word: m[0], wordWidth: wordWidth, rowWidth: rowWidth });
      }
    }
  });
  return out;
}"""

RECORD_FORM = {"quantity": "2", "price": "21", "date": "2026-10-03"}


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
        # A security is a link only when a stored call has its key (the page then has its security link): both
        # long-text securities get one, so the daily and issue tables carry links with long names.
        store.save_suggestions(ws.DAILY_DATE, "daily", [
            {"key": STOCK_ISIN, "name": PHRASE_NAME, "action": "SELL", "confidence": 70,
             "isin": STOCK_ISIN, "symbol": None},
            {"key": LONG_ISIN, "name": LONG_NAME, "action": "HOLD", "confidence": 55,
             "isin": LONG_ISIN, "symbol": None}])
        # The daily calls are listed in the order of the brief's charts, so the long-name security gets one too.
        long_chart = brief_action(CHART_DATES, CHART_AVERAGES)
        long_chart.update(key=LONG_ISIN, position=1)
        long_chart["data"].update(key=LONG_ISIN, name=LONG_NAME)
        store.save_chart_inputs(ws.DAILY_DATE, "daily", [brief_action(CHART_DATES, CHART_AVERAGES), long_chart,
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
        store.save_analysis(ws.ISSUE_RUN, f"issue:{ws.ISSUE_KEY}",
                            SimpleNamespace(model="test-model", data=issue, usage={}), "2026-05-30T09:00:00+02:00")
        record_trade(store, "buy", 4, 20, "EUR", date(2026, 11, 5), isin=LONG_ISIN, symbol=None,
                     name=f"{LONG_WORD} Donaudampfschifffahrt AG", when="2026-10-01")
        record_trade(store, "buy", 10, 5, "EUR", date(2026, 11, 5), isin=STOCK_ISIN, symbol="BSP.DE",
                     name=PHRASE_NAME, when="2026-10-02")
        # A recorded split of the long-name holding (#168): the trades page then shows the splits table too.
        record_split(store, ratio="10:1", when="2026-10-05", today=date(2026, 11, 5), isin=LONG_ISIN)
    finally:
        store.close()


class NarrowLayoutBrowserTests(BrowserTestCase):
    """Issue 70: the narrow and touch layouts. Subclasses run the same tests in German."""

    @classmethod
    def seed(cls, root):
        seed_all(root)
        seed_long_text(root)

    def pages(self):
        """(name, path) for every signed-in page; a path of None is a review page (see open_page)."""
        return SIGNED_IN_PAGES + [("trades", "/trades"), ("trades-record", "/trades/record"),
                                  ("trade-review", None), ("trade-edit-review", None)]

    def open_page(self, page, name, path):
        """Opens a page. The two review pages come from submitting the trade form, as a POST cannot be reloaded."""
        if path is not None:
            page.goto(self.server.url + path)
            page.wait_for_load_state("networkidle")
            return
        if name == "trade-review":
            page.goto(self.server.url + "/trades/record")
            page.wait_for_load_state("networkidle")
            # The holding with the long name, from the menu: the form then needs no ISIN or name.
            held = page.locator("#security option", has_text=LONG_WORD).first.get_attribute("value")
            page.select_option("#security", held)
            page.fill("#quantity", RECORD_FORM["quantity"])
            page.fill("#price", RECORD_FORM["price"])
            page.fill("#date", RECORD_FORM["date"])
        else:
            page.goto(self.server.url + "/trades")
            page.wait_for_load_state("networkidle")
            # The buy with the long name: its edit link is in the same row.
            edit = page.locator("tr", has_text=LONG_WORD).locator('a[href^="/trades/edit/"]').first
            page.goto(self.server.url + edit.get_attribute("href"))
            page.wait_for_load_state("networkidle")
        page.locator("main form.trade-form button[type=submit]").click()
        page.wait_for_load_state("networkidle")
        self.assertIn("/review", page.url, f"{name}: the trade form did not reach the review page")
        # The form answers an invalid trade on the same URL with an error notice; that is not a review page.
        self.assertEqual(page.locator(".notice.error").count(), 0, f"{name}: the trade form shows an error")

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
                    self.open_page(page, name, path)
                    scroll = page.evaluate("document.documentElement.scrollWidth")
                    self.assertLessEqual(scroll, width, f"{name} at {width} px is {scroll} px wide")
            self.assertEqual(seen["errors"], [], f"console or network errors at {width} px")
            context.close()

    def test_at_390_px_every_scroll_box_fits_its_table(self):
        context, page, _seen = self.signed_in(PHONE)
        for name, path in self.pages():
            with self.subTest(page=name):
                self.open_page(page, name, path)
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
                    self.open_page(page, name, path)
                    boxes = page.evaluate("Array.from(document.querySelectorAll('.table-wrap')).map(w => "
                                          "({ scroll: w.scrollWidth, client: w.clientWidth }))")
                    for box in boxes:
                        self.assertLessEqual(box["scroll"], box["client"] + 1,
                                             f"{name} at {width} px: a table box is {box['scroll']} px in "
                                             f"{box['client']} px")
            context.close()

    def test_the_stacked_tables_name_every_value_from_390_to_767_px(self):
        for width in STACKED_WIDTHS:
            context, page, _seen = self.signed_in(width)
            for name, expected in STACKED_PER_PAGE.items():
                with self.subTest(width=width, page=name):
                    self.open_page(page, name, STACK_PATHS[name])
                    tables = page.evaluate(STACK_CELLS_JS)
                    self.assertEqual(len(tables), expected, f"{name}: stacked tables")
                    for table in tables:
                        self.assertEqual(table["display"], "block", f"{name}: a table is not stacked")
                        self.assertTrue(table["head"], f"{name}: the header row is missing from the page")
                        for row in table["rows"]:
                            cells = row["cells"]
                            self.assertEqual(len(cells), len(table["head"]), f"{name}: a row has a different cell count")
                            for head, cell in zip(table["head"], cells):
                                where = f"{name} at {width} px: cell under '{head}' ({cell['text']!r})"
                                self.assertLessEqual(cell["left"], width, where)
                                self.assertLessEqual(cell["right"], width, where)
                                self.assertFalse(cell["scrollWide"], where + " is cut off")
                                self.assertGreaterEqual(cell["width"], row["width"] - 2, where + " is not full width")
                                if cell["title"]:
                                    # The row title looks like the other stacked tables' titles: not the uppercase
                                    # header style that a review page's title cell (a th) would otherwise get.
                                    self.assertEqual((cell["transform"], cell["spacing"], cell["fontSize"]),
                                                     ("none", "normal", "15px"), where + " title style differs")
                                if cell["title"] or not head:
                                    continue  # the row title, or a column with no name (Edit, Reset)
                                if cell["label"] is None:
                                    self.assertTrue(cell["action"], where + " has no column name")
                                    continue
                                self.assertEqual(cell["before"], f'"{cell["label"]}"', where + " is not named above")
            context.close()

    def test_long_text_wraps_at_spaces_inside_the_screen(self):
        context, page, _seen = self.signed_in(PHONE)
        page.goto(f"{self.server.url}/daily/{ws.DAILY_DATE}")
        page.wait_for_load_state("networkidle")
        title = page.evaluate("(() => { const td = document.querySelector('table.stack .row-title');"
                              " const r = document.createRange(); r.selectNodeContents(td.querySelector('a'));"
                              " return { lines: new Set(Array.from(r.getClientRects()).map(b => Math.round(b.top))).size,"
                              " text: td.textContent.trim() }; })()")
        self.assertGreaterEqual(title["lines"], 2, "a long security name does not wrap onto a second line")
        self.assertIn(PHRASE_NAME, title["text"])
        context.close()

    def test_long_words_break_only_when_one_word_is_wider_than_the_row(self):
        context, page, _seen = self.signed_in(PHONE)
        for name in ("daily", "issue", "trades", "trade-review", "trade-edit-review"):
            with self.subTest(page=name):
                self.open_page(page, name, STACK_PATHS[name])
                for item in page.evaluate(SPLIT_WORDS_JS, "table.stack td, table.stack th"):
                    self.assertGreater(item["wordWidth"], item["rowWidth"],
                                       f"{name}: '{item['word']}' breaks inside the word though it fits the row")
        context.close()

    def test_at_768_px_and_wider_a_name_never_breaks_inside_a_word(self):
        """The real tables (daily and issue) keep names whole: a word breaks only if it is wider than the table row.
        The touch sizes and the mouse size are all checked, as the table names are the same at each size."""
        for width, height, touch in ((768, 1024, True), (1024, 768, True), (DESKTOP[0], DESKTOP[1], False)):
            context, page, seen = self.signed_in(width, height, touch=touch)
            for name in ("daily", "issue"):
                with self.subTest(width=width, height=height, touch=touch, page=name):
                    self.open_page(page, name, STACK_PATHS[name])
                    cells = page.evaluate("document.querySelectorAll('main table td').length")
                    self.assertGreater(cells, 0, f"{name} at {width} px: no table cells to check")
                    for item in page.evaluate(SPLIT_WORDS_JS, "main table td, main table th"):
                        self.assertGreater(item["wordWidth"], item["rowWidth"],
                                           f"{name} at {width}x{height}: '{item['word']}' breaks inside the word "
                                           f"though it fits the row")
            self.assertEqual(seen["errors"], [], f"console or network errors at {width}x{height}")
            context.close()

    def test_at_390_px_a_one_word_link_name_fits_its_box(self):
        """A link whose name is one long word (LONG_NAME) cannot push its table box or the page wider than the screen."""
        context, page, _seen = self.signed_in(PHONE)
        self.open_page(page, "daily", STACK_PATHS["daily"])
        link = page.locator("table.stack td.row-title a", has_text=LONG_NAME)
        self.assertEqual(link.count(), 1, "the one-word link name is not on the daily page")
        fit = link.evaluate("a => { const r = a.getBoundingClientRect(); const box = a.closest('.table-wrap');"
                            " const b = box.getBoundingClientRect(); return { right: r.right, boxRight: b.right,"
                            " scroll: box.scrollWidth, client: box.clientWidth, text: a.textContent.trim() }; }")
        self.assertEqual(fit["text"], LONG_NAME)
        self.assertLessEqual(fit["right"], PHONE, "the one-word link runs past the screen")
        self.assertLessEqual(fit["right"], fit["boxRight"] + 1, "the one-word link runs past its table box")
        self.assertLessEqual(fit["scroll"], fit["client"] + 1, "the table box scrolls sideways for the one-word link")
        context.close()

    def test_at_768_px_and_wider_the_daily_and_issue_tables_stay_tables_with_headers(self):
        for width, height in ((768, 1024), (1024, 768)):
            context, page, seen = self.signed_in(width, height)
            for name, path in (("daily", STACK_PATHS["daily"]), ("issue", STACK_PATHS["issue"])):
                with self.subTest(width=width, page=name):
                    self.open_page(page, name, path)
                    tables = page.evaluate(TABLE_HEADS_JS)
                    self.assertEqual(len(tables), STACKED_PER_PAGE[name], f"{name} at {width} px: tables")
                    for table in tables:
                        self.assertEqual(table["display"], "table", f"{name} at {width} px: not a real table")
                        self.assertTrue(table["heads"] and all(h > 0 for h in table["heads"]),
                                        f"{name} at {width} px: the header row is not shown")
            self.assertEqual(seen["errors"], [], f"console or network errors at {width}x{height}")
            context.close()

    def test_touch_screens_have_44_px_tap_targets_on_every_page(self):
        for width, height in TOUCH_SIZES:
            context, page, seen = self.signed_in(width, height, touch=True)
            self.assertTrue(page.evaluate("matchMedia('(pointer: coarse)').matches"),
                            "the touch context does not report a coarse pointer")
            # The edit form (not its review) is measured too: the buy with the long name, from the trades page.
            page.goto(self.server.url + "/trades")
            page.wait_for_load_state("networkidle")
            edit_form = page.locator("tr", has_text=LONG_WORD).locator('a[href^="/trades/edit/"]').first
            pages = ([("sign-in", "/login")] + self.pages() + [("trade-edit", edit_form.get_attribute("href"))]
                     + [NOT_FOUND_PAGE])
            for name, path in pages:
                with self.subTest(width=width, page=name):
                    if name == "sign-in":
                        context.clear_cookies()
                    self.open_page(page, name, path)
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

    def test_a_mouse_at_1280_px_keeps_the_desktop_sizes_and_table_headers(self):
        context, page, seen = self.signed_in(*DESKTOP)
        for name in ("daily", "issue"):
            with self.subTest(page=name):
                self.open_page(page, name, STACK_PATHS[name])
                tables = page.evaluate(TABLE_HEADS_JS)
                # Checked by element, not by the stack class, so the same test runs on the old code.
                self.assertEqual(len(tables), STACKED_PER_PAGE[name], f"{name} at 1280 px: tables")
                for table in tables:
                    self.assertEqual(table["display"], "table", f"{name}: a table is not a table on the desktop")
                    self.assertTrue(table["heads"] and all(h > 0 for h in table["heads"]),
                                    f"{name}: a desktop table header is not shown")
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
