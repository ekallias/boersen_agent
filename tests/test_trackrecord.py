"""The track record rules (#207), pure module only: generated data, no database, no network."""
import unittest

from boersen_agent import trackrecord as tr

RUN = "2026-01-05"


def row(key, ai, rules, run=RUN):
    return {"run_date": run, "key": key, "ai": ai, "rules": rules}


def closes(start, end, end_day="2026-02-02"):
    """Start close on the run date, end close on the 28-day target (2026-02-02)."""
    return [(RUN, start), (end_day, end)]


class OutcomeTests(unittest.TestCase):
    def only(self, action, start, end, horizon=28, splits=(), end_day="2026-02-02"):
        secs = {"A": {"closes": closes(start, end, end_day), "splits": list(splits)}}
        out = tr.compute([row("A", action, action)], secs)
        return out["horizons"][str(horizon)]["rules"]

    def test_buy_and_add_are_right_when_the_price_is_higher(self):
        for action in ("BUY", "ADD"):
            s = self.only(action, 10, 12)
            self.assertEqual((s["hits"], s["scored"]), (1, 1), action)

    def test_sell_and_reduce_are_right_when_the_price_is_lower(self):
        for action in ("SELL", "REDUCE"):
            s = self.only(action, 10, 8)
            self.assertEqual((s["hits"], s["scored"]), (1, 1), action)

    def test_an_equal_price_is_a_miss(self):
        s = self.only("BUY", 10, 10)
        self.assertEqual((s["hits"], s["scored"]), (0, 1))

    def test_hold_watch_and_review_are_not_scored(self):
        for action in ("HOLD", "WATCH", "REVIEW"):
            s = self.only(action, 10, 12)
            self.assertEqual((s["hits"], s["scored"], s["open"]), (0, 0, 0), action)

    def test_a_start_close_older_than_4_days_makes_the_call_open(self):
        secs = {"A": {"closes": [("2025-12-25", 10), ("2026-02-02", 12)]}}
        out = tr.compute([row("A", "BUY", "BUY")], secs)
        self.assertEqual(out["horizons"]["28"]["rules"]["open"], 1)

    def test_an_end_close_more_than_4_days_late_makes_the_call_open(self):
        s = self.only("BUY", 10, 12, end_day="2026-02-08")
        self.assertEqual((s["scored"], s["open"]), (0, 1))

    def test_a_missing_end_close_makes_the_call_open(self):
        secs = {"A": {"closes": [(RUN, 10)]}}
        out = tr.compute([row("A", "BUY", "BUY")], secs)
        self.assertEqual(out["horizons"]["28"]["rules"]["open"], 1)

    def test_a_recorded_split_in_the_window_excludes_the_call(self):
        s = self.only("BUY", 10, 12, splits=["2026-01-20"])
        self.assertEqual((s["scored"], s["excluded"]), (0, 1))

    def test_a_split_after_the_window_does_not_exclude(self):
        s = self.only("BUY", 10, 12, splits=["2026-06-01"])
        self.assertEqual((s["scored"], s["hits"]), (1, 1))

    def test_the_84_day_horizon_uses_its_own_target(self):
        secs = {"A": {"closes": [(RUN, 10), ("2026-03-30", 9)]}}
        out = tr.compute([row("A", "SELL", "SELL")], secs)
        self.assertEqual(out["horizons"]["84"]["rules"]["hits"], 1)
        self.assertEqual(out["horizons"]["28"]["rules"]["open"], 1)


class CountingTests(unittest.TestCase):
    def test_a_repeated_action_counts_once(self):
        rows = [row("A", "BUY", "BUY", "2026-01-05"), row("A", "BUY", "BUY", "2026-01-06"),
                row("A", "BUY", "BUY", "2026-01-07")]
        out = tr.compute(rows, {"A": {"closes": []}})
        self.assertEqual(out["horizons"]["28"]["rules"]["open"], 1)

    def test_a_change_of_action_counts_again(self):
        rows = [row("A", "HOLD", "HOLD", "2026-01-05"), row("A", "BUY", "BUY", "2026-01-06")]
        out = tr.compute(rows, {"A": {"closes": []}})
        self.assertEqual(out["horizons"]["28"]["rules"]["open"], 1)

    def test_the_ai_figure_skips_rules_only_days(self):
        rows = [{"run_date": RUN, "key": "A", "ai": None, "rules": "BUY"}]
        out = tr.compute(rows, {"A": {"closes": []}})
        self.assertEqual(out["horizons"]["28"]["ai"]["open"], 0)
        self.assertEqual(out["horizons"]["28"]["rules"]["open"], 1)

    def test_the_rules_figure_uses_the_rule_action_on_ai_days(self):
        rows = [row("A", "BUY", "HOLD")]
        secs = {"A": {"closes": closes(10, 12)}}
        out = tr.compute(rows, secs)["horizons"]["28"]
        self.assertEqual((out["ai"]["hits"], out["ai"]["scored"]), (1, 1))
        self.assertEqual(out["rules"]["scored"], 0)


class SummaryTests(unittest.TestCase):
    def test_no_scored_call_gives_no_rate_and_a_small_sample(self):
        out = tr.compute([], {})["horizons"]["28"]["ai"]
        self.assertIsNone(out["rate"])
        self.assertTrue(out["small_sample"])

    def test_fewer_than_ten_scored_calls_is_a_small_sample(self):
        rows = [row(f"K{i}", "BUY", "BUY") for i in range(9)]
        secs = {f"K{i}": {"closes": closes(10, 12)} for i in range(9)}
        s = tr.compute(rows, secs)["horizons"]["28"]["rules"]
        self.assertEqual((s["scored"], s["small_sample"]), (9, True))

    def test_ten_scored_calls_are_judged_and_the_rate_is_rounded(self):
        rows = [row(f"K{i}", "BUY", "BUY") for i in range(10)]
        secs = {f"K{i}": {"closes": closes(10, 12 if i < 7 else 9)} for i in range(10)}
        s = tr.compute(rows, secs)["horizons"]["28"]["rules"]
        self.assertEqual((s["hits"], s["scored"], s["rate"], s["small_sample"]), (7, 10, 0.7, False))


class DeviationTests(unittest.TestCase):
    def test_a_disagreeing_run_is_classified_by_who_was_right(self):
        rows = [row("A", "BUY", "SELL"), row("B", "SELL", "BUY"), row("C", "BUY", "HOLD")]
        secs = {k: {"closes": closes(10, 12)} for k in "ABC"}
        d = tr.compute(rows, secs)["horizons"]["28"]["deviation"]
        self.assertEqual(d["ai_right"], 1)        # A: AI BUY right, rule SELL wrong
        self.assertEqual(d["rules_right"], 1)     # B: AI SELL wrong, rule BUY right
        self.assertEqual(d["rules_no_call"], 1)   # C: rule HOLD is not scored
        self.assertEqual(d["scored"], 3)

    def test_agreeing_runs_are_not_deviations(self):
        rows = [row("A", "BUY", "BUY")]
        d = tr.compute(rows, {"A": {"closes": closes(10, 12)}})["horizons"]["28"]["deviation"]
        self.assertEqual(d["scored"], 0)


if __name__ == "__main__":
    unittest.main()
