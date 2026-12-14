"""The market strip on the Overview page (#146). Generated data only: made-up symbols and closes, a throwaway
folder. The provider is never reached: every test injects a fake fetch function, and the real provider
constructor is patched to fail if anything asks for it."""
import dataclasses
import hashlib
import re
import threading
import time
import unittest
from datetime import date, datetime, timedelta
from unittest import mock

from fastapi.testclient import TestClient

from boersen_agent import brief, config, i18n, marketdata
from boersen_agent.web import auth, market_strip
from boersen_agent.web.app import create_app
from tests import web_support as ws
from tests.test_web_settings import market as settings_market

ITEMS = [  # the same shape as [[brief.market_items]]: one row of each kind, plus one row with no closes
    {"label": "Index A", "symbol": "^AAA", "kind": "index"},
    {"label": "Index B", "symbol": "^BBB", "kind": "index"},
    {"label": "Commodity", "symbol": "CC=F", "kind": "usd"},
    {"label": "Currency", "symbol": "XX=X", "kind": "fx"},
    {"label": "Yield", "symbol": "^YYY", "kind": "yield"},
    {"label": "Empty", "symbol": "^EMP", "kind": "index"},
]
CLOSES = {  # (date, close), oldest first; made up
    "^AAA": [("2026-12-10", 5000.0), ("2026-12-11", 5100.0)],
    "^BBB": [("2026-12-10", 20000.0), ("2026-12-11", 19800.0)],
    "CC=F": [("2026-12-10", 80.0), ("2026-12-11", 82.0)],
    "XX=X": [("2026-12-10", 1.1), ("2026-12-11", 1.099)],
    "^YYY": [("2026-12-10", 4.2), ("2026-12-11", 4.25)],
    "^EMP": [],
}
NOW = datetime(2026, 12, 12, 9, 5)


def fake_fetch(table):
    """A fetch function for tests: returns table[symbol]; an exception instance in the table is raised."""
    calls = []

    def fetch(symbol):
        calls.append(symbol)
        if symbol not in table:
            raise AssertionError(f"unexpected symbol in a test: {symbol}")
        value = table[symbol]
        if isinstance(value, BaseException):
            raise value
        return list(value)
    return fetch, calls


def brief_strip(items, closes_by_symbol, lang):
    """What brief.market_quotes gives for the same closes: the reference for the strip's formats."""
    quotes = {}
    for symbol, series in closes_by_symbol.items():
        if series and series[-1][1]:
            prev = series[-2][1] if len(series) > 1 else None
            quotes[symbol] = marketdata.Quote(symbol, series[-1][1], series[-1][0] + "T00:00:00+00:00", prev)
    previous = i18n.LANG
    try:
        i18n.set_lang(lang)
        return brief.market_quotes(lambda s: quotes.get(s), NOW, items)
    finally:
        i18n.set_lang(previous)


class NoRealProviderCase(unittest.TestCase):
    def setUp(self):
        patch = mock.patch.object(marketdata, "make_provider",
                                  side_effect=AssertionError("a test must not reach a real provider"))
        patch.start()
        self.addCleanup(patch.stop)


class StripFormatTests(NoRealProviderCase):
    def strip(self, lang="en", table=CLOSES):
        fetch, _ = fake_fetch(table)
        return market_strip.overview_strip(ITEMS, fetch, lang, NOW)

    def test_one_cell_per_row_in_the_configured_order(self):
        s = self.strip()
        self.assertEqual([c["label"] for c in s["items"]], [i["label"] for i in ITEMS])
        self.assertFalse(s["unavailable"])

    def test_values_and_changes_in_english(self):
        cells = {c["label"]: c for c in self.strip()["items"]}
        self.assertEqual(cells["Index A"], {"label": "Index A", "value": "5 100", "chg": "+2.00%", "dir": "up"})
        self.assertEqual(cells["Index B"], {"label": "Index B", "value": "19 800", "chg": "−1.00%", "dir": "down"})
        self.assertEqual(cells["Commodity"]["value"], "82.00 $")
        self.assertEqual(cells["Currency"]["value"], "1.0990")
        self.assertEqual(cells["Currency"]["chg"], "−0.09%")
        self.assertEqual(cells["Yield"], {"label": "Yield", "value": "4.25%", "chg": "+1.19%", "dir": "up"})

    def test_values_and_changes_in_german(self):
        cells = {c["label"]: c for c in self.strip("de")["items"]}
        self.assertEqual(cells["Index A"]["value"], "5.100")
        self.assertEqual(cells["Index A"]["chg"], "+2,00 %")
        self.assertEqual(cells["Commodity"]["value"], "82,00 $")
        self.assertEqual(cells["Currency"]["value"], "1,0990")
        self.assertEqual(cells["Yield"]["value"], "4,25 %")

    def test_matches_the_formats_of_the_daily_brief_in_both_languages(self):
        # The cells only: the heading differs from the brief's ("Markets" here, "Markets today" in the brief).
        for lang in ("en", "de"):
            with self.subTest(lang=lang):
                ours = self.strip(lang)
                theirs = brief_strip(ITEMS, CLOSES, lang)
                self.assertEqual(ours["items"], theirs["items"])

    def test_the_title_is_markets(self):
        self.assertEqual(self.strip()["title"], "Markets")
        self.assertEqual(self.strip("de")["title"], "Märkte")

    def test_the_heading_gives_the_closing_day_and_the_fetch_time(self):
        self.assertEqual(self.strip()["note"], "Closes of 11.12.2026 · fetched 12.12.2026 09:05")
        self.assertEqual(self.strip("de")["note"], "Schlusskurse vom 11.12.2026 · abgerufen 12.12.2026 09:05")

    def test_a_row_with_no_closes_shows_dashes_and_no_direction(self):
        cell = {c["label"]: c for c in self.strip()["items"]}["Empty"]
        self.assertEqual(cell, {"label": "Empty", "value": "–", "chg": "–", "dir": None})

    def test_one_close_gives_a_value_and_a_dash_for_the_change(self):
        table = dict(CLOSES, **{"^AAA": [("2026-12-11", 5100.0)]})
        cell = {c["label"]: c for c in self.strip(table=table)["items"]}["Index A"]
        self.assertEqual(cell, {"label": "Index A", "value": "5 100", "chg": "–", "dir": None})

    def test_the_fetch_time_is_the_load_time_the_closes_came_with(self):
        fetch, _ = fake_fetch(CLOSES)
        s = market_strip.overview_strip(ITEMS, fetch, "en", datetime(2026, 12, 12, 17, 30))
        self.assertEqual(s["note"], "Closes of 11.12.2026 · fetched 12.12.2026 17:30")

    def test_a_price_dated_today_is_not_used_and_the_cell_shows_the_last_finished_day(self):
        table = dict(CLOSES, **{"^AAA": [("2026-12-10", 5000.0), ("2026-12-11", 5100.0), ("2026-12-12", 5200.0)]})
        cell = {c["label"]: c for c in self.strip(table=table)["items"]}["Index A"]
        self.assertEqual(cell, {"label": "Index A", "value": "5 100", "chg": "+2.00%", "dir": "up"})

    def test_a_cell_whose_last_close_is_older_than_the_heading_day_shows_its_own_date(self):
        table = dict(CLOSES, **{"^BBB": [("2026-12-09", 20100.0), ("2026-12-10", 20000.0)]})
        cells = {c["label"]: c for c in self.strip(table=table)["items"]}
        self.assertEqual(cells["Index B"]["date"], "10.12.")
        self.assertEqual(cells["Index B"]["value"], "20 000")
        self.assertNotIn("date", cells["Index A"])
        self.assertNotIn("date", cells["Commodity"])

    def test_the_heading_uses_the_newest_closing_day_among_the_items(self):
        table = dict(CLOSES, **{"^BBB": [("2026-12-08", 1.0), ("2026-12-09", 2.0)]})
        s = self.strip(table=table)
        self.assertEqual(s["note"], "Closes of 11.12.2026 · fetched 12.12.2026 09:05")
        self.assertEqual({c["label"]: c for c in s["items"]}["Index B"]["date"], "09.12.")

    def test_everything_unavailable_gives_the_plain_heading_and_no_dates(self):
        table = {row["symbol"]: TimeoutError("timed out") for row in ITEMS}
        s = self.strip(table=table)
        self.assertEqual(s, {"title": "Markets", "note": "", "unavailable": True, "items": []})
        self.assertEqual(self.strip("de", table=table)["title"], "Märkte")


