"""Headless-browser checks of the overview page (#75) at 1280 and 390 px, with generated data only.

Set OVERVIEW_SCREENSHOTS to a folder to also write full-page screenshots there (overview-1280.png and
overview-390.png); without it the screenshot test is skipped.
"""
import os
from pathlib import Path

from tests import changes_support, overview_support, rules_only_support
from tests.test_browser import DESKTOP_HEIGHT, DESKTOP_WIDTH, PHONE_HEIGHT, PHONE_WIDTH, BrowserTestCase

RED = "rgb(179, 38, 30)"       # --red
AMBER_INK = "rgb(94, 60, 0)"  # --amber-ink

ROW_CHILDREN_LEFT_JS = (
    "Array.from(document.querySelectorAll('.attn')).map(a => Array.from(a.children)"
    ".map(c => Math.round(c.getBoundingClientRect().left)))")
FIG_BOXES_JS = (
    "Array.from(document.querySelectorAll('.figures .fig')).filter(e => getComputedStyle(e).display !== 'none')"
    ".map(e => { const r = e.getBoundingClientRect(); return [Math.round(r.left), Math.round(r.top)]; })")


class OverviewBrowserTests(BrowserTestCase):
    @classmethod
    def seed(cls, root):
        overview_support.seed_overview(root)

    def open_overview(self, width, height):
        context, seen = self.open_context(width, height)
        page = context.new_page()
        self.watch(page, seen)
        self.sign_in(page)
        page.goto(self.server.url + "/")
        page.wait_for_load_state("networkidle")
        return page, seen

    def test_no_sideways_scroll_no_errors_and_no_request_to_another_host(self):
        for width, height in [(DESKTOP_WIDTH, DESKTOP_HEIGHT), (PHONE_WIDTH, PHONE_HEIGHT)]:
            with self.subTest(width=width):
                page, seen = self.open_overview(width, height)
                scroll = page.evaluate("document.documentElement.scrollWidth")
                self.assertLessEqual(scroll, width, f"the overview is {scroll} px wide at {width}")
                self.assertEqual(seen["errors"], [])
                self.assertEqual(seen["external"], [])

    def test_every_link_on_the_overview_has_the_focus_outline(self):
        page, seen = self.open_overview(DESKTOP_WIDTH, DESKTOP_HEIGHT)
        links = page.locator("main a")
        self.assertGreaterEqual(links.count(), 5)
        for i in range(links.count()):
            with self.subTest(link=i):
                link = links.nth(i)
                href = link.get_attribute("href")
                link.focus()
                page.keyboard.press("Shift+Tab")
                page.keyboard.press("Tab")
                self.assertEqual(page.evaluate("document.activeElement.getAttribute('href')"), href)
                outline = page.evaluate(
                    "(() => { const s = getComputedStyle(document.activeElement);"
                    " return [s.outlineStyle, s.outlineWidth, s.outlineOffset]; })()")
                self.assertEqual(outline, ["solid", "2px", "2px"], href)

    def test_each_attention_row_is_one_link_to_its_security(self):
        page, seen = self.open_overview(DESKTOP_WIDTH, DESKTOP_HEIGHT)
        rows = page.locator("ul.attention > li")
        self.assertEqual(rows.count(), 5)
        for i in range(rows.count()):
            with self.subTest(row=i):
                self.assertEqual(rows.nth(i).locator("a").count(), 1)
                self.assertTrue(rows.nth(i).locator("a").get_attribute("href").startswith("/securities/"))

    def test_desktop_attention_row_is_a_grid_and_phone_stacks_it_in_one_column(self):
        page, seen = self.open_overview(DESKTOP_WIDTH, DESKTOP_HEIGHT)
        first_row = page.evaluate(ROW_CHILDREN_LEFT_JS)[0]
        self.assertEqual(len(set(first_row)), len(first_row), f"desktop row columns: {first_row}")
        page.close()
        page, seen = self.open_overview(PHONE_WIDTH, PHONE_HEIGHT)
        for lefts in page.evaluate(ROW_CHILDREN_LEFT_JS):
            self.assertEqual(len(set(lefts)), 1, f"phone row children do not share one column: {lefts}")

    def test_phone_figures_are_a_two_by_two_grid_and_regime_leaves_the_strip(self):
        page, seen = self.open_overview(PHONE_WIDTH, PHONE_HEIGHT)
        boxes = page.evaluate(FIG_BOXES_JS)
        self.assertEqual(len(boxes), 3)  # regime hidden on the phone
        self.assertEqual(boxes[0][1], boxes[1][1])  # first two side by side
        self.assertNotEqual(boxes[0][0], boxes[1][0])
        self.assertGreater(boxes[2][1], boxes[0][1])  # the third below them
        page.close()
        page, seen = self.open_overview(DESKTOP_WIDTH, DESKTOP_HEIGHT)
        self.assertEqual(len(page.evaluate(FIG_BOXES_JS)), 4)

    def test_distance_colours_follow_the_bands(self):
        page, seen = self.open_overview(DESKTOP_WIDTH, DESKTOP_HEIGHT)
        near = page.locator(".attn-dist.stop-near")
        self.assertEqual(near.count(), 1)
        self.assertIn("Near", near.inner_text())
        self.assertEqual(page.evaluate("getComputedStyle(document.querySelector('.attn-dist.stop-near')).color"), RED)
        caution = page.locator(".attn-dist.stop-caution")
        self.assertEqual(caution.count(), 1)
        self.assertNotIn("Near", caution.inner_text())
        self.assertEqual(page.evaluate(
            "getComputedStyle(document.querySelector('.attn-dist.stop-caution')).color"), AMBER_INK)

    def test_screenshots(self):
        out = os.environ.get("OVERVIEW_SCREENSHOTS")
        if not out:
            self.skipTest("set OVERVIEW_SCREENSHOTS to a folder to write the overview screenshots")
        folder = Path(out)
        folder.mkdir(parents=True, exist_ok=True)
        for width, height in [(DESKTOP_WIDTH, DESKTOP_HEIGHT), (PHONE_WIDTH, PHONE_HEIGHT)]:
            page, seen = self.open_overview(width, height)
            page.screenshot(path=str(folder / f"overview-{width}.png"), full_page=True)
            self.assertTrue((folder / f"overview-{width}.png").stat().st_size > 0)
            page.close()


