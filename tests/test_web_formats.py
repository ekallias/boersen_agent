"""One set of display formats for the HTML pages (issue #74): helper unit tests, and page tests on generated data.

The pages are read as their visible text (no tags, no attributes, no script) and their table cells with the
classes they carry. Synthetic data only (tests/browser_support.seed_all). No browser is needed.
"""
import re
import unittest
from datetime import date, datetime
from html.parser import HTMLParser

from types import SimpleNamespace

from markupsafe import Markup

from boersen_agent import i18n
from boersen_agent.store import Store
from boersen_agent.web import formats as f
from boersen_agent.web import pages
from tests import web_support as ws
from tests.browser_support import SIGNED_IN_PAGES, STOCK_ISIN, WHATIF_PATH, seed_all
from tests.test_api import ApiTestCase
from tests.test_web_style import rules_for

MINUS = "−"
THIN = " "
MISSING = '<span class="muted">–</span>'
ISO_DATE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")


# ---------------------------------------------------------------- helper unit tests
class NumberHelperTests(unittest.TestCase):
    def test_thousands_are_separated_by_commas(self):
        self.assertEqual(f.number(1234.5), "1,234.50")
        self.assertEqual(f.number(950684.89), "950,684.89")
        self.assertEqual(f.number(999.999), "1,000.00")  # rounding carries into the thousands

    def test_negative_uses_a_true_minus_sign(self):
        self.assertEqual(f.number(-1234.5), MINUS + "1,234.50")
        self.assertIn(MINUS, f.number(-0.3))
        self.assertNotIn("-", f.number(-0.3))

    def test_zero_shows_as_zero_without_sign(self):
        self.assertEqual(f.number(0), "0.00")
        self.assertEqual(f.number(0.0, 0), "0")
        self.assertEqual(f.number(-0.0001), "0.00")  # rounds to zero: no minus sign
        self.assertEqual(f.number(-0.001, 1), "0.0")

    def test_missing_values_show_the_muted_dash(self):
        for value in (None, "", "   ", float("nan"), float("inf")):
            with self.subTest(value=value):
                self.assertEqual(f.number(value), MISSING)
                self.assertIsInstance(f.number(value), Markup)

    def test_large_values_keep_every_digit(self):
        self.assertEqual(f.number(123456789012.345), "123,456,789,012.35")
        self.assertEqual(f.number(1e15, 0), "1,000,000,000,000,000")

    def test_rounding_is_half_up_not_binary(self):
        self.assertEqual(f.number(1.005), "1.01")
        self.assertEqual(f.number(2.5, 0), "3")
        self.assertEqual(f.number(-2.5, 0), MINUS + "3")


class MoneyHelperTests(unittest.TestCase):
    def test_money_has_two_decimals_and_eur(self):
        self.assertEqual(f.money(1234.5), "1,234.50 EUR")
        self.assertEqual(f.money(0), "0.00 EUR")
        self.assertEqual(f.money(0.0), "0.00 EUR")

    def test_negative_money(self):
        self.assertEqual(f.money(-12.3), MINUS + "12.30 EUR")

    def test_missing_money(self):
        self.assertEqual(f.money(None), MISSING)

    def test_large_money(self):
        self.assertEqual(f.money(1_000_000_000_000), "1,000,000,000,000.00 EUR")

    def test_rounded_money_is_for_figure_strips(self):
        self.assertEqual(f.money_rounded(1234.5), "1,235 EUR")
        self.assertEqual(f.money_rounded(1234.4), "1,234 EUR")
        self.assertEqual(f.money_rounded(0), "0 EUR")
        self.assertEqual(f.money_rounded(-1234.6), MINUS + "1,235 EUR")
        self.assertEqual(f.money_rounded(None), MISSING)