class StripFetchTests(NoRealProviderCase):
    def test_one_fetch_per_row_in_each_strip_call(self):
        fetch, calls = fake_fetch(CLOSES)
        market_strip.overview_strip(ITEMS, fetch, "en", NOW)
        self.assertEqual(calls, [row["symbol"] for row in ITEMS])

    def test_a_failed_row_shows_a_dash_and_the_others_still_show(self):
        table = dict(CLOSES, **{"CC=F": marketdata.DataError("yahoo: no data for CC=F")})
        fetch, _ = fake_fetch(table)
        cells = {c["label"]: c for c in market_strip.overview_strip(ITEMS, fetch, "en", NOW)["items"]}
        self.assertEqual(cells["Commodity"]["value"], "–")
        self.assertEqual(cells["Index A"]["value"], "5 100")

    def test_every_row_failing_is_unavailable_with_no_cells(self):
        table = {row["symbol"]: TimeoutError("timed out") for row in ITEMS}
        fetch, _ = fake_fetch(table)
        s = market_strip.overview_strip(ITEMS, fetch, "en", NOW)
        self.assertTrue(s["unavailable"])
        self.assertEqual(s["items"], [])

    def test_a_call_past_the_per_call_limit_is_dropped_within_the_total_limit(self):
        def slow(symbol):
            if symbol == "^AAA":
                time.sleep(2.0)
            return CLOSES[symbol]
        with mock.patch.object(market_strip, "CALL_TIMEOUT_S", 0.2), \
                mock.patch.object(market_strip, "TOTAL_TIMEOUT_S", 0.5):
            started = time.monotonic()
            s = market_strip.overview_strip(ITEMS, slow, "en", NOW)
            elapsed = time.monotonic() - started
        self.assertLess(elapsed, 1.5)
        self.assertEqual({c["label"]: c for c in s["items"]}["Index A"]["value"], "–")

    def test_each_call_is_cut_at_its_own_limit_from_its_own_start(self):
        # The first slow row is cut at 0.3 s. The second slow row takes 0.5 s, so it must be cut at its own 0.3 s
        # too. Counting its limit from when the loop reached it would let it pass (up to 0.6 s).
        items = [{"label": "Slow A", "symbol": "^SLA", "kind": "index"},
                 {"label": "Slow B", "symbol": "^SLB", "kind": "index"},
                 {"label": "Quick", "symbol": "^QCK", "kind": "index"}]

        def fetch(symbol):
            if symbol == "^SLA":
                time.sleep(0.9)
            elif symbol == "^SLB":
                time.sleep(0.5)
            return [("2026-12-10", 100.0), ("2026-12-11", 101.0)]
        with mock.patch.object(market_strip, "CALL_TIMEOUT_S", 0.3), \
                mock.patch.object(market_strip, "TOTAL_TIMEOUT_S", 1.0):
            s = market_strip.overview_strip(items, fetch, "en", NOW)
        cells = {c["label"]: c for c in s["items"]}
        self.assertEqual(cells["Slow A"]["value"], "–")
        self.assertEqual(cells["Slow B"]["value"], "–")
        self.assertEqual(cells["Quick"]["value"], "101")

    def test_every_call_timing_out_stays_within_the_total_limit(self):
        def stuck(symbol):
            time.sleep(2.0)
            return []
        with mock.patch.object(market_strip, "CALL_TIMEOUT_S", 0.2), \
                mock.patch.object(market_strip, "TOTAL_TIMEOUT_S", 0.5):
            started = time.monotonic()
            s = market_strip.overview_strip(ITEMS, stuck, "en", NOW)
            elapsed = time.monotonic() - started
        self.assertTrue(s["unavailable"])
        self.assertLess(elapsed, 1.5)

    def test_the_limits_are_the_ticket_values(self):
        self.assertEqual(market_strip.CALL_TIMEOUT_S, 5.0)
        self.assertEqual(market_strip.TOTAL_TIMEOUT_S, 10.0)


VALUED = [row for row in ITEMS if row["symbol"] != "^EMP"]  # every row with closes


class FakeClock:
    """The reuse and retry windows read this clock; a test moves it by hand."""

    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def running_job(cache, row):
    """A call registered as running for the row, started by hand so that a test decides when it finishes."""
    job = market_strip._Job()
    job.rows[market_strip.row_key(row)] = 0
    cache._jobs[row["symbol"]] = job
    return job


def wait_idle(cache, seconds=3.0):
    """Wait until no call is still running in the cache (a timed-out call finishes after its load returned)."""
    end = time.monotonic() + seconds
    while cache._jobs and time.monotonic() < end:
        time.sleep(0.01)
    if cache._jobs:
        raise AssertionError("a call is still running")


