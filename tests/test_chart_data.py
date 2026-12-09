import tempfile
import unittest
from datetime import date
from pathlib import Path
from types import SimpleNamespace

from boersen_agent import chart_data, svgcharts
from boersen_agent.brief import _series, sparkline
from boersen_agent.signals import Component
from boersen_agent.store import Store

from .helpers import daily_series, trend


def figs_fixture() -> dict:
    full = [c for _d, c in daily_series(date(2025, 1, 6), 90, trend(50, 0.4, 3))]
    closes, stops = _series(full, 39)
    universe = [{"name": f"Werk {i}", "list": "A", "rs": 40.0 + i * 3, "kuv": 0.4 + i * 0.15, "kbv": 1.0 + i * 0.1}
                for i in range(30)]
    return {
        "stock_series": [{"name": "Testwerk", "key": "isin:CH0000000017", "action": "SELL", "closes": closes,
                          "stops": stops, "today": 61.5, "caption": "Price 61.50 · stop 55.20"}],
        "idea_series": [{"name": "Beispiel Corp", "key": "name:beispiel", "action": "BUY", "closes": closes[:20],
                         "stops": stops[:20], "today": None, "caption": ""}],
        "gesamt_rows": [{"date": f"2026-0{m}-01", "score": [p, n]}
                        for m, (p, n) in ((1, (3, 0)), (2, (2, 1)), (3, (3, 1)), (4, (1, 2)))],
        "zins_rows": [("2026-01-02", 0.31, 0.29), ("2026-02-06", 0.18, None), ("2026-03-06", -0.04, -0.02)],
        "scatter": {"universe": universe, "highlights": {"your holdings": universe[:2]}, "top_n": 40, "kuv_max": 2.5},
    }


def market_state():
    comps = [Component("zinsstruktur", "Yield curve", -1, "computed", "V", "inverted", newsletter=1),
             Component("oel", "Oil", 1, "newsletter", "I")]
    return SimpleNamespace(components={c.key: c for c in comps})


class ChartDataTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / "a.db")
        self.figs = figs_fixture()
        self.regime = chart_data.regime_rows(market_state())

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def test_round_trip_reproduces_chart_numbers(self):
        n = chart_data.save(self.store, "2026-11-06", "issue", self.figs, self.regime,
                            brief_actions=self.figs["stock_series"])
        self.assertEqual(n, 7)
        got = chart_data.load(self.store, "2026-11-06", "issue")
        self.assertEqual(got["stock_series"], self.figs["stock_series"])
        self.assertEqual(got["idea_series"], self.figs["idea_series"])
        self.assertEqual(got["brief_actions"], self.figs["stock_series"])
        self.assertEqual(got["gesamt_rows"], self.figs["gesamt_rows"])
        self.assertEqual(got["zins_rows"], self.figs["zins_rows"])
        self.assertEqual(got["scatter"], self.figs["scatter"])
        self.assertEqual(got["regime"], self.regime)

    def test_rendered_svgs_are_identical_from_storage(self):
        chart_data.save(self.store, "2026-11-06", "issue", self.figs, self.regime)
        got = chart_data.load(self.store, "2026-11-06", "issue")
        s0, s1 = self.figs["stock_series"][0], got["stock_series"][0]
        self.assertEqual(sparkline(s0["closes"], s0["stops"], s0["today"]),
                         sparkline(s1["closes"], s1["stops"], s1["today"]))
        self.assertEqual(svgcharts.votes_svg(self.figs["gesamt_rows"]), svgcharts.votes_svg(got["gesamt_rows"]))
        self.assertEqual(svgcharts.zins_svg(self.figs["zins_rows"]), svgcharts.zins_svg(got["zins_rows"]))
        self.assertNotEqual(svgcharts.scatter_svg(**got["scatter"]), "")
        self.assertEqual(svgcharts.scatter_svg(**self.figs["scatter"]), svgcharts.scatter_svg(**got["scatter"]))

    def test_regime_rows(self):
        by_key = {r["key"]: r for r in self.regime}
        self.assertTrue(by_key["zinsstruktur"]["diverges"])
        self.assertFalse(by_key["oel"]["diverges"])
        self.assertEqual(by_key["zinsstruktur"]["now"], -1)

    def test_save_replaces_the_run_and_keeps_others(self):
        chart_data.save(self.store, "2026-11-06", "issue", self.figs, self.regime)
        chart_data.save(self.store, "2026-11-05", "daily", {"stock_series": self.figs["stock_series"]})
        chart_data.save(self.store, "2026-11-06", "issue", {"gesamt_rows": self.figs["gesamt_rows"]})
        again = chart_data.load(self.store, "2026-11-06", "issue")
        self.assertEqual(again["stock_series"], [])
        self.assertEqual(again["gesamt_rows"], self.figs["gesamt_rows"])
        self.assertEqual(len(chart_data.load(self.store, "2026-11-05", "daily")["stock_series"]), 1)
        self.assertEqual(self.store.chart_runs(), [("2026-11-06", "issue"), ("2026-11-05", "daily")])

    def test_missing_run_loads_empty(self):
        got = chart_data.load(self.store, "2026-01-01", "daily")
        self.assertEqual((got["stock_series"], got["zins_rows"], got["scatter"], got["regime"]), ([], [], None, []))

    def test_series_order_is_kept(self):
        a, b = dict(self.figs["stock_series"][0], key="b", name="B"), dict(self.figs["stock_series"][0], key="a", name="A")
        chart_data.save(self.store, "2026-11-06", "issue", {"stock_series": [a, b]})
        self.assertEqual([s["key"] for s in chart_data.load(self.store, "2026-11-06", "issue")["stock_series"]],
                         ["b", "a"])


if __name__ == "__main__":
    unittest.main()
