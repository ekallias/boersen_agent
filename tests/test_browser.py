"""Headless-browser tests of the web view (#37): the pages run in Chromium on 127.0.0.1 with generated data.

Needs the Playwright package and its Chromium (requirements-dev.txt, then `python -m playwright install chromium`).
Without them the tests are skipped with the reason; the rest of the suite still runs.
"""
import os
import shutil
import unittest
from urllib.parse import urlparse

from fastapi.testclient import TestClient

from tests import web_support as ws
from tests.browser_support import NOT_FOUND_PAGE, SIGNED_IN_PAGES, STOCK_ISIN, LiveServer, seed_all

try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright = None

LOCAL_HOSTS = {"127.0.0.1", "localhost"}


class BrowserTestCase(unittest.TestCase):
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
        try:
            cls.root = ws.make_root()
            cls.seed(cls.root)
            cls.server = LiveServer(cls.make_app(cls.root))
            cls.server.__enter__()
        except BaseException:  # setUpClass failed: release the browser and the folder before reporting it
            cls.tearDownClass()
            raise

    @classmethod
    def seed(cls, root):
        """The data the server shows; a test class with other data overrides this."""
        seed_all(root)

    @classmethod
    def make_app(cls, root):
        """The app the server runs; a test class with another report language overrides this."""
        return ws.make_app(root)

    @classmethod
    def tearDownClass(cls):
        if hasattr(cls, "server"):
            cls.server.__exit__(None, None, None)
        if hasattr(cls, "browser"):
            cls.browser.close()
        if hasattr(cls, "_playwright"):
            cls._playwright.stop()
        if hasattr(cls, "root"):
            ws.cleanup(cls.root)

    def open_context(self, width=1280, height=800, touch=False):
        """A browser context whose requests are recorded; requests to any other host are blocked.
        touch=True makes it a touch phone: its main pointer is a finger (pointer: coarse)."""
        context = self.browser.new_context(viewport={"width": width, "height": height},
                                           has_touch=touch, is_mobile=touch)
        self.addCleanup(context.close)
        seen = {"errors": [], "external": [], "urls": []}

        def guard(route):
            url = urlparse(route.request.url)
            seen["urls"].append(url.path)
            if url.hostname not in LOCAL_HOSTS:
                seen["external"].append(route.request.url)
                route.abort()
            else:
                route.continue_()

        context.route("**/*", guard)
        return context, seen

    def watch(self, page, seen):
        page.on("console", lambda m: seen["errors"].append(m.text) if m.type == "error" else None)
        page.on("pageerror", lambda e: seen["errors"].append(str(e)))
        page.on("response", lambda r: seen["errors"].append(f"HTTP {r.status} {r.url}")
                if r.status >= 400 and urlparse(r.url).hostname in LOCAL_HOSTS else None)

    def sign_in(self, page):
        page.goto(self.server.url + "/login")
        page.fill("input[name=password]", ws.PASSWORD)
        page.click("button[type=submit]")
        page.wait_for_url(self.server.url + "/")


class SignInBrowserTests(BrowserTestCase):
    def test_wrong_password_is_refused(self):
        context, seen = self.open_context()
        page = context.new_page()
        self.watch(page, seen)
        page.goto(self.server.url + "/login")
        page.fill("input[name=password]", "not-the-password")
        page.click("button[type=submit]")
        page.wait_for_load_state("networkidle")
        self.assertTrue(page.url.endswith("/login"), page.url)
        self.assertEqual(page.locator("#password-error").inner_text(), "That password did not work. Try again.")
        self.assertEqual(page.locator("#password").get_attribute("aria-invalid"), "true")
        self.assertEqual(page.locator("#password").get_attribute("aria-describedby"), "password-error")

    def test_correct_password_opens_the_overview(self):
        context, seen = self.open_context()
        page = context.new_page()
        self.watch(page, seen)
        self.sign_in(page)
        self.assertEqual(page.url, self.server.url + "/")
        self.assertEqual(seen["errors"], [])

    def test_after_sign_out_the_page_says_so_and_a_normal_visit_does_not(self):
        context, seen = self.open_context()
        page = context.new_page()
        self.watch(page, seen)
        self.sign_in(page)
        page.click("button.signout")
        page.wait_for_url(self.server.url + "/login?signed_out=1")
        self.assertEqual(page.locator("p.notice.ok").inner_text(), "You are signed out.")
        page.goto(self.server.url + "/login")
        self.assertEqual(page.locator("p.notice.ok").count(), 0)
        self.assertEqual(seen["errors"], [])

    def test_sign_in_page_fits_390_px_with_full_width_controls_and_a_focus_ring(self):
        context, seen = self.open_context(width=390, height=844)
        page = context.new_page()
        self.watch(page, seen)
        page.goto(self.server.url + "/login")
        page.wait_for_load_state("networkidle")
        self.assertTrue(page.evaluate("document.documentElement.scrollWidth <= document.documentElement.clientWidth"))
        button = page.locator("button.btn-primary").bounding_box()
        field = page.locator("#password").bounding_box()
        self.assertGreaterEqual(button["height"], 44)
        self.assertAlmostEqual(button["width"], field["width"], delta=1)
        page.focus("#password")
        self.assertTrue(page.evaluate("document.querySelector('#password').matches(':focus-visible')"))
        self.assertNotEqual(page.evaluate("getComputedStyle(document.querySelector('#password')).outlineStyle"), "none")
        self.assertEqual(seen["errors"], [])

    def test_sign_in_page_screenshots(self):
        out = os.environ.get("LOGIN_SCREENSHOTS")
        if not out:
            self.skipTest("set LOGIN_SCREENSHOTS to a folder to write the sign-in screenshots")
        for width in (1280, 390):
            context, seen = self.open_context(width=width, height=800)
            page = context.new_page()
            self.watch(page, seen)
            page.goto(self.server.url + "/login?signed_out=1")
            page.wait_for_load_state("networkidle")
            page.screenshot(path=os.path.join(out, f"login-signed-out-{width}.png"), full_page=True)
            page.fill("#password", "not-the-password")
            page.click("button[type=submit]")
            page.wait_for_load_state("networkidle")
            page.screenshot(path=os.path.join(out, f"login-wrong-{width}.png"), full_page=True)