class StripReuseTests(NoRealProviderCase):
    """#190: closes are reused in this process for 15 minutes; a failed, empty or timed-out item waits a minute; a
    call still running is shared and never repeated; only finished days are used."""

    def setUp(self):
        super().setUp()
        self.clock = FakeClock()
        patch = mock.patch.object(market_strip, "_clock", self.clock)
        patch.start()
        self.addCleanup(patch.stop)

    def test_two_loads_within_fifteen_minutes_make_one_call_per_item_and_show_the_same_values(self):
        cache = market_strip.Cache()
        fetch, calls = fake_fetch(CLOSES)
        first = market_strip.overview_strip(VALUED, fetch, "en", NOW, cache)
        self.clock.t += 14 * 60 + 59
        second = market_strip.overview_strip(VALUED, fetch, "en", NOW + timedelta(minutes=14), cache)
        self.assertEqual(sorted(calls), sorted(row["symbol"] for row in VALUED))
        self.assertEqual(second, first)

    def test_a_load_fifteen_minutes_after_the_fetch_asks_again(self):
        cache = market_strip.Cache()
        fetch, calls = fake_fetch(CLOSES)
        market_strip.overview_strip(VALUED, fetch, "en", NOW, cache)
        self.clock.t += 15 * 60
        market_strip.overview_strip(VALUED, fetch, "en", NOW + timedelta(minutes=15), cache)
        self.assertEqual(len(calls), 2 * len(VALUED))

    def test_a_failed_or_empty_item_is_not_asked_for_a_minute_and_the_others_keep_their_values(self):
        cache = market_strip.Cache()
        table = dict(CLOSES, **{"CC=F": marketdata.DataError("yahoo: no data for CC=F")})
        fetch, calls = fake_fetch(table)
        market_strip.overview_strip(ITEMS, fetch, "en", NOW, cache)
        self.assertEqual(len(calls), len(ITEMS))
        self.clock.t += 30
        second = market_strip.overview_strip(ITEMS, fetch, "en", NOW, cache)
        self.assertEqual(len(calls), len(ITEMS))  # nothing asked again within the minute
        self.assertEqual({c["label"]: c for c in second["items"]}["Index A"]["value"], "5 100")
        self.assertEqual({c["label"]: c for c in second["items"]}["Commodity"]["value"], "–")
        self.clock.t += 30  # one minute after the failure
        market_strip.overview_strip(ITEMS, fetch, "en", NOW, cache)
        self.assertEqual(sorted(calls[len(ITEMS):]), ["CC=F", "^EMP"])  # only the two that failed are asked again

    def test_a_load_where_every_item_failed_is_not_repeated_within_the_minute(self):
        cache = market_strip.Cache()
        fetch, calls = fake_fetch({row["symbol"]: TimeoutError("timed out") for row in ITEMS})
        market_strip.overview_strip(ITEMS, fetch, "en", NOW, cache)
        self.clock.t += 59
        s = market_strip.overview_strip(ITEMS, fetch, "en", NOW, cache)
        self.assertEqual(len(calls), len(ITEMS))
        self.assertTrue(s["unavailable"])

    def test_two_loads_at_once_share_one_call_per_item_and_both_show_the_values(self):
        cache = market_strip.Cache()
        entered, release, calls, results = threading.Event(), threading.Event(), [], {}

        def fetch(symbol):
            calls.append(symbol)
            entered.set()
            release.wait(5)
            return CLOSES[symbol]

        def load(name):
            results[name] = market_strip.overview_strip(VALUED, fetch, "en", NOW, cache)
        first = threading.Thread(target=load, args=("first",))
        first.start()
        self.assertTrue(entered.wait(2))
        second = threading.Thread(target=load, args=("second",))
        second.start()
        time.sleep(0.2)  # the second load arrives while the calls are still running
        release.set()
        first.join(5)
        second.join(5)
        self.assertEqual(sorted(calls), sorted(row["symbol"] for row in VALUED))
        for name in ("first", "second"):
            with self.subTest(load=name):
                self.assertEqual({c["label"]: c["value"] for c in results[name]["items"]}["Index A"], "5 100")
                self.assertFalse(results[name]["unavailable"])

    def test_a_timed_out_call_still_running_is_not_repeated_and_later_loads_do_not_wait_for_it(self):
        cache = market_strip.Cache()
        release, calls = threading.Event(), []
        items = [row for row in ITEMS if row["symbol"] in ("^AAA", "^BBB")]

        def fetch(symbol):
            calls.append(symbol)
            if symbol == "^AAA":
                release.wait(5)
            return CLOSES[symbol]
        with mock.patch.object(market_strip, "CALL_TIMEOUT_S", 0.3), \
                mock.patch.object(market_strip, "TOTAL_TIMEOUT_S", 2.0):
            first = market_strip.overview_strip(items, fetch, "en", NOW, cache)
            started = time.monotonic()
            second = market_strip.overview_strip(items, fetch, "en", NOW, cache)
            elapsed = time.monotonic() - started
            self.assertEqual({c["label"]: c for c in first["items"]}["Index A"]["value"], "–")
            self.assertLess(elapsed, 0.25)  # the later load does not wait for the call that is still running
            self.assertEqual({c["label"]: c for c in second["items"]}["Index A"]["value"], "–")
            self.assertEqual(calls.count("^AAA"), 1)  # no second call while the first runs
            release.set()
            wait_idle(cache)
            self.clock.t += RETRY_WAIT_S
            third = market_strip.overview_strip(items, fetch, "en", NOW, cache)
        self.assertEqual(calls.count("^AAA"), 2)  # asked again once the minute was over
        self.assertEqual({c["label"]: c for c in third["items"]}["Index A"]["value"], "5 100")

    def test_a_price_dated_today_is_not_kept_for_later_loads(self):
        cache = market_strip.Cache()
        table = dict(CLOSES, **{"^AAA": [("2026-12-10", 5000.0), ("2026-12-11", 5100.0), ("2026-12-12", 5200.0)]})
        fetch, _ = fake_fetch(table)
        market_strip.overview_strip(VALUED, fetch, "en", NOW, cache)  # NOW is 12 Dec 09:05: 12 Dec is still open
        self.clock.t += 10 * 60
        later = datetime(2026, 12, 13, 0, 10)  # past midnight, still within the reuse window
        s = market_strip.overview_strip(VALUED, fetch, "en", later, cache)
        self.assertEqual({c["label"]: c for c in s["items"]}["Index A"]["value"], "5 100")
        self.assertEqual(s["note"], "Closes of 11.12.2026 · fetched 12.12.2026 09:05")
        self.clock.t += REUSE_WAIT_S  # reuse ends: the closes are fetched again, and 12 Dec is finished now
        s = market_strip.overview_strip(VALUED, fetch, "en", later, cache)
        self.assertEqual({c["label"]: c for c in s["items"]}["Index A"]["value"], "5 200")
        self.assertEqual(s["note"], "Closes of 12.12.2026 · fetched 13.12.2026 00:10")

    def test_a_cache_is_not_shared_between_strips_built_without_one(self):
        fetch, calls = fake_fetch(CLOSES)
        market_strip.overview_strip(VALUED, fetch, "en", NOW)
        market_strip.overview_strip(VALUED, fetch, "en", NOW)
        self.assertEqual(len(calls), 2 * len(VALUED))


RETRY_WAIT_S = market_strip.RETRY_S + 1
REUSE_WAIT_S = market_strip.REUSE_S


class ClockedCase(NoRealProviderCase):
    def setUp(self):
        super().setUp()
        self.clock = FakeClock()
        patch = mock.patch.object(market_strip, "_clock", self.clock)
        patch.start()
        self.addCleanup(patch.stop)


