"""The overview page and its API fields (#75). Generated data only: every name, price and total here is made up.

The helpers in tests/overview_support.py write a daily run, snapshots and regime rows the way a real run stores
them, so the fields are checked against the stored shape and not against hand-made JSON."""
import re
import unittest
from datetime import date
from unittest import mock

from fastapi.testclient import TestClient

from boersen_agent import i18n, marketdata
from boersen_agent.web import formats as f
from boersen_agent.web import pages
from tests import changes_support as cs
from tests import overview_support
from tests import web_support as ws
from tests.overview_support import (CALLS, DAY1, DAY2, DAY3, live, regime_row)

class OverviewDataCase(unittest.TestCase):
    """A throwaway folder with no runs. Helpers write what a run stores; the client is made after the writes."""

    def setUp(self):
        i18n.set_lang("en")
        self.addCleanup(i18n.set_lang, "en")
        self.root = ws.make_root()
        self.addCleanup(ws.cleanup, self.root)
        # No network in Overview tests (#193 review). The market strip gets generated closes, and any HTTP call
        # through marketdata or urllib fails the test instead of reaching a real provider.
        self.http_calls: list = []
        self.strip_symbols: list[str] = []

        def refuse(*args, **kwargs):
            self.http_calls.append((args, kwargs))
            raise AssertionError("an overview test must not call the network")

        def generated_closes(cfg):
            def fetch(symbol: str):
                self.strip_symbols.append(symbol)
                return [("2026-11-09", 100.0), ("2026-11-10", 101.0)]
            return fetch

        for target, fake in (("boersen_agent.marketdata.http_get", refuse), ("urllib.request.urlopen", refuse),
                             ("boersen_agent.web.market_strip.provider_closes", generated_closes)):
            patcher = mock.patch(target, fake)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.addCleanup(self.assertEqual, self.http_calls, [])

    def save_snapshots(self, rows):
        overview_support.save_snapshots(self.root, rows)

    def save_daily(self, calls, regime=None, questions=(), run_date=ws.DAILY_DATE):
        overview_support.save_daily(self.root, calls, regime, questions, run_date)

    def api(self, path="/api/overview"):
        app = ws.make_app(self.root)
        client = TestClient(app)
        self.assertEqual(client.post("/api/login", json={"password": ws.PASSWORD}).status_code, 200)
        return client.get(path).json()


class OverviewSnapshotFieldTests(OverviewDataCase):
    def test_change_is_the_value_move_since_the_previous_snapshot(self):
        self.save_snapshots([(DAY1, 1000.0, False), (DAY2, 1150.0, False)])
        body = self.api()
        self.assertEqual(body["total_eur"], 1150.0)
        self.assertEqual(body["previous_total"], {"date": DAY1, "total_eur": 1000.0})
        self.assertEqual(body["change"], {"since": DAY1, "amount_eur": 150.0, "pct": 15.0})
        self.assertFalse(body["incomplete"])

    def test_one_snapshot_has_no_change(self):
        self.save_snapshots([(DAY1, 1000.0, False)])
        body = self.api()
        self.assertEqual(body["total_eur"], 1000.0)
        self.assertIsNone(body["previous_total"])
        self.assertIsNone(body["change"])
        self.assertIsNone(body["value_history_summary"]["change"])

    def test_latest_snapshot_with_an_unpriced_holding_is_incomplete(self):
        self.save_snapshots([(DAY1, 1000.0, False), (DAY2, 1150.0, True)])
        body = self.api()
        self.assertIsNone(body["total_eur"])
        self.assertTrue(body["incomplete"])
        self.assertIsNone(body["change"])  # no change figure for an incomplete latest total
        self.assertEqual(body["previous_total"], {"date": DAY1, "total_eur": 1000.0})

    def test_missing_previous_total_hides_the_change_but_keeps_the_latest(self):
        self.save_snapshots([(DAY1, 1000.0, True), (DAY2, 1150.0, False)])
        body = self.api()
        self.assertEqual(body["total_eur"], 1150.0)
        self.assertFalse(body["incomplete"])
        self.assertIsNone(body["previous_total"]["total_eur"])
        self.assertIsNone(body["change"])

    def test_history_summary_gives_low_point_and_change_over_known_values(self):
        self.save_snapshots([(DAY1, 900.0, False), (DAY2, 1200.0, False), (DAY3, 1100.0, True)])
        summary = self.api()["value_history_summary"]
        self.assertEqual((summary["first_date"], summary["last_date"], summary["known"]), (DAY1, DAY3, 2))
        self.assertEqual(summary["low"], {"date": DAY1, "total_eur": 900.0})
        self.assertEqual(summary["change"], {"from": DAY1, "to": DAY2, "amount_eur": 300.0,
                                             "pct": 33.33})

    def test_no_runs_gives_empty_fields(self):
        body = self.api()
        self.assertFalse(body["incomplete"])
        self.assertIsNone(body["change"])
        self.assertIsNone(body["value_history_summary"])
        self.assertEqual(body["needs_action"], {"count": 0, "by_action": {"SELL": 0, "REDUCE": 0, "REVIEW": 0,
                                                                          "BUY": 0}})
        self.assertEqual(body["regime_summary"], {"positive": 0, "total": 0, "differing": 0})