class PageBrowserTests(BrowserTestCase):
    def test_every_page_loads_without_console_errors(self):
        for name, path in SIGNED_IN_PAGES:
            with self.subTest(page=name):
                context, seen = self.open_context()
                page = context.new_page()
                self.watch(page, seen)
                self.sign_in(page)
                response = page.goto(self.server.url + path)
                page.wait_for_load_state("networkidle")
                self.assertEqual(response.status, 200)
                self.assertNotIn("/login", page.url)
                self.assertTrue(page.locator("h1").count() >= 1)
                self.assertEqual(seen["errors"], [], f"{name}: console or network errors")
                context.close()

    def test_price_chart_is_drawn(self):
        context, seen = self.open_context()
        page = context.new_page()
        self.watch(page, seen)
        self.sign_in(page)
        page.goto(f"{self.server.url}/daily/{ws.DAILY_DATE}")
        # Plotly draws its SVG inside the chart container once charts.js has run.
        page.wait_for_selector(".chart .main-svg", timeout=20000)
        self.assertGreaterEqual(page.locator(".chart .main-svg").count(), 1)

    def test_no_request_leaves_the_host_and_no_report_file_is_opened(self):
        context, seen = self.open_context()
        page = context.new_page()
        self.watch(page, seen)
        self.sign_in(page)
        for _name, path in SIGNED_IN_PAGES:
            page.goto(self.server.url + path)
            page.wait_for_load_state("networkidle")
        self.assertEqual(seen["external"], [], "requests to another host")
        self.assertFalse([p for p in seen["urls"] if p.startswith("/api/reports/")],
                         "a stored report file was requested by a page")


PHONE_WIDTH, PHONE_HEIGHT = 390, 844
DESKTOP_WIDTH, DESKTOP_HEIGHT = 1280, 800
# Line boxes of the Sign out label: one rect per line of text, so 1 means the label is on one line.
LABEL_LINE_BOXES_JS = (
    "(() => { const b = document.querySelector('header button'); const r = document.createRange();"
    " r.selectNodeContents(b); return r.getClientRects().length; })()")


class DesktopLayoutBrowserTests(BrowserTestCase):
    """#72: at desktop width no page scrolls sideways, and a keyboard-focused link or button shows the
    2 px focus outline from app.css."""

    def test_every_page_fits_the_desktop_width(self):
        pages = [("sign-in", "/login")] + SIGNED_IN_PAGES + [NOT_FOUND_PAGE]
        for name, path in pages:
            with self.subTest(page=name):
                context, seen = self.open_context(DESKTOP_WIDTH, DESKTOP_HEIGHT)
                page = context.new_page()
                self.watch(page, seen)
                if name != "sign-in":
                    self.sign_in(page)
                page.goto(self.server.url + path)
                page.wait_for_load_state("networkidle")
                width = page.evaluate("document.documentElement.scrollWidth")
                self.assertLessEqual(width, DESKTOP_WIDTH, f"{name}: the page is {width} px wide")
                context.close()

    def test_focused_link_and_button_show_the_focus_outline(self):
        context, seen = self.open_context(DESKTOP_WIDTH, DESKTOP_HEIGHT)
        page = context.new_page()
        self.watch(page, seen)
        self.sign_in(page)
        page.goto(f"{self.server.url}/daily/{ws.DAILY_DATE}")
        page.wait_for_load_state("networkidle")
        for selector in ["header a", "header button"]:
            with self.subTest(selector=selector):
                page.locator(selector).first.focus()
                page.keyboard.press("Shift+Tab")
                page.keyboard.press("Tab")
                outline = page.evaluate(
                    "(() => { const s = getComputedStyle(document.activeElement);"
                    " return [s.outlineStyle, s.outlineWidth, s.outlineOffset]; })()")
                self.assertEqual(outline, ["solid", "2px", "2px"], selector)
        context.close()

    def test_market_strip_at_1280_px_is_a_table_with_side_by_side_fields_and_visible_headers(self):
        """#140: after #132 stacked the Settings market strip on phones, at desktop width it stays a normal table:
        one row per item, with its label, symbol and kind side by side, and the column headers shown."""
        context, seen = self.open_context(DESKTOP_WIDTH, DESKTOP_HEIGHT)
        page = context.new_page()
        self.watch(page, seen)
        self.sign_in(page)
        page.goto(self.server.url + "/settings")
        page.wait_for_load_state("networkidle")
        strip = page.locator("table.market-strip")
        self.assertEqual(strip.evaluate("e => getComputedStyle(e).display"), "table")
        headers = strip.locator("tr").first.locator("th")
        self.assertEqual(headers.count(), 4, "the header row should show #, Label, Symbol and Kind")
        for i in range(headers.count()):
            with self.subTest(header=i):
                self.assertTrue(headers.nth(i).is_visible(), f"header {i} is not visible")
        for n in range(1, 7):
            with self.subTest(row=n):
                row = strip.locator("tr").nth(n)
                self.assertEqual(row.evaluate("e => getComputedStyle(e).display"), "table-row")
                boxes = {}
                for field in ("label", "symbol", "kind"):
                    control = row.get_by_label(f"Market item {n} {field}")
                    self.assertEqual(control.count(), 1, f"{field} is not in row {n}")
                    boxes[field] = control.bounding_box()
                    self.assertIsNotNone(boxes[field], f"{field} of row {n} is not shown")
                label, symbol, kind = boxes["label"], boxes["symbol"], boxes["kind"]
                self.assertLess(label["x"] + label["width"], symbol["x"], f"row {n}: symbol is not right of label")
                self.assertLess(symbol["x"] + symbol["width"], kind["x"], f"row {n}: kind is not right of symbol")
                centre = label["y"] + label["height"] / 2
                tolerance = max(b["height"] for b in boxes.values()) / 2
                for field, box in boxes.items():
                    self.assertLessEqual(abs(box["y"] + box["height"] / 2 - centre), tolerance,
                                         f"row {n}: {field} is not on the same line as the label")
        self.assertEqual(seen["errors"], [])
        context.close()