class StripReviewFixTests(ClockedCase):
    """Review round 1 of #190: a timed-out row keeps its first failure time; a call that finishes in time is never
    lost to a waiter that gave up; a changed or removed row is fetched again; malformed provider data is a failed
    row, not a failed page; and the heading comes only from the rows that are shown."""

    def blocking_fetch(self, release, calls):
        def fetch(symbol):
            calls.append(symbol)
            release.wait(5)
            return CLOSES[symbol]
        return fetch

    def test_a_call_still_running_past_the_retry_window_is_not_repeated(self):
        cache = market_strip.Cache()
        release, calls = threading.Event(), []
        rows = [row for row in ITEMS if row["symbol"] == "^AAA"]
        fetch = self.blocking_fetch(release, calls)
        with mock.patch.object(market_strip, "CALL_TIMEOUT_S", 0.2), \
                mock.patch.object(market_strip, "TOTAL_TIMEOUT_S", 2.0):
            self.assertTrue(market_strip.overview_strip(rows, fetch, "en", NOW, cache)["unavailable"])
            self.clock.t += RETRY_WAIT_S  # past the minute, and the call is still running
            self.assertTrue(market_strip.overview_strip(rows, fetch, "en", NOW, cache)["unavailable"])
            self.assertEqual(calls, ["^AAA"])  # not repeated while it runs
            release.set()
            wait_idle(cache)  # the late result is dropped; the failure time is the first one
            third = market_strip.overview_strip(rows, fetch, "en", NOW, cache)
        self.assertEqual(calls, ["^AAA", "^AAA"])  # asked again at once: the minute since the first failure is over
        self.assertEqual({c["label"]: c for c in third["items"]}["Index A"]["value"], "5 100")

    def test_repeat_loads_while_a_call_runs_do_not_start_another(self):
        cache = market_strip.Cache()
        release, calls = threading.Event(), []
        rows = [row for row in ITEMS if row["symbol"] == "^AAA"]
        fetch = self.blocking_fetch(release, calls)
        with mock.patch.object(market_strip, "CALL_TIMEOUT_S", 0.2), \
                mock.patch.object(market_strip, "TOTAL_TIMEOUT_S", 2.0):
            for seconds in (0, 10, 20):
                self.clock.t += seconds
                self.assertTrue(market_strip.overview_strip(rows, fetch, "en", NOW, cache)["unavailable"])
            self.assertEqual(calls, ["^AAA"])
            release.set()
            wait_idle(cache)

    def test_a_call_that_finishes_before_the_wait_gives_up_is_kept_for_later_loads(self):
        cache = market_strip.Cache()
        row = ITEMS[0]
        key = market_strip.row_key(row)
        fetch, calls = fake_fetch(CLOSES)
        job = running_job(cache, row)
        cache._run(job, "^AAA", fetch, NOW)  # published in time, under the lock
        got = cache._await(key, job, time.monotonic() - 1)  # the waiter gives up afterwards
        self.assertEqual(got[0][-1][1], 5100.0)
        self.assertNotIn(key, cache._failed)
        self.assertEqual(market_strip.overview_strip([row], fetch, "en", NOW, cache)["items"][0]["value"], "5 100")
        self.assertEqual(calls, ["^AAA"])

    def test_a_call_that_finishes_in_time_after_the_wait_gave_up_is_kept_for_later_loads(self):
        cache = market_strip.Cache()
        row = ITEMS[0]
        key = market_strip.row_key(row)
        fetch, calls = fake_fetch(CLOSES)
        job = running_job(cache, row)
        self.assertIsNone(cache._await(key, job, time.monotonic() - 1))  # the waiter gives up first
        self.assertIn(key, cache._failed)
        cache._run(job, "^AAA", fetch, NOW)  # then the call finishes, still within its own limit
        self.assertNotIn(key, cache._failed)
        self.assertEqual(market_strip.overview_strip([row], fetch, "en", NOW, cache)["items"][0]["value"], "5 100")
        self.assertEqual(calls, ["^AAA"])

    def test_a_late_call_publishes_nothing_and_keeps_the_first_failure_time(self):
        cache = market_strip.Cache()
        row = ITEMS[0]
        key = market_strip.row_key(row)
        fetch, calls = fake_fetch(CLOSES)
        job = running_job(cache, row)
        job.t0 = time.monotonic() - 10  # started long ago: its result comes too late
        self.assertIsNone(cache._await(key, job, time.monotonic() - 1))
        first = cache._failed[key]
        self.clock.t += RETRY_WAIT_S
        cache._run(job, "^AAA", fetch, NOW)
        self.assertNotIn(key, cache._values)
        self.assertEqual(cache._failed[key], first)  # the minute counts from the first failure
        market_strip.overview_strip([row], fetch, "en", NOW, cache)
        self.assertEqual(calls, ["^AAA", "^AAA"])

    def test_a_changed_label_or_kind_is_fetched_on_the_next_load_and_unchanged_rows_are_not(self):
        cache = market_strip.Cache()
        fetch, calls = fake_fetch(CLOSES)
        market_strip.overview_strip([dict(ITEMS[0]), dict(ITEMS[1])], fetch, "en", NOW, cache)
        self.assertEqual(calls, ["^AAA", "^BBB"])
        market_strip.overview_strip([dict(ITEMS[0], label="Index A renamed"), dict(ITEMS[1])], fetch, "en", NOW, cache)
        self.assertEqual(calls, ["^AAA", "^BBB", "^AAA"])  # the renamed row only
        s = market_strip.overview_strip([dict(ITEMS[0], label="Index A renamed", kind="fx"), dict(ITEMS[1])],
                                        fetch, "en", NOW, cache)
        self.assertEqual(calls, ["^AAA", "^BBB", "^AAA", "^AAA"])  # a changed kind is fetched too
        self.assertEqual(s["items"][0]["value"], "5 100.0000")  # and shown in its new kind's format (fx: 4 decimals)

    def test_a_row_removed_and_added_back_within_the_window_is_fetched_again(self):
        cache = market_strip.Cache()
        fetch, calls = fake_fetch(CLOSES)
        rows = [dict(ITEMS[0]), dict(ITEMS[1])]
        market_strip.overview_strip(rows, fetch, "en", NOW, cache)
        cache.retain([dict(ITEMS[1])])  # Settings saves without Index A
        cache.retain(rows)              # and then with it again, before any load in between
        market_strip.overview_strip(rows, fetch, "en", NOW, cache)
        self.assertEqual(calls, ["^AAA", "^BBB", "^AAA"])

    def test_a_load_with_other_rows_drops_nothing_as_only_settings_does(self):
        cache = market_strip.Cache()
        fetch, calls = fake_fetch(CLOSES)
        rows = [dict(ITEMS[0]), dict(ITEMS[1])]
        market_strip.overview_strip(rows, fetch, "en", NOW, cache)
        market_strip.overview_strip([dict(ITEMS[1])], fetch, "en", NOW, cache)  # an older request's rows, say
        market_strip.overview_strip(rows, fetch, "en", NOW, cache)
        self.assertEqual(calls, ["^AAA", "^BBB"])

    def test_malformed_provider_rows_are_a_failed_row_and_the_others_still_show(self):
        cache = market_strip.Cache()
        table = dict(CLOSES, **{"CC=F": [(None, 80.0), ("2026-12-11", 82.0)],
                                "XX=X": [("2026-13-45", 1.1), ("2026-12-11", 1.099)],
                                "^YYY": [("2026-12-11", "4.25")]})
        fetch, calls = fake_fetch(table)
        s = market_strip.overview_strip(ITEMS, fetch, "en", NOW, cache)  # must not raise
        cells = {c["label"]: c for c in s["items"]}
        self.assertEqual(cells["Commodity"]["value"], "–")
        self.assertEqual(cells["Currency"]["value"], "–")
        self.assertEqual(cells["Yield"]["value"], "–")
        self.assertEqual(cells["Index A"]["value"], "5 100")
        self.clock.t += RETRY_WAIT_S
        market_strip.overview_strip(ITEMS, fetch, "en", NOW, cache)
        self.assertEqual(sorted(calls[len(ITEMS):]), sorted(["CC=F", "XX=X", "^YYY", "^EMP"]))  # only the failed rows

    def test_a_zero_newest_close_counts_as_unavailable(self):
        table = {row["symbol"]: [("2026-12-10", 1.0), ("2026-12-11", 0.0)] for row in ITEMS}
        fetch, _ = fake_fetch(table)
        s = market_strip.overview_strip(ITEMS, fetch, "en", NOW)
        self.assertEqual(s, {"title": "Markets", "note": "", "unavailable": True, "items": []})

    def test_a_zero_newest_close_does_not_set_the_heading_day_or_the_fetch_time(self):
        items = [dict(ITEMS[0]), dict(ITEMS[1])]  # Index A (valid, last 10 Dec), Index B (zero, last 11 Dec)
        table = {"^AAA": [("2026-12-09", 5000.0), ("2026-12-10", 5100.0)], "^BBB": [("2026-12-11", 0.0)]}
        fetch, _ = fake_fetch(table)
        s = market_strip.overview_strip(items, fetch, "en", NOW)
        self.assertEqual(s["note"], "Closes of 10.12.2026 · fetched 12.12.2026 09:05")
        cells = {c["label"]: c for c in s["items"]}
        self.assertEqual(cells["Index B"]["value"], "–")
        self.assertNotIn("date", cells["Index B"])
        self.assertNotIn("date", cells["Index A"])

    def test_the_heading_fetch_time_is_the_oldest_of_a_cached_and_a_new_value(self):
        cache = market_strip.Cache()
        fetch, _ = fake_fetch(CLOSES)
        market_strip.overview_strip([dict(ITEMS[0])], fetch, "en", NOW, cache)  # Index A fetched at 09:05
        self.clock.t += 600
        s = market_strip.overview_strip([dict(ITEMS[0]), dict(ITEMS[1])], fetch, "en",
                                        NOW + timedelta(minutes=10), cache)  # Index B fetched at 09:15
        self.assertEqual(s["note"], "Closes of 11.12.2026 · fetched 12.12.2026 09:05")


