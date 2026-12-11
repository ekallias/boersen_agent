"""The 10-week and 39-week averages on the price charts (issue #67): the SVG cards, the weekly report's cards,
and the stored series as the API returns it. Generated data only."""
import hashlib
import re
import unittest

from boersen_agent import i18n, pricechart, weekly
from tests import web_support as ws
from tests.test_web_charts import ChartTestCase, brief_action

AMBER, TEAL = pricechart.AMBER, pricechart.TEAL
N = 30
CLOSES = [10.0 + 0.1 * i for i in range(N)]
STOPS = [9.0] * N
AVERAGES = {"ma10": [None] * 9 + [10.0 + 0.1 * i for i in range(9, N)],
            "ma39": [None] * 10 + [10.5] * (N - 10)}


def polylines(svg: str, colour: str) -> int:
    return len(re.findall(r'<polyline[^>]*stroke="%s"' % re.escape(colour), svg))


class WindowAverageTests(unittest.TestCase):
    def test_averages_cover_the_window_and_start_with_gaps(self):
        closes = [float(i) for i in range(1, 13)]  # 1..12
        avg = pricechart.window_averages(closes, 5)  # the last 5 points: 8..12
        self.assertEqual(avg["ma10"], [None, None, 5.5, 6.5, 7.5])
        self.assertEqual(avg["ma39"], [None] * 5)  # less than 39 weeks of history: gaps, never 0


class PriceSvgAverageTests(unittest.TestCase):
    def test_weekly_card_width_draws_both_averages_with_a_legend(self):
        svg = pricechart.price_svg(CLOSES, STOPS, w=330, h=120, averages=AVERAGES)
        self.assertEqual(polylines(svg, AMBER), 1)
        self.assertEqual(polylines(svg, TEAL), 1)
        self.assertIn("10 W avg", svg)
        self.assertIn("39 W avg", svg)

    def test_a_null_point_is_a_gap_not_zero(self):
        ma10 = list(AVERAGES["ma10"])
        ma10[15] = None
        svg = pricechart.price_svg(CLOSES, STOPS, w=330, h=120, averages={"ma10": ma10, "ma39": AVERAGES["ma39"]})
        self.assertEqual(polylines(svg, AMBER), 2)  # the line breaks at the gap, it does not drop to zero

    def test_the_brief_line_width_draws_no_averages(self):
        svg = pricechart.price_svg(CLOSES, STOPS, w=230, h=54, averages=AVERAGES)
        self.assertEqual(polylines(svg, AMBER), 0)
        self.assertEqual(polylines(svg, TEAL), 0)
        self.assertNotIn("W avg", svg)

    def test_a_card_without_averages_has_no_legend(self):
        svg = pricechart.price_svg(CLOSES, STOPS, w=330, h=120)
        self.assertEqual(polylines(svg, AMBER), 0)
        self.assertNotIn("W avg", svg)

    def test_an_average_with_no_value_yet_has_no_line_and_no_legend_entry(self):
        empty = {"ma10": AVERAGES["ma10"], "ma39": [None] * N}  # less than 39 weeks of history
        svg = pricechart.price_svg(CLOSES, STOPS, w=330, h=120, averages=empty)
        self.assertEqual(polylines(svg, TEAL), 0)
        self.assertNotIn("39 W avg", svg)
        self.assertIn("10 W avg", svg)

    def test_an_average_that_does_not_match_the_closes_is_left_out_alone(self):
        short = {"ma10": AVERAGES["ma10"][:-1], "ma39": AVERAGES["ma39"]}
        svg = pricechart.price_svg(CLOSES, STOPS, w=330, h=120, averages=short)
        self.assertEqual(polylines(svg, AMBER), 0)
        self.assertEqual(polylines(svg, TEAL), 1)
        self.assertNotIn("10 W avg", svg)  # no legend entry for a line that is not drawn
        self.assertIn("39 W avg", svg)