class PhoneLayoutBrowserTests(BrowserTestCase):
    """At phone width (#64) no page is wider than the screen, Sign out is whole and on screen, charts fit,
    and each table scrolls inside its own box. The data includes position rows, a long stock name and
    a what-if result (browser_support.seed_all)."""

    def test_every_page_fits_the_phone_width(self):
        pages = [("sign-in", "/login")] + SIGNED_IN_PAGES + [NOT_FOUND_PAGE]
        for name, path in pages:
            with self.subTest(page=name):
                context, seen = self.open_context(PHONE_WIDTH, PHONE_HEIGHT)
                page = context.new_page()
                self.watch(page, seen)
                if name != "sign-in":
                    self.sign_in(page)
                page.goto(self.server.url + path)
                page.wait_for_load_state("networkidle")
                width = page.evaluate("document.documentElement.scrollWidth")
                self.assertLessEqual(width, PHONE_WIDTH, f"{name}: the page is {width} px wide")
                charts_fit = page.evaluate(
                    "Array.from(document.querySelectorAll('.chart')).every(e => e.getBoundingClientRect().right <= window.innerWidth)")
                self.assertTrue(charts_fit, f"{name}: a price chart is wider than the screen")
                tables_scroll = page.evaluate(
                    "Array.from(document.querySelectorAll('.table-wrap')).every(e => getComputedStyle(e).overflowX === 'auto')")
                self.assertTrue(tables_scroll, f"{name}: a table is not in a sideways-scrolling box")
                if page.locator("header button").count():
                    button = page.locator("header button").bounding_box()
                    self.assertGreaterEqual(button["x"], 0, f"{name}: Sign out starts off screen")
                    self.assertLessEqual(button["x"] + button["width"], PHONE_WIDTH,
                                         f"{name}: Sign out ends off screen")
                    self.assertAlmostEqual(button["height"], 44, delta=0.5,
                                           msg=f"{name}: Sign out is not the 44 px phone button height")
                    lines = page.evaluate(LABEL_LINE_BOXES_JS)
                    self.assertEqual(lines, 1, f"{name}: the Sign out label is on {lines} lines")
                errors = seen["errors"]
                if name == NOT_FOUND_PAGE[0]:  # the 404 answer of this page is the expected one
                    errors = [e for e in errors if "404" not in e and "Failed to load resource" not in e]
                self.assertEqual(errors, [], f"{name}: console or network errors")
                context.close()


CURRENT_ITEM_JS = ("Array.from(document.querySelectorAll('header nav a[aria-current=\"page\"]'))"
                   ".map(a => a.textContent.trim())")
# #73: the item of the current page is marked; daily, issue and security pages mark none (by design).
CURRENT_ITEM = {
    "overview": ["Overview"], "positions": ["Positions"], "positions-whatif": ["Positions"], "recommendations": ["Recommendations"],
    "stocks": ["Stocks"], "stock": ["Stocks"], "stock-long-name": ["Stocks"], "archive": ["Archive"],
    "track-record": ["Track record"], "settings": ["Settings"], "daily": [], "issue": [], "security": [],
}