class PercentHelperTests(unittest.TestCase):
    def test_percent_has_one_decimal_and_a_thin_space(self):
        self.assertEqual(f.pct(35.85), "35.9" + THIN + "%")
        self.assertEqual(f.pct(35.85), "35.9 %".replace(" ", THIN))

    def test_zero_percent(self):
        self.assertEqual(f.pct(0), "0.0" + THIN + "%")

    def test_negative_percent_keeps_true_minus(self):
        self.assertEqual(f.pct(-4.25), MINUS + "4.3" + THIN + "%")

    def test_large_percent(self):
        self.assertEqual(f.pct(1234.56), "1,234.6" + THIN + "%")

    def test_missing_percent(self):
        self.assertEqual(f.pct(None), MISSING)
        self.assertEqual(f.pct(float("nan")), MISSING)


class SignedPointsHelperTests(unittest.TestCase):
    def test_difference_in_points_is_signed(self):
        self.assertEqual(f.signed_pts(20), "+20.0 pts")
        self.assertEqual(f.signed_pts(-3.04), MINUS + "3.0 pts")

    def test_zero_has_no_sign(self):
        self.assertEqual(f.signed_pts(0), "0.0 pts")

    def test_missing_is_the_muted_dash(self):
        self.assertEqual(f.signed_pts(None), MISSING)


class SignedChangeHelperTests(unittest.TestCase):
    def test_gain_has_a_plus_sign(self):
        self.assertEqual(f.signed_pct(1.2), "+1.2" + THIN + "%")

    def test_loss_has_a_true_minus_sign(self):
        self.assertEqual(f.signed_pct(-0.3), MINUS + "0.3" + THIN + "%")

    def test_zero_has_no_sign(self):
        self.assertEqual(f.signed_pct(0), "0.0" + THIN + "%")
        self.assertEqual(f.signed_pct(0.0), "0.0" + THIN + "%")

    def test_a_value_that_rounds_to_zero_has_no_sign(self):
        self.assertEqual(f.signed_pct(0.04), "0.0" + THIN + "%")
        self.assertEqual(f.signed_pct(-0.04), "0.0" + THIN + "%")

    def test_missing_change(self):
        self.assertEqual(f.signed_pct(None), MISSING)


class SignedMoneyAndStopZoneTests(unittest.TestCase):
    """Overview figures (#75): a change in euros with a sign, and one shared distance-to-stop tone."""

    def test_gain_loss_and_zero(self):
        self.assertEqual(f.signed_money_rounded(150), "+150 EUR")
        self.assertEqual(f.signed_money_rounded(-12.4), MINUS + "12 EUR")
        self.assertEqual(f.signed_money_rounded(0), "0 EUR")
        self.assertEqual(f.signed_money_rounded(None), MISSING)

    def test_stop_zone_bands_meet_at_the_shared_thresholds(self):
        self.assertEqual(f.STOP_DISTANCE_PCT, {"near": 5.0, "caution": 10.0})
        self.assertEqual(f.stop_zone(0), "near")
        self.assertEqual(f.stop_zone(4.99), "near")
        self.assertEqual(f.stop_zone(5), "caution")  # 5 is amber, not red
        self.assertEqual(f.stop_zone(10), "caution")  # 10 is still amber
        self.assertIsNone(f.stop_zone(10.01))
        self.assertIsNone(f.stop_zone(None))  # no distance, no tone

    def test_both_filters_are_registered(self):
        self.assertIs(f.FILTERS["signed_money_rounded"], f.signed_money_rounded)
        self.assertIs(f.FILTERS["stop_zone"], f.stop_zone)


