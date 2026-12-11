"""The Xetra trading-day rule and the stale-data notice rule (#81). Fixed dates only, no clock."""
import unittest
from datetime import date

from boersen_agent import trading_days as td


class EasterTests(unittest.TestCase):
    def test_known_easter_sundays(self):
        self.assertEqual(td.easter_sunday(2024), date(2024, 3, 31))
        self.assertEqual(td.easter_sunday(2025), date(2025, 4, 20))
        self.assertEqual(td.easter_sunday(2026), date(2026, 4, 5))
        self.assertEqual(td.easter_sunday(2027), date(2027, 3, 28))
        self.assertEqual(td.easter_sunday(2028), date(2028, 4, 16))


class XetraDaysTests(unittest.TestCase):
    def test_2026_closing_days(self):
        closed = td.xetra_closing_days(2026)
        for day in [date(2026, 1, 1), date(2026, 4, 3), date(2026, 4, 6), date(2026, 5, 1),
                    date(2026, 12, 24), date(2026, 12, 25), date(2026, 12, 26), date(2026, 12, 31)]:
            self.assertIn(day, closed)
        self.assertEqual(len(closed), 8)

    def test_weekends_and_closing_days_are_not_trading_days(self):
        self.assertFalse(td.is_trading_day(date(2026, 11, 7)))  # Saturday
        self.assertFalse(td.is_trading_day(date(2026, 11, 8)))  # Sunday
        self.assertFalse(td.is_trading_day(date(2026, 4, 3)))   # Good Friday
        self.assertFalse(td.is_trading_day(date(2026, 4, 6)))   # Easter Monday
        self.assertFalse(td.is_trading_day(date(2026, 5, 1)))   # Labour Day
        self.assertFalse(td.is_trading_day(date(2026, 12, 25)))
        self.assertTrue(td.is_trading_day(date(2026, 11, 9)))   # an ordinary Monday
        self.assertTrue(td.is_trading_day(date(2026, 4, 7)))    # the Tuesday after Easter Monday


class TradingDaysAfterTests(unittest.TestCase):
    def test_same_day_and_earlier_day_count_nothing(self):
        self.assertEqual(td.trading_days_after(date(2026, 11, 5), date(2026, 11, 5)), 0)
        self.assertEqual(td.trading_days_after(date(2026, 11, 5), date(2026, 11, 4)), 0)

    def test_run_day_itself_is_not_counted_but_today_is(self):
        self.assertEqual(td.trading_days_after(date(2026, 11, 5), date(2026, 11, 6)), 1)  # Thu -> Fri

    def test_weekend_is_skipped(self):
        self.assertEqual(td.trading_days_after(date(2026, 11, 6), date(2026, 11, 9)), 1)  # Fri -> Mon


class StaleDaysTests(unittest.TestCase):
    def test_same_day_is_fresh(self):
        self.assertIsNone(td.stale_days(date(2026, 11, 5), date(2026, 11, 5)))

    def test_next_day_is_fresh(self):
        self.assertIsNone(td.stale_days(date(2026, 11, 5), date(2026, 11, 6)))  # Thursday -> Friday

    def test_friday_run_is_fresh_on_monday_and_stale_on_tuesday(self):
        run = date(2026, 11, 6)  # a Friday
        self.assertIsNone(td.stale_days(run, date(2026, 11, 9)))  # Monday
        self.assertEqual(td.stale_days(run, date(2026, 11, 10)), 4)  # Tuesday: 4 calendar days

    def test_thursday_run_is_stale_on_monday(self):
        # Fri and Mon are two trading days after a Thursday run.
        self.assertEqual(td.stale_days(date(2026, 11, 5), date(2026, 11, 9)), 4)

    def test_days_are_calendar_days(self):
        self.assertEqual(td.stale_days(date(2026, 11, 5), date(2026, 11, 10)), 5)

    def test_easter_weekend(self):
        # Thursday before Good Friday: Fri and Mon are closed, so Tuesday is the first trading day after it.
        run = date(2026, 4, 2)
        self.assertIsNone(td.stale_days(run, date(2026, 4, 6)))   # Easter Monday
        self.assertIsNone(td.stale_days(run, date(2026, 4, 7)))   # one trading day so far
        self.assertEqual(td.stale_days(run, date(2026, 4, 8)), 6)  # two trading days

    def test_may_day_is_not_a_trading_day(self):
        run = date(2026, 4, 30)  # Thursday; Friday 1 May is closed
        self.assertIsNone(td.stale_days(run, date(2026, 5, 4)))   # Monday: one trading day
        self.assertEqual(td.stale_days(run, date(2026, 5, 5)), 5)

    def test_christmas_run_before_the_holidays(self):
        run = date(2026, 12, 23)  # Wednesday; 24, 25, 26 closed, then the weekend
        self.assertIsNone(td.stale_days(run, date(2026, 12, 28)))  # Monday: one trading day
        self.assertEqual(td.stale_days(run, date(2026, 12, 29)), 6)

    def test_year_end_run(self):
        run = date(2026, 12, 30)  # Wednesday; 31 Dec closed, 1 Jan 2027 closed (Friday)
        self.assertIsNone(td.stale_days(run, date(2027, 1, 1)))
        self.assertIsNone(td.stale_days(run, date(2027, 1, 4)))   # Monday: one trading day
        self.assertEqual(td.stale_days(run, date(2027, 1, 5)), 6)


if __name__ == "__main__":
    unittest.main()