class HeaderNavigationBrowserTests(BrowserTestCase):
    """#73: the navigation marks the current page, fits at phone width, and Sign out still signs out."""

    def test_each_page_marks_its_navigation_item(self):
        self.assertEqual(sorted(CURRENT_ITEM), sorted(name for name, _ in SIGNED_IN_PAGES))
        for name, path in SIGNED_IN_PAGES:
            with self.subTest(page=name):
                context, seen = self.open_context()
                page = context.new_page()
                self.watch(page, seen)
                self.sign_in(page)
                page.goto(self.server.url + path)
                page.wait_for_load_state("networkidle")
                self.assertEqual(page.evaluate(CURRENT_ITEM_JS), CURRENT_ITEM[name])
                context.close()

    def test_tablet_header_keeps_its_one_row_height_and_never_scrolls_sideways(self):
        """#284: with six navigation items the header stays one row (61 px as before) from 641 px up."""
        pages = [(n, p) for n, p in SIGNED_IN_PAGES if n in ("overview", "positions", "stocks", "archive", "settings", "recommendations")]
        for width in (641, 700, 768, 850, 900, 901, 930, 1000, 1100):
            context, seen = self.open_context(width, 900)
            page = context.new_page()
            self.watch(page, seen)
            self.sign_in(page)
            for name, path in pages:
                with self.subTest(width=width, page=name):
                    page.goto(self.server.url + path)
                    page.wait_for_load_state("networkidle")
                    self.assertLessEqual(page.evaluate("document.querySelector('header').getBoundingClientRect().height"), 62)
                    self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth"), width)
            context.close()

    def test_phone_keeps_every_item_and_sign_out_inside_the_screen(self):
        context, seen = self.open_context(PHONE_WIDTH, PHONE_HEIGHT)
        page = context.new_page()
        self.watch(page, seen)
        self.sign_in(page)
        page.goto(f"{self.server.url}/positions")
        page.wait_for_load_state("networkidle")
        nav = page.locator("header nav").bounding_box()
        for label in ["Overview", "Positions", "Recommendations", "Stocks", "Archive", "Sign out"]:
            with self.subTest(item=label):
                selector = "header .signout" if label == "Sign out" else f"header nav a:text-is('{label}')"
                box = page.locator(selector).bounding_box()
                self.assertGreaterEqual(box["x"], 0, f"{label} starts off screen")
                self.assertLessEqual(box["x"] + box["width"], PHONE_WIDTH, f"{label} ends off screen")
                self.assertGreaterEqual(box["height"], 44, f"{label} is under the 44 px phone tap height")
                if label != "Sign out":  # visible without scrolling the navigation row
                    self.assertLessEqual(box["x"] + box["width"], nav["x"] + nav["width"] + 0.5,
                                         f"{label} is cut off by the navigation row")
        context.close()

    def test_phone_sign_out_is_44_px_in_every_state(self):
        # The phone height must hold in the hover, focus and press states too: the hover selector is more specific.
        context, seen = self.open_context(PHONE_WIDTH, PHONE_HEIGHT)
        page = context.new_page()
        self.watch(page, seen)
        self.sign_in(page)
        page.goto(f"{self.server.url}/positions")
        page.wait_for_load_state("networkidle")
        button = page.locator("header .signout")
        heights = {"plain": button.bounding_box()["height"]}
        button.hover()
        page.wait_for_timeout(150)
        heights["hover"] = button.bounding_box()["height"]
        button.focus()
        page.keyboard.press("Shift+Tab")
        page.keyboard.press("Tab")
        heights["focus"] = button.bounding_box()["height"]
        box = button.bounding_box()
        page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
        page.mouse.down()
        page.wait_for_timeout(150)
        heights["tap"] = button.bounding_box()["height"]
        page.mouse.up()
        context.close()
        for state, height in heights.items():
            with self.subTest(state=state):
                self.assertAlmostEqual(height, 44, delta=0.5, msg=f"Sign out is {height} px in the {state} state")

    def test_phone_nav_focus_ring_is_not_clipped_by_the_navigation_row(self):
        # The 2 px ring sits 2 px outside each link, so it reaches 4 px beyond the link box.
        context, seen = self.open_context(PHONE_WIDTH, PHONE_HEIGHT)
        page = context.new_page()
        self.watch(page, seen)
        self.sign_in(page)
        page.goto(f"{self.server.url}/positions")
        page.wait_for_load_state("networkidle")
        links = page.locator("header nav a")
        for index in range(links.count()):
            with self.subTest(item=links.nth(index).text_content()):
                links.nth(index).focus()
                page.keyboard.press("Shift+Tab")
                page.keyboard.press("Tab")
                ring = page.evaluate(
                    "(() => { const a = document.activeElement; const n = a.closest('nav');"
                    " const ar = a.getBoundingClientRect(); const nr = n.getBoundingClientRect();"
                    " return { visible: a.matches(':focus-visible'), style: getComputedStyle(a).outlineStyle,"
                    " left: ar.left - 4 >= nr.left - 0.5, right: ar.right + 4 <= nr.right + 0.5,"
                    " top: ar.top - 4 >= nr.top - 0.5, bottom: ar.bottom + 4 <= nr.bottom + 0.5 }; })()")
                self.assertTrue(ring["visible"], "the link does not show keyboard focus")
                self.assertEqual(ring["style"], "solid")
                for side in ["left", "right", "top", "bottom"]:
                    self.assertTrue(ring[side], f"the focus ring is clipped on the {side} side")
        context.close()

    def test_sign_out_still_signs_out(self):
        context, seen = self.open_context()
        page = context.new_page()
        self.watch(page, seen)
        self.sign_in(page)
        page.click("header .signout")
        page.wait_for_url(self.server.url + "/login?signed_out=1")  # the notice (#80)
        self.assertEqual(seen["errors"], [])
        context.close()


class SignedInPagesServeTests(unittest.TestCase):
    """No browser needed: every page the screenshots and browser tests visit answers 200 with the seeded data."""

    @classmethod
    def setUpClass(cls):
        cls.root = ws.make_root()
        try:
            seed_all(cls.root)
            cls.client = TestClient(ws.make_app(cls.root))
            assert cls.client.post("/api/login", json={"password": ws.PASSWORD}).status_code == 200
        except BaseException:
            ws.cleanup(cls.root)
            raise

    @classmethod
    def tearDownClass(cls):
        ws.cleanup(cls.root)

    def test_every_signed_in_page_answers_200(self):
        for name, path in SIGNED_IN_PAGES:
            with self.subTest(page=name):
                self.assertEqual(self.client.get(path).status_code, 200, path)

    def test_stock_pages_show_the_seeded_stock(self):
        self.assertIn("Beispiel AG", self.client.get("/stocks").text)
        self.assertEqual(self.client.get(f"/stocks/{STOCK_ISIN}").status_code, 200)