class StripInFlightTests(ClockedCase):
    """Review round 2 of #190: a call still running is never repeated, even when its row is removed or changed
    meanwhile; a call that finishes after its row was removed or changed is not kept for reuse."""

    def blocking_fetch(self, release, calls, started=None):
        def fetch(symbol):
            calls.append(symbol)
            if started is not None:
                started.set()
            release.wait(5)
            return CLOSES[symbol]
        return fetch

    def test_a_row_removed_and_added_back_while_its_timed_out_call_runs_starts_no_second_call(self):
        cache = market_strip.Cache()
        release, calls = threading.Event(), []
        row = dict(ITEMS[0])
        fetch = self.blocking_fetch(release, calls)
        with mock.patch.object(market_strip, "CALL_TIMEOUT_S", 0.2), \
                mock.patch.object(market_strip, "TOTAL_TIMEOUT_S", 2.0):
            self.assertTrue(market_strip.overview_strip([row], fetch, "en", NOW, cache)["unavailable"])  # times out
            cache.retain([])  # Settings saves without the row
            self.assertTrue(market_strip.overview_strip([row], fetch, "en", NOW, cache)["unavailable"])  # added back
            self.assertEqual(calls, ["^AAA"])  # the running call is shared, not repeated
            release.set()
            wait_idle(cache)
            self.clock.t += RETRY_WAIT_S
            shown = market_strip.overview_strip([row], fetch, "en", NOW, cache)
        self.assertEqual(calls, ["^AAA", "^AAA"])  # the result of the call that ran through the removal was not kept
        self.assertEqual(shown["items"][0]["value"], "5 100")

    def changed_while_timed_out(self, **change):
        """The row is changed in Settings while its timed-out call runs: no second call for the symbol, a dash
        without waiting, and the changed row is fetched by the first load after the call has finished."""
        cache = market_strip.Cache()
        release, calls = threading.Event(), []
        row, changed = dict(ITEMS[0]), dict(ITEMS[0], **change)
        fetch = self.blocking_fetch(release, calls)
        with mock.patch.object(market_strip, "CALL_TIMEOUT_S", 0.2), \
                mock.patch.object(market_strip, "TOTAL_TIMEOUT_S", 2.0):
            market_strip.overview_strip([row], fetch, "en", NOW, cache)  # times out
            cache.retain([changed])  # Settings saves the change
            started = time.monotonic()
            self.assertTrue(market_strip.overview_strip([changed], fetch, "en", NOW, cache)["unavailable"])
            self.assertLess(time.monotonic() - started, 0.15)  # not waited for
            self.assertEqual(calls, ["^AAA"])
            release.set()
            wait_idle(cache)
            shown = market_strip.overview_strip([changed], fetch, "en", NOW, cache)  # at once, no retry wait
        self.assertEqual(calls, ["^AAA", "^AAA"])
        return shown["items"][0]

    def test_a_label_change_while_the_timed_out_call_runs_starts_no_second_call(self):
        cell = self.changed_while_timed_out(label="Index A renamed")
        self.assertEqual((cell["label"], cell["value"]), ("Index A renamed", "5 100"))

    def test_a_kind_change_while_the_timed_out_call_runs_starts_no_second_call(self):
        self.assertEqual(self.changed_while_timed_out(kind="fx")["value"], "5 100.0000")

    def test_a_changed_row_shares_a_call_that_is_still_within_its_limit(self):
        for change in ({"label": "Index A renamed"}, {"kind": "fx"}):
            with self.subTest(change=change):
                cache = market_strip.Cache()
                release, calls, started = threading.Event(), [], threading.Event()
                row, changed = dict(ITEMS[0]), dict(ITEMS[0], **change)
                fetch = self.blocking_fetch(release, calls, started)
                results = {}

                def load(name, rows):
                    results[name] = market_strip.overview_strip(rows, fetch, "en", NOW, cache)
                with mock.patch.object(market_strip, "CALL_TIMEOUT_S", 2.0), \
                        mock.patch.object(market_strip, "TOTAL_TIMEOUT_S", 4.0):
                    first = threading.Thread(target=load, args=("old", [row]))
                    first.start()
                    self.assertTrue(started.wait(3))
                    cache.retain([changed])
                    second = threading.Thread(target=load, args=("changed", [changed]))
                    second.start()
                    time.sleep(0.05)
                    release.set()
                    first.join(5)
                    second.join(5)
                    wait_idle(cache)
                    load("next", [changed])
                self.assertEqual(calls, ["^AAA"])  # one call for the symbol, and reused afterwards
                self.assertTrue(results["old"]["unavailable"])  # its row was changed: not for it
                self.assertNotEqual(results["changed"]["items"][0]["value"], "–")
                self.assertEqual(results["next"]["items"], results["changed"]["items"])

    def test_two_rows_with_one_symbol_share_one_call(self):
        cache = market_strip.Cache()
        fetch, calls = fake_fetch(CLOSES)
        rows = [dict(ITEMS[0]), dict(ITEMS[0], label="Index A again")]
        s = market_strip.overview_strip(rows, fetch, "en", NOW, cache)
        self.assertEqual(calls, ["^AAA"])
        self.assertEqual([c["value"] for c in s["items"]], ["5 100", "5 100"])

    def test_two_rows_with_one_symbol_both_wait_a_minute_after_a_shared_failed_call(self):
        cache = market_strip.Cache()
        fetch, calls = fake_fetch({"^AAA": []})
        rows = [dict(ITEMS[0]), dict(ITEMS[0], label="Index A again")]
        market_strip.overview_strip(rows, fetch, "en", NOW, cache)
        self.clock.t += RETRY_WAIT_S
        market_strip.overview_strip(rows, fetch, "en", NOW, cache)  # one shared retry, which fails too
        market_strip.overview_strip(rows, fetch, "en", NOW, cache)  # within the minute for both rows
        self.assertEqual(calls, ["^AAA", "^AAA"])

    def old_snapshot_load(self, finished_first: bool):
        """An older request takes the rows [A] and pauses; Settings adds B; a new load starts B's call; then the older
        request goes on with [A], while B's call runs or after it has finished. B's value is shown and reused."""
        cache = market_strip.Cache()
        release_a, release_b, b_started = threading.Event(), threading.Event(), threading.Event()
        release_a.set()
        calls, results = [], {}
        a, b = dict(ITEMS[0]), dict(ITEMS[1])

        def fetch(symbol):
            calls.append(symbol)
            if symbol == "^BBB":
                b_started.set()
                release_b.wait(5)
            return CLOSES[symbol]

        def load(name, rows):
            results[name] = market_strip.overview_strip(rows, fetch, "en", NOW, cache)
        with mock.patch.object(market_strip, "CALL_TIMEOUT_S", 2.0), \
                mock.patch.object(market_strip, "TOTAL_TIMEOUT_S", 4.0):
            old_rows = [dict(a)]     # taken by the older request before the change
            cache.retain([a, b])     # Settings adds B
            new = threading.Thread(target=load, args=("new", [a, b]))
            new.start()
            self.assertTrue(b_started.wait(3))
            if finished_first:
                release_b.set()
                new.join(5)
            load("old", old_rows)    # the older request goes on
            release_b.set()
            new.join(5)
            wait_idle(cache)
            load("next", [a, b])
        self.assertEqual(calls, ["^AAA", "^BBB"])
        self.assertEqual(results["new"]["items"][1]["value"], "19 800")
        self.assertEqual(results["next"]["items"], results["new"]["items"])

    def test_an_old_snapshot_load_leaves_the_running_call_of_a_new_row_alone(self):
        self.old_snapshot_load(finished_first=False)

    def test_an_old_snapshot_load_leaves_the_reused_value_of_a_new_row_alone(self):
        self.old_snapshot_load(finished_first=True)

    def test_an_old_snapshot_load_keeps_nothing_for_a_row_that_settings_removed(self):
        cache = market_strip.Cache()
        fetch, calls = fake_fetch(CLOSES)
        a, b = dict(ITEMS[0]), dict(ITEMS[1])
        cache.retain([b])  # Settings removes A
        market_strip.overview_strip([a, b], fetch, "en", NOW, cache)  # a request that still holds A
        cache.retain([a, b])  # A is added back
        market_strip.overview_strip([a, b], fetch, "en", NOW, cache)
        self.assertEqual(calls, ["^AAA", "^BBB", "^AAA"])  # A is fetched on the next load, B is reused

    def test_a_call_finishing_after_its_row_was_removed_is_not_kept_even_within_its_limit(self):
        cache = market_strip.Cache()
        row = ITEMS[0]
        key = market_strip.row_key(row)
        fetch, calls = fake_fetch(CLOSES)
        job = running_job(cache, row)
        cache.retain([])  # its row is removed while it runs
        cache._run(job, "^AAA", fetch, NOW)  # it finishes well within its own limit
        self.assertIsNone(cache._await(key, job, time.monotonic() + 1))  # its waiters show a dash
        self.assertNotIn(key, cache._values)
        self.assertNotIn(key, cache._failed)  # a removed row has no failure to keep
        self.assertEqual(market_strip.overview_strip([row], fetch, "en", NOW, cache)["items"][0]["value"], "5 100")
        self.assertEqual(calls, ["^AAA", "^AAA"])  # the finished call, then the next load's own call