class OverviewRunFieldTests(OverviewDataCase):
    def test_needs_action_counts_each_call_and_leaves_out_holds(self):
        self.save_daily([("A", "Alpha", "SELL", 70, None), ("B", "Beta", "REVIEW", 55, None),
                         ("C", "Gamma", "REVIEW", 60, None), ("D", "Delta", "BUY", 65, None),
                         ("E", "Epsilon", "HOLD", 50, None)])
        body = self.api()
        self.assertEqual(body["needs_action"], {"count": 4, "by_action": {"SELL": 1, "REDUCE": 0, "REVIEW": 2,
                                                                          "BUY": 1}})
        self.assertEqual(len(body["attention"]), 4)

    def test_attention_rows_carry_the_live_price_stop_and_distance(self):
        self.save_daily([("A", "Alpha", "SELL", 70, live(10.5, 9.0, 3.0)),
                         ("B", "Beta", "REVIEW", 55, live(20.0, 18.0, 7.5)),
                         ("C", "Gamma", "BUY", 60, live(30.0, 25.0, 12.0)),
                         ("D", "Delta", "REDUCE", 50, live(None, None, None)),
                         ("E", "Epsilon", "SELL", 40, None)])
        rows = {r["key"]: r for r in self.api()["attention"]}
        self.assertEqual((rows["A"]["price"], rows["A"]["stop"], rows["A"]["dist_to_stop_pct"]), (10.5, 9.0, 3.0))
        self.assertEqual(rows["B"]["dist_to_stop_pct"], 7.5)
        self.assertEqual(rows["C"]["dist_to_stop_pct"], 12.0)
        self.assertEqual((rows["D"]["price"], rows["D"]["stop"], rows["D"]["dist_to_stop_pct"]), (None, None, None))
        self.assertEqual((rows["E"]["price"], rows["E"]["stop"], rows["E"]["dist_to_stop_pct"]), (None, None, None))

    def test_regime_summary_counts_positive_and_differing_rows(self):
        self.save_daily([("A", "Alpha", "HOLD", 50, None)],
                        regime=[regime_row("r1", 1), regime_row("r2", -1, newsletter=1, diverges=True),
                                regime_row("r3", 0), regime_row("r4", 1)])
        body = self.api()
        self.assertEqual(body["regime_summary"], {"positive": 2, "total": 4, "differing": 1})
        self.assertEqual(len(body["regime"]), 4)

    def test_questions_are_listed_from_the_latest_run(self):
        self.save_daily([("A", "Alpha", "HOLD", 50, None)], questions=["Testfrage eins?"])
        self.assertEqual(self.api()["questions_for_user"], ["Testfrage eins?"])

    def test_existing_keys_keep_their_values(self):
        self.save_snapshots([(DAY1, 1000.0, False)])
        self.save_daily([("A", "Alpha", "SELL", 70, live(10.5, 9.0, 3.0))])
        body = self.api()
        self.assertEqual(body["daily"]["run_date"], ws.DAILY_DATE)
        self.assertEqual(body["attention"][0]["action"], "SELL")
        self.assertEqual(body["attention"][0]["confidence"], 70)
        self.assertEqual(body["attention"][0]["source"], "ai")
        self.assertEqual(body["total_eur"], 1000.0)
        self.assertEqual(body["value_history"], [{"date": DAY1, "total_eur": 1000.0}])


if __name__ == "__main__":
    unittest.main()


THIN = " "


def row_of(html: str, name: str) -> str:
    """The HTML of one attention row (its <li>) by security name."""
    return next(part for part in html.split("<li>") if f">{name}</a>" in part)


