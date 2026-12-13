"""Stock splits in the stored price history (#162). Generated data only: a fake provider with a per-call script, a
temporary SQLite file, no network, and no path under data/agent.db or /mnt/boersen_agent."""
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest import mock

from boersen_agent import backfill, config, marketdata, rules
from boersen_agent.agent import Agent
from boersen_agent.marketdata import DataError, Market, NO_DATA, Provider
from boersen_agent.store import Store

TODAY = date(2026, 11, 5)
FIRST = date(2025, 1, 1)
ISIN_A = "DE0007164600"  # valid ISINs for the watchlist (checksum is checked on add)
ISIN_HENKEL = "DE0006048408"
ISIN_HENKEL_VZ = "DE0006048432"
ISIN_BETA = "DE0005190003"


def constant(start: date, end: date, value: float):
    """Weekdays from start to end at one value (exact floats, so a 1% change is exactly 1%)."""
    out, d = [], start
    while d <= end:
        if d.weekday() < 5:
            out.append((d.isoformat(), value))
        d += timedelta(days=1)
    return out


def closes(start: date, end: date, scale: float = 1.0, offset: float = 0.0):
    """Weekdays from start to end, shape 50 + 0.01 per day, times scale (a split is a change of scale)."""
    out, d = [], start
    while d <= end:
        if d.weekday() < 5:
            out.append((d.isoformat(), round(scale * (50.0 + offset + (d - FIRST).days * 0.01), 6)))
        d += timedelta(days=1)
    return out


class ScriptedProvider(Provider):
    """Returns the series from the requested start on. `plan` gives the behaviour of each call in turn:
    'ok' (default when the plan is used up), 'raise', 'empty', 'late' (rows start after late_from) or 'crash'
    (an error that is not a DataError)."""
    name = "fake"

    def __init__(self, series, plan=(), late_from=None):
        self.series = list(series)
        self.plan = list(plan)
        self.late_from = late_from
        self.calls: list[tuple[str, date]] = []

    def history(self, symbol, start):
        self.calls.append((symbol, start))
        mode = self.plan.pop(0) if self.plan else "ok"
        if mode == "raise":
            raise DataError("provider down")
        if mode == "crash":
            raise ValueError("bad response")
        if mode == "empty":
            return []
        rows = [p for p in self.series if p[0] >= start.isoformat()]
        if mode == "late":
            rows = [p for p in rows if p[0] >= self.late_from.isoformat()]
        return rows

    def quote(self, symbol):
        raise DataError("no quote in this test")

    def search(self, query):
        return []