# #136: the word beside the stop distance on the attention rows, at the edges of the bands (generated data only).
BAND_CALLS = [("A", "Alpha", "SELL", 70, overview_support.live(10.5, 9.5, 4.9)),
              ("B", "Beta", "REVIEW", 55, overview_support.live(30.0, 27.0, 5.0)),
              ("C", "Gamma", "BUY", 60, overview_support.live(50.0, 45.0, 10.0)),
              ("D", "Delta", "REDUCE", 50, overview_support.live(100.0, 90.0, 10.01))]
ATTN_DIST_JS = ("Array.from(document.querySelectorAll('.attn')).map(a => { const d = a.querySelector('.attn-dist');"
                " return { name: a.querySelector('.attn-name').textContent.trim(), text: d.textContent.trim(),"
                " cls: d.className, color: getComputedStyle(d).color }; })")


class OverviewStopWordBrowserTests(BrowserTestCase):
    @classmethod
    def seed(cls, root):
        overview_support.save_snapshots(root, [(overview_support.DAY3, 1150.0, False)])
        overview_support.save_daily(root, BAND_CALLS)

    def test_the_word_and_colour_follow_the_bands_at_each_edge(self):
        context, seen = self.open_context(DESKTOP_WIDTH, DESKTOP_HEIGHT)
        page = context.new_page()
        self.watch(page, seen)
        self.sign_in(page)
        page.goto(self.server.url + "/")
        page.wait_for_load_state("networkidle")
        rows = page.evaluate(ATTN_DIST_JS)
        expected = {"Alpha": ("Near", "attn-dist stop-near", RED, "4.9"),
                    "Beta": ("Caution", "attn-dist stop-caution", AMBER_INK, "5.0"),
                    "Gamma": ("Caution", "attn-dist stop-caution", AMBER_INK, "10.0"),
                    "Delta": (None, "attn-dist", None, "10.0")}
        for name, (word, cls, color, figure) in expected.items():
            with self.subTest(row=name):
                row = next(r for r in rows if r["name"] == name)
                self.assertIn(figure, row["text"])
                self.assertEqual(row["cls"], cls)
                if color is not None:  # a row with no tone keeps the row's ink colour
                    self.assertEqual(row["color"], color)
                if word:
                    self.assertTrue(row["text"].startswith(word + " · "), row["text"])
                else:
                    self.assertNotIn("Near", row["text"])
                    self.assertNotIn("Caution", row["text"])
        self.assertEqual(seen["errors"], [])
        page.close()