class WeeklyPriceCardTests(unittest.TestCase):
    def series(self, averages):
        return [{"name": "Beispiel AG", "action": "SELL", "closes": CLOSES, "stops": STOPS, "today": 12.0,
                 "dates": None, "caption": "", "averages": averages}]

    def test_small_price_cards_show_both_averages(self):
        html = weekly._price_cards(self.series(AVERAGES))
        self.assertEqual(polylines(html, AMBER), 1)
        self.assertEqual(polylines(html, TEAL), 1)
        self.assertIn("10 W avg", html)

    def test_small_price_cards_without_averages_are_as_before(self):
        html = weekly._price_cards(self.series(None))
        self.assertEqual(polylines(html, AMBER), 0)
        self.assertIn("<svg", html)

    def test_the_section_note_names_the_averages_only_when_cards_show_them(self):
        with_avg = weekly._price_section_note(self.series(AVERAGES))
        without = weekly._price_section_note(self.series(None))
        self.assertIn("Amber line: 10-week average", with_avg)
        self.assertNotIn("Amber line", without)
        self.assertIn("dashed line is the rolling 9-month stop", without)

    def test_the_section_note_is_translated_to_german(self):
        english = "Amber line: 10-week average. Teal line: 39-week average."
        self.addCleanup(i18n.set_lang, "en")
        self.assertEqual(i18n._(english), english)
        i18n.set_lang("de")
        self.assertEqual(i18n._(english), "Bernsteinfarben: 10-Wochen-Durchschnitt. Petrol: 39-Wochen-Durchschnitt.")


AMBER_ONLY = "Amber line: 10-week average."
TEAL_ONLY = "Teal line: 39-week average."
BOTH = "Amber line: 10-week average. Teal line: 39-week average."


def weekly_card(n: int, name: str = "Beispiel AG", averages=None) -> dict:
    """A stock of n weekly closes with the averages the report stores for it (window = its history)."""
    closes = [10.0 + 0.1 * i for i in range(n)]
    return {"name": name, "action": "SELL", "closes": closes, "stops": [9.0] * n, "today": 12.0,
            "dates": None, "caption": "", "averages": averages if averages is not None else pricechart.window_averages(closes, n)}


def note_lines(note: str) -> set[str]:
    """The averages the section note names (#105)."""
    return {line for line, text in (("ma10", "Amber line"), ("ma39", "Teal line")) if text in note}


