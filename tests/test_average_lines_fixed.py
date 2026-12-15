"""The 10-week and 39-week averages are fixed (#279): they do not follow the `nine_month_weeks` setting, which only
sets the stop line. Generated data only: a real agent run per setting in a temp folder, and generated weekly closes
for the chart functions."""
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

from boersen_agent import brief, charts, pricechart
from boersen_agent import rules as R
from boersen_agent.newsletter import name_key
from boersen_agent.web import api
from tests.helpers import write_csv
from tests.test_agent import AgentFixture, FakeAI, back_series

SETTINGS = (39, 20, 52)  # the default, then two other values the Settings page can set


def weekly_series(n: int, rising: bool) -> list[tuple[str, float]]:
    start = date(2025, 1, 6)
    out = []
    for i in range(n):
        close = 100 + i * 0.5 if rising else 150 - i * 0.5 + (i % 7) * 0.8
        out.append(((start + timedelta(weeks=i)).isoformat(), round(close, 4)))
    return out


class DailyAveragesFixedTests(AgentFixture):
    """One agent run per setting. Each run starts from an empty folder and store (tearDown and setUp again)."""

    def run_with(self, nine: int) -> dict:
        self.tearDown()
        self.setUp()
        self.cfg.rules = {**self.cfg.rules, "nine_month_weeks": nine}
        got = {}
        real_daily, real_series = brief.daily_data, brief._series

        def capture_daily(*a, **k):
            got["d"] = real_daily(*a, **k)
            return got["d"]

        def capture_series(full, stop_weeks):
            got.setdefault("series", []).append((list(full), stop_weeks))
            return real_series(full, stop_weeks)

        with mock.patch.object(brief, "daily_data", side_effect=capture_daily), \
             mock.patch.object(brief, "_series", side_effect=capture_series):
            self.run_agent(FakeAI())
        return got

    def test_averages_are_the_same_and_stop_lines_change_with_the_setting(self):  # criteria 2 and 3
        runs = {n: self.run_with(n) for n in SETTINGS}
        actions = {n: [a for a in runs[n]["d"]["actions"] if a.get("averages")] for n in SETTINGS}
        self.assertTrue(actions[39], "the run should chart at least one security with averages")
        for n in SETTINGS:
            # the averages are computed from the full history with the fixed windows, whatever the setting
            for a in actions[n]:
                full = next(f for f, _w in runs[n]["series"] if f[-len(a["closes"]):] == a["closes"])
                self.assertEqual(a["averages"], pricechart.window_averages(full, brief.CHART_WEEKS))
        self.assertEqual([a["averages"] for a in actions[20]], [a["averages"] for a in actions[39]])
        self.assertEqual([a["averages"] for a in actions[52]], [a["averages"] for a in actions[39]])
        self.assertEqual(sorted(actions[39][0]["averages"]), ["ma10", "ma39"])
        self.assertTrue(any(v is not None for v in actions[39][0]["averages"]["ma39"]))
        # the stop line does follow the setting
        self.assertNotEqual([a["stops"] for a in actions[20]], [a["stops"] for a in actions[52]])
        self.assertNotEqual([a["stops"] for a in actions[39]], [a["stops"] for a in actions[20]])