BORDER_PROBE_JS = ("(() => { const d = document.createElement('div'); d.style.borderLeftColor = '%s';"
                   " document.body.appendChild(d); const c = getComputedStyle(d).borderLeftColor; d.remove();"
                   " return c; })()")


class RulesOnlyNoticeBrowserTests(BrowserTestCase):
    """The rules-only notice (#177) is navy (#294); the nav's Trades item is 44 px high on a phone (#294)."""

    @classmethod
    def seed(cls, root):
        overview_support.seed_overview(root)
        rules_only_support.add_rules_day(root)  # the latest run has no AI analysis

    def open_overview(self, width, height):
        context, seen = self.open_context(width, height)
        page = context.new_page()
        self.watch(page, seen)
        self.sign_in(page)
        page.goto(self.server.url + "/")
        page.wait_for_load_state("networkidle")
        return page, seen

    def test_rules_only_notice_has_the_navy_link_border_and_the_stale_notice_keeps_amber(self):
        page, seen = self.open_overview(DESKTOP_WIDTH, DESKTOP_HEIGHT)
        notice = page.locator(".notice.rules-only")
        self.assertEqual(notice.count(), 1)
        self.assertEqual(notice.first.evaluate("e => getComputedStyle(e).borderLeftColor"),
                         page.evaluate(BORDER_PROBE_JS % "var(--link)"))
        self.assertEqual(notice.first.evaluate("e => getComputedStyle(e).color"),
                         page.evaluate(BORDER_PROBE_JS % "var(--body)"))
        stale = page.locator(".notice.stale")
        self.assertEqual(stale.count(), 1, "the seeded run is older than today, so the stale notice must show")
        self.assertEqual(stale.first.evaluate("e => getComputedStyle(e).borderLeftColor"),
                         page.evaluate(BORDER_PROBE_JS % "var(--amber)"))
        self.assertEqual(seen["errors"], [])
        page.close()

    def test_trades_item_is_at_least_44_px_high_and_inside_the_navigation_at_390_px(self):
        page, seen = self.open_overview(PHONE_WIDTH, PHONE_HEIGHT)
        link = page.locator("header nav a", has_text="Trades")
        self.assertEqual(link.count(), 1)
        box = link.first.bounding_box()
        nav = page.locator("header nav").bounding_box()
        self.assertGreaterEqual(box["height"], 44)
        self.assertLessEqual(box["x"] + box["width"], nav["x"] + nav["width"] + 1)
        self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth"), PHONE_WIDTH)
        self.assertEqual(seen["errors"], [])
        page.close()


BREACH_CALLS = [("A", "Alpha with a very long security name to test the wrapping", "SELL", 70,
                 dict(price=96.7, stop=95.0, dist_to_stop_pct=1.7, stop_breach_confirmed=True,
                      breach_level=100.0, breach_weeks_ago=12)),
                ("B", "Beta", "SELL", 60, dict(price=101.4, stop=95.0, dist_to_stop_pct=6.7, stop_breach_confirmed=True,
                                               breach_level=100.0, breach_weeks_ago=0))]


class OverviewBreachTextBrowserTests(BrowserTestCase):
    @classmethod
    def seed(cls, root):
        overview_support.save_daily(root, BREACH_CALLS)

    def test_phone_and_desktop_show_the_whole_text_without_sideways_scroll(self):
        for width, height in [(DESKTOP_WIDTH, DESKTOP_HEIGHT), (PHONE_WIDTH, PHONE_HEIGHT)]:
            with self.subTest(width=width):
                context, seen = self.open_context(width, height)
                page = context.new_page()
                self.watch(page, seen)
                self.sign_in(page)
                page.goto(self.server.url + "/")
                page.wait_for_load_state("networkidle")
                self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth"), width)
                rows = page.evaluate("Array.from(document.querySelectorAll('.attn')).map(a => { const d = a.querySelector('.attn-dist');"
                                     " const r = a.getBoundingClientRect(); const c = getComputedStyle(d);"
                                     " return {text: d.textContent, height: r.height, color: c.color, weight: c.fontWeight,"
                                     " over: d.scrollWidth > d.clientWidth + 1}; })")
                self.assertIn("below the broken low (since 12 wks)", rows[0]["text"].replace("\u2009", " ").replace("  ", " "))
                self.assertIn("above the broken low (since last week)", rows[1]["text"])
                self.assertEqual(rows[0]["color"], RED)
                self.assertEqual(rows[0]["weight"], "600")
                self.assertNotEqual(rows[1]["color"], RED)
                for row in rows:
                    self.assertGreaterEqual(row["height"], 44)
                    self.assertFalse(row["over"])
                self.assertEqual(seen["errors"], [])
                page.close()