class IssueChartBrowserTests(BrowserTestCase):
    """#66: the issue page draws the report's three charts with the local Plotly, and hovering a stock of the
    stock list shows its name, relative strength and KUV. The data is browser_support.seed_all (generated)."""

    def test_three_charts_render_without_errors(self):
        context, seen = self.open_context()
        page = context.new_page()
        self.watch(page, seen)
        self.sign_in(page)
        page.goto(f"{self.server.url}/issues/{ws.ISSUE_KEY}")
        page.wait_for_selector("div.chart[data-chart-kind] .main-svg", timeout=20000)
        drawn = page.evaluate("Array.from(document.querySelectorAll('div.chart[data-chart-kind]'))"
                              ".every(e => e.querySelector('.main-svg') !== null)")
        self.assertTrue(drawn, "a chart on the issue page was not drawn")
        kinds = page.evaluate("Array.from(document.querySelectorAll('div.chart[data-chart-kind]'))"
                              ".map(e => e.dataset.chartKind)")
        self.assertEqual(kinds, ["gesamt", "zins", "scatter"])
        self.assertEqual(seen["errors"], [], "console or network errors on the issue page")
        context.close()

    def test_axis_titles_render_on_the_three_charts(self):
        # Plotly 3 drops a string axis title and needs {text: ...}; the titles must be in the SVG (#66 review).
        context, seen = self.open_context()
        page = context.new_page()
        self.watch(page, seen)
        self.sign_in(page)
        page.goto(f"{self.server.url}/issues/{ws.ISSUE_KEY}")
        page.wait_for_selector("div.chart[data-chart-kind='scatter'] .main-svg", timeout=20000)
        titles = page.evaluate("""() => {
            const out = {};
            for (const el of document.querySelectorAll('div.chart[data-chart-kind]')) {
                const x = el.querySelector('.g-xtitle'), y = el.querySelector('.g-ytitle');
                out[el.dataset.chartKind] = [x ? x.textContent.trim() : null, y ? y.textContent.trim() : null];
            }
            return out;
        }""")
        self.assertEqual(titles, {
            "gesamt": ["Issue", "Positive votes"],
            "zins": ["Issue date", "Zinsstruktur value"],
            "scatter": ["relative strength (price ÷ 15-month median × 100)", "KUV (price / sales, log)"],
        })
        self.assertEqual(seen["errors"], [], "console or network errors on the issue page")
        context.close()

    def test_hover_on_a_stock_shows_name_rs_and_kuv(self):
        context, seen = self.open_context()
        page = context.new_page()
        self.watch(page, seen)
        self.sign_in(page)
        page.goto(f"{self.server.url}/issues/{ws.ISSUE_KEY}")
        page.wait_for_selector("div.chart[data-chart-kind='scatter'] .main-svg", timeout=20000)
        # Hover the one point of the "your holdings" group, by its trace name (the trace order is not fixed).
        page.evaluate("""() => {
            const el = document.querySelector("div.chart[data-chart-kind='scatter']");
            const curve = el._fullData.findIndex(t => t.name === "your holdings");
            Plotly.Fx.hover(el, [{ curveNumber: curve, pointNumber: 0 }]);
        }""")
        page.wait_for_selector(".hovertext", timeout=10000)
        text = page.locator(".hovertext").first.text_content()
        self.assertIn("Testtitel 02", text)
        self.assertIn("RS 117.5", text)
        self.assertIn("KUV 0.55", text)
        self.assertEqual(seen["errors"], [], "console or network errors on the issue page")
        context.close()


# Read the traces of every price chart on the page: name and hover format, by chart.
TRACES_JS = ("() => Array.from(document.querySelectorAll('.chart[data-series]'))"
             ".map(el => (el._fullData || []).map(t => ({name: t.name, hover: t.hovertemplate || ''})))")


class PriceAveragesBrowserTests(BrowserTestCase):
    """#67: the daily and security price charts draw the stored 10-week and 39-week averages, with a legend
    entry each and two decimals on hover. The data is browser_support.seed_all (generated)."""

    def check_averages_drawn(self, path):
        context, seen = self.open_context()
        page = context.new_page()
        self.watch(page, seen)
        self.sign_in(page)
        page.goto(f"{self.server.url}{path}")
        page.wait_for_selector(".chart[data-series] .main-svg", timeout=20000)
        charts = page.evaluate(TRACES_JS)
        self.assertTrue(charts, f"no price chart on {path}")
        traces = charts[0]
        names = [t["name"] for t in traces]
        self.assertIn("Close", names)
        for name in ("10 W avg", "39 W avg"):
            self.assertIn(name, names, f"{name} missing on {path}")
        for t in traces:
            if t["name"] in ("10 W avg", "39 W avg"):
                self.assertIn(".2f", t["hover"], f"{t['name']} hover is not two decimals on {path}")
        self.assertEqual(seen["errors"], [], f"console or network errors on {path}")
        context.close()

    def test_daily_chart_draws_both_averages(self):
        self.check_averages_drawn(f"/daily/{ws.DAILY_DATE}")

    def test_security_chart_draws_both_averages(self):
        self.check_averages_drawn(f"/securities/{STOCK_ISIN}")

    def check_legend_clear_of_plot(self, path):
        # At 390 px (a phone) the legend must sit above the plot, not over its data area (#67 review).
        context, seen = self.open_context(width=390, height=844)
        page = context.new_page()
        self.watch(page, seen)
        self.sign_in(page)
        page.goto(f"{self.server.url}{path}")
        page.wait_for_selector(".chart[data-series] .main-svg", timeout=20000)
        boxes = page.evaluate("""() => {
            const el = document.querySelector('.chart[data-series]');
            const legend = el.querySelector('.legend');
            const plot = el.querySelector('.nsewdrag');
            const r = (node) => { const b = node.getBoundingClientRect(); return {top: b.top, bottom: b.bottom}; };
            return {legend: legend ? r(legend) : null, plot: plot ? r(plot) : null,
                    names: el._fullData.map(t => t.name)};
        }""")
        self.assertIsNotNone(boxes["legend"], f"no legend on {path}")
        self.assertIsNotNone(boxes["plot"], f"no plot area on {path}")
        self.assertLessEqual(boxes["legend"]["bottom"], boxes["plot"]["top"] + 1,
                             f"the legend covers the top of the plot at 390 px on {path}")
        for name in ("10 W avg", "39 W avg"):
            self.assertIn(name, boxes["names"], f"{name} missing at 390 px on {path}")
        self.assertEqual(seen["errors"], [], f"console or network errors at 390 px on {path}")
        context.close()

    def test_daily_legend_does_not_cover_the_plot_at_390_px(self):
        self.check_legend_clear_of_plot(f"/daily/{ws.DAILY_DATE}")

    def test_security_legend_does_not_cover_the_plot_at_390_px(self):
        self.check_legend_clear_of_plot(f"/securities/{STOCK_ISIN}")