class OverviewPageTests(OverviewDataCase):
    """The rendered overview: order of the sections, figures, attention rows, history chart, regime list."""

    def page(self):
        app = ws.make_app(self.root)
        client = TestClient(app)
        client.post("/api/login", json={"password": ws.PASSWORD})
        r = client.get("/")
        self.assertEqual(r.status_code, 200)
        return r.text

    def seed_full(self, questions=("Testfrage eins?",)):
        self.save_snapshots([(DAY1, 1000.0, False), (DAY2, 1150.0, False), (DAY3, 1150.0, False)])
        self.save_daily(CALLS, questions=questions, regime=[
            regime_row("r1", 1, newsletter=1), regime_row("r2", -1, newsletter=1, diverges=True),
            regime_row("r3", 0), regime_row("r4", 1)])

    def test_sections_come_in_the_agreed_order(self):
        self.seed_full()
        html = self.page()
        order = [html.index(s) for s in ("Updated 5 Nov 2026, 08:00", "Portfolio value", "Needs action",
                                         "Questions for you", "<h2>Needs attention</h2>", "<h2>Daily brief</h2>",
                                         "<h2>Value history</h2>", "<h2>Market regime</h2>")]
        self.assertEqual(order, sorted(order))

    def test_head_gives_the_long_run_date_and_the_update_time(self):
        self.seed_full()
        html = self.page()
        self.assertIn("Thursday, 5 November 2026", html)  # the latest daily run, long form
        self.assertIn("Updated 5 Nov 2026, 08:00", html)


    def test_attention_is_sorted_by_action_then_confidence(self):
        self.seed_full()
        html = self.page()
        names = [name for name in ("Alpha", "Delta", "Epsilon", "Gamma", "Beta")]
        positions = [html.index(f">{n}</a>") for n in names]
        self.assertEqual(positions, sorted(positions))

    def test_each_attention_row_is_one_link_to_its_security(self):
        self.seed_full()
        html = self.page()
        self.assertEqual(html.count('class="attn-link" href="/securities/'), len(CALLS))
        self.assertIn('href="/securities/A"', row_of(html, "Alpha"))

    def test_row_shows_price_and_stop_or_no_live_price(self):
        self.seed_full()
        html = self.page()
        self.assertIn("Price 10.50 · Stop 9.00", row_of(html, "Alpha"))
        self.assertIn("No live price", row_of(html, "Delta"))
        self.assertIn("No live price", row_of(html, "Epsilon"))

    def test_distance_tones_follow_the_shared_bands(self):
        self.seed_full()
        html = self.page()
        self.assertIn('class="attn-dist stop-near"', row_of(html, "Alpha"))
        self.assertIn("Near · " + f.pct(3.0), row_of(html, "Alpha"))
        self.assertIn('class="attn-dist stop-caution"', row_of(html, "Gamma"))
        self.assertIn("Caution · " + f.pct(7.5), row_of(html, "Gamma"))  # #136: the word beside the figure
        self.assertNotIn("stop-", row_of(html, "Beta"))  # above 10 %: no tone, no word
        self.assertNotIn("Near", row_of(html, "Beta"))
        self.assertNotIn("stop-", row_of(html, "Delta"))  # no distance: muted dash
        self.assertIn('<span class="muted">–</span>', row_of(html, "Delta"))

    def test_each_row_has_a_confidence_number_and_bar(self):
        self.seed_full()
        row = row_of(self.page(), "Alpha")
        self.assertIn('<span class="conf-num">70</span>', row)
        self.assertIn('<progress class="conf-bar" max="100" value="70"', row)

    def test_needs_action_counts_each_call(self):
        self.seed_full()
        self.assertIn("1 sell · 1 reduce · 2 review · 1 buy", self.page())

    def test_questions_block_shows_with_questions_and_is_hidden_without(self):
        self.seed_full()
        html = self.page()
        self.assertIn('<section class="questions"', html)
        self.assertIn("Testfrage eins?", html)
        self.save_daily(CALLS, questions=())
        self.assertNotIn("Questions for you", self.page())

    def test_regime_figure_and_list_say_how_many_are_positive_and_differ(self):
        self.seed_full()
        html = self.page()
        self.assertIn("2 of 4 positive", html)
        self.assertIn("1 differs from the newsletter", html)
        self.assertIn('<span class="sign" aria-hidden="true">+</span>', html)
        self.assertIn('<span class="sign" aria-hidden="true">−</span>', html)
        self.assertIn('<span class="sign" aria-hidden="true">?</span>', html)
        self.assertIn("Negative", html)

    def test_regime_says_none_differ_when_none_do(self):
        self.save_daily(CALLS, regime=[regime_row("r1", 1, newsletter=1)])
        self.assertIn("None differ from the newsletter", self.page())

    def test_nothing_needs_action_when_the_brief_has_no_open_call(self):
        self.save_daily([("A", "Alpha", "HOLD", 50, None)])
        html = self.page()
        self.assertIn("Nothing needs action today", html)
        self.assertNotIn('class="attention"', html)

    def test_no_run_yet_when_there_is_no_run(self):
        html = self.page()
        self.assertIn("No run yet", html)
        self.assertIn("No snapshots yet", html)
        self.assertNotIn("Nothing needs action today", html)

    def test_two_known_values_draw_a_line_with_its_label(self):
        self.seed_full()
        html = self.page()
        self.assertIn('<svg class="history"', html)
        self.assertIn("All stored snapshots, 1 Nov 2026 to 9 Nov 2026.", html)
        self.assertIn("Low point 1,000 EUR on 1 Nov 2026.", html)
        self.assertIn("Show all 3 values", html)

    def test_an_unknown_total_breaks_the_line_and_is_not_zero(self):
        self.save_snapshots([(DAY1, 900.0, False), (DAY2, 1000.0, True), (DAY3, 1100.0, False)])
        html = self.page()
        self.assertEqual(html.count('<path class="line"'), 2)  # two pieces: the gap is not drawn
        self.assertNotIn(">0 EUR<", html)  # a gap, never a zero total
        self.assertIn('<td class="num"><span class="muted">–</span></td>', html)

    def test_the_note_under_the_chart_explains_the_shading_and_the_dashes(self):  # #200
        self.seed_full()
        html = self.page()
        self.assertIn("Shaded: weekends. Dashed: days without a snapshot.", html)
        self.assertLess(html.index("</svg>"), html.index("Shaded: weekends."))
        self.assertLess(html.index("Shaded: weekends."), html.index('<details class="all-values">'))

    def test_the_table_still_lists_every_snapshot_and_the_chart_keeps_its_description(self):  # #200
        self.save_snapshots([(DAY1, 900.0, False), (DAY2, 1000.0, True), (DAY3, 1100.0, False)])
        html = self.page()
        table = html[html.index('<details class="all-values">'):]
        self.assertEqual(table.count("<tr><td>"), 3)
        self.assertIn('<td class="num"><span class="muted">–</span></td>', table)
        self.assertIn('role="img" aria-label="Line chart of the stored portfolio values, 1 Nov 2026 to 9 Nov 2026"', html)

    def test_no_note_without_a_chart(self):  # #200
        self.save_snapshots([(DAY1, 1000.0, False), (DAY2, 1100.0, True)])
        self.assertNotIn("Shaded: weekends.", self.page())

    def test_fewer_than_two_known_values_show_text_and_no_chart(self):
        self.save_snapshots([(DAY1, 1000.0, False), (DAY2, 1100.0, True)])
        html = self.page()
        self.assertNotIn("<svg", html)
        self.assertIn("Fewer than two known values, so there is no chart yet.", html)

    def test_incomplete_latest_total_shows_the_word_and_no_change(self):
        self.save_snapshots([(DAY1, 1000.0, False), (DAY2, 1150.0, True)])
        html = self.page()
        self.assertIn('<div class="value incomplete-value">incomplete</div>', html)
        self.assertNotIn(" since ", html.split('<div class="fig fig-value">')[1].split("</div>\n  </div>")[0])

    def test_a_single_snapshot_has_a_value_and_no_change(self):
        self.save_snapshots([(DAY1, 1000.0, False)])
        html = self.page()
        self.assertIn("1,000 EUR", html)
        self.assertNotIn(" since ", html)

    def test_a_change_line_gives_the_amount_percentage_and_previous_date(self):
        self.save_snapshots([(DAY1, 1000.0, False), (DAY2, 1150.0, False)])
        html = self.page()
        self.assertIn("+150 EUR (+15.0" + THIN + "%) since 1 Nov 2026", html)

    def test_overview_uses_generated_closes_and_refuses_network(self):
        self.seed_full()
        self.page()
        self.assertTrue(self.strip_symbols)
        with self.assertRaises(AssertionError):
            marketdata.YahooProvider().history("^GSPC", date(2026, 1, 1))
        self.assertEqual(len(self.http_calls), 1)
        self.http_calls.clear()


