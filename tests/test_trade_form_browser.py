"""Headless-browser checks of the live number reading on the trade forms (#202): generated data only.

The reading comes from the server (GET /trades/read-number); these tests type into the three number fields and look
at the text under them, at 1280 and 390 px.
"""
import dataclasses
from datetime import date

from boersen_agent import i18n
from boersen_agent.portfolio import record_trade
from boersen_agent.store import Store
from boersen_agent.web import auth
from boersen_agent.web.app import create_app
from tests import web_support as ws
from tests.test_browser import DESKTOP_HEIGHT, DESKTOP_WIDTH, PHONE_HEIGHT, PHONE_WIDTH, BrowserTestCase

ISIN = "DE0000000001"
FIELDS = ("quantity", "price", "fee")
# typed text -> reading in English, in German
READINGS = [("1.234,56", "✓ read as 1,234.56", "✓ gelesen als 1.234,56"),
            ("1,000", "? Ambiguous: 1 or 1,000?", "? Mehrdeutig: 1 oder 1.000?"),
            ("1,234", "? Ambiguous: 1.234 or 1,234?", "? Mehrdeutig: 1,234 oder 1.234?"),
            ("abc", "✗ Not a number", "✗ Keine Zahl"),
            ("1,234.56", "✗ Not a number", "✗ Keine Zahl"),
            ("12.5,3", "✗ Not a number", "✗ Keine Zahl"),
            ("nan", "✗ Not a number", "✗ Keine Zahl"),
            ("inf", "✗ Not a number", "✗ Keine Zahl"),
            ("12,5", "✓ read as 12.5", "✓ gelesen als 12,5"),
            ("12.5", "✓ read as 12.5", "✓ gelesen als 12,5"),
            ("1000", "✓ read as 1,000", "✓ gelesen als 1.000"),
            ("0,125", "✓ read as 0.125", "✓ gelesen als 0,125"),
            ("1.2340", "✓ read as 1.234", "✓ gelesen als 1,234")]


def seed_trades(root):
    store = Store(root / "data" / "agent.db")
    record_trade(store, "buy", 12.345, 1.234, "EUR", date(2026, 11, 5), isin=ISIN, symbol="TST.DE", name="Testwert",
                 fee=1.125, when="2026-10-01")
    store.close()


class TradeFormBrowserBase(BrowserTestCase):
    @classmethod
    def seed(cls, root):
        seed_trades(root)

    def open_form(self, path="/trades/record", width=DESKTOP_WIDTH, height=DESKTOP_HEIGHT):
        context, seen = self.open_context(width, height)
        page = context.new_page()
        self.watch(page, seen)
        self.sign_in(page)
        page.goto(self.server.url + path)
        page.wait_for_load_state("networkidle")
        return page, seen

    def echo(self, page, field):
        return page.locator(f"#{field}-echo").text_content()

    def type_into(self, page, field, text):
        page.fill(f"#{field}", "")
        page.locator(f"#{field}").press_sequentially(text)

    def wait_echo(self, page, field, text):
        page.wait_for_function("([id, t]) => document.getElementById(id).textContent === t", arg=[f"{field}-echo", text],
                               timeout=1000)  # at most one second