class StripSnapshotTests(ClockedCase):
    """#252: a load that read its rows before a Settings save must not seed the cache for a row that Settings removed
    and added back while its call was running. Calls are held by events; the one timing test uses a short limit."""

    def held(self, gate, calls, outcome="close"):
        def fetch(symbol):
            calls.append(symbol)
            gate.wait(5)
            if outcome == "error":
                raise RuntimeError("provider down")
            if outcome == "empty":
                return []
            return CLOSES[symbol]
        return fetch

    def in_background(self, fn):
        out = {}
        t = threading.Thread(target=lambda: out.update(result=fn()), daemon=True)
        t.start()
        return t, out

    def wait_for_call(self, calls, symbol="^AAA", seconds=3.0):
        end = time.monotonic() + seconds
        while symbol not in calls and time.monotonic() < end:
            time.sleep(0.01)
        self.assertIn(symbol, calls)

    def older_load_during_readd(self, cache, older_rows, gens_before, readd, outcome="close", before_release=None):
        """An older load (rows and generations read before the removal) starts a held call for A, A is added back
        while the call runs, then the call ends. Returns the fetch calls and the fetch function."""
        gate = threading.Event()
        calls = []
        fetch = self.held(gate, calls, outcome)
        t, _ = self.in_background(lambda: market_strip.overview_strip(older_rows, fetch, "en", NOW, cache, gens_before))
        self.wait_for_call(calls)
        readd()
        if before_release:
            before_release()
        gate.set()
        t.join(5)
        wait_idle(cache)
        return calls, fetch

    def assert_fetched_again(self, cache, rows, calls, fetch):
        before = calls.count("^AAA")
        result = market_strip.overview_strip(rows, fetch, "en", NOW, cache)
        self.assertEqual(calls.count("^AAA"), before + 1)
        return result

    def test_older_load_started_after_removal_does_not_seed_the_readded_row(self):
        cache = market_strip.Cache(ITEMS[:2])
        a, b = dict(ITEMS[0]), dict(ITEMS[1])
        gens_before = cache.generations()
        cache.retain([b])  # Settings removes A
        calls, fetch = self.older_load_during_readd(cache, [a, b], gens_before, lambda: cache.retain([a, b]))
        result = self.assert_fetched_again(cache, [a, b], calls, fetch)
        self.assertEqual(result["items"][0]["value"], "5 100")
        self.assertEqual(calls.count("^BBB"), 1)  # B was never removed: its result is still reused

    def test_label_or_kind_changed_and_changed_back_during_the_call_is_fetched_again(self):
        for changed in (dict(ITEMS[0], label="Renamed A"), dict(ITEMS[0], kind="fx")):
            with self.subTest(changed=changed):
                cache = market_strip.Cache(ITEMS[:2])
                a, b = dict(ITEMS[0]), dict(ITEMS[1])
                gens_before = cache.generations()
                cache.retain([changed, b])  # Settings changes A
                calls, fetch = self.older_load_during_readd(
                    cache, [a, b], gens_before, lambda: cache.retain([a, b]))  # and changes it back
                self.assert_fetched_again(cache, [a, b], calls, fetch)

    def test_older_load_joining_a_call_that_was_already_running_does_not_seed_the_readded_row(self):
        cache = market_strip.Cache(ITEMS[:2])
        a, b = dict(ITEMS[0]), dict(ITEMS[1])
        gate = threading.Event()
        calls = []
        fetch = self.held(gate, calls)
        first, _ = self.in_background(lambda: market_strip.overview_strip([a], fetch, "en", NOW, cache))
        self.wait_for_call(calls)
        gens_before = cache.generations()  # read while the first call is running, before the removal
        cache.retain([b])  # Settings removes A
        older, _ = self.in_background(lambda: market_strip.overview_strip([a, b], fetch, "en", NOW, cache, gens_before))
        time.sleep(0.05)  # the older load asks while the call still runs
        cache.retain([a, b])  # A is added back
        gate.set()
        first.join(5)
        older.join(5)
        wait_idle(cache)
        self.assert_fetched_again(cache, [a, b], calls, fetch)

    def test_older_load_with_a_failed_call_gives_the_readded_row_no_wait(self):
        for outcome in ("error", "empty"):
            with self.subTest(outcome=outcome):
                cache = market_strip.Cache(ITEMS[:2])
                a, b = dict(ITEMS[0]), dict(ITEMS[1])
                gens_before = cache.generations()
                cache.retain([b])
                calls, fetch = self.older_load_during_readd(
                    cache, [a, b], gens_before, lambda: cache.retain([a, b]), outcome=outcome)
                self.assertNotIn(market_strip.row_key(a), cache._failed)  # no minute of waiting is kept
                self.assert_fetched_again(cache, [a, b], calls, fetch)

    def test_older_load_whose_call_ends_after_its_limit_gives_the_readded_row_no_wait(self):
        cache = market_strip.Cache(ITEMS[:2])
        a, b = dict(ITEMS[0]), dict(ITEMS[1])
        gens_before = cache.generations()
        cache.retain([b])
        with mock.patch.object(market_strip, "CALL_TIMEOUT_S", 0.2):
            calls, fetch = self.older_load_during_readd(
                cache, [a, b], gens_before, lambda: cache.retain([a, b]), before_release=lambda: time.sleep(0.3))
        self.assertNotIn(market_strip.row_key(a), cache._failed)
        self.assert_fetched_again(cache, [a, b], calls, fetch)

    def test_a_load_that_asks_before_the_removal_and_is_joined_by_a_current_load_keeps_the_result(self):
        for older_first in (True, False):
            with self.subTest(older_first=older_first):
                cache = market_strip.Cache(ITEMS[:2])
                a, b = dict(ITEMS[0]), dict(ITEMS[1])
                gate = threading.Event()
                calls = []
                fetch = self.held(gate, calls)
                gens_before = cache.generations()
                cache.retain([b])
                cache.retain([a, b])  # removed and added back before any load asks
                older = lambda: market_strip.overview_strip([a, b], fetch, "en", NOW, cache, gens_before)
                current = lambda: market_strip.overview_strip([a, b], fetch, "en", NOW, cache)
                first, second = (older, current) if older_first else (current, older)
                t1, _ = self.in_background(first)
                self.wait_for_call(calls)
                t2, _ = self.in_background(second)
                time.sleep(0.05)
                gate.set()
                t1.join(5)
                t2.join(5)
                wait_idle(cache)
                self.assertEqual(calls.count("^AAA"), 1)
                reused = market_strip.overview_strip([a, b], fetch, "en", NOW, cache)
                self.assertEqual(calls.count("^AAA"), 1)  # kept: the current load's result is reused
                self.assertEqual(reused["items"][0]["value"], "5 100")

    def test_a_current_load_joining_a_running_call_shows_it_and_reuses_it(self):
        cache = market_strip.Cache(ITEMS[:2])
        a = dict(ITEMS[0])
        gate = threading.Event()
        calls = []
        fetch = self.held(gate, calls)
        first, out1 = self.in_background(lambda: market_strip.overview_strip([a], fetch, "en", NOW, cache))
        self.wait_for_call(calls)
        second, out2 = self.in_background(lambda: market_strip.overview_strip([a], fetch, "en", NOW, cache))
        time.sleep(0.05)
        gate.set()
        first.join(5)
        second.join(5)
        wait_idle(cache)
        self.assertEqual(calls, ["^AAA"])
        self.assertEqual(out1["result"]["items"][0]["value"], "5 100")
        self.assertEqual(out2["result"]["items"][0]["value"], "5 100")
        market_strip.overview_strip([a], fetch, "en", NOW, cache)
        self.assertEqual(calls, ["^AAA"])

    def test_settings_editing_another_row_keeps_the_running_call_of_an_unchanged_row(self):
        cache = market_strip.Cache(ITEMS[:2])
        a = dict(ITEMS[0])
        gate = threading.Event()
        calls = []
        fetch = self.held(gate, calls)
        first, out = self.in_background(lambda: market_strip.overview_strip([a], fetch, "en", NOW, cache))
        self.wait_for_call(calls)
        cache.retain([a, dict(ITEMS[2])])  # Settings adds another row; A is unchanged
        gate.set()
        first.join(5)
        wait_idle(cache)
        self.assertEqual(out["result"]["items"][0]["value"], "5 100")
        market_strip.overview_strip([a], fetch, "en", NOW, cache)
        self.assertEqual(calls, ["^AAA"])

    def test_the_page_read_before_a_save_is_not_kept_after_the_row_is_added_back(self):
        from types import SimpleNamespace

        from boersen_agent.web import pages

        cache = market_strip.Cache(ITEMS[:2])
        a, b = dict(ITEMS[0]), dict(ITEMS[1])
        cfg = SimpleNamespace(market_items=[dict(a), dict(b)], report_language="en")
        request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(cfg=cfg, market_cache=cache)))
        gate, go = threading.Event(), threading.Event()
        calls = []
        fetch = self.held(gate, calls)
        entered = threading.Event()
        original = market_strip.Cache.collect
        paused = {"once": True}

        def pausing_collect(self_, rows, fetch_, now, read_gens=None):
            if paused["once"]:  # the older request: its rows are read, now it waits before asking the cache
                paused["once"] = False
                entered.set()
                go.wait(5)
            return original(self_, rows, fetch_, now, read_gens)

        with mock.patch.object(market_strip, "provider_closes", lambda _cfg: fetch), \
                mock.patch.object(market_strip.Cache, "collect", pausing_collect):
            older, _ = self.in_background(lambda: pages._market_strip(request))
            self.assertTrue(entered.wait(5))
            cfg.market_items = [dict(b)]  # Settings saves without A
            cache.retain(cfg.market_items)
            go.set()  # the older request now asks the cache: a provider call for A starts
            self.wait_for_call(calls)
            cfg.market_items = [dict(a), dict(b)]  # Settings saves with A again, before that call ends
            cache.retain(cfg.market_items)
            gate.set()
            older.join(5)
            wait_idle(cache)
            result = pages._market_strip(request)  # the first current load
        self.assertEqual(calls.count("^AAA"), 2)  # fetched again, not taken from the older call
        self.assertEqual(result["items"][0]["value"], "5 100")