class HistoryChartScaleTests(unittest.TestCase):
    """The value-history chart places points by calendar day (#193). Generated totals and dates only: read straight
    from pages._history_svg, the x positions are the circles' cx values (one per known total)."""

    PLOT_W = pages._CHART_W - pages._CHART_L - pages._CHART_R

    def setUp(self):
        i18n.set_lang("en")
        self.addCleanup(i18n.set_lang, "en")

    def _svg(self, rows):
        return str(pages._history_svg([{"date": d, "total_eur": v} for d, v in rows]))

    def _dots(self, svg):
        return [float(v) for v in re.findall(r'<circle cx="([\d.]+)"', svg)]

    def _expected(self, offsets_days, span_days):
        """x of points that are offsets_days after the first point, on an axis span_days long."""
        return [pages._CHART_L + d * self.PLOT_W / span_days for d in offsets_days]

    def assertXs(self, actual, expected):
        self.assertEqual(len(actual), len(expected), actual)
        for got, want in zip(actual, expected):
            self.assertAlmostEqual(got, want, delta=0.1)

    def test_uneven_gaps_follow_the_calendar_days(self):
        # 1, 2, 6 and 7 January: the steps are 1, 4 and 1 days, so the drawn steps are in the ratio 1 : 4 : 1.
        svg = self._svg([("2026-01-01", 100.0), ("2026-01-02", 101.0), ("2026-01-06", 102.0), ("2026-01-07", 103.0)])
        dots = self._dots(svg)
        self.assertXs(dots, self._expected([0, 1, 5, 6], 6))
        steps = [b - a for a, b in zip(dots, dots[1:])]
        self.assertAlmostEqual(steps[1] / steps[0], 4.0, delta=0.05)
        self.assertAlmostEqual(steps[2] / steps[0], 1.0, delta=0.05)

    def test_a_period_across_a_month_end_and_a_year_end(self):
        svg = self._svg([("2026-12-30", 100.0), ("2026-12-31", 101.0), ("2027-01-02", 102.0)])
        self.assertXs(self._dots(svg), self._expected([0, 1, 3], 3))

    def test_an_unknown_total_at_the_first_date_keeps_the_other_points_by_date(self):
        svg = self._svg([("2026-01-01", None), ("2026-01-02", 100.0), ("2026-01-06", 110.0), ("2026-01-07", 120.0)])
        self.assertXs(self._dots(svg), self._expected([1, 5, 6], 6))  # the axis still starts at 1 January

    def test_an_unknown_total_at_the_last_date_keeps_the_axis_to_that_date(self):
        svg = self._svg([("2026-01-01", 100.0), ("2026-01-02", 101.0), ("2026-01-06", 110.0), ("2026-01-07", None)])
        self.assertXs(self._dots(svg), self._expected([0, 1, 5], 6))  # the axis still ends at 7 January

    def test_an_unknown_total_in_the_middle_breaks_the_line_and_keeps_dates(self):
        svg = self._svg([("2026-01-01", 100.0), ("2026-01-02", None), ("2026-01-06", 110.0), ("2026-01-07", 120.0)])
        self.assertEqual(svg.count('<path class="line"'), 2)
        self.assertXs(self._dots(svg), self._expected([0, 5, 6], 6))

    def test_missing_days_do_not_break_the_line(self):
        # No snapshot on 5 and 6 January (Monday, Tuesday): the two known neighbours are joined by a dashed bridge
        # after one solid piece, placed by their dates (#200).
        svg = self._svg([("2026-01-01", 100.0), ("2026-01-02", 101.0), ("2026-01-07", 103.0)])
        self.assertEqual(svg.count('<path class="line"'), 1)
        self.assertEqual(svg.count('<path class="line bridge"'), 1)
        self.assertXs(self._dots(svg), self._expected([0, 1, 6], 6))

    # --- #200: date axis, shaded weekends, dashed bridge, hover tooltip

    def _labels(self, svg):
        return re.findall(r'<text class="tick" x="([\d.]+)" y="%d" text-anchor="(\w+)">([^<]+)</text>'
                          % (pages._CHART_H - 8), svg)

    def _bands(self, svg):
        return [(float(x), float(w)) for x, w in re.findall(r'<rect class="weekend" x="([\d.]+)" y="\d+" width="([\d.]+)"', svg)]

    def test_eight_day_span_has_five_labels_placed_by_day(self):
        svg = self._svg([("2026-01-01", 100.0), ("2026-01-09", 110.0)])
        labels = self._labels(svg)
        self.assertEqual([t for _, _, t in labels],
                         ["1 Jan 2026", "3 Jan 2026", "5 Jan 2026", "7 Jan 2026", "9 Jan 2026"])
        self.assertXs([float(x) for x, _, _ in labels], self._expected([0, 2, 4, 6, 8], 8))
        self.assertEqual([a for _, a, _ in labels], ["start", "middle", "middle", "middle", "end"])

    def test_two_day_span_has_three_labels_and_the_ends_stay_put(self):
        labels = self._labels(self._svg([("2026-01-01", 100.0), ("2026-01-03", 110.0)]))
        self.assertEqual([t for _, _, t in labels], ["1 Jan 2026", "2 Jan 2026", "3 Jan 2026"])
        self.assertEqual(labels[0][0], str(pages._CHART_L))
        self.assertEqual(labels[-1][0], str(pages._CHART_W - pages._CHART_R))

    def test_labels_follow_the_report_language(self):
        i18n.set_lang("de")
        labels = self._labels(self._svg([("2026-01-01", 100.0), ("2026-01-09", 110.0)]))
        self.assertEqual([t for _, _, t in labels],
                         ["01.01.2026", "03.01.2026", "05.01.2026", "07.01.2026", "09.01.2026"])

    def test_a_week_has_one_weekend_band_from_half_a_day_before_saturday_to_half_a_day_after_sunday(self):
        svg = self._svg([("2026-01-05", 100.0), ("2026-01-12", 110.0)])  # Monday to Monday
        day = self.PLOT_W / 7
        self.assertEqual(len(self._bands(svg)), 1)
        (x, w), = self._bands(svg)
        self.assertAlmostEqual(x, pages._CHART_L + 4.5 * day, delta=0.1)
        self.assertAlmostEqual(w, 2 * day, delta=0.1)
        self.assertIn('aria-hidden="true"', svg)
        self.assertLess(svg.index('class="weekend"'), svg.index('<path class="line'))
        self.assertLess(svg.index('class="weekend"'), svg.index("<circle"))

    def test_no_weekend_day_in_the_range_gives_no_band(self):
        self.assertEqual(self._bands(self._svg([("2026-01-06", 100.0), ("2026-01-09", 110.0)])), [])  # Tue to Fri

    def test_a_range_that_starts_on_a_sunday_is_cut_at_the_plot_edge(self):
        svg = self._svg([("2026-01-04", 100.0), ("2026-01-09", 110.0)])  # Sunday to Friday
        (x, w), = self._bands(svg)
        self.assertEqual(x, pages._CHART_L)
        self.assertAlmostEqual(w, 0.5 * self.PLOT_W / 5, delta=0.1)

    def test_a_range_that_ends_on_a_saturday_is_cut_at_the_right_edge(self):
        (x, w), = self._bands(self._svg([("2026-01-07", 100.0), ("2026-01-10", 110.0)]))
        self.assertAlmostEqual(x + w, pages._CHART_W - pages._CHART_R, delta=0.1)

    def test_no_band_reaches_outside_the_plot(self):
        for rows in ([("2026-01-03", 1.0), ("2026-01-18", 2.0)], [("2026-01-04", 1.0), ("2026-01-25", 2.0)]):
            for x, w in self._bands(self._svg(rows)):
                self.assertGreaterEqual(x, pages._CHART_L)
                self.assertLessEqual(x + w, pages._CHART_W - pages._CHART_R + 0.1)

    def test_an_axis_longer_than_360_days_has_no_band_and_the_same_labels(self):
        svg = self._svg([("2025-01-01", 100.0), ("2026-02-05", 110.0)])
        self.assertEqual(self._bands(svg), [])
        self.assertEqual(len(self._labels(svg)), 5)
        self.assertNotIn("weekend", svg)

    def test_friday_to_monday_is_one_solid_line(self):
        svg = self._svg([("2026-01-02", 100.0), ("2026-01-05", 101.0)])  # no snapshot on Saturday and Sunday
        self.assertEqual(svg.count('<path class="line"'), 1)
        self.assertNotIn("bridge", svg)

    def test_friday_to_tuesday_gives_solid_bridge_solid(self):
        svg = self._svg([("2026-01-01", 100.0), ("2026-01-02", 101.0), ("2026-01-06", 103.0), ("2026-01-07", 104.0)])
        self.assertEqual(svg.count('<path class="line"'), 2)  # Monday 5 January has no snapshot
        bridge = re.findall(r'<path class="line bridge" d="M([\d.]+) ([\d.]+) L([\d.]+) ([\d.]+)"/>', svg)
        self.assertEqual(len(bridge), 1)
        xs = self._dots(svg)
        self.assertAlmostEqual(float(bridge[0][0]), xs[1], delta=0.1)  # from Friday
        self.assertAlmostEqual(float(bridge[0][2]), xs[2], delta=0.1)  # to Tuesday
        self.assertGreater(svg.index('class="line bridge"'), svg.index('<path class="line"'))

    def test_a_missing_weekday_is_bridged_whatever_the_reason(self):
        # Wednesday 7 January missing (a holiday looks the same): bridge between Tuesday and Thursday.
        svg = self._svg([("2026-01-05", 100.0), ("2026-01-06", 101.0), ("2026-01-08", 102.0), ("2026-01-09", 103.0)])
        self.assertEqual(svg.count('<path class="line bridge"'), 1)

    def test_the_bridge_is_dashed_in_the_stylesheet(self):
        css = (pages.STATIC_DIR / "app.css").read_text()
        self.assertRegex(css, r"\.history \.line\.bridge \{[^}]*stroke-dasharray")

    def test_an_unknown_total_is_never_bridged(self):
        # Friday, Monday unknown, Tuesday, Wednesday: two solid pieces, no bridge across the unknown total.
        svg = self._svg([("2026-01-01", 100.0), ("2026-01-02", 101.0), ("2026-01-05", None), ("2026-01-06", 103.0),
                         ("2026-01-07", 104.0)])
        self.assertEqual(svg.count('<path class="line"'), 2)
        self.assertNotIn("bridge", svg)
        self.assertNotIn("M84.0 0", svg)

    def test_a_missing_weekday_next_to_an_unknown_total_gives_no_bridge(self):
        svg = self._svg([("2026-01-05", 100.0), ("2026-01-06", 101.0), ("2026-01-07", None), ("2026-01-09", 103.0),
                         ("2026-01-12", 104.0)])  # Thursday 8 January has no snapshot, but the unknown total breaks it
        self.assertNotIn("bridge", svg)

    def test_every_known_point_has_a_tooltip_and_an_unknown_total_has_none(self):
        svg = self._svg([("2026-11-02", 1000.0), ("2026-11-03", None), ("2026-11-09", 1100.0)])
        self.assertEqual(re.findall(r"<text x=\"[\d.]+\" y=\"[\d.]+\">([^<]+)</text>", svg),
                         ["2 Nov 2026 · 1,000.00 EUR", "9 Nov 2026 · 1,100.00 EUR"])
        self.assertEqual(svg.count('class="pt"'), 2)
        self.assertEqual(svg.count('class="cross"'), 2)

    def test_the_tooltip_is_in_the_report_language(self):
        i18n.set_lang("de")
        svg = self._svg([("2026-11-02", 1000.0), ("2026-11-09", 1100.0)])
        self.assertIn("09.11.2026 · 1.100,00 EUR", svg)

    def test_the_tooltip_stays_inside_the_plot_at_both_edges(self):
        svg = self._svg([("2026-11-02", 1000.0), ("2026-11-05", 1050.0), ("2026-11-09", 1100.0)])
        boxes = [(float(x), float(w)) for x, w in re.findall(r'<g class="tip"><rect x="([\d.]+)" y="[\d.]+" width="([\d.]+)"', svg)]
        self.assertEqual(len(boxes), 3)
        for x, w in boxes:
            self.assertGreaterEqual(x, pages._CHART_L)
            self.assertLessEqual(x + w, pages._CHART_W - pages._CHART_R + 0.1)

    def test_the_hit_strips_do_not_overlap_and_cover_the_plot(self):
        svg = self._svg([("2026-11-02", 1000.0), ("2026-11-03", None), ("2026-11-09", 1100.0), ("2026-11-12", 1.0)])
        strips = [(float(x), float(w)) for x, w in re.findall(r'<rect class="hit" x="([\d.]+)" y="\d+" width="([\d.]+)"', svg)]
        self.assertEqual(len(strips), 3)
        for (x1, w1), (x2, _) in zip(strips, strips[1:]):
            self.assertAlmostEqual(x1 + w1, x2, delta=0.2)
        self.assertEqual(strips[0][0], pages._CHART_L)
        self.assertAlmostEqual(strips[-1][0] + strips[-1][1], pages._CHART_W - pages._CHART_R, delta=0.2)

    def test_the_axis_labels_and_description_are_unchanged(self):
        svg = self._svg([("2026-01-01", 100.0), ("2026-01-02", 101.0), ("2026-01-07", 103.0)])
        self.assertIn('aria-label="Line chart of the stored portfolio values, 1 Jan 2026 to 7 Jan 2026"', svg)
        self.assertIn(f'x="{pages._CHART_L}" y="{pages._CHART_H - 8}" text-anchor="start">1 Jan 2026</text>', svg)
        self.assertIn(f'x="{pages._CHART_W - pages._CHART_R}" y="{pages._CHART_H - 8}" text-anchor="end">'
                      "7 Jan 2026</text>", svg)


