"""Headless-browser checks of the Positions table and phone cards (#76) at 1280 and 390 px, with generated data only.

Set POSITIONS_SCREENSHOTS to a folder to also write full-page screenshots there (positions-1280.png and
positions-390.png); without it the screenshot test is skipped.
"""
import json
import os
from pathlib import Path

from tests import positions_support as ps
from tests.test_browser import DESKTOP_HEIGHT, DESKTOP_WIDTH, PHONE_HEIGHT, PHONE_WIDTH, BrowserTestCase

RED = "rgb(179, 38, 30)"       # --red
AMBER_INK = "rgb(94, 60, 0)"  # --amber-ink
# Rows whose name links to a security page: each has a stored suggestion (#95).
LINKED_ROWS = {"Alpha AG": ps.ALPHA, "Beta AG": ps.BETA, "Gamma Fonds": ps.GAMMA, "Epsilon AG": ps.EPSILON}

ROW_BOX_JS = ("(name) => { const tr = Array.from(document.querySelectorAll('table.positions tbody tr'))"
              ".find(r => r.querySelector('.c-security a') && r.querySelector('.c-security a').textContent === name);"
              " const box = c => { const e = tr.querySelector('.' + c); const r = e.getBoundingClientRect();"
              " return [Math.round(r.left), Math.round(r.top)]; };"
              " return { security: box('c-security'), value: box('c-value'), call: box('c-call'), pnl: box('c-pnl'),"
              " stop: box('c-stop'), weight: box('c-weight') }; }")


# The strategy cards (#135): the Actual and Target figures of each bucket, as the text boxes of the figures.
STRATEGY_BOX_JS = ("() => Array.from(document.querySelectorAll('table.strategy tbody tr')).map(tr => {"
                   " const box = node => { const r = document.createRange(); r.selectNodeContents(node);"
                   " const b = r.getBoundingClientRect();"
                   " return { left: b.left, right: b.right, top: b.top, bottom: b.bottom }; };"
                   " const actual = tr.querySelector('td.c-actual'); const target = tr.querySelector('td.c-target');"
                   " return { label: box(actual.querySelector('.cell-label')), actual: box(actual.lastChild),"
                   " target: box(target.lastChild) }; })")
# The positions card whose name contains the given text (#135): the name's lines and the value's box.
NAME_BOX_JS = ("(name) => { const tr = Array.from(document.querySelectorAll('table.positions tbody tr'))"
               ".find(r => r.querySelector('td.c-security').textContent.includes(name));"
               " const cell = tr.querySelector('td.c-security'); const first = cell.firstChild;"
               " const r = document.createRange(); r.selectNodeContents(first);"
               " const lines = Array.from(r.getClientRects());"
               " const v = document.createRange(); v.selectNodeContents(tr.querySelector('td.c-value').firstChild);"
               " const vb = v.getBoundingClientRect();"
               " return { name: first.textContent.trim(), lines: lines.length,"
               " nameLeft: Math.min(...lines.map(l => l.left)), nameRight: Math.max(...lines.map(l => l.right)),"
               " nameTop: Math.min(...lines.map(l => l.top)), valueLeft: vb.left, valueTop: vb.top,"
               " cellRight: cell.getBoundingClientRect().right }; }")


class PositionsLongNameBrowserTests(BrowserTestCase):
    """#135: the long generated name of one positions card (one word, no space to break at) at 390 px."""
    LONG_NAME = "Donaudampfschifffahrtsgesellschaftskapitaensfonds"

    @classmethod
    def seed(cls, root):
        rows = [dict(r, name=cls.LONG_NAME) if r["key"] == ps.ALPHA else r for r in ps.ROWS]
        ps.seed_positions(root, rows=rows)

    def test_phone_long_name_wraps_in_full_and_stays_left_of_the_value(self):
        context, seen = self.open_context(PHONE_WIDTH, PHONE_HEIGHT)
        page = context.new_page()
        self.watch(page, seen)
        self.sign_in(page)
        page.goto(self.server.url + "/positions")
        page.wait_for_load_state("networkidle")
        box = page.evaluate(f"({NAME_BOX_JS})({json.dumps(self.LONG_NAME)})")
        self.assertEqual(box["name"], self.LONG_NAME, "the name is shown in full, not cut off")
        self.assertGreaterEqual(box["lines"], 2, "the long name wraps onto more lines")
        self.assertLessEqual(box["nameRight"], box["valueLeft"], f"the name runs under the value: {box}")
        self.assertLessEqual(box["nameRight"], box["cellRight"])
        self.assertLessEqual(box["nameTop"], box["valueTop"] + 1, "the first line of the name sits beside the value")
        scroll = page.evaluate("document.documentElement.scrollWidth")
        self.assertLessEqual(scroll, PHONE_WIDTH, f"the positions page is {scroll} px wide")
        self.assertEqual(seen["errors"], [])
        page.close()