class OverviewValueHistoryBrowserTests(BrowserTestCase):
    """#200: the value history shows a crosshair and one tooltip on hover and on keyboard focus (plain SVG and CSS)."""

    VISIBLE_JS = ("Array.from(document.querySelectorAll('.history .pt')).map(g => ["
                  "getComputedStyle(g.querySelector('.tip')).visibility === 'visible',"
                  "getComputedStyle(g.querySelector('.cross')).visibility === 'visible'])")

    @classmethod
    def seed(cls, root):
        overview_support.seed_overview(root)

    def open_overview(self, width, height):
        context, seen = self.open_context(width, height)
        page = context.new_page()
        self.watch(page, seen)
        self.sign_in(page)
        page.goto(self.server.url + "/")
        page.wait_for_load_state("networkidle")
        return page, seen

    def test_hover_shows_one_crosshair_and_tooltip_and_moving_away_hides_them(self):
        page, seen = self.open_overview(DESKTOP_WIDTH, DESKTOP_HEIGHT)
        self.assertEqual(page.evaluate(self.VISIBLE_JS), [[False, False]] * 3)
        page.locator("svg.history").scroll_into_view_if_needed()
        for index in range(3):
            box = page.locator(".history .pt .hit").nth(index).bounding_box()
            page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
            shown = page.evaluate(self.VISIBLE_JS)
            self.assertEqual([i for i, s in enumerate(shown) if s[0]], [index], shown)
            self.assertEqual(sum(1 for s in shown if s[1]), 1)
        text = page.locator(".history .pt").nth(2).locator(".tip text").text_content()
        self.assertEqual(text, "9 Nov 2026 · 1,150.00 EUR")
        page.mouse.move(5, 5)
        self.assertEqual(page.evaluate(self.VISIBLE_JS), [[False, False]] * 3)
        self.assertEqual(seen["errors"], [])

    def test_keyboard_focus_shows_the_same(self):
        page, _ = self.open_overview(DESKTOP_WIDTH, DESKTOP_HEIGHT)
        page.locator(".history .pt").nth(0).focus()
        self.assertEqual(page.evaluate(self.VISIBLE_JS), [[True, True], [False, False], [False, False]])
        page.keyboard.press("Tab")
        self.assertEqual(page.evaluate(self.VISIBLE_JS), [[False, False], [True, True], [False, False]])
        page.locator(".history .pt").nth(1).blur()
        self.assertEqual(page.evaluate(self.VISIBLE_JS), [[False, False]] * 3)

    def test_phone_has_no_sideways_scroll_and_the_tooltip_stays_inside_the_chart(self):
        page, seen = self.open_overview(PHONE_WIDTH, PHONE_HEIGHT)
        self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth"), PHONE_WIDTH)
        page.locator("svg.history").scroll_into_view_if_needed()
        svg = page.locator("svg.history").bounding_box()
        for index in (0, 2):  # the first and the last point
            box = page.locator(".history .pt .hit").nth(index).bounding_box()
            page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
            tip = page.locator(".history .pt").nth(index).locator(".tip rect").bounding_box()
            self.assertGreaterEqual(tip["x"], svg["x"] - 0.5)
            self.assertLessEqual(tip["x"] + tip["width"], svg["x"] + svg["width"] + 0.5)
            self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth"), PHONE_WIDTH)
        self.assertEqual(seen["errors"], [])

    def test_the_chart_text_is_not_smaller_than_before(self):
        page, _ = self.open_overview(PHONE_WIDTH, PHONE_HEIGHT)
        sizes = page.evaluate("Array.from(document.querySelectorAll('.history .tick')).map(t => getComputedStyle(t).fontSize)")
        self.assertTrue(sizes and all(size == "11px" for size in sizes), sizes)



class OverviewChangesBrowserTests(BrowserTestCase):
    """#204: the "Since the last brief" block sits above the attention list and does not widen the phone page."""

    @classmethod
    def seed(cls, root):
        changes_support.seed_changes(root)

    def test_the_block_is_above_the_attention_list_and_fits_390_px(self):
        for width, height in [(DESKTOP_WIDTH, DESKTOP_HEIGHT), (PHONE_WIDTH, PHONE_HEIGHT)]:
            with self.subTest(width=width):
                context, seen = self.open_context(width, height)
                page = context.new_page()
                self.watch(page, seen)
                self.sign_in(page)
                page.goto(self.server.url + "/")
                page.wait_for_load_state("networkidle")
                block = page.locator("section.changes")
                self.assertEqual(block.count(), 1)
                self.assertGreaterEqual(block.locator("li").count(), 3)
                self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth"), width)
                box = block.bounding_box()
                self.assertGreaterEqual(box["x"] + box["width"], 1)
                self.assertLessEqual(box["x"] + box["width"], width)
                self.assertLess(box["y"], page.locator("ul.attention").bounding_box()["y"])
                self.assertEqual(seen["errors"], [])
                self.assertEqual(seen["external"], [])