class OverviewChangesTests(OverviewDataCase):
    """"Since the last brief" (#204): the payload keys, the block on the page, and no block without a reference run."""

    def page(self):
        client = TestClient(ws.make_app(self.root))
        client.post("/api/login", json={"password": ws.PASSWORD})
        r = client.get("/")
        self.assertEqual(r.status_code, 200)
        return r.text

    def test_the_payload_has_one_item_per_change_in_the_agreed_order(self):  # criteria 1, 2, 3, 4, 5, 6, 8
        cs.seed_changes(self.root)
        body = self.api()
        self.assertEqual(body["changes_since"], cs.DAY1)
        got = [(i["kind"], i["key"]) for i in body["changes"]]
        self.assertEqual(got, [("sell_new", "A"), ("sell_cleared", "B"), ("action", "C"), ("confidence", "D"),
                               ("safety", "r1"), ("value", "C"), ("value", "A"), ("value", "B")])
        sell = body["changes"][0]
        self.assertEqual(sell, {"kind": "sell_new", "key": "A", "name": "Alpha", "from": "HOLD", "to": "SELL"})
        self.assertEqual(body["changes"][4], {"kind": "safety", "key": "r1", "name": "Gesamtsystem", "from": 1,
                                              "to": -1})
        self.assertEqual([i["delta_eur"] for i in body["changes"][5:]], [200.0, 100.0, -100.0])  # a tie in size: by name
        # Epsilon moved 9 points, Neu is new, Gone is gone, Kandidat is not held, r3 was unknown: no items
        self.assertFalse({"E", "N", "G", "K", "r3"} & {i["key"] for i in body["changes"]})

    def test_the_shown_action_is_the_ai_call_when_the_run_has_one(self):  # criterion 2
        cs.seed_changes(self.root, run1=[("A", "Alpha", "HOLD", 60)], run2=[("A", "Alpha", "HOLD", 60)],
                        ai1=None, ai2={"A": ("REDUCE", 77)})
        item = self.api()["changes"][0]
        self.assertEqual((item["kind"], item["from"], item["to"]), ("action", "HOLD", "REDUCE"))
        # and the reverse: the earlier run had the AI call, the later one has only the rules value
        for p in (self.root / "data").glob("agent.db*"):
            p.unlink()
        cs.seed_changes(self.root, run1=[("A", "Alpha", "HOLD", 60)], run2=[("A", "Alpha", "SELL", 60)],
                        ai1={"A": ("SELL", 60)}, ai2=None)
        got = [i for i in self.api()["changes"] if i["kind"] in ("sell_new", "sell_cleared", "action", "confidence")]
        self.assertEqual(got, [])  # SELL (AI) then SELL (rules): the pages show no change

    def test_existing_keys_keep_their_values(self):  # criterion 11
        cs.seed_changes(self.root)
        body = self.api()
        self.assertEqual(body["latest_run"]["run_date"], cs.DAY2)
        self.assertEqual(body["total_eur"], 3040.0)
        self.assertEqual(body["change"], {"since": cs.DAY1, "amount_eur": 240.0, "pct": 8.57})
        self.assertEqual(body["needs_action"]["count"], 3)  # Alpha SELL, Gamma REDUCE, Neu SELL

    def test_without_an_earlier_run_there_are_no_changes_and_no_block(self):  # criterion 7
        cs.save_run(self.root, cs.DAY2, cs.RUN2, regime=cs.REGIME2)
        body = self.api()
        self.assertEqual((body["changes"], body["changes_since"]), ([], None))
        self.assertNotIn("Since the last brief", self.page())

    def test_an_earlier_run_without_suggestions_gives_no_changes(self):  # criterion 7
        cs.save_run(self.root, cs.DAY1, [], ai={"A": ("SELL", 60)})  # an analysis only
        cs.save_run(self.root, "2026-10-30", cs.RUN1)  # older, with suggestions: not used
        cs.save_run(self.root, cs.DAY2, cs.RUN2)
        body = self.api()
        self.assertEqual((body["changes"], body["changes_since"]), ([], None))
        self.assertNotIn("Since the last brief", self.page())

    def test_an_empty_database_has_empty_keys(self):
        body = self.api()
        self.assertEqual((body["changes"], body["changes_since"]), ([], None))

    def test_runs_without_a_difference_have_a_date_but_no_block(self):
        cs.save_run(self.root, cs.DAY1, cs.RUN2)
        cs.save_run(self.root, cs.DAY2, cs.RUN2)
        body = self.api()
        self.assertEqual((body["changes"], body["changes_since"]), ([], cs.DAY1))
        self.assertNotIn("Since the last brief", self.page())

    def test_the_block_sits_above_the_attention_list_with_links(self):  # criteria 1, 9
        cs.seed_changes(self.root)
        html = self.page()
        self.assertIn(">Since the last brief</h2>", html)
        self.assertLess(html.index("Since the last brief"), html.index(">Needs attention</h2>"))
        block = html[html.index('class="changes"'):html.index(">Needs attention</h2>")]
        self.assertEqual(block.count('<li class="change'), 8)
        self.assertIn('<a href="/securities/A">Alpha</a>: HOLD → SELL', block)
        self.assertIn('<a href="/securities/B">Beta</a>: SELL → HOLD', block)
        self.assertIn("Confidence 50 → 61", block)
        self.assertIn('<span class="change-name">Gesamtsystem</span>: Positive → Negative', block)
        self.assertIn('<a href="/securities/C">Gamma</a>: +200 EUR', block)
        self.assertIn('<a href="/securities/B">Beta</a>: −100 EUR', block)  # the true minus of the page formats

    def test_the_page_shows_at_most_eight_lines(self):  # criterion 8
        held1 = [(f"K{i}", f"Name {i:02d}", "HOLD", 50) for i in range(12)]
        held2 = [(f"K{i}", f"Name {i:02d}", "SELL", 50) for i in range(12)]
        cs.save_run(self.root, cs.DAY1, held1)
        cs.save_run(self.root, cs.DAY2, held2)
        body = self.api()
        self.assertEqual(len(body["changes"]), 8)
        self.assertEqual(self.page().count('<li class="change change-'), 8)

    def test_a_snapshot_with_an_unknown_total_gives_no_value_items(self):  # criterion 5
        cs.seed_changes(self.root)
        cs.save_snapshot(self.root, cs.DAY2, None, cs.POS2)
        self.assertEqual([i for i in self.api()["changes"] if i["kind"] == "value"], [])

    def test_the_page_makes_no_change_to_the_database(self):  # criterion 13
        cs.seed_changes(self.root)
        db = self.root / "data" / "agent.db"
        before = db.read_bytes()
        self.page()
        self.api()
        self.assertEqual(db.read_bytes(), before)