class DateHelperTests(unittest.TestCase):
    def test_short_date(self):
        self.assertEqual(f.date_short("2026-12-10"), "10 Dec 2026")
        self.assertEqual(f.date_short("2026-11-05"), "5 Nov 2026")
        self.assertEqual(f.date_short(date(2026, 5, 29)), "29 May 2026")

    def test_short_date_takes_the_date_of_a_timestamp(self):
        self.assertEqual(f.date_short("2026-11-05T08:00:00+01:00"), "5 Nov 2026")

    def test_date_and_time_keep_the_stored_wall_clock_time(self):
        # 11:23 in the stored +01:00 wall clock stays 11:23: no conversion to another time zone.
        self.assertEqual(f.date_time("2026-12-10T11:23:00+01:00"), "10 Dec 2026, 11:23")
        self.assertEqual(f.date_time("2026-11-05T08:00:00+01:00"), "5 Nov 2026, 08:00")
        self.assertEqual(f.date_time(datetime(2026, 12, 10, 11, 23)), "10 Dec 2026, 11:23")

    def test_date_time_of_a_plain_date_has_no_time(self):
        self.assertEqual(f.date_time("2026-12-10"), "10 Dec 2026")

    def test_long_date(self):
        self.assertEqual(f.date_long("2026-12-10"), "Thursday, 10 December 2026")
        self.assertEqual(f.date_long("2026-11-05"), "Thursday, 5 November 2026")

    def test_missing_dates(self):
        for helper in (f.date_short, f.date_time, f.date_long):
            with self.subTest(helper=helper.__name__):
                self.assertEqual(helper(None), MISSING)
                self.assertEqual(helper(""), MISSING)

    def test_text_that_is_not_a_date_is_shown_as_it_is(self):
        self.assertEqual(f.date_short("not a date"), "not a date")

    def test_iso_dates_inside_generated_text_are_shortened(self):
        self.assertEqual(f.dates_in_text("Calls from the daily brief of 2026-11-05."),
                         "Calls from the daily brief of 5 Nov 2026.")
        self.assertEqual(f.dates_in_text("Snapshot 2026-11-05; calls from 2026-10-01."),
                         "Snapshot 5 Nov 2026; calls from 1 Oct 2026.")
        self.assertEqual(f.dates_in_text("No date here"), "No date here")
        self.assertEqual(f.dates_in_text(None), MISSING)


class GermanFormatTests(unittest.TestCase):
    """The German report language (issue #148): German separators and month and weekday names; English is unchanged."""

    def setUp(self):
        i18n.set_lang("de")
        self.addCleanup(i18n.set_lang, "en")

    def test_numbers_and_money_use_a_German_decimal_comma_and_thousands_dot(self):
        self.assertEqual(f.number(1234.5), "1.234,50")
        self.assertEqual(f.number(999.999), "1.000,00")
        self.assertEqual(f.money(1234.5), "1.234,50 EUR")
        self.assertEqual(f.money(0), "0,00 EUR")

    def test_percent_has_a_comma_and_a_plain_space_before_the_percent_sign(self):
        self.assertEqual(f.pct(35.9), "35,9 %")
        self.assertEqual(f.signed_pct(1.2), "+1,2 %")
        self.assertEqual(f.signed_pct(-0.3), "\u2212" + "0,3 %")  # the true minus sign stays

    def test_dates_are_day_month_year_with_German_month_and_weekday_names(self):
        self.assertEqual(f.date_short("2026-12-10"), "10.12.2026")
        self.assertEqual(f.date_short(date(2026, 5, 29)), "29.05.2026")
        self.assertEqual(f.date_time("2026-12-10T11:23:00+01:00"), "10.12.2026, 11:23")
        self.assertEqual(f.date_long("2026-12-10"), "Donnerstag, 10. Dezember 2026")

    def test_the_same_helpers_in_English_keep_their_formats(self):
        i18n.set_lang("en")
        self.assertEqual(f.money(1234.5), "1,234.50 EUR")
        self.assertEqual(f.date_short("2026-12-10"), "10 Dec 2026")
        self.assertEqual(f.date_time("2026-12-10T11:23:00+01:00"), "10 Dec 2026, 11:23")


class LabelHelperTests(unittest.TestCase):
    def test_snake_case_becomes_a_plain_label(self):
        self.assertEqual(f.label("high_risk"), "High risk")
        self.assertEqual(f.label("stock"), "Stock")
        self.assertEqual(f.label("unclassified"), "Unclassified")

    def test_only_the_first_letter_is_capitalised(self):
        self.assertEqual(f.label("confirmed"), "Confirmed")
        self.assertEqual(f.label("EUR"), "EUR")

    def test_missing_label(self):
        self.assertEqual(f.label(None), MISSING)

    def test_signal_words(self):
        self.assertEqual(f.signal(1), "Positive")
        self.assertEqual(f.signal(-1), "Negative")
        self.assertEqual(f.signal(0), "Neutral")
        self.assertEqual(f.signal(None), MISSING)

    def test_plain_text_and_zero(self):
        self.assertEqual(f.plain("K"), "K")
        self.assertEqual(f.plain(0), "0")  # zero is a value, not missing
        self.assertEqual(f.plain(""), MISSING)
        self.assertEqual(f.plain(None), MISSING)