class PositionsBrowserTests(BrowserTestCase):
    @classmethod
    def seed(cls, root):
        ps.seed_positions(root)

    def open_positions(self, width, height, query=""):
        context, seen = self.open_context(width, height)
        page = context.new_page()
        self.watch(page, seen)
        self.sign_in(page)
        page.goto(self.server.url + "/positions" + query)
        page.wait_for_load_state("networkidle")
        return page, seen

    def row_boxes(self, page, name):
        return page.evaluate(f"({ROW_BOX_JS})({json.dumps(name)})")

    def test_no_sideways_scroll_no_errors_and_no_request_to_another_host(self):
        for width, height in [(DESKTOP_WIDTH, DESKTOP_HEIGHT), (PHONE_WIDTH, PHONE_HEIGHT)]:
            with self.subTest(width=width):
                page, seen = self.open_positions(width, height)
                scroll = page.evaluate("document.documentElement.scrollWidth")
                self.assertLessEqual(scroll, width, f"the positions page is {scroll} px wide at {width}")
                self.assertEqual(seen["errors"], [])
                self.assertEqual(seen["external"], [])
                page.close()

    def test_a_row_with_a_security_page_is_one_link_and_clicking_a_cell_follows_it(self):
        page, seen = self.open_positions(DESKTOP_WIDTH, DESKTOP_HEIGHT)
        rows = page.locator("table.positions tbody tr")
        self.assertEqual(rows.count(), 6)
        for i in range(rows.count()):
            name = rows.nth(i).locator("td.c-security").inner_text().splitlines()[0].strip()
            with self.subTest(row=name):
                links = rows.nth(i).locator("a")
                if name in LINKED_ROWS:  # a name is a link only when its security page exists (#95)
                    self.assertEqual(links.count(), 1)
                    self.assertEqual(links.get_attribute("href"), f"/securities/{LINKED_ROWS[name]}")
                else:  # Delta (no stored call) and the cash row stay plain text
                    self.assertEqual(links.count(), 0)
        box = page.locator("table.positions tbody tr", has_text="Alpha AG").locator("td.c-value").bounding_box()
        page.mouse.click(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)  # a real click on the value cell
        page.wait_for_url(f"**/securities/{ps.ALPHA}", timeout=10000)
        self.assertTrue(page.url.endswith(f"/securities/{ps.ALPHA}"), page.url)

    def test_every_row_link_has_the_focus_outline(self):
        page, seen = self.open_positions(DESKTOP_WIDTH, DESKTOP_HEIGHT)
        links = page.locator("table.positions td.c-security a")
        self.assertEqual(links.count(), len(LINKED_ROWS))
        for i in range(links.count()):
            with self.subTest(link=i):
                link = links.nth(i)
                link.focus()
                page.keyboard.press("Shift+Tab")
                page.keyboard.press("Tab")
                self.assertEqual(page.evaluate("document.activeElement.tagName"), "A")
                outline = page.evaluate(
                    "(() => { const s = getComputedStyle(document.activeElement);"
                    " return [s.outlineStyle, s.outlineWidth]; })()")
                self.assertEqual(outline, ["solid", "2px"], link.inner_text())

    def test_desktop_sell_row_has_a_red_left_edge_and_the_others_do_not(self):
        page, seen = self.open_positions(DESKTOP_WIDTH, DESKTOP_HEIGHT)
        sell = page.evaluate("getComputedStyle(document.querySelector('tr.sell td:first-child')).boxShadow")
        self.assertIn(RED, sell)
        self.assertIn("inset", sell)
        self.assertEqual(page.evaluate("getComputedStyle(document.querySelector('tr.sell')).boxShadow"), "none",
                         "on desktop the edge is on the first cell, not the row")
        other = page.evaluate("getComputedStyle(document.querySelector('tr:not(.sell) td:first-child')).boxShadow")
        self.assertNotIn(RED, other)

    def test_phone_sell_card_has_exactly_one_red_edge_on_the_row(self):
        page, seen = self.open_positions(PHONE_WIDTH, PHONE_HEIGHT)
        row = page.evaluate("getComputedStyle(document.querySelector('tr.sell')).boxShadow")
        self.assertEqual(row.count(RED), 1, row)
        self.assertIn("inset", row)
        cell = page.evaluate("getComputedStyle(document.querySelector('tr.sell td:first-child')).boxShadow")
        self.assertEqual(cell, "none", "the first cell must not add a second red edge on the phone")
        self.assertEqual(page.evaluate(
            "document.querySelectorAll('tr.sell td').length"), 6)  # the one SELL card's cells, all in the row

    def test_stop_colours_follow_the_bands(self):
        page, seen = self.open_positions(DESKTOP_WIDTH, DESKTOP_HEIGHT)
        self.assertEqual(page.locator("td.c-stop .stop-near").count(), 1)  # the nearest-stop figure also has the class
        self.assertEqual(page.evaluate("getComputedStyle(document.querySelector('td.c-stop .stop-near')).color"), RED)
        self.assertEqual(page.locator("td.c-stop .stop-caution").count(), 1)
        self.assertEqual(page.evaluate(
            "getComputedStyle(document.querySelector('td.c-stop .stop-caution')).color"), AMBER_INK)

    def test_phone_hides_the_column_headers_visually_but_keeps_them(self):
        page, seen = self.open_positions(PHONE_WIDTH, PHONE_HEIGHT)
        self.assertEqual(page.locator("table.positions thead th").count(), 6)  # still in the DOM for screen readers
        clip = page.evaluate("getComputedStyle(document.querySelector('table.positions thead')).position")
        self.assertEqual(clip, "absolute")
        width = page.evaluate("document.querySelector('table.positions thead').getBoundingClientRect().width")
        self.assertLessEqual(width, 1)

    def test_phone_card_lines_are_aligned_name_value_call_pnl_stop_weight(self):
        page, seen = self.open_positions(PHONE_WIDTH, PHONE_HEIGHT)
        alpha = self.row_boxes(page, "Alpha AG")
        self.assertEqual(alpha["security"][1], alpha["value"][1], "name and value share a line")
        self.assertEqual(alpha["call"][1], alpha["pnl"][1], "call and P&L share a line")
        self.assertEqual(alpha["stop"][1], alpha["weight"][1], "stop distance and weight share a line")
        self.assertGreater(alpha["call"][1], alpha["security"][1], "the call line comes after the name line")
        self.assertGreater(alpha["stop"][1], alpha["call"][1], "the stop line comes after the call line")
        self.assertNotEqual(alpha["security"][0], alpha["value"][0], "name and value sit in two columns")

    def test_phone_strategy_figures_line_up_on_every_card(self):
        """#135: on each strategy card the Actual figure ends at the same x as on the others, and so does the Target
        figure. Each label stays beside its figure, and Actual stays left of Target."""
        page, seen = self.open_positions(PHONE_WIDTH, PHONE_HEIGHT)
        cards = page.evaluate(STRATEGY_BOX_JS)
        self.assertEqual(len(cards), 5)
        actual_right = [c["actual"]["right"] for c in cards]
        target_right = [c["target"]["right"] for c in cards]
        self.assertLessEqual(max(actual_right) - min(actual_right), 1.0, f"Actual edges differ: {actual_right}")
        self.assertLessEqual(max(target_right) - min(target_right), 1.0, f"Target edges differ: {target_right}")
        for card in cards:
            self.assertLessEqual(card["label"]["right"], card["actual"]["left"] + 1.0, "the label overlaps its figure")
            self.assertLess(card["label"]["top"], card["actual"]["bottom"], "the label is not beside its figure")
            self.assertGreater(card["label"]["bottom"], card["actual"]["top"], "the label is not beside its figure")
            self.assertLessEqual(card["actual"]["right"], card["target"]["left"], "Actual is not left of Target")
        self.assertEqual(seen["errors"], [])
        page.close()

    def test_phone_filter_links_take_the_full_width(self):
        page, seen = self.open_positions(PHONE_WIDTH, PHONE_HEIGHT)
        seg = page.evaluate("document.querySelector('nav.segment').getBoundingClientRect().width")
        self.assertGreaterEqual(seg, PHONE_WIDTH * 0.85)
        links = page.locator("nav.segment a")
        self.assertEqual(links.count(), 5)
        for i in range(links.count()):
            self.assertGreater(links.nth(i).bounding_box()["height"], 30)  # a comfortable tap target

    def test_focus_ring_on_each_filter_link(self):
        page, seen = self.open_positions(DESKTOP_WIDTH, DESKTOP_HEIGHT)
        links = page.locator("nav.segment a")
        for i in range(links.count()):
            with self.subTest(link=i):
                links.nth(i).focus()
                page.keyboard.press("Shift+Tab")
                page.keyboard.press("Tab")
                outline = page.evaluate(
                    "(() => { const s = getComputedStyle(document.activeElement); return s.outlineStyle; })()")
                self.assertEqual(outline, "solid")

    def test_strategy_bars_fill_their_track_and_the_tick_sits_inside_it(self):
        """#77: the bars are decoration, but their geometry must hold at both widths: the stocks share is above
        60 %, so its bar is full, and every target tick lies inside its bar."""
        for width, height in [(DESKTOP_WIDTH, DESKTOP_HEIGHT), (PHONE_WIDTH, PHONE_HEIGHT)]:
            with self.subTest(width=width):
                page, seen = self.open_positions(width, height)
                self.assertEqual(page.locator("table.strategy .bar").count(), 5)
                stocks = page.locator("table.strategy tr", has_text="Stocks").locator(".bar")
                bar = stocks.bounding_box()
                fill = stocks.locator(".bar-fill").bounding_box()
                self.assertAlmostEqual(fill["width"], bar["width"], delta=1.0)
                for row in range(page.locator("table.strategy .bar").count()):
                    bar_row = page.locator("table.strategy .bar").nth(row)
                    box = bar_row.bounding_box()
                    tick = bar_row.locator(".bar-tick")
                    if tick.count():
                        t = tick.bounding_box()
                        self.assertGreaterEqual(t["x"] + 1.0, box["x"], f"tick {row} left of its bar")
                        self.assertLessEqual(t["x"] + t["width"], box["x"] + box["width"] + 1.0,
                                             f"tick {row} right of its bar")
                self.assertEqual(seen["errors"], [])
                page.close()

    def test_whatif_compare_reopens_the_section_and_marks_a_wrong_total(self):
        """#78: Compare reopens the page at the what-if section; a total that is not 100 marks all three fields and
        names the total under the row. No sideways scroll; on the phone the fields and the button are 44 px high."""
        for width, height in [(DESKTOP_WIDTH, DESKTOP_HEIGHT), (PHONE_WIDTH, PHONE_HEIGHT)]:
            with self.subTest(width=width):
                page, seen = self.open_positions(width, height)
                for name, value in (("stocks", "50"), ("bonds", "30"), ("cash", "15")):
                    page.fill(f"#whatif-{name}", value)
                page.get_by_role("button", name="Compare").click()
                page.wait_for_load_state("networkidle")
                self.assertTrue(page.url.endswith("#what-if"), page.url)
                top = page.locator("#what-if").bounding_box()["y"]
                self.assertTrue(0 <= top < height, f"the what-if section starts at {top} px, not in view")
                self.assertEqual(page.locator(".whatif-form input[aria-invalid='true']").count(), 3)
                self.assertEqual(page.locator("#whatif-total-error").inner_text(),
                                 "Shares must add up to 100.0 %. Now 95.0 %.")
                scroll = page.evaluate("document.documentElement.scrollWidth")
                self.assertLessEqual(scroll, width, f"the positions page is {scroll} px wide at {width}")
                if width == PHONE_WIDTH:
                    for locator in (page.locator("#whatif-stocks"), page.locator("#whatif-bonds"),
                                    page.locator("#whatif-cash"), page.locator(".whatif-form button")):
                        self.assertGreaterEqual(locator.bounding_box()["height"], 44)
                self.assertEqual(seen["errors"], [])
                page.close()

    def test_whatif_field_message_is_linked_to_its_field(self):
        page, seen = self.open_positions(DESKTOP_WIDTH, DESKTOP_HEIGHT, "?stocks=abc&bonds=30&cash=70")
        linked = page.evaluate("(() => { const i = document.getElementById('whatif-stocks');"
                               " return document.getElementById(i.getAttribute('aria-describedby')).textContent; })()")
        self.assertEqual(linked, "Enter numbers for all three.")
        self.assertEqual(page.locator("#whatif-bonds").get_attribute("aria-invalid"), None)
        self.assertEqual(seen["errors"], [])
        page.close()

    def test_whatif_error_screenshots(self):
        out = os.environ.get("POSITIONS_SCREENSHOTS")
        if not out:
            self.skipTest("set POSITIONS_SCREENSHOTS to a folder to write the what-if error screenshots")
        folder = Path(out)
        folder.mkdir(parents=True, exist_ok=True)
        for width, height in [(DESKTOP_WIDTH, DESKTOP_HEIGHT), (PHONE_WIDTH, PHONE_HEIGHT)]:
            page, seen = self.open_positions(width, height, "?stocks=50&bonds=30&cash=15")
            page.locator("#what-if").scroll_into_view_if_needed()
            target = folder / f"whatif-error-{width}.png"
            page.screenshot(path=str(target), full_page=True)
            self.assertTrue(target.stat().st_size > 0)
            page.close()

    def test_screenshots(self):
        out = os.environ.get("POSITIONS_SCREENSHOTS")
        if not out:
            self.skipTest("set POSITIONS_SCREENSHOTS to a folder to write the positions screenshots")
        folder = Path(out)
        folder.mkdir(parents=True, exist_ok=True)
        for width, height in [(DESKTOP_WIDTH, DESKTOP_HEIGHT), (PHONE_WIDTH, PHONE_HEIGHT)]:
            page, seen = self.open_positions(width, height)
            target = folder / f"positions-{width}.png"
            page.screenshot(path=str(target), full_page=True)
            self.assertTrue(target.stat().st_size > 0)
            page.close()


