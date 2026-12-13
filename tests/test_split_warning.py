"""Suspected unrecorded splits (#168): detection, ending, dismissing, and that a warning never changes a holding.
Temporary store only; no network."""
import tempfile
import unittest
from datetime import date
from pathlib import Path

from boersen_agent import i18n
from boersen_agent.portfolio import holdings, open_findings, plan_dismiss, record_split
from boersen_agent.splits import jump_findings, near_split_factor, record_refetch, refetch_finding, scan, warning_text
from boersen_agent.store import Store

TODAY = date(2026, 12, 13)
ISIN = "DE0000000001"
SERIES = "fake:ALPHA"


def closes(*pairs):
    return list(pairs)


class JumpTests(unittest.TestCase):
    def test_ten_for_one_drop_is_found(self):
        self.assertEqual(jump_findings(closes(("2026-01-02", 100), ("2026-01-05", 10), ("2026-01-06", 10.1))),
                         [("2026-01-05", 10.0)])

    def test_reverse_split_is_found_as_a_rise(self):
        found = jump_findings(closes(("2026-01-02", 1), ("2026-01-05", 10)))
        self.assertEqual([d for d, _ in found], ["2026-01-05"])
        self.assertAlmostEqual(found[0][1], 0.1)

    def test_ordinary_move_is_not_found(self):
        self.assertEqual(jump_findings(closes(("2026-01-02", 100), ("2026-01-05", 150))), [])
        self.assertEqual(jump_findings(closes(("2026-01-02", 100), ("2026-01-05", 102))), [])

    def test_gap_longer_than_ten_days_is_not_found(self):
        self.assertEqual(jump_findings(closes(("2026-01-02", 100), ("2026-01-13", 10))), [])

    def test_ratio_must_be_within_five_percent_of_a_factor(self):
        self.assertTrue(near_split_factor(5.2))       # 4% off 5
        self.assertFalse(near_split_factor(5.5))      # 10% off 5, 8.3% off 6
        self.assertFalse(near_split_factor(1.0))

    def test_missing_or_zero_closes_are_skipped(self):
        self.assertEqual(jump_findings(closes(("2026-01-02", 0), ("2026-01-05", 10))), [])


class RefetchTests(unittest.TestCase):
    def stored(self):
        return [(f"2026-01-{d:02d}", 100.0) for d in range(1, 11)]

    def test_split_shaped_change_is_found_with_first_unchanged_day(self):
        fetched = [(f"2026-01-{d:02d}", 10.0) for d in range(1, 4)] + \
                  [(f"2026-01-{d:02d}", 100.0) for d in range(4, 11)]
        self.assertEqual(refetch_finding(self.stored(), fetched), ("2026-01-04", 10.0))

    def test_single_changed_close_is_not_a_split(self):
        fetched = [("2026-01-01", 10.0)] + [(f"2026-01-{d:02d}", 100.0) for d in range(2, 11)]
        self.assertIsNone(refetch_finding(self.stored(), fetched))

    def test_different_factors_are_not_a_split(self):
        fetched = [("2026-01-01", 10.0), ("2026-01-02", 11.0)] + \
                  [(f"2026-01-{d:02d}", 100.0) for d in range(3, 11)]
        self.assertIsNone(refetch_finding(self.stored(), fetched))

    def test_small_factor_is_not_a_split(self):
        fetched = [("2026-01-01", 90.0), ("2026-01-02", 90.0)] + \
                  [(f"2026-01-{d:02d}", 100.0) for d in range(3, 11)]
        self.assertIsNone(refetch_finding(self.stored(), fetched))

    def test_no_unchanged_day_after_the_change_is_not_a_split(self):
        fetched = [(f"2026-01-{d:02d}", 10.0) for d in range(1, 11)]
        self.assertIsNone(refetch_finding(self.stored(), fetched))


class ScanTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / "a.db")
        self.store.set_symbol(ISIN, "ALPHA", "Alpha Corp", "EUR", "user", True)
        self.store.save_prices(SERIES, [("2026-01-02", 100.0), ("2026-01-05", 10.0), ("2026-01-06", 10.1)],
                               "2026-01-06")
        self.store.add_transaction(date="2026-01-01", kind="buy", isin=ISIN, symbol="ALPHA", name="Alpha Corp",
                                   quantity=10, price=100, currency="EUR", asset="stock")

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def test_scan_stores_one_finding_and_is_repeatable(self):
        self.assertEqual(scan(self.store, "fake", TODAY), 1)
        self.assertEqual(scan(self.store, "fake", TODAY), 0)
        f = self.store.split_findings()
        self.assertEqual(len(f), 1)
        self.assertEqual((f[0]["date"], f[0]["isin"], f[0]["symbol"], f[0]["source"]),
                         ("2026-01-05", ISIN, "ALPHA", "jump"))

    def test_finding_changes_no_holding(self):
        before = [(h.key, h.quantity, h.avg_price, h.realized) for h in holdings(self.store)]
        scan(self.store, "fake", TODAY)
        self.assertEqual([(h.key, h.quantity, h.avg_price, h.realized) for h in holdings(self.store)], before)
        self.assertEqual(self.store.splits(), [])

    def test_refetch_finding_is_stored_once(self):
        self.assertTrue(record_refetch(self.store, SERIES, "2026-01-04", 10.0, TODAY))
        self.assertFalse(record_refetch(self.store, SERIES, "2026-01-04", 10.0, TODAY))
        self.assertEqual(self.store.split_findings()[0]["source"], "refetch")


class EndingAndDismissingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / "a.db")
        self.store.add_transaction(date="2026-01-01", kind="buy", isin=ISIN, symbol="ALPHA", name="Alpha Corp",
                                   quantity=10, price=100, currency="EUR", asset="stock")
        self.store.add_split_finding(series=SERIES, isin=ISIN, symbol="ALPHA", name="Alpha Corp",
                                     date="2026-01-05", ratio=10.0, source="jump", found="2026-01-06")

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def open_dates(self):
        return [f["date"] for f in open_findings(self.store.split_findings(), self.store.splits())]

    def test_open_until_a_split_is_recorded(self):
        self.assertEqual(self.open_dates(), ["2026-01-05"])

    def test_recording_a_split_within_seven_days_ends_it(self):
        record_split(self.store, ratio="10:1", when="2026-01-10", today=TODAY, isin=ISIN)
        self.assertEqual(self.open_dates(), [])

    def test_split_exactly_seven_days_away_still_ends_it(self):
        record_split(self.store, ratio="10:1", when="2026-01-12", today=TODAY, isin=ISIN)
        self.assertEqual(self.open_dates(), [])

    def test_split_more_than_seven_days_away_does_not_end_it(self):
        record_split(self.store, ratio="10:1", when="2026-01-20", today=TODAY, isin=ISIN)
        self.assertEqual(self.open_dates(), ["2026-01-05"])

    def test_split_of_another_security_does_not_end_it(self):
        self.store.add_transaction(date="2026-01-01", kind="buy", isin="DE0000000002", symbol="BETA",
                                   name="Beta", quantity=5, price=20, currency="EUR", asset="stock")
        record_split(self.store, ratio="2:1", when="2026-01-06", today=TODAY, isin="DE0000000002")
        self.assertEqual(self.open_dates(), ["2026-01-05"])

    def test_dismiss_preview_writes_nothing(self):
        plan = plan_dismiss(self.store, isin=ISIN, symbol=None, when="2026-01-05")
        self.assertEqual(plan["finding"]["ratio"], 10.0)
        self.assertIsNone(self.store.split_findings()[0]["dismissed"])

    def test_dismiss_hides_the_finding_and_changes_no_holding(self):
        before = [(h.key, h.quantity, h.avg_price, h.realized) for h in holdings(self.store)]
        fid = plan_dismiss(self.store, isin=ISIN, symbol=None, when="2026-01-05")["finding"]["id"]
        self.store.dismiss_split_finding(fid, TODAY.isoformat())
        self.assertEqual(self.open_dates(), [])
        self.assertEqual(self.store.splits(), [])
        self.assertEqual([(h.key, h.quantity, h.avg_price, h.realized) for h in holdings(self.store)], before)

    def test_later_finding_is_still_flagged_after_dismissal(self):
        self.store.add_split_finding(series=SERIES, isin=ISIN, symbol="ALPHA", name="Alpha Corp",
                                     date="2026-03-01", ratio=2.0, source="jump", found="2026-03-02")
        fid = plan_dismiss(self.store, isin=ISIN, symbol=None, when="2026-01-05")["finding"]["id"]
        self.store.dismiss_split_finding(fid, TODAY.isoformat())
        self.assertEqual(self.open_dates(), ["2026-03-01"])

    def test_dismiss_by_symbol_for_a_symbol_only_holding(self):
        self.store.add_split_finding(series="fake:BETA", isin=None, symbol="BETA", name="Beta", date="2026-02-01",
                                     ratio=5.0, source="jump", found="2026-02-02")
        plan = plan_dismiss(self.store, isin=None, symbol="BETA", when="2026-02-01")
        self.assertEqual(plan["finding"]["symbol"], "BETA")

    def test_dismiss_without_a_matching_finding_is_refused(self):
        with self.assertRaisesRegex(ValueError, "no open suspected split"):
            plan_dismiss(self.store, isin=ISIN, symbol=None, when="2026-01-06")
        with self.assertRaisesRegex(ValueError, "give --isin or --symbol"):
            plan_dismiss(self.store, isin=None, symbol=None, when="2026-01-05")


class WarningTextTests(unittest.TestCase):
    def tearDown(self):
        i18n.set_lang("en")

    def test_english_text_names_ratio_date_and_symbol(self):
        text = warning_text({"ratio": 10.0, "date": "2026-01-05", "symbol": "ALPHA"})
        self.assertIn("10:1", text)
        self.assertIn("2026-01-05", text)
        self.assertIn("ALPHA", text)
        self.assertTrue(text.startswith("Suspected unrecorded split"))

    def test_reverse_ratio_text(self):
        self.assertIn("1:10", warning_text({"ratio": 0.1, "date": "2026-01-05", "symbol": "ALPHA"}))

    def test_german_text(self):
        i18n.set_lang("de")
        text = warning_text({"ratio": 10.0, "date": "2026-01-05", "symbol": "ALPHA"})
        self.assertTrue(text.startswith("Vermutlich nicht erfasster Aktiensplit"))
        self.assertIn("10:1", text)


if __name__ == "__main__":
    unittest.main()
