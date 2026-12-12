"""Headless-browser checks of the charts on touch screens (#147), with generated data only.

A touch screen is one whose main pointer is a finger (pointer: coarse). The touch tests run in a phone context
(390 x 844, touch) on the daily, issue and security pages, for every chart on them: a swipe over a chart scrolls the
page, a pinch zooms the page, a drag leaves the chart's axes alone and draws no zoom box, a tap shows the same
values as a mouse hover, and no toolbar is shown. The mouse tests check that the drag zoom, the double-click reset
and the toolbar still work. The gestures are real touch events sent through the browser's debugging protocol
(Input.dispatchTouchEvent).
"""
from tests import web_support as ws
from tests.browser_support import STOCK_ISIN, seed_all
from tests.test_browser import DESKTOP_HEIGHT, DESKTOP_WIDTH, PHONE_HEIGHT, PHONE_WIDTH, BrowserTestCase

PAGES = [("daily", f"/daily/{ws.DAILY_DATE}"),
         ("issue", f"/issues/{ws.ISSUE_KEY}"),
         ("security", f"/securities/{STOCK_ISIN}")]

# Every chart on the page is drawn (Plotly adds its svg to each chart box).
DRAWN = ("() => document.querySelectorAll('div.chart').length > 0 && "
         "Array.from(document.querySelectorAll('div.chart')).every(c => c.querySelector('.main-svg'))")
COARSE = "() => window.matchMedia('(pointer: coarse)').matches"
AXES = "el => JSON.stringify([el._fullLayout.xaxis.range, el._fullLayout.yaxis.range])"
# Where the data point number k of the chart's first trace is on the page (k is the middle point). A bar is hovered
# halfway up, since the hover of a bar is on its body.
POINT = """el => {
  const fl = el._fullLayout, t = el._fullData[0], xa = fl.xaxis, ya = fl.yaxis;
  const k = Math.floor(t.x.length / 2), r = el.getBoundingClientRect();
  const yv = t.type === 'bar' ? t.y[k] / 2 : t.y[k];
  return { x: r.left + xa._offset + xa.c2p(xa.d2c(t.x[k])), y: r.top + ya._offset + ya.c2p(ya.d2c(yv)) };
}"""
HOVER_TEXT = "el => { const h = el.querySelector('.hoverlayer'); return h ? h.textContent.replace(/\\s+/g, ' ').trim() : ''; }"
ZOOM_HINT = "Double-click to zoom back out"
STEPS = 12


def lerp(a, b, t):
    return (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t)


def touch_point(number, xy):
    return {"x": xy[0], "y": xy[1], "id": number}


def drag_fingers(page, cdp, fingers):
    """One (start, end) pair per finger; each finger moves in a straight line in small steps."""
    cdp.send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": [
        touch_point(i, start) for i, (start, _) in enumerate(fingers)]})
    for step in range(1, STEPS + 1):
        cdp.send("Input.dispatchTouchEvent", {"type": "touchMove", "touchPoints": [
            touch_point(i, lerp(start, end, step / STEPS)) for i, (start, end) in enumerate(fingers)]})
        page.wait_for_timeout(15)
    cdp.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
    page.wait_for_timeout(400)  # let a scroll settle


def tap(page, cdp, xy):
    cdp.send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": [touch_point(0, xy)]})
    page.wait_for_timeout(60)
    cdp.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
    page.wait_for_timeout(300)