class StoreFixture(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.cfg = config.load(None)
        self.cfg.data_dir, self.cfg.reports_dir, self.cfg.provider = root / "data", root / "reports", "fake"
        self.cfg.ai_enabled = False
        self.store = Store(self.cfg.db_path)

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def market(self, provider, today=TODAY, history_years=3):
        return Market(self.store, provider, history_years, today=today)

    def stored(self, series="fake:ALPHA"):
        return self.store.prices(series)


class SplitRefreshTests(StoreFixture):
    """The daily refresh of a stock history (Market.history) with the split check (#162)."""

    def split_case(self, old_scale, new_scale):
        """Stored closes on the old scale until 20 days before today; the provider now returns every close on the
        new scale (the adjusted history of a provider such as Yahoo)."""
        self.store.save_prices("fake:ALPHA", closes(FIRST, TODAY - timedelta(days=20), old_scale), "2026-10-01")
        return ScriptedProvider(closes(FIRST, TODAY, new_scale))

    def test_two_for_one_split_replaces_the_whole_series(self):
        provider = self.split_case(2.0, 1.0)
        self.market(provider).history("ALPHA")
        got = self.stored()
        self.assertEqual(got, closes(FIRST, TODAY, 1.0))  # every row on the new scale, no old row left
        self.assertEqual(len(provider.calls), 2)  # the plain refresh, then the full re-fetch

    def test_two_for_one_split_keeps_relative_strength_and_no_jump(self):
        provider = self.split_case(2.0, 1.0)
        history = self.market(provider).history("ALPHA")
        clean = closes(FIRST, TODAY, 1.0)
        self.assertEqual(rules.relative_strength(history, 15), rules.relative_strength(clean, 15))
        ratios = [b[1] / a[1] for a, b in zip(history, history[1:])]
        self.assertTrue(all(0.9 < r < 1.1 for r in ratios), "a day-to-day jump is left in the series")

    def test_one_for_ten_reverse_split_replaces_the_whole_series(self):
        provider = self.split_case(1.0, 10.0)
        history = self.market(provider).history("ALPHA")
        self.assertEqual(self.stored(), closes(FIRST, TODAY, 10.0))
        self.assertEqual(rules.relative_strength(history, 15),
                         rules.relative_strength(closes(FIRST, TODAY, 10.0), 15))

    def test_the_nine_month_rule_sees_no_break_after_the_repair(self):
        """Criterion 10: with the 2:1 case, the next run gives no 9-month-low break and the unsplit result."""
        history = self.market(self.split_case(2.0, 1.0)).history("ALPHA")
        clean = closes(FIRST, TODAY, 1.0)
        unrepaired = closes(FIRST, TODAY - timedelta(days=20), 2.0) + closes(TODAY - timedelta(days=19), TODAY, 1.0)

        def weekly(rows):  # one close per five weekdays, the last row included
            return [c for _, c in rows[::-1][::5][::-1]]

        self.assertTrue(rules.nine_month(weekly(unrepaired)).confirmed_breach,
                        "the unrepaired series should show the false break this ticket fixes")
        self.assertFalse(rules.nine_month(weekly(history)).confirmed_breach)
        self.assertEqual(rules.nine_month(weekly(history)), rules.nine_month(weekly(clean)))

    def test_a_change_of_exactly_one_percent_does_not_refetch(self):
        self.store.save_prices("fake:ALPHA", constant(FIRST, TODAY - timedelta(days=20), 100.0), "2026-10-01")
        provider = ScriptedProvider(constant(FIRST, TODAY, 101.0))  # exactly 1.0% on every overlapping date
        market = self.market(provider)
        market.history("ALPHA")
        self.assertEqual(len(provider.calls), 1)
        self.assertEqual(market.notes, [])

    def test_a_change_just_above_one_percent_refetches(self):
        self.store.save_prices("fake:ALPHA", constant(FIRST, TODAY - timedelta(days=20), 100.0), "2026-10-01")
        provider = ScriptedProvider(constant(FIRST, TODAY, 101.01))  # 1.01% on every overlapping date
        market = self.market(provider)
        market.history("ALPHA")
        self.assertEqual(len(provider.calls), 2)
        self.assertEqual(len(market.notes), 1)
        self.assertIn("fake:ALPHA", market.notes[0])
        self.assertIn("stored closes changed", market.notes[0])

    def test_only_the_newest_stored_date_differs_does_not_refetch(self):
        rows = closes(FIRST, TODAY - timedelta(days=20), 1.0)
        self.store.save_prices("fake:ALPHA", rows, "2026-10-01")
        newest = rows[-1][0]
        fresh = [(d, 150.0 if d == newest else c) for d, c in closes(FIRST, TODAY, 1.0)]  # intraday price
        provider = ScriptedProvider(fresh)
        self.market(provider).history("ALPHA")
        self.assertEqual(len(provider.calls), 1)

    def test_stored_rows_before_market_start_are_replaced_too(self):
        old = closes(date(2024, 6, 3), TODAY - timedelta(days=20), 2.0)  # older than the 1-year window below
        self.store.save_prices("fake:ALPHA", old, "2026-10-01")
        provider = ScriptedProvider(closes(date(2024, 6, 3), TODAY, 1.0))
        market = self.market(provider, history_years=1)
        self.assertLess(date(2024, 6, 3), market.start)
        market.history("ALPHA")
        got = self.stored()
        self.assertEqual(got[0], ("2024-06-03", closes(date(2024, 6, 3), TODAY, 1.0)[0][1]))
        self.assertEqual(len(got), len(closes(date(2024, 6, 3), TODAY, 1.0)))

    def test_accepted_series_is_never_fetched(self):
        self.store.save_prices("fake:ALPHA", closes(FIRST, TODAY - timedelta(days=20), 2.0), "2026-10-01")
        self.store.price_status_accept("fake:ALPHA", NO_DATA, "2026-10-01")
        provider = ScriptedProvider(closes(FIRST, TODAY, 1.0))
        market = self.market(provider)
        market.history("ALPHA")
        self.assertEqual(provider.calls, [])
        self.assertEqual(market.refetch("ALPHA"), "accepted")
        self.assertEqual(provider.calls, [])

    def test_rate_series_with_a_large_change_is_not_refetched(self):
        self.store.save_prices("TEST:RATE", [("2026-10-01", 2.0)], "2026-10-01")
        calls = []

        def rate_source(start):
            calls.append(start)
            return [("2026-10-01", 3.0), ("2026-10-02", 3.0)]

        with mock.patch.dict(marketdata.RATE_SOURCES, {"TEST:RATE": rate_source}):
            self.market(ScriptedProvider([])).rate("TEST:RATE")
        self.assertEqual(len(calls), 1)
        self.assertEqual(self.store.prices("TEST:RATE"), [("2026-10-01", 3.0), ("2026-10-02", 3.0)])


class FailedFullRefetchTests(StoreFixture):
    """The full re-fetch fails: the stored rows stay exactly as they were, the reason is recorded, and a later run
    repairs the series (#162)."""

    def setUp(self):
        super().setUp()
        self.old = closes(FIRST, TODAY - timedelta(days=20), 2.0)
        self.store.save_prices("fake:ALPHA", self.old, "2026-10-01")

    def assert_kept_and_flagged(self, plan, late_from=None):
        provider = ScriptedProvider(closes(FIRST, TODAY, 1.0), plan=["ok", *plan], late_from=late_from)
        market = self.market(provider)
        market.history("ALPHA")
        self.assertEqual(self.stored(), self.old, "the stored rows changed or new days were added")
        status = self.store.price_status_rows()["fake:ALPHA"]
        self.assertTrue(status["reason"].startswith("split check: "), status["reason"])
        self.assertFalse(status["accepted"])
        return provider

    def test_provider_error_keeps_the_rows_and_records_the_reason(self):
        provider = self.assert_kept_and_flagged(["raise"])
        self.assertEqual(len(provider.calls), 2)

    def test_empty_result_keeps_the_rows_and_records_the_reason(self):
        self.assert_kept_and_flagged(["empty"])

    def test_an_unexpected_error_keeps_the_rows_and_records_the_reason(self):
        self.assert_kept_and_flagged(["crash"])
        self.assertIn("ValueError: bad response", self.store.price_status_rows()["fake:ALPHA"]["reason"])

    def test_result_starting_too_late_keeps_the_rows_and_records_the_reason(self):
        self.assert_kept_and_flagged(["late"], late_from=FIRST + timedelta(days=11))

    def test_a_later_run_repairs_the_series_and_clears_the_reason(self):
        self.assert_kept_and_flagged(["raise"])
        provider = ScriptedProvider(closes(FIRST, TODAY, 1.0))
        self.market(provider, today=TODAY + timedelta(days=1)).history("ALPHA")  # a later run, not the same day
        self.assertEqual(self.stored(), closes(FIRST, TODAY, 1.0))
        self.assertNotIn("fake:ALPHA", self.store.price_status_rows())


class RefetchCommandTests(StoreFixture):
    """`history refetch <ISIN or name>` and `history refetch --all` (#162)."""

    def agent(self, provider):
        market = self.market(provider)
        return Agent(self.cfg, self.store, market, None, datetime(2026, 11, 5, 18, 0))

    def add_stock(self, isin, symbol, name, rows):
        backfill.watchlist_add(self.store, isin, symbol, name, TODAY)
        self.store.save_prices(f"fake:{symbol}", rows, "2026-10-01")

    def test_refetch_by_isin_and_by_name_fetches_one_series(self):
        self.add_stock(ISIN_A, "ALPHA", "Alpha AG", closes(FIRST, TODAY, 2.0))
        provider = ScriptedProvider(closes(FIRST, TODAY, 1.0))
        agent = self.agent(provider)
        self.assertEqual(backfill.refetch(agent, ISIN_A, True), ("Alpha AG", "fetched"))
        self.assertEqual(self.stored("fake:ALPHA"), closes(FIRST, TODAY, 1.0))
        self.add_stock(ISIN_BETA, "BETA", "Beta AG", closes(FIRST, TODAY, 2.0))
        self.assertEqual(backfill.refetch(agent, "Beta AG", True), ("Beta AG", "fetched"))
        self.assertEqual(self.stored("fake:BETA"), closes(FIRST, TODAY, 1.0))

    def test_single_refetch_without_apply_makes_no_call_and_no_write(self):
        self.add_stock(ISIN_A, "ALPHA", "Alpha AG", closes(FIRST, TODAY, 2.0))
        provider = ScriptedProvider(closes(FIRST, TODAY, 1.0))
        before = (self.stored("fake:ALPHA"), self.store.fetched_on("fake:ALPHA"), self.store.price_status_rows())
        name, outcome = backfill.refetch(self.agent(provider), ISIN_A)  # no apply
        self.assertEqual(name, "Alpha AG")
        self.assertIn("dry run", outcome)
        self.assertEqual(provider.calls, [])
        after = (self.stored("fake:ALPHA"), self.store.fetched_on("fake:ALPHA"), self.store.price_status_rows())
        self.assertEqual(before, after)
        self.assertFalse((self.cfg.reports_dir / backfill.FILE_NAME).exists())

    def test_single_dry_run_names_the_accepted_and_empty_series_as_skipped(self):
        self.add_stock(ISIN_A, "ALPHA", "Alpha AG", closes(FIRST, TODAY, 2.0))
        self.store.price_status_accept("fake:ALPHA", NO_DATA, "2026-10-01")
        backfill.watchlist_add(self.store, ISIN_BETA, "BETA", "Beta AG", TODAY)  # on the list, no stored prices
        provider = ScriptedProvider(closes(FIRST, TODAY, 1.0))
        agent = self.agent(provider)
        before = (self.stored("fake:ALPHA"), self.store.price_status_rows())
        _, accepted = backfill.refetch(agent, ISIN_A)
        _, empty = backfill.refetch(agent, ISIN_BETA)
        self.assertIn("skipped", accepted)
        self.assertIn("never re-fetched", accepted)
        self.assertIn("skipped", empty)
        self.assertIn("no stored prices", empty)
        self.assertNotIn("would re-fetch", accepted + empty)
        self.assertEqual(provider.calls, [])
        self.assertEqual(before, (self.stored("fake:ALPHA"), self.store.price_status_rows()))

    def test_henkel_does_not_refetch_henkel_vz(self):
        self.add_stock(ISIN_HENKEL, "HEN", "Henkel", closes(FIRST, TODAY, 2.0))
        self.add_stock(ISIN_HENKEL_VZ, "HVZ", "Henkel Vz", closes(FIRST, TODAY, 2.0))
        provider = ScriptedProvider(closes(FIRST, TODAY, 1.0))
        backfill.refetch(self.agent(provider), "Henkel", True)
        self.assertEqual([symbol for symbol, _ in provider.calls], ["HEN"])
        self.assertEqual(self.stored("fake:HVZ"), closes(FIRST, TODAY, 2.0))

    def test_refetch_all_dry_run_makes_no_call_and_no_write(self):
        self.store.save_prices("fake:ALPHA", closes(FIRST, TODAY, 2.0), "2026-10-01")
        self.store.save_prices("fake:GAMMA", closes(FIRST, TODAY, 2.0), "2026-10-01")
        self.store.save_prices("TEST:RATE", [("2026-10-01", 2.0)], "2026-10-01")
        self.store.price_status_accept("fake:GAMMA", NO_DATA, "2026-10-01")
        before = (self.store.prices("fake:ALPHA"), self.store.fetched_on("fake:ALPHA"),
                  self.store.price_status_rows())
        provider = ScriptedProvider(closes(FIRST, TODAY, 1.0))
        res = backfill.refetch_all(self.agent(provider), apply=False)
        self.assertTrue(res["dry_run"])
        self.assertEqual(res["would_fetch"], ["ALPHA"])
        self.assertEqual(res["accepted"], ["GAMMA"])
        self.assertEqual(provider.calls, [])
        after = (self.store.prices("fake:ALPHA"), self.store.fetched_on("fake:ALPHA"),
                 self.store.price_status_rows())
        self.assertEqual(before, after)

    def test_refetch_all_apply_names_the_kept_series_and_keeps_an_untracked_flag(self):
        self.store.save_prices("fake:ALPHA", closes(FIRST, TODAY, 2.0), "2026-10-01")  # not on the backfill list
        self.store.save_prices("fake:GAMMA", closes(FIRST, TODAY, 2.0), "2026-10-01")
        self.store.price_status_accept("fake:GAMMA", NO_DATA, "2026-10-01")
        provider = ScriptedProvider(closes(FIRST, TODAY, 1.0), plan=["raise"])
        res = backfill.refetch_all(self.agent(provider), apply=True)
        self.assertEqual(res["counts"], {"kept": 1})
        self.assertEqual(res["accepted"], ["GAMMA"])
        self.assertEqual(res["kept"], {"ALPHA": "split check: full re-fetch failed: provider down"})
        self.assertEqual(self.stored("fake:ALPHA"), closes(FIRST, TODAY, 2.0))
        self.assertEqual(self.store.price_status_rows()["fake:ALPHA"]["reason"],
                         "split check: full re-fetch failed: provider down")  # write_no_data did not drop it

    def test_refetch_all_with_apply_skips_accepted_and_rate_series(self):
        self.store.save_prices("fake:ALPHA", closes(FIRST, TODAY, 2.0), "2026-10-01")
        self.store.save_prices("fake:GAMMA", closes(FIRST, TODAY, 2.0), "2026-10-01")
        self.store.save_prices("TEST:RATE", [("2026-10-01", 2.0)], "2026-10-01")
        self.store.price_status_accept("fake:GAMMA", NO_DATA, "2026-10-01")
        provider = ScriptedProvider(closes(FIRST, TODAY, 1.0))
        res = backfill.refetch_all(self.agent(provider), apply=True)
        self.assertEqual([symbol for symbol, _ in provider.calls], ["ALPHA"])
        self.assertEqual(res["counts"], {"fetched": 1})
        self.assertEqual(self.stored("fake:ALPHA"), closes(FIRST, TODAY, 1.0))
        self.assertEqual(self.stored("fake:GAMMA"), closes(FIRST, TODAY, 2.0))


class HandoffNotesTests(StoreFixture):
    """An automatic re-fetch while `prepare` builds its context is named in the hand-off manifest (#162, criterion 8)."""

    def test_an_automatic_refetch_during_prepare_is_named_in_the_manifest(self):
        self.cfg.ai_mode = "handoff"
        self.store.save_prices("fake:ALPHA", closes(FIRST, TODAY - timedelta(days=20), 2.0), "2026-10-01")
        agent = Agent(self.cfg, self.store, self.market(ScriptedProvider(closes(FIRST, TODAY, 1.0))), None,
                      datetime(2026, 11, 5, 18, 0))
        real_context = Agent.context

        def context_after_the_split_check(this, *args, **kwargs):
            this.market.history("ALPHA")  # the automatic split check runs while the context is built
            return real_context(this, *args, **kwargs)

        def fixed_rate(value):  # generated monthly rates: prepare must not reach FRED, Bundesbank or ECB
            return lambda start: [(f"{y}-{m:02d}-01", value) for y in (2024, 2025, 2026) for m in range(1, 13)]

        rates = {"FRED:DGS10": fixed_rate(4.5), "FRED:DGS1": fixed_rate(4.0),
                 "BBK:UMLAUFRENDITE": fixed_rate(3.0), "ECB:EURIBOR12M": fixed_rate(2.5)}
        with mock.patch.dict(marketdata.RATE_SOURCES, rates), \
             mock.patch.object(Agent, "context", context_after_the_split_check):
            manifest = agent.prepare(self.cfg.data_dir / "handoff")
        self.assertEqual(self.stored(), closes(FIRST, TODAY, 1.0))
        self.assertIn("full re-fetch of fake:ALPHA (stored closes changed: split or similar)", manifest["notes"])


if __name__ == "__main__":
    unittest.main()