class PriceAveragesAbsentBrowserTests(BrowserTestCase):
    """#67: a run stored without averages draws the price chart as before: no average traces, no error."""

    @classmethod
    def seed(cls, root):
        from boersen_agent.store import Store
        from tests.browser_support import CHART_DATES
        from tests.test_web_charts import brief_action
        ws.seed(root)
        ws.write_reports(root)
        store = Store(root / "data" / "agent.db")
        try:
            store.save_chart_inputs(ws.DAILY_DATE, "daily", [brief_action(CHART_DATES)])
        finally:
            store.close()

    def test_daily_chart_without_averages_has_no_average_traces(self):
        context, seen = self.open_context()
        page = context.new_page()
        self.watch(page, seen)
        self.sign_in(page)
        page.goto(f"{self.server.url}/daily/{ws.DAILY_DATE}")
        page.wait_for_selector(".chart[data-series] .main-svg", timeout=20000)
        names = [t["name"] for t in page.evaluate(TRACES_JS)[0]]
        self.assertIn("Close", names)
        self.assertNotIn("10 W avg", names)
        self.assertNotIn("39 W avg", names)
        self.assertEqual(seen["errors"], [], "console or network errors on the daily page")
        context.close()


# The axis titles of every price chart on the page, with the boxes of the chart, its titles and tick labels (#100).
PRICE_AXES_JS = """() => Array.from(document.querySelectorAll('.chart[data-series]')).map(el => {
    const box = (n) => { const b = n.getBoundingClientRect(); return {l: b.left, r: b.right, t: b.top, b: b.bottom}; };
    const text = (sel) => { const n = el.querySelector(sel); return n ? n.textContent.trim() : null; };
    const xt = el.querySelector('.g-xtitle'), yt = el.querySelector('.g-ytitle');
    return {
        x: text('.g-xtitle'), y: text('.g-ytitle'), chart: box(el),
        xtitle: xt ? box(xt) : null, ytitle: yt ? box(yt) : null,
        xticks: Array.from(el.querySelectorAll('.xtick text')).map(box),
        yticks: Array.from(el.querySelectorAll('.ytick text')).map(box)
    };
})"""


class PriceAxisChecks:
    """Mixin: the price charts of a page show 'Price' vertically and the given horizontal title; both titles are
    inside the chart and clear of the tick labels."""

    def check_price_axis_titles(self, path, expected_x, width=1280, height=800):
        context, seen = self.open_context(width=width, height=height)
        page = context.new_page()
        self.watch(page, seen)
        self.sign_in(page)
        page.goto(f"{self.server.url}{path}")
        page.wait_for_selector(".chart[data-series] .main-svg", timeout=20000)
        charts = page.evaluate(PRICE_AXES_JS)
        self.assertTrue(charts, f"no price chart on {path}")
        for i, c in enumerate(charts):
            where = f"chart {i} on {path} at {width} px"
            self.assertEqual(c["x"], expected_x, f"horizontal title on {where}")
            self.assertEqual(c["y"], "Price", f"vertical title on {where}")
            ch = c["chart"]
            for name in ("xtitle", "ytitle"):
                t = c[name]
                self.assertIsNotNone(t, f"{name} missing on {where}")
                inside = (t["l"] >= ch["l"] - 1 and t["r"] <= ch["r"] + 1
                          and t["t"] >= ch["t"] - 1 and t["b"] <= ch["b"] + 1)
                self.assertTrue(inside, f"{name} is outside the chart on {where}")
            if c["xticks"]:
                below = max(b["b"] for b in c["xticks"])
                self.assertGreaterEqual(c["xtitle"]["t"], below - 1,
                                        f"horizontal title overlaps the tick labels on {where}")
            if c["yticks"]:
                left = min(b["l"] for b in c["yticks"])
                self.assertLessEqual(c["ytitle"]["r"], left + 1,
                                     f"vertical title overlaps the tick labels on {where}")
        self.assertEqual(seen["errors"], [], f"console or network errors on {path} at {width} px")
        context.close()