class TradeFormEchoTests(TradeFormBrowserBase):
    def test_every_value_shows_its_reading_under_its_own_field_only(self):
        for field in FIELDS:
            page, seen = self.open_form()
            self.assertEqual(self.echo(page, "fee"), "")   # #311: the prefilled fee stays quiet on load
            others = [f for f in FIELDS if f != field]
            before = {f: self.echo(page, f) for f in others}
            for typed, english, _ in READINGS:
                with self.subTest(field=field, typed=typed):
                    self.type_into(page, field, typed)
                    self.wait_echo(page, field, english)
                    self.assertEqual({f: self.echo(page, f) for f in others}, before)
            self.assertEqual(seen["errors"], [])
            self.assertEqual(seen["external"], [])
            page.close()

    def test_clearing_a_field_removes_the_text(self):
        page, _ = self.open_form()
        self.type_into(page, "quantity", "12,5")
        self.wait_echo(page, "quantity", "✓ read as 12.5")
        page.fill("#quantity", "")
        self.assertEqual(self.echo(page, "quantity"), "")
        page.wait_for_timeout(500)
        self.assertEqual(self.echo(page, "quantity"), "")

    def test_only_the_answer_to_the_last_text_stays(self):
        page, _ = self.open_form()
        held = []

        def handler(route):
            if route.request.url.endswith("value=1"):
                held.append(route)     # the answer for "1" is kept back until the answer for "12" is on screen
            else:
                route.continue_()

        page.route("**/trades/read-number**", handler)
        self.type_into(page, "price", "1")
        page.wait_for_timeout(500)
        self.assertEqual(len(held), 1)
        page.locator("#price").press_sequentially("2")
        self.wait_echo(page, "price", "✓ read as 12")
        held[0].continue_()   # the old answer arrives late
        page.wait_for_timeout(500)
        self.assertEqual(self.echo(page, "price"), "✓ read as 12")

    def test_typing_fast_ends_with_the_reading_of_the_whole_text(self):
        page, _ = self.open_form()
        self.type_into(page, "quantity", "1.234,56")
        self.wait_echo(page, "quantity", "✓ read as 1,234.56")

    def test_html_is_shown_as_text_and_creates_no_element(self):
        page, seen = self.open_form()
        self.type_into(page, "quantity", "<b>1</b>")
        self.wait_echo(page, "quantity", "✗ Not a number")
        self.assertEqual(page.evaluate("document.querySelectorAll('#quantity-echo *').length"), 0)
        self.assertEqual(page.evaluate("document.querySelectorAll('.trade-form b').length"), 0)
        self.assertEqual(seen["errors"], [])

    def test_the_edit_form_reads_its_prefilled_values_on_load(self):
        page, seen = self.open_form()
        page.goto(self.server.url + "/trades")
        href = page.locator('a[href^="/trades/edit/"]').first.get_attribute("href")
        page.goto(self.server.url + href)
        self.wait_echo(page, "quantity", "✓ read as 12.345")
        self.wait_echo(page, "price", "✓ read as 1.234")
        self.wait_echo(page, "fee", "✓ read as 1.125")
        self.assertEqual(seen["errors"], [])

    def test_the_record_form_stays_quiet_on_load(self):
        """#311: the prefilled Fee 0 shows no reading and sends no read request until the person types."""
        context, seen = self.open_context()
        page = context.new_page()
        self.watch(page, seen)
        self.sign_in(page)
        reads = []
        page.route("**/trades/read-number**", lambda route: (reads.append(route.request.url), route.continue_()))
        page.goto(self.server.url + "/trades/record")
        page.wait_for_load_state("networkidle")
        self.assertEqual([self.echo(page, f) for f in FIELDS], ["", "", ""])
        self.assertEqual(page.locator("#fee").get_attribute("value"), "0")
        self.assertEqual(reads, [])
        self.assertEqual(seen["errors"], [])

    def test_the_fee_reads_after_typing(self):
        page, _ = self.open_form()
        self.assertEqual(self.echo(page, "fee"), "")
        self.type_into(page, "fee", "1.5")
        self.wait_echo(page, "fee", "✓ read as 1.5")
        self.type_into(page, "fee", "abc")
        self.wait_echo(page, "fee", "✗ Not a number")
        page.fill("#fee", "")
        self.wait_echo(page, "fee", "")
        self.type_into(page, "fee", "0")
        self.wait_echo(page, "fee", "✓ read as 0")

    def test_a_refused_record_form_reads_its_fee_on_load(self):
        page, _ = self.open_form()
        page.fill("#isin", "DE0000000009")
        page.fill("#name", "Neuwert")
        page.fill("#quantity", "1,000")   # ambiguous: the form refuses and shows itself again
        page.fill("#price", "10")
        page.fill("#fee", "2")
        page.click("button.btn-primary")
        page.wait_for_load_state("networkidle")
        self.assertIn("is ambiguous", page.content())
        self.wait_echo(page, "fee", "✓ read as 2")

    def test_the_echo_is_polite_and_tied_to_its_field(self):
        page, _ = self.open_form()
        for field in FIELDS:
            self.assertEqual(page.get_attribute(f"#{field}", "aria-describedby"), f"{field}-echo")
            self.assertEqual(page.get_attribute(f"#{field}-echo", "aria-live"), "polite")

    def test_the_glyph_and_the_colour_follow_the_state(self):
        page, _ = self.open_form()
        colours = {}
        for typed, expected in (("12", "ok"), ("1,234", "ambiguous"), ("abc", "error")):
            self.type_into(page, "quantity", typed)
            page.wait_for_function("() => document.getElementById('quantity-echo').dataset.state", timeout=1000)
            page.wait_for_function("t => document.getElementById('quantity-echo').dataset.state === t", arg=expected,
                                   timeout=1000)
            colours[expected] = page.evaluate("getComputedStyle(document.getElementById('quantity-echo')).color")
        self.assertEqual(len(set(colours.values())), 3, colours)
        self.assertEqual(colours["error"], "rgb(179, 38, 30)")  # --red

    def test_a_trade_still_posts_and_is_refused_with_the_script_on(self):
        page, _ = self.open_form()
        page.fill("#isin", "DE0000000009")
        page.fill("#name", "Neuwert")
        page.fill("#quantity", "1,000")
        page.fill("#price", "10")
        page.click("button.btn-primary")
        page.wait_for_load_state("networkidle")
        self.assertIn("is ambiguous", page.content())