class FilterRegistrationTests(unittest.TestCase):
    def test_every_format_is_a_template_filter(self):
        for name in ("number", "money", "money_rounded", "pct", "signed_pct", "date_short", "date_time",
                     "date_long", "dates_in_text", "label", "signal", "plain"):
            with self.subTest(name=name):
                self.assertIs(pages.templates.env.filters[name], f.FILTERS[name])


class PercentCssTests(unittest.TestCase):
    def test_numeric_cells_are_right_aligned_with_tabular_figures(self):
        css = (pages.STATIC_DIR / "app.css").read_text(encoding="utf-8")
        body = rules_for(css, "td.num")
        self.assertIn("text-align: right", body)
        self.assertIn("font-variant-numeric: tabular-nums", body)
        self.assertIn("text-align: right", rules_for(css, "th.num"))


# ---------------------------------------------------------------- page text and cells
class _Page(HTMLParser):
    """The visible text of a page, and each table cell as [classes, text]. Scripts and styles are skipped."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.text = []
        self.cells = []
        self._skip = 0
        self._cell = None

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self._skip += 1
        elif tag in ("td", "th"):
            self._cell = [(dict(attrs).get("class") or "").split(), ""]
            self.cells.append(self._cell)

    def handle_endtag(self, tag):
        if tag in ("script", "style") and self._skip:
            self._skip -= 1
        elif tag in ("td", "th"):
            self._cell = None

    def handle_data(self, data):
        if self._skip:
            return
        self.text.append(data)
        if self._cell is not None:
            self._cell[1] += data


def read_page(html: str) -> _Page:
    page = _Page()
    page.feed(html)
    return page


class PageFormatTests(ApiTestCase):
    def setUp(self):
        super().setUp()
        seed_all(self.root)
        self.login()

    def get_text(self, path: str) -> str:
        r = self.client.get(path)
        self.assertEqual(r.status_code, 200, path)
        return "".join(read_page(r.text).text)

    def cell(self, page_path: str, text: str) -> list[str]:
        page = read_page(self.client.get(page_path).text)
        found = [c for c in page.cells if c[1] == text]
        self.assertTrue(found, f"no cell {text!r} on {page_path}")
        return found[0][0]

    def test_no_page_shows_a_raw_iso_date_in_its_text(self):
        for name, path in SIGNED_IN_PAGES:
            with self.subTest(page=name):
                text = self.get_text(path)
                self.assertIsNone(ISO_DATE.search(text), f"{name} shows {ISO_DATE.search(text)}")

    def test_the_daily_brief_heading_and_stored_time(self):
        text = self.get_text(f"/daily/{ws.DAILY_DATE}")
        self.assertIn("Thursday, 5 November 2026", text)
        self.assertIn("created 5 Nov 2026, 08:00", text)

    def test_overview_shows_the_latest_run_time_and_a_rounded_figure(self):
        text = self.get_text("/")
        self.assertIn("Updated 5 Nov 2026, 08:00", text)
        self.assertIn("1,150 EUR", text)  # the figure strip is rounded

    def test_issue_and_archive_dates_are_written_out(self):
        text = self.get_text(f"/issues/{ws.ISSUE_KEY}")
        self.assertIn("Issue 2026-22 (29 May 2026)", text)
        self.assertIn("Analysis run 30 May 2026", text)
        self.assertIn("Daily brief 5 Nov 2026", self.get_text("/archive"))

    def test_positions_money_and_percent_cells_are_right_aligned(self):
        self.assertIn("num", self.cell("/positions", "500.00 EUR"))
        self.assertIn("num", self.cell("/positions", "150.00 EUR"))
        self.assertIn("num", self.cell("/positions", "100.00 EUR"))
        self.assertIn("num", self.cell("/positions", "0.0" + THIN + "%"))

    def test_gains_and_losses_keep_colour_and_sign(self):
        gain = self.cell("/positions", "+12.5" + THIN + "%")
        self.assertEqual(gain, ["num", "c-pnl", "up"])
        loss = self.cell("/positions", MINUS + "1.0" + THIN + "%")
        self.assertEqual(loss, ["num", "c-pnl", "down"])
        self.assertEqual(self.cell("/positions", "0.0" + THIN + "%")[0], "num")
        self.assertNotIn("up", self.cell("/positions", "0.0" + THIN + "%"))
        self.assertNotIn("down", self.cell("/positions", "0.0" + THIN + "%"))

    def test_positions_use_plain_labels_not_codes(self):
        text = self.get_text("/positions")
        self.assertIn("High risk", text)
        self.assertNotIn("high_risk", text)
        self.assertIn("Stock", text)

    def test_missing_targets_show_the_muted_dash(self):
        html = self.client.get("/positions").text
        self.assertIn(MISSING, html)

    def test_what_if_change_is_signed_points(self):
        text = self.get_text(WHATIF_PATH)
        self.assertRegex(text, r"\+\d+\.\d pts")  # a weight difference is percentage points, signed

    def test_numeric_cells_on_the_stock_page(self):
        path = f"/stocks/{STOCK_ISIN}"
        text = self.get_text(path)
        self.assertIn("Recommendation date", text)
        self.assertIn("20 Nov 2026", text)
        self.assertIn("Price in issue 29 May 2026", text)
        self.assertEqual(self.cell(path, "40.50"), ["num"])

    def test_security_history_dates_and_confidence_cells(self):
        path = f"/securities/{STOCK_ISIN}"
        text = self.get_text(path)
        self.assertIn("5 Nov 2026", text)
        self.assertEqual(self.cell(path, "70"), ["num"])

    def test_the_json_api_still_returns_iso_dates(self):
        r = self.client.get(f"/api/daily/{ws.DAILY_DATE}")
        self.assertEqual(r.status_code, 200)
        body = r.json()
        self.assertEqual(body["run_date"], ws.DAILY_DATE)
        self.assertEqual(body["created_at"], "2026-11-05T08:00:00+01:00")


if __name__ == "__main__":
    unittest.main()


class EnumWordsPageTests(ApiTestCase):
    """Codes such as risk_off or adds_nuance show as words on the pages, never raw (#74 review)."""
    AI_KEY = "DE0000000001"

    def setUp(self):
        super().setUp()
        seed_all(self.root)
        self.login()
        daily = {
            "headline": "Testlauf Tagesbericht", "summary": "Synthetische Zusammenfassung.",
            "market_view": {"stance": "risk_off", "confidence": 50, "reasoning": "Testwerte."},
            "risks": ["Testrisiko"], "questions_for_user": ["Testfrage?"],
            "position_calls": [{"key": self.AI_KEY, "name": "Beispiel AG", "action": "SELL",
                                "confidence": 70, "rationale": "Testbegründung", "rule_action": "SELL",
                                "rule_agreement": "adds_nuance", "override_reason": ""}],
        }
        store = Store(self.root / "data" / "agent.db")
        store.save_analysis(ws.DAILY_DATE, "daily", SimpleNamespace(model="test-model", data=daily, usage={}),
                            "2026-11-05T08:00:00+01:00")
        store.close()

    def get_text(self, path: str) -> str:
        r = self.client.get(path)
        self.assertEqual(r.status_code, 200, path)
        return "".join(read_page(r.text).text)

    def assert_words_only(self, text: str, word: str, raw: str):
        self.assertIn(word, text)
        self.assertNotIn(raw, text)

    def test_overview_shows_the_market_stance_as_words(self):
        self.assert_words_only(self.get_text("/"), "Risk off", "risk_off")

    def test_daily_page_shows_the_market_stance_as_words(self):
        self.assert_words_only(self.get_text(f"/daily/{ws.DAILY_DATE}"), "Risk off", "risk_off")

    def test_security_page_shows_the_rule_agreement_as_words(self):
        self.assert_words_only(self.get_text(f"/securities/{self.AI_KEY}"), "Adds nuance", "adds_nuance")
