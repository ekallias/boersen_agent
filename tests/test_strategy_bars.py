"""Strategy bars (#77): the status words, the shared scale and the bar positions, with generated numbers only.

The bucket names and targets are made up; the boundaries are the ones the ticket lists: over, under, exactly on,
1 point off, no target, target 0, share above 60 %, and a missing share (no snapshot).
"""
import re
import unittest

from fastapi.testclient import TestClient

from boersen_agent.web import strategy_bars as sb
from tests import positions_support as ps
from tests import web_support as ws


def strategy(actual: dict, target: dict) -> dict:
    return {"actual_pct": actual, "target_pct": target}


BUCKETS = ("high_risk", "stocks", "diversified", "safe", "unclassified")


def shares(**values) -> dict:
    """Every bucket, with None for the ones not given."""
    return {b: values.get(b) for b in BUCKETS}


class StatusTests(unittest.TestCase):
    def test_over_target_names_the_points(self):
        self.assertEqual(sb.status(45.0, 40.0), "5.0 pts over target")

    def test_under_target_names_the_points(self):
        self.assertEqual(sb.status(35.0, 40.0), "5.0 pts under target")

    def test_exactly_on_target(self):
        self.assertEqual(sb.status(40.0, 40.0), "On target")

    def test_one_point_off_is_still_on_target_both_ways(self):
        self.assertEqual(sb.status(41.0, 40.0), "On target")
        self.assertEqual(sb.status(39.0, 40.0), "On target")

    def test_just_past_one_point_is_over_or_under(self):
        self.assertEqual(sb.status(41.1, 40.0), "1.1 pts over target")
        self.assertEqual(sb.status(38.9, 40.0), "1.1 pts under target")

    def test_no_target_says_so_whatever_the_share(self):
        self.assertEqual(sb.status(12.0, None), "No target")
        self.assertEqual(sb.status(None, None), "No target")

    def test_target_zero_is_a_target(self):
        self.assertEqual(sb.status(0.0, 0.0), "On target")
        self.assertEqual(sb.status(3.0, 0.0), "3.0 pts over target")

    def test_missing_share_with_a_target_shows_a_dash(self):
        self.assertEqual(sb.status(None, 40.0), "–")


class ScaleTests(unittest.TestCase):
    def test_scale_is_at_least_60_percent(self):
        self.assertEqual(sb.scale_max(shares(stocks=10.0), {"stocks": 40.0}), 60.0)

    def test_scale_grows_to_a_share_above_60(self):
        self.assertEqual(sb.scale_max(shares(stocks=72.5), {"stocks": 40.0}), 72.5)

    def test_scale_grows_to_a_target_above_60(self):
        self.assertEqual(sb.scale_max(shares(stocks=10.0), {"stocks": 65.0}), 65.0)

    def test_scale_with_nothing_known_is_60(self):
        self.assertEqual(sb.scale_max(shares(), {}), 60.0)


class RowTests(unittest.TestCase):
    def test_one_row_per_bucket_in_order_with_labels(self):
        rows = sb.rows(strategy(shares(high_risk=0.0, stocks=50.0, diversified=0.0, safe=30.0, unclassified=20.0),
                                {"high_risk": 10.0, "stocks": 40.0, "safe": 50.0}))
        self.assertEqual([r["label"] for r in rows],
                         ["High risk", "Stocks", "Diversified", "Safe", "Unclassified"])

    def test_bars_share_one_scale_and_never_overflow(self):
        rows = sb.rows(strategy(shares(high_risk=0.0, stocks=72.0, safe=30.0, unclassified=20.0),
                                {"high_risk": 10.0, "stocks": 65.0, "safe": 50.0}))
        for r in rows:
            for key in ("fill", "tick"):
                if r[key] is not None:
                    self.assertTrue(0.0 <= r[key] <= 100.0, (r["bucket"], key, r[key]))
        stocks = next(r for r in rows if r["bucket"] == "stocks")
        self.assertEqual(stocks["fill"], 100.0)                       # 72 is the top of the scale
        self.assertEqual(stocks["tick"], round(65 / 72 * 100, 2))     # the target on the same scale
        high = next(r for r in rows if r["bucket"] == "high_risk")
        self.assertEqual(high["fill"], 0.0)                           # target 0 share: an empty bar
        self.assertEqual(high["tick"], round(10 / 72 * 100, 2))

    def test_target_zero_puts_the_tick_at_the_start(self):
        rows = sb.rows(strategy(shares(high_risk=5.0), {"high_risk": 0.0}))
        high = rows[0]
        self.assertEqual(high["tick"], 0.0)
        self.assertEqual(high["status"], "5.0 pts over target")

    def test_missing_share_has_no_bar_and_a_dash(self):
        rows = sb.rows(strategy(shares(stocks=None, safe=30.0), {"stocks": 40.0, "safe": 50.0}))
        stocks = next(r for r in rows if r["bucket"] == "stocks")
        self.assertIsNone(stocks["fill"])
        self.assertEqual(stocks["tick"], round(40 / 60 * 100, 2))  # the target is still known: its tick shows
        self.assertEqual(stocks["status"], "–")

    def test_bucket_without_a_target_has_no_tick_and_says_no_target(self):
        rows = sb.rows(strategy(shares(diversified=8.0), {}))
        diversified = next(r for r in rows if r["bucket"] == "diversified")
        self.assertIsNone(diversified["tick"])
        self.assertEqual(diversified["fill"], round(8 / 60 * 100, 2))
        self.assertEqual(diversified["status"], "No target")

    def test_no_snapshot_has_no_bars_and_only_dashes(self):
        rows = sb.rows(strategy(shares(), {"high_risk": 10.0, "stocks": 40.0, "safe": 50.0}))
        for r in rows:
            self.assertIsNone(r["fill"])
            self.assertEqual(r["status"], "–" if r["target"] is not None else "No target")
        self.assertEqual(next(r for r in rows if r["bucket"] == "stocks")["tick"], round(40 / 60 * 100, 2))