class SectionNoteNamesDrawnLinesTests(unittest.TestCase):
    def test_five_weeks_of_history_names_no_line_and_draws_none(self):
        series = [weekly_card(5)]
        note = weekly._price_section_note(series)
        self.assertNotIn("Amber line", note)
        self.assertNotIn("Teal line", note)
        self.assertEqual(polylines(weekly._price_cards(series), AMBER), 0)
        self.assertEqual(polylines(weekly._price_cards(series), TEAL), 0)

    def test_twenty_weeks_names_only_the_amber_line(self):
        series = [weekly_card(20)]
        note = weekly._price_section_note(series)
        self.assertIn(AMBER_ONLY, note)
        self.assertNotIn("Teal line", note)
        self.assertNotIn(BOTH, note)
        html = weekly._price_cards(series)
        self.assertEqual(polylines(html, AMBER), 1)
        self.assertEqual(polylines(html, TEAL), 0)

    def test_forty_five_weeks_names_both_lines_as_before(self):
        note = weekly._price_section_note([weekly_card(45)])
        self.assertIn(BOTH, note)
        html = weekly._price_cards([weekly_card(45)])
        self.assertEqual(polylines(html, AMBER), 1)
        self.assertEqual(polylines(html, TEAL), 1)

    def test_a_line_is_named_if_any_card_of_the_section_draws_it(self):
        series = [weekly_card(5, "Kurz AG"), weekly_card(45, "Lang AG")]
        self.assertIn(BOTH, weekly._price_section_note(series))
        series = [weekly_card(5, "Kurz AG"), weekly_card(20, "Mittel AG")]
        self.assertIn(AMBER_ONLY, weekly._price_section_note(series))
        self.assertNotIn("Teal line", weekly._price_section_note(series))

    def test_a_list_of_the_wrong_length_is_not_named(self):
        closes_len = 45
        averages = pricechart.window_averages([10.0 + 0.1 * i for i in range(closes_len)], closes_len)
        averages["ma10"] = averages["ma10"][:-1]  # one point short: price_svg draws no amber line
        series = [weekly_card(closes_len, averages=averages)]
        note = weekly._price_section_note(series)
        self.assertNotIn("Amber line", note)
        self.assertIn(TEAL_ONLY, note)
        html = weekly._price_cards(series)
        self.assertEqual(polylines(html, AMBER), 0)
        self.assertEqual(polylines(html, TEAL), 1)

    def test_a_card_with_fewer_than_two_closes_draws_no_line_and_names_none(self):
        series = [weekly_card(1)]
        self.assertNotIn("Amber line", weekly._price_section_note(series))
        self.assertNotIn("Teal line", weekly._price_section_note(series))

    def test_each_new_sentence_is_translated_to_german(self):
        self.addCleanup(i18n.set_lang, "en")
        i18n.set_lang("de")
        self.assertEqual(i18n._(AMBER_ONLY), "Bernsteinfarben: 10-Wochen-Durchschnitt.")
        self.assertEqual(i18n._(TEAL_ONLY), "Petrol: 39-Wochen-Durchschnitt.")
        note = weekly._price_section_note([weekly_card(20)])
        self.assertIn("Bernsteinfarben: 10-Wochen-Durchschnitt.", note)
        note = weekly._price_section_note([weekly_card(45, averages={
            "ma10": [None] * 45, "ma39": weekly_card(45)["averages"]["ma39"]})])
        self.assertIn("Petrol: 39-Wochen-Durchschnitt.", note)

    def test_the_named_lines_match_the_lines_in_the_cards(self):
        cases = [[5], [20], [45], [5, 20], [5, 45], [20, 45], [5, 20, 45], [1, 5]]
        for lengths in cases:
            with self.subTest(lengths=lengths):
                series = [weekly_card(n, f"Aktie {i}") for i, n in enumerate(lengths)]
                note = weekly._price_section_note(series)
                html = weekly._price_cards(series)
                self.assertEqual(("ma10" in note_lines(note)), polylines(html, AMBER) > 0)
                self.assertEqual(("ma39" in note_lines(note)), polylines(html, TEAL) > 0)

    def test_the_drawn_rule_is_the_same_for_the_note_and_the_chart(self):
        closes = [10.0 + 0.1 * i for i in range(20)]
        averages = pricechart.window_averages(closes, 20)
        self.assertEqual(pricechart.drawn_average_keys(closes, averages, 330), {"ma10"})
        self.assertEqual(pricechart.drawn_average_keys(closes, averages, 299), set())  # narrower than 300 px
        self.assertEqual(pricechart.drawn_average_keys(closes[:1], averages, 330), set())

    def test_price_svg_output_is_unchanged_for_the_test_inputs(self):
        # SHA-256 of price_svg as it was before #105, for the inputs at the top of this file.
        cases = {
            "both": ("995b345d790f57bbe4093f7c4846c525e5ec99964342b108e824457ec38c4cc3", AVERAGES, 330),
            "ma10only": ("43effbb5af20ff602c7070556dc69b1c7b255ff991c6743e438a0d446433c8bf",
                         {"ma10": AVERAGES["ma10"], "ma39": [None] * N}, 330),
            "none": ("82181711659e1658b0a253fbd62d818fb765888980f57019ba87233c838cf225", None, 330),
            "brief": ("1763483a97cf934d094d5ade2e59b7a4f1aee0f820c8cf069dfbe1d26be94ceb", AVERAGES, 230),
        }
        for name, (digest, averages, width) in cases.items():
            with self.subTest(case=name):
                svg = pricechart.price_svg(CLOSES, STOPS, w=width, h=120, averages=averages)
                self.assertEqual(hashlib.sha256(svg.encode()).hexdigest(), digest)


class AverageSeriesApiTests(ChartTestCase):
    def store_daily(self, averages):
        from boersen_agent.store import Store
        store = Store(self.root / "data" / "agent.db")
        store.save_chart_inputs(ws.DAILY_DATE, "daily", [brief_action(["2026-11-01", "2026-11-02", "2026-11-03"],
                                                                      averages)])
        store.close()

    def daily_series(self):
        body = self.client.get(f"/api/daily/{ws.DAILY_DATE}").json()
        return next(c for c in body["calls"] if c["key"] == "DE0000000001")["series"]

    def test_stored_averages_are_returned_unchanged(self):
        stored = {"ma10": [None, 10.2, 10.4], "ma39": [10.1, 10.2, 10.3]}
        self.store_daily(stored)
        series = self.daily_series()
        self.assertEqual(series["averages"], stored)
        self.assertEqual(set(series), {"dates", "closes", "stops", "today", "averages"})

    def test_a_run_without_averages_returns_null(self):
        self.store_daily(None)
        self.assertIsNone(self.daily_series()["averages"])

    def test_averages_of_the_wrong_length_return_null(self):
        self.store_daily({"ma10": [None, 10.2], "ma39": [10.1, 10.2, 10.3]})
        self.assertIsNone(self.daily_series()["averages"])


if __name__ == "__main__":
    unittest.main()