# #136: the word beside each stop distance at the edges of the bands. 4.9 % is red and says Near; 5 % and 10 % are
# amber and say Caution; 10.01 % has no word and no colour. Generated data only.
BAND_CALLS = [
    (ps.ALPHA, "Alpha AG", "SELL", 70, {"price": 10.5, "stop": 9.5, "dist_to_stop_pct": 4.9}),
    (ps.BETA, "Beta AG", "HOLD", 55, {"price": 30.0, "stop": 27.0, "dist_to_stop_pct": 5.0}),
    (ps.GAMMA, "Gamma Fonds", "REVIEW", 55, {"price": 50.0, "stop": 45.0, "dist_to_stop_pct": 10.0}),
    (ps.DELTA, "Delta Anleihe", "HOLD", 50, {"price": 100.0, "stop": 90.0, "dist_to_stop_pct": 10.01}),
]
STOP_CELLS_JS = ("Array.from(document.querySelectorAll('table.positions tbody tr')).map(tr => {"
                 " const cell = tr.querySelector('td.c-stop'); const span = cell.querySelector('span');"
                 " return { name: tr.querySelector('td.c-security').textContent, text: cell.textContent.trim(),"
                 " cls: span ? span.className : '', color: span ? getComputedStyle(span).color : '' }; })")