class PositionsPageBarTests(unittest.TestCase):
    """The page with the generated positions: stocks 700 of 1100 EUR (63.6 %), above the 60 % floor."""

    def setUp(self):
        self.root = ws.make_root()
        self.addCleanup(ws.cleanup, self.root)
        ps.seed_positions(self.root)
        self.client = TestClient(ws.make_app(self.root))
        self.client.post("/login", data={"password": ws.PASSWORD})

    def bars(self, html: str) -> dict:
        """Label -> (status, fill width, tick left) as the page shows them."""
        out = {}
        for m in re.finditer(r'<tr>\s*<th scope="row" class="c-bucket">([^<]+)</th>(.*?)</tr>', html, re.S):
            label, body = m.group(1), m.group(2)
            fill = re.search(r'class="bar-fill" style="width: ([\d.]+)%"', body)
            tick = re.search(r'class="bar-tick" style="left: ([\d.]+)%"', body)
            status = re.search(r'<td class="c-status">([^<]*)</td>', body).group(1)
            out[label] = (status, float(fill.group(1)) if fill else None, float(tick.group(1)) if tick else None)
        return out

    def test_rows_show_status_words_bars_and_the_shared_scale(self):
        bars = self.bars(self.client.get("/positions").text)
        self.assertEqual(set(bars), {"High risk", "Stocks", "Diversified", "Safe", "Unclassified"})
        # Stocks 63.6 % is above the 60 % floor: the scale grows to it, so its bar is full and the target tick sits at 40 / 63.6.
        status, fill, tick = bars["Stocks"]
        self.assertEqual(status, "23.6 pts over target")
        self.assertEqual(fill, 100.0)
        self.assertEqual(tick, round(40 / (700 / 1100 * 100) * 100, 2))
        self.assertEqual(bars["High risk"][0], "10.0 pts under target")
        self.assertEqual(bars["Safe"][0], "31.8 pts under target")
        self.assertEqual(bars["Diversified"][0], "No target")
        self.assertIsNone(bars["Diversified"][2])
        self.assertEqual(bars["Unclassified"][0], "No target")

    def test_bars_are_decoration_and_the_numbers_are_text(self):
        html = self.client.get("/positions").text
        self.assertIn('<span class="bar" aria-hidden="true">', html)
        self.assertIn('<span class="cell-label" aria-hidden="true">Target </span>40.0', html)
        self.assertIn('class="num c-actual"', html)
        self.assertIn("The funds' stock share counts", html)  # the note stays

    def test_the_strategy_table_has_its_own_headers(self):
        html = self.client.get("/positions").text
        table = re.search(r'<table class="strategy">(.*?)</table>', html, re.S).group(1)
        self.assertEqual(re.findall(r'<th scope="col"[^>]*>([^<]*)</th>', table),
                         ["Bucket", "Share against target", "Actual", "Target", "Status"])


if __name__ == "__main__":
    unittest.main()