class OverviewPerformanceTests(OverviewDataCase):
    """#206: the payload key `performance` and the page block. Generated data only; stored closes, no fetch."""

    BENCH = "test:^GSPC"

    def page(self, lang="en"):
        app = ws.make_app(self.root)
        client = TestClient(app)
        client.post("/api/login", json={"password": ws.PASSWORD})
        r = client.get("/")
        self.assertEqual(r.status_code, 200)
        return r.text

    def seed_perf(self):
        self.save_snapshots([(DAY1, 1000.0, False), (DAY2, 1100.0, False), (DAY3, 1150.0, False)])
        overview_support.save_prices(self.root, self.BENCH, [(DAY1, 4000.0), (DAY2, 4100.0), (DAY3, 4200.0)])

    def test_the_payload_has_the_performance_shape(self):
        self.seed_perf()
        body = self.api()
        self.assertEqual(body["performance"], {
            "start_date": DAY1, "benchmark_label": "S&P 500",
            "points": [{"date": DAY1, "portfolio": 100.0, "benchmark": 100.0},
                       {"date": DAY2, "portfolio": 110.0, "benchmark": 102.5},
                       {"date": DAY3, "portfolio": 115.0, "benchmark": 105.0}],
            "portfolio_return_pct": 15.0, "benchmark_return_pct": 5.0, "difference_pp": 10.0, "note": None})

    def test_performance_is_null_without_snapshots_or_with_one(self):
        self.assertIsNone(self.api()["performance"])
        self.save_snapshots([(DAY1, 1000.0, False)])
        body = self.api()
        self.assertIsNone(body["performance"])
        self.assertEqual(body["total_eur"], 1000.0)   # the other keys still work

    def test_an_unpriced_snapshot_is_skipped_and_the_benchmark_may_be_missing(self):
        self.save_snapshots([(DAY1, 1000.0, False), (DAY2, 1100.0, True), (DAY3, 1200.0, False)])
        body = self.api()["performance"]
        self.assertEqual([p["date"] for p in body["points"]], [DAY1, DAY3])
        self.assertEqual([p["benchmark"] for p in body["points"]], [None, None])
        self.assertIsNone(body["benchmark_return_pct"])

    def test_a_foreign_cash_flow_uses_the_stored_eur_rate_series(self):
        self.seed_perf()
        overview_support.save_transactions(self.root, [
            {"kind": "cash", "date": DAY3, "quantity": 100.0, "currency": "USD"}])
        overview_support.save_prices(self.root, "test:EURUSD=X", [(DAY1, 2.0)])
        points = self.api()["performance"]["points"]
        self.assertEqual(points[-1]["portfolio"], round(100 * (1150 - 50) / 1100 * 1.1, 2))
        overview_support.save_transactions(self.root, [
            {"kind": "cash", "date": DAY3, "quantity": 5.0, "currency": "CHF"}])
        perf = self.api()["performance"]
        self.assertEqual(perf["note"], {"kind": "missing_rate", "currency": "CHF", "date": DAY3})
        self.assertEqual(perf["points"][-1]["date"], DAY2)

    def test_existing_keys_keep_their_values(self):
        overview_support.seed_overview(self.root)
        body = self.api()
        self.assertEqual(body["total_eur"], 1150.0)
        self.assertEqual(len(body["value_history"]), 3)
        self.assertEqual(body["value_history_summary"]["known"], 3)

    def test_the_read_only_store_reads_prices_and_has_no_write_path(self):
        import sqlite3
        from boersen_agent.web.store_ro import ReadOnlyStore
        self.seed_perf()
        store = ReadOnlyStore.open(self.root / "data" / "agent.db")
        self.addCleanup(store.close)
        self.assertEqual(store.prices(self.BENCH)[0], (DAY1, 4000.0))
        self.assertEqual(store.prices("test:missing"), [])
        with self.assertRaises(sqlite3.OperationalError):
            store.db.execute("INSERT INTO prices VALUES ('x', '2026-01-01', 1.0)")

    def test_the_block_shows_both_lines_the_summary_the_baseline_and_the_fallback_table(self):
        self.seed_perf()
        html = self.page()
        self.assertIn("Performance against benchmark", html)
        self.assertIn("Portfolio +15.0 % · S&amp;P 500 +5.0 % · Difference +10.0 points", html.replace("\u2009", " "))
        self.assertRegex(html, r"Difference \+10\.0 points")
        self.assertIn("100 = 1 Nov 2026", html)
        self.assertIn('class="line mine"', html)
        self.assertIn('class="line bench"', html)
        self.assertRegex(html, r'class="perf" viewBox="[^"]+" role="img" aria-label="Performance against S&amp;P 500, 1 Nov 2026 to 9 Nov 2026: Portfolio \+15\.0')
        self.assertIn("Time-weighted: deposits and withdrawals do not count.", html)
        self.assertEqual(html.count('class="perf-row"'), 3)
        block = html[html.index("Performance against benchmark"):]
        self.assertNotIn("<script", block[:block.index("Market regime")])

    def test_one_known_value_gives_one_sentence_and_no_chart(self):
        self.save_snapshots([(DAY1, 1000.0, False)])
        html = self.page()
        self.assertIn("Fewer than two known values, so there is no comparison with the benchmark yet.", html)
        self.assertNotIn('class="perf"', html)

    def test_the_missing_benchmark_start_is_said_on_the_page(self):
        self.save_snapshots([(DAY1, 1000.0, False), (DAY2, 1100.0, False)])
        html = self.page()
        self.assertIn("No S&amp;P 500 value for the start date, so there is no benchmark line.", html)
        self.assertNotIn('class="line bench"', html)