class OverviewPerformanceBrowserTests(BrowserTestCase):
    """#206: the performance block draws two differently styled lines with end labels, a baseline label and an
    opening table; it fits 390 px."""

    @classmethod
    def seed(cls, root):
        overview_support.seed_overview(root)
        overview_support.save_prices(root, "test:^GSPC", [(overview_support.DAY1, 4000.0),
                                                          (overview_support.DAY2, 4100.0),
                                                          (overview_support.DAY3, 4200.0)])

    def open_overview(self, width, height):
        context, seen = self.open_context(width, height)
        page = context.new_page()
        self.watch(page, seen)
        self.sign_in(page)
        page.goto(self.server.url + "/")
        page.wait_for_load_state("networkidle")
        return page, seen

    def test_two_lines_with_different_styles_labels_and_baseline(self):
        page, seen = self.open_overview(DESKTOP_WIDTH, DESKTOP_HEIGHT)
        svg = page.locator("svg.perf")
        svg.scroll_into_view_if_needed()
        self.assertEqual(svg.locator("path.line").count(), 2)
        mine = page.evaluate("getComputedStyle(document.querySelector('.perf .line.mine')).strokeDasharray")
        bench = page.evaluate("getComputedStyle(document.querySelector('.perf .line.bench')).strokeDasharray")
        self.assertEqual(mine, "none")
        self.assertNotEqual(bench, "none")
        colours = page.evaluate("['mine', 'bench'].map(c => getComputedStyle(document.querySelector('.perf .line.' + c)).stroke)")
        self.assertNotEqual(colours[0], colours[1])
        self.assertEqual(svg.locator(".endlabel").all_text_contents(), ["Portfolio 115.0", "S&P 500 105.0"])
        self.assertEqual(svg.locator(".base-label").text_content(), "100 = 1 Nov 2026")
        self.assertIn("Portfolio +15.0", svg.get_attribute("aria-label").replace("\u2009", " "))
        self.assertIn("S&P 500 +5.0", svg.get_attribute("aria-label").replace("\u2009", " "))
        self.assertEqual(seen["errors"], [])

    def test_the_table_fallback_opens_with_the_index_values(self):
        page, _ = self.open_overview(DESKTOP_WIDTH, DESKTOP_HEIGHT)
        details = page.locator("details.perf-values")
        details.scroll_into_view_if_needed()
        self.assertFalse(details.locator("table").is_visible())
        details.locator("summary").click()
        self.assertTrue(details.locator("table").is_visible())
        self.assertEqual(details.locator("tr.perf-row").count(), 3)
        self.assertEqual(details.locator("tr.perf-row").nth(2).locator("td").all_text_contents(),
                         ["9 Nov 2026", "115.0", "105.0"])

    def test_the_phone_page_has_no_sideways_scroll(self):
        page, seen = self.open_overview(PHONE_WIDTH, PHONE_HEIGHT)
        page.locator("details.perf-values summary").click()
        self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth"), PHONE_WIDTH)
        self.assertEqual(seen["errors"], [])


class OverviewPerformanceOneSnapshotBrowserTests(BrowserTestCase):
    """#206: with one snapshot the block is one short sentence, no chart and no error."""

    @classmethod
    def seed(cls, root):
        overview_support.save_snapshots(root, [(overview_support.DAY1, 1000.0, False)])

    def test_one_sentence_instead_of_the_chart(self):
        context, seen = self.open_context(DESKTOP_WIDTH, DESKTOP_HEIGHT)
        page = context.new_page()
        self.watch(page, seen)
        self.sign_in(page)
        page.goto(self.server.url + "/")
        page.wait_for_load_state("networkidle")
        self.assertEqual(page.locator("svg.perf").count(), 0)
        self.assertEqual(page.locator(".perf-none").text_content(),
                         "Fewer than two known values, so there is no comparison with the benchmark yet.")
        self.assertEqual(seen["errors"], [])
