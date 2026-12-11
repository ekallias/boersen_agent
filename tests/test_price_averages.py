"""The 10-week and 39-week averages on the price charts (issue #67): the SVG cards, the weekly report's cards,
and the stored series as the API returns it. Generated data only."""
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