class PriceAxisTitlesBrowserTests(PriceAxisChecks, BrowserTestCase):
    """#100: the daily, security and issue price charts show 'Date' and 'Price' at desktop and phone width.
    The data is browser_support.seed_all (generated)."""

    def test_daily_price_chart_titles(self):
        self.check_price_axis_titles(f"/daily/{ws.DAILY_DATE}", "Date")

    def test_daily_price_chart_titles_at_390_px(self):
        self.check_price_axis_titles(f"/daily/{ws.DAILY_DATE}", "Date", width=390, height=844)

    def test_security_price_chart_titles(self):
        self.check_price_axis_titles(f"/securities/{STOCK_ISIN}", "Date")

    def test_security_price_chart_titles_at_390_px(self):
        self.check_price_axis_titles(f"/securities/{STOCK_ISIN}", "Date", width=390, height=844)

    def test_issue_price_chart_titles(self):
        self.check_price_axis_titles(f"/issues/{ws.ISSUE_KEY}", "Date")

    def test_issue_price_chart_titles_at_390_px(self):
        self.check_price_axis_titles(f"/issues/{ws.ISSUE_KEY}", "Date", width=390, height=844)


class PriceAxisObservationBrowserTests(PriceAxisChecks, BrowserTestCase):
    """#100: a run stored without dates (an older run) shows 'Observation' on the horizontal axis."""

    @classmethod
    def seed(cls, root):
        from boersen_agent.store import Store
        from tests.test_web_charts import brief_action
        ws.seed(root)
        ws.write_reports(root)
        store = Store(root / "data" / "agent.db")
        try:
            store.save_chart_inputs(ws.DAILY_DATE, "daily", [brief_action([])])
        finally:
            store.close()

    def test_daily_price_chart_without_dates_says_observation(self):
        self.check_price_axis_titles(f"/daily/{ws.DAILY_DATE}", "Observation")

    def test_daily_price_chart_without_dates_says_observation_at_390_px(self):
        self.check_price_axis_titles(f"/daily/{ws.DAILY_DATE}", "Observation", width=390, height=844)

    def test_security_price_chart_without_dates_says_observation(self):
        self.check_price_axis_titles(f"/securities/{STOCK_ISIN}", "Observation")


TAP_MIN = 44
# A link inside a sentence of running text (a paragraph or list item with other text beside it) is not exempt by
# itself. A link that may stay under 44 px is named here by (page path, href), with its page and link in the issue
# comment. The list is empty.
TAP_EXEMPT_LINKS = []
# Every link, button, input, select, summary and textarea that is shown, with its height. A link that is a whole
# table row (positions, stocks) or a whole attention row is measured by that row. The details blocks are opened first
# (open_details), so the links inside a closed block are measured too. A link on TAP_EXEMPT_LINKS is skipped.
SMALL_TARGETS_JS = """(exempt) => {
  const small = [];
  for (const e of document.querySelectorAll('a, button, input, select, summary, textarea')) {
    if (e.classList.contains('sr-only') || getComputedStyle(e).visibility === 'hidden') continue;
    const target = e.closest('table.positions tr, table.stocks tr, .attn') || e;
    const r = target.getBoundingClientRect();
    if (r.width === 0 && r.height === 0) continue;  // not shown (a hidden field)
    if (e.tagName === 'A' && exempt.some(([path, href]) => path === location.pathname && href === e.getAttribute('href'))) continue;
    if (r.height < 44) {
      small.push({tag: e.tagName, name: (e.innerText || e.value || e.getAttribute('aria-label') || e.id || '').trim().slice(0, 40),
                  height: Math.round(r.height * 10) / 10});
    }
  }
  return small;
}"""


def open_details(page):
    """Opens every details block on the page, so that what is inside a closed block is shown, sized and measured (#140)."""
    page.evaluate("document.querySelectorAll('details').forEach(d => { d.open = true; })")