class PositionsStopWordBrowserTests(BrowserTestCase):
    @classmethod
    def seed(cls, root):
        ps.seed_positions(root, calls=BAND_CALLS)

    def test_the_word_and_colour_follow_the_bands_at_each_edge(self):
        context, seen = self.open_context(DESKTOP_WIDTH, DESKTOP_HEIGHT)
        page = context.new_page()
        self.watch(page, seen)
        self.sign_in(page)
        page.goto(self.server.url + "/positions")
        page.wait_for_load_state("networkidle")
        cells = page.evaluate(STOP_CELLS_JS)
        expected = {"Alpha AG": ("Near", "stop-near", RED, "4.9"),
                    "Beta AG": ("Caution", "stop-caution", AMBER_INK, "5.0"),
                    "Gamma Fonds": ("Caution", "stop-caution", AMBER_INK, "10.0"),
                    "Delta Anleihe": (None, "", "", "10.0")}
        for name, (word, cls, color, figure) in expected.items():
            with self.subTest(row=name):
                cell = next(c for c in cells if name in c["name"])
                self.assertIn(figure, cell["text"])
                self.assertEqual(cell["cls"], cls)
                self.assertEqual(cell["color"], color)
                if word:
                    self.assertTrue(cell["text"].startswith(word + " · "), cell["text"])
                else:
                    self.assertNotIn("Near", cell["text"])
                    self.assertNotIn("Caution", cell["text"])
        self.assertEqual(seen["errors"], [])
        page.close()
