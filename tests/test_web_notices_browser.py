"""Headless-browser checks of the notice pop-ups (#269) at 1280 and 375 px, with generated data only: the button
removes only its notice without a reload, focus moves on, the batch stays small and scrolls inside itself, and the
form post works with JavaScript turned off. "Today" is patched to the seeded run day, so no stale notice is shown."""
from unittest import mock

from tests import notices_support as ns
from tests import web_support as ws
from tests.test_browser import DESKTOP_HEIGHT, DESKTOP_WIDTH, BrowserTestCase

PHONE = (375, 667)
REGION_JS = ("(() => { const r = document.getElementById('notices'); if (!r) return null;"
             " const b = r.getBoundingClientRect();"
             " return {height: b.height, left: b.left, right: b.right, scrollHeight: r.scrollHeight,"
             " clientHeight: r.clientHeight, overflowY: getComputedStyle(r).overflowY}; })()")
ACTIVE_JS = "(() => { const a = document.activeElement; return [a.tagName, a.closest('li') ? a.closest('li').dataset.id : null]; })()"
NAMES = tuple(f"Wert {i:02d}" for i in range(1, 11))  # ten notices: eight listed, "2 more notices"


class NoticeBrowserBase(BrowserTestCase):
    @classmethod
    def seed(cls, root):
        ns.seed_notices(root, NAMES)

    def setUp(self):
        patch = ns.today()
        patch.start()
        self.addCleanup(patch.stop)

    def open_page(self, width=DESKTOP_WIDTH, height=DESKTOP_HEIGHT, javascript=True, path="/positions"):
        context = self.browser.new_context(viewport={"width": width, "height": height}, java_script_enabled=javascript)
        self.addCleanup(context.close)
        seen = {"errors": [], "external": []}
        context.route("**/*", lambda route: route.continue_() if route.request.url.startswith(self.server.url)
                      else (seen["external"].append(route.request.url), route.abort()))
        page = context.new_page()
        self.watch(page, seen)
        self.sign_in(page)
        page.goto(self.server.url + path)
        page.wait_for_load_state("networkidle")
        return page, seen

    @staticmethod
    def shown(page):
        return page.eval_on_selector_all("#notices li", "els => els.map(e => e.dataset.id)")


class AcknowledgeBrowserTests(NoticeBrowserBase):
    def setUp(self):
        super().setUp()
        # every test acknowledges: start each one from an empty acknowledged list
        (self.root / "data" / "acknowledged-notices.json").unlink(missing_ok=True)

    def test_a_click_removes_only_that_notice_without_a_reload_and_moves_the_focus(self):
        page, seen = self.open_page()
        page.evaluate("window.marker = 'still here'; document.scrollingElement.scrollTop = 0")
        before = self.shown(page)
        self.assertEqual(len(before), 8)
        page.locator("#notices li").nth(1).get_by_role("button", name="Got it").click()
        page.wait_for_function("document.querySelectorAll('#notices li[data-id]').length === 8 "
                               "&& !document.querySelector(\"#notices li[data-id='%s']\")" % before[1])
        after = self.shown(page)
        self.assertEqual(page.evaluate("window.marker"), "still here")  # no reload
        self.assertEqual(after[:1] + after[1:7], before[:1] + before[2:])  # only that one went, the rest stay in order
        self.assertEqual(after[7], "near-stop:N08:2026-W45")  # the ninth is listed now
        self.assertEqual(page.evaluate(ACTIVE_JS), ["BUTTON", before[2]])  # focus: the next notice's button
        self.assertEqual(page.locator(".notices-more").inner_text(), "1 more notices")
        self.assertEqual(seen["errors"], [])
        self.assertEqual(seen["external"], [])
        page.reload()
        self.assertNotIn(before[1], self.shown(page))  # saved: it stays gone after a reload

    def test_the_last_notice_hands_the_focus_to_the_main_area_and_leaves_no_empty_box(self):
        page, _ = self.open_page()
        while page.locator("#notices li").count():
            page.locator("#notices li").first.get_by_role("button", name="Got it").click()
            page.wait_for_timeout(150)
        self.assertEqual(page.locator("#notices").count(), 0)
        self.assertEqual(page.evaluate("document.activeElement.tagName"), "MAIN")

    def test_without_javascript_the_same_button_posts_and_redirects(self):
        page, _ = self.open_page(javascript=False, path="/stocks")
        first = self.shown(page)[0]
        page.get_by_role("button", name="Got it").first.click()
        page.wait_for_load_state("networkidle")
        self.assertTrue(page.url.endswith("/stocks"))
        self.assertNotIn(first, self.shown(page))
        self.assertEqual(len(self.shown(page)), 8)

    def test_a_save_that_fails_keeps_the_notice_and_says_so_in_place(self):
        page, _ = self.open_page()
        before = self.shown(page)
        with mock.patch("boersen_agent.web.notice_pages.notices.acknowledge", side_effect=RuntimeError("x")):
            page.locator("#notices li").first.get_by_role("button", name="Got it").click()
            page.wait_for_selector("#notices .notice-error")
        self.assertEqual(self.shown(page), before)
        self.assertEqual(page.locator("#notices .notice-error").first.inner_text(), "Could not save this. Try again.")
        self.assertTrue(page.get_by_role("button", name="Got it").first.is_enabled())


class LayoutBrowserTests(NoticeBrowserBase):
    def setUp(self):
        super().setUp()
        (self.root / "data" / "acknowledged-notices.json").unlink(missing_ok=True)

    def test_the_batch_is_small_scrolls_inside_itself_and_leaves_the_page_reachable(self):
        for width, height in [(DESKTOP_WIDTH, DESKTOP_HEIGHT), PHONE]:
            with self.subTest(width=width):
                page, seen = self.open_page(width, height)
                self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth"), width)
                box = page.evaluate(REGION_JS)
                self.assertLessEqual(box["height"], 0.4 * height + 1)
                self.assertGreaterEqual(box["left"], 0)
                self.assertLessEqual(box["right"], width)
                self.assertGreater(box["scrollHeight"], box["clientHeight"])  # eight notices scroll inside the box
                self.assertIn(box["overflowY"], ("auto", "scroll"))
                heading = page.locator("main h1")
                heading.scroll_into_view_if_needed()
                top = heading.bounding_box()
                self.assertEqual(page.evaluate("(p) => document.elementFromPoint(p[0], p[1]).closest('h1') !== null",
                                               [top["x"] + 2, top["y"] + top["height"] / 2]), True)
                self.assertEqual(seen["errors"], [])
                self.assertEqual(seen["external"], [])
                page.close()

    def test_tab_enter_and_space_work_and_escape_dismisses_nothing(self):
        page, _ = self.open_page()
        count = len(self.shown(page))
        page.locator("#notices li").first.get_by_role("button", name="Got it").focus()
        page.keyboard.press("Escape")
        page.keyboard.press("Tab")
        page.keyboard.press("Escape")
        self.assertEqual(len(self.shown(page)), count)
        page.keyboard.press("Shift+Tab")
        first = self.shown(page)[0]
        page.keyboard.press("Enter")
        page.wait_for_function("(id) => !document.querySelector(`#notices li[data-id='${id}']`)", arg=first)
        second = self.shown(page)[0]
        self.assertEqual(page.evaluate(ACTIVE_JS), ["BUTTON", second])  # focus is on the next notice's button
        page.keyboard.press("Space")
        page.wait_for_function("(id) => !document.querySelector(`#notices li[data-id='${id}']`)", arg=second)
        self.assertEqual(len(self.shown(page)), count - 2 + 2)  # eight stay listed: the hidden ones moved up