class PhoneTapTargetBrowserTests(BrowserTestCase):
    """#132: at phone width no page, Settings included, is wider than the screen, and every link, button, input,
    select and summary is at least 44 px high. The Settings market strip holds form fields, so its rows stack
    and it has no inner scroll; a read-only table may scroll inside its own box."""

    def check_page(self, page, name):
        open_details(page)
        width = page.evaluate("document.documentElement.scrollWidth")
        self.assertLessEqual(width, PHONE_WIDTH, f"{name}: the page is {width} px wide")
        small = page.evaluate(SMALL_TARGETS_JS, TAP_EXEMPT_LINKS)
        self.assertEqual(small, [], f"{name}: tap targets under {TAP_MIN} px")

    def test_every_page_fits_the_phone_width_and_has_44_px_tap_targets(self):
        for name, path in [("sign-in", "/login")] + SIGNED_IN_PAGES:
            with self.subTest(page=name):
                context, seen = self.open_context(PHONE_WIDTH, PHONE_HEIGHT)
                page = context.new_page()
                self.watch(page, seen)
                if name != "sign-in":
                    self.sign_in(page)
                page.goto(self.server.url + path)
                page.wait_for_load_state("networkidle")
                if page.locator(".chart").count():
                    page.wait_for_selector(".chart .main-svg", timeout=20000)  # the chart toolbar is drawn with it
                self.check_page(page, name)
                context.close()

    def test_settings_fits_the_phone_width_in_every_state(self):
        context, seen = self.open_context(PHONE_WIDTH, PHONE_HEIGHT)
        page = context.new_page()
        self.watch(page, seen)
        self.sign_in(page)
        page.goto(self.server.url + "/settings")
        page.wait_for_load_state("networkidle")
        self.check_page(page, "settings: normal")
        page.goto(self.server.url + "/settings?notice=saved")
        page.wait_for_load_state("networkidle")
        self.check_page(page, "settings: saved notice")
        page.goto(self.server.url + "/settings")
        page.wait_for_load_state("networkidle")
        page.fill("#conclusion_page", "not a page")  # refused, so nothing is saved
        page.get_by_role("button", name="Save settings").click()
        page.wait_for_load_state("networkidle")
        self.assertIn("Nothing was saved", page.inner_text(".notice.error"))
        self.check_page(page, "settings: error list")
        context.close()

    def test_settings_with_the_ai_note_fits_the_phone_width(self):
        import dataclasses
        from boersen_agent.web import auth
        from boersen_agent.web.app import create_app
        # AI off in config.toml: the page shows the AI note under the model heading.
        cfg = dataclasses.replace(ws.make_cfg(self.root), ai_enabled=False)
        app = create_app(cfg, password_hash=auth.hash_password(ws.PASSWORD, n=2 ** 10), secret=ws.TEST_SECRET,
                         cookie_secure=False)
        with LiveServer(app) as server:
            context, seen = self.open_context(PHONE_WIDTH, PHONE_HEIGHT)
            page = context.new_page()
            self.watch(page, seen)
            page.goto(server.url + "/login")
            page.fill("input[name=password]", ws.PASSWORD)
            page.click("button[type=submit]")
            page.wait_for_url(server.url + "/")
            page.goto(server.url + "/settings")
            page.wait_for_load_state("networkidle")
            self.assertEqual(page.locator("p.notice[role=note]").count(), 1, "the AI note is not shown")
            self.check_page(page, "settings: AI note")
            context.close()

    def test_market_strip_rows_stack_with_labels_and_no_inner_scroll(self):
        context, seen = self.open_context(PHONE_WIDTH, PHONE_HEIGHT)
        page = context.new_page()
        self.watch(page, seen)
        self.sign_in(page)
        page.goto(self.server.url + "/settings")
        page.wait_for_load_state("networkidle")
        fits = page.evaluate("(() => { const w = document.querySelector('form.settings-form .table-wrap');"
                             " return w.scrollWidth <= w.clientWidth; })()")
        self.assertTrue(fits, "the market strip scrolls sideways inside its box")
        for n in range(1, 7):
            for field in ("label", "symbol", "kind"):
                with self.subTest(row=n, field=field):
                    self.assertEqual(page.get_by_label(f"Market item {n} {field}").count(), 1)
        context.close()


class ReportHtmlSandboxBrowserTests(BrowserTestCase):
    """#194: served .html reports run in an isolated null origin and still load Fraunces and Inter."""

    @classmethod
    def seed(cls, root):
        from boersen_agent import brief
        from tests.test_brief_email import DATA

        seed_all(root)
        html = brief.render(DATA)
        (root / "reports" / f"{ws.DAILY_DATE}_daily-brief.html").write_text(html, encoding="utf-8")

    def test_html_brief_has_null_origin_and_loads_both_fonts(self):
        context, seen = self.open_context()
        page = context.new_page()
        self.watch(page, seen)
        self.sign_in(page)
        page.goto(f"{self.server.url}/api/reports/{ws.DAILY_DATE}_daily-brief.html")
        page.wait_for_load_state("networkidle")
        self.assertEqual(page.evaluate("self.origin"), "null")
        loaded = page.evaluate(
            "document.fonts.ready.then(() => [...document.fonts]"
            ".filter(f => f.status === 'loaded').map(f => f.family))"
        )
        self.assertIn("Fraunces", loaded)
        self.assertIn("Inter", loaded)
        self.assertEqual(seen["errors"], [], "console or network errors on the HTML brief")
        self.assertEqual(seen["external"], [], "requests outside the local server from the HTML brief")
        context.close()


class HeaderWidthBrowserTests(BrowserTestCase):
    """#294 review: the header stays one row, 62 px or less, and never scrolls the page sideways from 641 px up,
    with all seven navigation items, in English, and on /trades too."""

    WIDTHS = (641, 700, 720, 768, 850, 900, 1000, 1001, 1003, 1050, 1090, 1100)
    PAGES = [("overview", "/"), ("positions", "/positions"), ("stocks", "/stocks"), ("archive", "/archive"),
             ("settings", "/settings"), ("recommendations", "/recommendations"), ("trades", "/trades")]

    def test_header_stays_one_row_and_no_sideways_scroll_from_641_px(self):
        for width in self.WIDTHS:
            context, seen = self.open_context(width, 900)
            page = context.new_page()
            self.watch(page, seen)
            self.sign_in(page)
            for name, path in self.PAGES:
                with self.subTest(width=width, page=name):
                    page.goto(self.server.url + path)
                    page.wait_for_load_state("networkidle")
                    height = page.evaluate("document.querySelector('header').getBoundingClientRect().height")
                    self.assertLessEqual(height, 62, f"header is {height} px high at {width} px")
                    scroll = page.evaluate("document.documentElement.scrollWidth")
                    self.assertLessEqual(scroll, width, f"page is {scroll} px wide at {width} px")
            context.close()


class HeaderWidthGermanBrowserTests(HeaderWidthBrowserTests):
    """The same header checks with the report language set to German (the longer labels)."""

    @classmethod
    def make_app(cls, root):
        import dataclasses
        app = ws.make_app(root)
        app.state.cfg = dataclasses.replace(app.state.cfg, report_language="de")
        return app


if __name__ == "__main__":
    unittest.main()