class ChartTouchBrowserTests(BrowserTestCase):
    @classmethod
    def seed(cls, root):
        seed_all(root)

    def open(self, path, width, height, touch):
        context, seen = self.open_context(width, height, touch=touch)
        page = context.new_page()
        self.watch(page, seen)
        self.sign_in(page)
        page.goto(self.server.url + path)
        page.wait_for_load_state("networkidle")
        page.wait_for_function(DRAWN, timeout=15000)
        return context, page, seen

    def centre_chart(self, page, index):
        """Scrolls so the chart is in view with room to scroll both ways: 200 px of page above and below it
        (a chart at the foot of the page could not be swiped up, a chart at the top not down)."""
        loc = page.locator("div.chart").nth(index)
        loc.evaluate("""el => {
          const top = el.getBoundingClientRect().top + window.scrollY;
          const bottom = document.documentElement.scrollHeight - window.innerHeight;
          window.scrollTo(0, Math.max(200, Math.min(top - 100, bottom - 200)));
        }""")
        page.wait_for_timeout(150)
        return loc

    def chart_centre(self, loc):
        box = loc.bounding_box()
        return box["x"] + box["width"] / 2, box["y"] + box["height"] / 2

    def test_touch_screen_has_a_finger_as_its_main_pointer(self):
        context, page, seen = self.open(PAGES[0][1], PHONE_WIDTH, PHONE_HEIGHT, touch=True)
        self.assertTrue(page.evaluate(COARSE), "the phone context does not report pointer: coarse")
        context, page, seen = self.open(PAGES[0][1], DESKTOP_WIDTH, DESKTOP_HEIGHT, touch=False)
        self.assertFalse(page.evaluate(COARSE), "the desktop context reports pointer: coarse")

    def test_no_toolbar_is_shown_on_a_touch_screen(self):
        for name, path in PAGES:
            with self.subTest(page=name):
                context, page, seen = self.open(path, PHONE_WIDTH, PHONE_HEIGHT, touch=True)
                self.assertEqual(page.locator("div.chart .modebar").count(), 0, "a chart toolbar is shown")
                self.assertEqual(seen["errors"], [])

    def test_touch_gestures_on_every_chart(self):
        for name, path in PAGES:
            context, page, seen = self.open(path, PHONE_WIDTH, PHONE_HEIGHT, touch=True)
            count = page.locator("div.chart").count()
            self.assertGreaterEqual(count, 1, f"the {name} page has no chart")
            context.close()
            for index in range(count):
                with self.subTest(page=name, chart=index + 1):
                    self.check_chart_gestures(path, index)

    def check_chart_gestures(self, path, index):
        context, page, seen = self.open(path, PHONE_WIDTH, PHONE_HEIGHT, touch=True)
        cdp = context.new_cdp_session(page)
        loc = self.centre_chart(page, index)
        cx, cy = self.chart_centre(loc)
        axes = loc.evaluate(AXES)

        # Criterion 1: a vertical swipe scrolls the page, both ways, and leaves the axes alone.
        before = page.evaluate("window.scrollY")
        drag_fingers(page, cdp, [((cx, cy + 100), (cx, cy - 100))])  # finger up: page scrolls down
        with self.subTest(gesture="swipe up"):
            self.assertGreater(page.evaluate("window.scrollY"), before + 30, "the page did not scroll down")
            self.assertEqual(loc.evaluate(AXES), axes, "the swipe changed the chart's axis ranges")
        before = page.evaluate("window.scrollY")
        cx, cy = self.chart_centre(loc)
        drag_fingers(page, cdp, [((cx, cy - 100), (cx, cy + 100))])  # finger down: page scrolls up
        with self.subTest(gesture="swipe down"):
            self.assertLess(page.evaluate("window.scrollY"), before - 30, "the page did not scroll up")
            self.assertEqual(loc.evaluate(AXES), axes, "the swipe changed the chart's axis ranges")

        # Criterion 3: a diagonal one-finger drag changes no axis range, draws no zoom box, shows no notice.
        cx, cy = self.chart_centre(loc)
        drag_fingers(page, cdp, [((cx - 90, cy - 50), (cx + 90, cy + 50))])
        with self.subTest(gesture="diagonal drag"):
            self.assertEqual(loc.evaluate(AXES), axes, "the drag changed the chart's axis ranges")
            self.assertEqual(page.get_by_text(ZOOM_HINT).count(), 0, "the zoom notice is shown")

        # Criterion 4: a tap on a data point shows the same values as a mouse hover on that point.
        point = loc.evaluate(POINT)
        tap(page, cdp, (point["x"], point["y"]))
        touch_text = loc.evaluate(HOVER_TEXT)
        desktop_context, desktop, _ = self.open(path, DESKTOP_WIDTH, DESKTOP_HEIGHT, touch=False)
        desktop_loc = self.centre_chart(desktop, index)
        desktop_point = desktop_loc.evaluate(POINT)
        desktop.mouse.move(desktop_point["x"], desktop_point["y"])
        desktop.wait_for_timeout(150)
        mouse_text = desktop_loc.evaluate(HOVER_TEXT)
        desktop_context.close()
        with self.subTest(gesture="tap"):
            self.assertTrue(touch_text, "the tap shows no values")
            self.assertEqual(touch_text, mouse_text, "the tap shows other values than a mouse hover")

        # Criterion 2: a two-finger pinch zooms the page and leaves the axes alone.
        loc = self.centre_chart(page, index)
        cx, cy = self.chart_centre(loc)
        drag_fingers(page, cdp, [((cx - 30, cy), (cx - 110, cy)), ((cx + 30, cy), (cx + 110, cy))])
        with self.subTest(gesture="pinch"):
            self.assertGreater(page.evaluate("window.visualViewport.scale"), 1.0, "the page did not zoom")
            self.assertEqual(loc.evaluate(AXES), axes, "the pinch changed the chart's axis ranges")
        self.assertEqual(seen["errors"], [])
        context.close()

    def test_mouse_drag_zoom_double_click_reset_and_toolbar_still_work(self):
        context, page, seen = self.open(PAGES[0][1], DESKTOP_WIDTH, DESKTOP_HEIGHT, touch=False)
        loc = self.centre_chart(page, 0)
        plot = loc.locator(".nsewdrag").first.bounding_box()
        original = loc.evaluate(AXES)
        y = plot["y"] + plot["height"] / 2
        left, right = plot["x"] + plot["width"] * 0.25, plot["x"] + plot["width"] * 0.75
        page.mouse.move(left, y)
        page.mouse.down()
        page.mouse.move(right, y, steps=10)
        page.mouse.up()
        page.wait_for_timeout(300)
        self.assertNotEqual(loc.evaluate(AXES), original, "the mouse drag did not zoom the chart")
        self.assertGreaterEqual(page.get_by_text(ZOOM_HINT).count(), 1, "the zoom notice is not shown")

        page.mouse.dblclick(plot["x"] + plot["width"] / 2, y)
        page.wait_for_timeout(300)
        self.assertEqual(loc.evaluate(AXES), original, "the double-click did not reset the chart")
        self.assertGreaterEqual(page.locator("div.chart .modebar").count(), 1, "the chart toolbar is not shown")
        self.assertEqual(seen["errors"], [])
        context.close()