class TradeFormPhoneTests(TradeFormBrowserBase):
    def test_no_sideways_scroll_with_all_three_echoes_and_text_is_at_least_14_px(self):
        for path in ("/trades/record", None):
            page, seen = self.open_form(width=PHONE_WIDTH, height=PHONE_HEIGHT)
            if path is None:
                page.goto(self.server.url + "/trades")
                page.goto(self.server.url + page.locator('a[href^="/trades/edit/"]').first.get_attribute("href"))
            else:
                page.goto(self.server.url + path)
            for field, typed, shown in (("quantity", "1,234", "? Ambiguous: 1.234 or 1,234?"),
                                        ("price", "1.234,56", "✓ read as 1,234.56"),
                                        ("fee", "abc", "✗ Not a number")):
                self.type_into(page, field, typed)
                self.wait_echo(page, field, shown)
            self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth"), PHONE_WIDTH)
            sizes = page.evaluate("Array.from(document.querySelectorAll('.number-echo')).map(e => parseFloat(getComputedStyle(e).fontSize))")
            self.assertEqual(len(sizes), 3)
            self.assertTrue(all(size >= 14 for size in sizes), sizes)
            self.assertEqual(seen["errors"], [])
            self.assertEqual(seen["external"], [])
            page.close()


class TradeFormGermanBrowserTests(TradeFormBrowserBase):
    @classmethod
    def make_app(cls, root):
        cfg = dataclasses.replace(ws.make_cfg(root), report_language="de")
        return create_app(cfg, password_hash=auth.hash_password(ws.PASSWORD, n=2 ** 10), secret=ws.TEST_SECRET,
                          cookie_secure=False)

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        i18n.set_lang("en")   # the server thread set the process-wide language to German

    def test_the_german_readings(self):
        page, seen = self.open_form()
        for typed, _, german in READINGS:
            with self.subTest(typed=typed):
                self.type_into(page, "quantity", typed)
                self.wait_echo(page, "quantity", german)
        self.assertEqual(seen["errors"], [])