class OverviewPageTests(NoRealProviderCase):
    """The Overview through the app, with a daily run, the strip's fetch injected."""

    def setUp(self):
        super().setUp()
        self.root = ws.make_root()
        self.addCleanup(ws.cleanup, self.root)
        ws.seed(self.root)

    def client(self, table=CLOSES):
        self.fetch, self.calls = fake_fetch(table)
        patch = mock.patch.object(market_strip, "provider_closes", return_value=self.fetch)
        patch.start()
        self.addCleanup(patch.stop)
        app = ws.make_app(self.root)
        app.state.cfg = dataclasses.replace(app.state.cfg, market_items=[dict(i) for i in ITEMS])
        client = TestClient(app)
        self.assertEqual(client.post("/api/login", json={"password": ws.PASSWORD}).status_code, 200)
        return app, client

    def test_the_strip_sits_after_the_updated_line_and_before_the_figures(self):
        _, client = self.client()
        html = client.get("/").text
        self.assertEqual(html.count('class="market-strip"'), 1)
        updated = html.index("Updated ")
        strip = html.index('class="market-strip"')
        figures = html.index('class="figures"')
        self.assertLess(updated, strip)
        self.assertLess(strip, figures)

    def test_the_page_shows_the_cells_in_order_with_their_values(self):
        _, client = self.client()
        html = client.get("/").text
        positions = [html.index(f'<span class="market-label">{i["label"]}</span>') for i in ITEMS]
        self.assertEqual(positions, sorted(positions))
        self.assertIn('<span class="market-value">5 100</span>', html)
        self.assertIn('<li class="market-cell up">', html)
        self.assertIn('<li class="market-cell down">', html)

    def test_a_row_with_no_closes_has_no_direction_class(self):
        _, client = self.client()
        html = client.get("/").text
        start = html.index('<span class="market-label">Empty</span>')
        cell = html[html.rindex("<li", 0, start):html.index("</li>", start)]
        self.assertEqual(cell.count("market-cell"), 1)
        self.assertNotIn(" up", cell)
        self.assertNotIn(" down", cell)
        self.assertIn('<span class="market-value">–</span>', cell)

    def test_loads_within_fifteen_minutes_reuse_the_closes_and_a_settings_change_is_fetched_on_the_next_load(self):
        app, client = self.client()
        client.get("/")
        self.assertEqual(len(self.calls), len(ITEMS))
        client.get("/")
        self.assertEqual(len(self.calls), len(ITEMS))  # reused: no second call for any item
        table = dict(CLOSES, **{"GC=F": [("2026-12-10", 2000.0), ("2026-12-11", 2010.0)]})
        fetch, calls = fake_fetch(table)
        app.state.cfg = dataclasses.replace(
            app.state.cfg, market_items=[{"label": "Gold", "symbol": "GC=F", "kind": "usd"}, dict(ITEMS[0])])
        with mock.patch.object(market_strip, "provider_closes", return_value=fetch):
            html = client.get("/").text
        self.assertEqual(calls, ["GC=F"])  # only the new row; Index A is reused
        self.assertIn('<span class="market-label">Gold</span>', html)
        self.assertIn('<span class="market-label">Index A</span>', html)
        self.assertNotIn('<span class="market-label">Index B</span>', html)

    def test_only_an_odd_last_cell_is_marked_for_the_full_width_on_phones(self):
        app, client = self.client()
        self.assertEqual(client.get("/").text.count("odd-last"), 0)  # six rows: the last one has a partner
        app.state.cfg = dataclasses.replace(app.state.cfg, market_items=[dict(i) for i in ITEMS[:5]])
        r = client.get("/")
        self.assertEqual(r.text.count("odd-last"), 1)
        self.assertIn('class="market-cell up odd-last"', r.text)  # the fifth row, Yield (4.20 to 4.25), is the lone last cell

    def test_malformed_provider_dates_do_not_fail_the_page(self):
        _, client = self.client({row["symbol"]: [("2026-13-45", 1.0), ("2026-12-11", 2.0)] for row in ITEMS})
        r = client.get("/")
        self.assertEqual(r.status_code, 200)
        self.assertIn("Quotes unavailable right now.", r.text)
        self.assertNotIn("Traceback", r.text)

    def test_every_call_failing_renders_the_page_with_the_unavailable_line(self):
        _, client = self.client({row["symbol"]: TimeoutError("timed out") for row in ITEMS})
        r = client.get("/")
        self.assertEqual(r.status_code, 200)
        self.assertIn("Quotes unavailable right now.", r.text)
        self.assertNotIn('class="market-cell', r.text)
        self.assertIn("Portfolio value", r.text)
        self.assertIn("Needs attention", r.text)
        self.assertNotIn("Traceback", r.text)

    def test_a_timeout_on_the_page_still_returns_within_the_bound(self):
        def stuck(symbol):
            time.sleep(2.0)
            return []
        patch = mock.patch.object(market_strip, "provider_closes", return_value=stuck)
        patch.start()
        self.addCleanup(patch.stop)
        client = TestClient(ws.make_app(self.root))
        client.post("/api/login", json={"password": ws.PASSWORD})
        with mock.patch.object(market_strip, "CALL_TIMEOUT_S", 0.2), \
                mock.patch.object(market_strip, "TOTAL_TIMEOUT_S", 0.5):
            started = time.monotonic()
            r = client.get("/")
            elapsed = time.monotonic() - started
        self.assertEqual(r.status_code, 200)
        self.assertIn("Quotes unavailable right now.", r.text)
        self.assertLess(elapsed, 1.5)

    def test_no_daily_run_means_no_strip_and_no_fetch(self):
        root = ws.make_root()
        self.addCleanup(ws.cleanup, root)
        fetch, calls = fake_fetch(CLOSES)
        with mock.patch.object(market_strip, "provider_closes", return_value=fetch):
            client = TestClient(ws.make_app(root))
            client.post("/api/login", json={"password": ws.PASSWORD})
            r = client.get("/")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(calls, [])
        self.assertNotIn('class="market-strip"', r.text)

    def test_the_fetch_writes_nothing_to_the_database(self):
        db = self.root / "data" / "agent.db"
        before = hashlib.sha256(db.read_bytes()).hexdigest()
        _, client = self.client()
        client.get("/")
        client.get("/")
        self.assertEqual(hashlib.sha256(db.read_bytes()).hexdigest(), before)

    def test_the_daily_page_has_no_strip(self):
        _, client = self.client()
        r = client.get(f"/daily/{ws.DAILY_DATE}")
        self.assertEqual(r.status_code, 200)
        self.assertNotIn("market-strip", r.text)

    def test_the_api_overview_keys_are_unchanged(self):
        _, client = self.client()
        body = client.get("/api/overview").json()
        self.assertNotIn("market_strip", body)
        self.assertEqual(self.calls, [])  # the JSON API does not fetch quotes