class IssueRunAveragesFixedTests(AgentFixture):
    """The issue run's stored chart inputs (agent.py `_stock_series` and `_idea_series`) and the web view's read of
    them (web/api.py `_averages`): the same 10 and 39-week averages for every setting, stop lines that follow it (#279 B1)."""

    def stored(self, nine: int) -> dict:
        self.tearDown()
        self.setUp()
        self.cfg.rules = {**self.cfg.rules, "nine_month_weeks": nine}
        # The candidate "Kandidat AG" gets a market symbol with generated closes, so the idea series is charted
        write_csv(Path(self.cfg.data_dir) / "csv", "KAND", back_series(800, lambda i: 80 + i * 0.03 - (i % 9) * 0.5))
        self.store.set_name_symbol(name_key("Kandidat AG"), "Kandidat AG", "KAND", "test", True)
        self.run_agent(FakeAI(), day=7)  # a Saturday: the run's own week is final and charted
        items = self.store.chart_inputs("2026-11-07", "issue:2026-22")
        return {(it["kind"], it["key"]): it["data"] for it in items if it["kind"] in ("stock_series", "idea_series")}

    def test_issue_run_averages_are_fixed_and_stop_lines_change_with_the_setting(self):  # criteria 1 and 2
        runs = {n: self.stored(n) for n in SETTINGS}
        self.assertTrue(any(kind == "stock_series" for kind, _k in runs[39]), "the issue run should store stock charts")
        for n in SETTINGS:
            self.assertEqual(set(runs[n]), set(runs[39]))
        self.assertTrue(any(d.get("closes") for d in runs[39].values()), "some item should be charted")
        idea = runs[39].get(("idea_series", "name:kandidat"))
        self.assertIsNotNone(idea, "the candidate idea should be stored")
        self.assertTrue(idea.get("closes"), "the candidate idea should have closes")  # not skipped (#279 B1)
        idea_avg = {n: api._averages(runs[n][("idea_series", "name:kandidat")],
                                     len(runs[n][("idea_series", "name:kandidat")]["closes"])) for n in SETTINGS}
        self.assertIsNotNone(idea_avg[39])
        self.assertEqual(sorted(idea_avg[39]), ["ma10", "ma39"])
        self.assertTrue(any(v is not None for v in idea_avg[39]["ma39"]))
        for n in SETTINGS:
            self.assertEqual(idea_avg[n], idea_avg[39], ("idea", n))
        for ident, data39 in runs[39].items():
            if not data39.get("closes"):  # an item with no market symbol has no chart and no averages
                continue
            avg39 = api._averages(data39, len(data39["closes"]))
            self.assertIsNotNone(avg39, ident)  # the web view reads both averages, lined up with the closes
            self.assertEqual(sorted(avg39), ["ma10", "ma39"])
            for n in SETTINGS:
                data = runs[n][ident]
                self.assertEqual(api._averages(data, len(data["closes"])), avg39, (n, ident))
        self.assertTrue(any(runs[20][i]["stops"] != runs[52][i]["stops"] for i in runs[39]))  # the stop line follows
        self.assertTrue(any(runs[39][i]["stops"] != runs[20][i]["stops"] for i in runs[39]))


class ChartAveragesFixedTests(unittest.TestCase):
    """charts.price_vs_stop draws the 10 and 39-week averages for any `weeks` (stop horizon)."""

    def test_price_vs_stop_averages_do_not_follow_the_stop_weeks(self):  # criteria 2 and 3
        panels = [{"name": "Beispiel AG", "weekly": weekly_series(80, rising=True)},
                  {"name": "Testwerk AG", "weekly": weekly_series(80, rising=False)}]
        with tempfile.TemporaryDirectory() as tmp:
            for weeks in SETTINGS:
                with self.subTest(weeks=weeks):
                    windows = []
                    real_sma = R.sma

                    def record(values, n):
                        windows.append(n)
                        return real_sma(values, n)

                    with mock.patch.object(charts.R, "sma", side_effect=record):
                        out = charts.price_vs_stop(panels, Path(tmp) / f"stops_{weeks}.png", weeks=weeks)
                    self.assertIsNotNone(out)
                    self.assertEqual(sorted(set(windows)), [pricechart.MA_SHORT, pricechart.MA_LONG])


class AverageLegendTests(unittest.TestCase):
    def test_price_svg_legend_names_the_fixed_windows(self):  # criterion 2, legend text
        closes = [100 + i * 0.5 for i in range(80)]
        averages = pricechart.window_averages(closes, 60)
        svg = pricechart.price_svg(closes[-60:], [95.0] * 60, averages=averages, w=330)
        self.assertIn("10 W avg", svg)
        self.assertIn("39 W avg", svg)

    def test_comment_no_longer_calls_the_39_weeks_the_stop_horizon(self):  # criterion 1
        source = Path(pricechart.__file__).read_text(encoding="utf-8")
        self.assertNotIn("rolling-stop horizon", source)
        self.assertIn("fixed at 10 and 39 weeks", source)
        self.assertIn("nine_month_weeks", source)