class SettingsHookTests(NoRealProviderCase):
    """Review round 2 of #190, optional: a market row removed or changed by Settings is fetched again on the next
    load. Saves and resets go through the application, so a missing or misordered hook in settings.py is caught."""

    def setUp(self):
        super().setUp()
        self.root = ws.make_root()
        self.addCleanup(ws.cleanup, self.root)
        ws.seed(self.root)
        self.fetch, self.calls = fake_fetch(CLOSES)
        patch = mock.patch.object(market_strip, "provider_closes", return_value=self.fetch)
        patch.start()
        self.addCleanup(patch.stop)
        self.app = ws.make_app(self.root)
        base = config.base_settings(self.app.state.cfg)  # config.toml's values: the default rows, what a reset returns to
        self.app.state.cfg = dataclasses.replace(self.app.state.cfg, market_items=[dict(i) for i in ITEMS],
                                                 settings_base=base)  # the rows as a saved Settings change left them
        self.client = TestClient(self.app)
        self.assertEqual(self.client.post("/login", data={"password": ws.PASSWORD}).status_code, 200)

    def token(self) -> str:
        return re.search(r'name="csrf" value="([^"]*)"', self.client.get("/settings").text).group(1)

    def save_rows(self, items) -> None:
        form = {"language": "en", "daily_format": "pdf", "conclusion_page": "5",
                **settings_market([(i["label"], i["symbol"], i["kind"]) for i in items])}
        form["csrf"] = self.token()
        self.assertEqual(self.client.post("/settings", data=form, follow_redirects=False).status_code, 303)

    def reset(self, key: str) -> None:
        r = self.client.post("/settings/reset", data={"setting": key, "csrf": self.token()}, follow_redirects=False)
        self.assertEqual(r.status_code, 303)

    def test_a_row_removed_in_settings_and_saved_back_is_fetched_again_and_the_others_are_not(self):
        self.client.get("/")
        self.assertEqual(len(self.calls), len(ITEMS))
        self.save_rows([i for i in ITEMS if i["symbol"] != "^AAA"])
        self.save_rows(ITEMS)  # back again, before any load in between
        html = self.client.get("/").text
        self.assertEqual(self.calls[len(ITEMS):], ["^AAA"])  # only the removed row; the others are reused
        self.assertIn('<span class="market-value">5 100</span>', html)

    def test_a_row_reset_in_settings_is_fetched_again_once_it_is_back(self):
        self.client.get("/")
        self.assertEqual(len(self.calls), len(ITEMS))
        self.reset("brief.market_items")  # back to the config.toml rows; a row of ITEMS not among them is dropped
        default_keys = {market_strip.row_key(d) for d in config.DEFAULT_MARKET_ITEMS}
        evicted = [i["symbol"] for i in ITEMS if market_strip.row_key(i) not in default_keys]
        self.save_rows(ITEMS)  # the test rows again, before any load in between
        self.client.get("/")
        self.assertEqual(self.calls[len(ITEMS):], evicted)  # every row the reset dropped is fetched again


class StartRowsThroughAppTests(NoRealProviderCase):
    """#252 review B1: the app's cache starts with the configured rows, so a Settings save that removes a row no load
    has fetched yet is seen. Built through create_app; the saves go through the real POST /settings."""

    def setUp(self):
        super().setUp()
        self.root = ws.make_root()
        self.addCleanup(ws.cleanup, self.root)
        ws.seed(self.root)
        cfg = ws.make_cfg(self.root)
        cfg = dataclasses.replace(cfg, settings_base=config.base_settings(cfg),
                                  market_items=[dict(i) for i in ITEMS])  # the rows the app starts with
        self.app = create_app(cfg, password_hash=auth.hash_password(ws.PASSWORD, n=2 ** 10), secret=ws.TEST_SECRET,
                              cookie_secure=False)
        self.calls = []
        self.gate = threading.Event()  # holds the provider call for A until the test releases it

        def fetch(symbol):
            self.calls.append(symbol)
            if symbol == "^AAA":
                self.gate.wait(5)
            return CLOSES[symbol]
        patch = mock.patch.object(market_strip, "provider_closes", return_value=fetch)
        patch.start()
        self.addCleanup(patch.stop)
        self.client = self.signed_in_client()

    def signed_in_client(self) -> TestClient:
        client = TestClient(self.app)  # no redirect followed: following it would load the Overview and fetch every row
        self.assertEqual(client.post("/login", data={"password": ws.PASSWORD}, follow_redirects=False).status_code, 303)
        return client

    def save_rows(self, items) -> None:
        form = {"language": "en", "daily_format": "pdf", "conclusion_page": "5",
                **settings_market([(i["label"], i["symbol"], i["kind"]) for i in items])}
        form["csrf"] = re.search(r'name="csrf" value="([^"]*)"', self.client.get("/settings").text).group(1)
        r = self.client.post("/settings", data=form, follow_redirects=False)
        self.assertEqual(r.status_code, 303)

    def test_saves_without_then_with_a_row_the_app_never_fetched_fetch_it_again_for_a_page_read_before_them(self):
        older_client = self.signed_in_client()
        self.assertEqual(self.calls, [])  # no load yet: no row has been fetched, so the first save meets A as new
        entered, go = threading.Event(), threading.Event()
        original = market_strip.Cache.collect
        paused = {"once": True}

        def pausing_collect(cache, rows, fetch, now, read_gens=None):
            if paused["once"]:  # the older page: its rows and generations are read, it waits before asking the cache
                paused["once"] = False
                entered.set()
                go.wait(5)
            return original(cache, rows, fetch, now, read_gens)

        out = {}
        with mock.patch.object(market_strip.Cache, "collect", pausing_collect):
            older = threading.Thread(target=lambda: out.update(r=older_client.get("/")), daemon=True)
            older.start()
            self.assertTrue(entered.wait(5))
            self.save_rows([i for i in ITEMS if i["symbol"] != "^AAA"])  # Settings removes A; no load has fetched it
            self.save_rows(ITEMS)  # and adds it back, before the older page asks the cache
            go.set()
            end = time.monotonic() + 3.0
            while "^AAA" not in self.calls and time.monotonic() < end:  # the older page's call for A starts
                time.sleep(0.01)
            self.assertIn("^AAA", self.calls)
            self.gate.set()
            older.join(5)
        wait_idle(self.app.state.market_cache)
        before = self.calls.count("^AAA")
        html = self.client.get("/").text
        self.assertEqual(self.calls.count("^AAA"), before + 1)  # the older call's result was not kept for A
        self.assertIn('<span class="market-value">5 100</span>', html)


class FakeFetchTests(NoRealProviderCase):
    def test_the_fake_fetch_refuses_unknown_symbols(self):
        fetch, _ = fake_fetch(CLOSES)
        with self.assertRaises(AssertionError):
            fetch("NOT-IN-TABLE")


class OfflineProviderPageTests(unittest.TestCase):
    """The real Provider.history path (the offline CSV provider, generated files in a throwaway folder) on the
    Overview. The network is patched to fail, so a Yahoo or EODHD call would show up as an error here."""

    def setUp(self):
        self.root = ws.make_root()
        self.addCleanup(ws.cleanup, self.root)
        ws.seed(self.root)
        folder = self.root / "data" / "csv"
        folder.mkdir(parents=True)
        today = date.today()
        for symbol, closes in {"^AAA": (5000.0, 5100.0), "^BBB": (20000.0, 19800.0)}.items():
            rows = [f"{(today - timedelta(days=2 - i)).isoformat()},{c}" for i, c in enumerate(closes)]
            (folder / (symbol.replace("^", "_") + ".csv")).write_text("date,close\n" + "\n".join(rows) + "\n")
        network = mock.patch.object(marketdata, "http_get",
                                    side_effect=AssertionError("a test must not reach the network"))
        network.start()
        self.addCleanup(network.stop)

    def test_the_strip_shows_the_csv_closes_and_the_database_is_unchanged(self):
        items = [{"label": "Index A", "symbol": "^AAA", "kind": "index"},
                 {"label": "Index B", "symbol": "^BBB", "kind": "index"}]
        app = ws.make_app(self.root)
        app.state.cfg = dataclasses.replace(app.state.cfg, provider="csv", data_dir=self.root / "data",
                                            market_items=items)
        client = TestClient(app)
        self.assertEqual(client.post("/api/login", json={"password": ws.PASSWORD}).status_code, 200)
        db = self.root / "data" / "agent.db"
        before = hashlib.sha256(db.read_bytes()).hexdigest()
        r = client.get("/")
        self.assertEqual(r.status_code, 200)
        self.assertIn('class="market-strip"', r.text)
        self.assertIn("5 100", r.text)   # last close of ^AAA
        self.assertIn("+2.00%", r.text)  # against the close before
        self.assertIn("19 800", r.text)
        self.assertIn("−1.00%", r.text)  # 19 800 against 20 000
        self.assertEqual(hashlib.sha256(db.read_bytes()).hexdigest(), before)


if __name__ == "__main__":
    unittest.main()
