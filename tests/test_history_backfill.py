"""History backfill (#154). Generated data only: a fake provider that counts its calls, a temporary SQLite file,
no network, and no path under data/agent.db or /mnt/boersen_agent."""
import json
import sqlite3
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import date, datetime, timedelta
from io import StringIO
from pathlib import Path
from unittest import mock

from boersen_agent import agent as agent_mod
from boersen_agent import backfill, cli, config, marketdata
from boersen_agent.agent import Agent
from boersen_agent.marketdata import CSVProvider, DataError, Market, Match, Provider
from boersen_agent.newsletter import name_key
from boersen_agent.store import Store
from tests.helpers import write_csv
from tests.test_agent import AgentFixture, issue, rates

END = date(2026, 11, 5)


def series_between(start: date, end: date, f=lambda i: 100.0 + i * 0.01):
    """Business days from start to end (inclusive), value f(i) with i=0 at start."""
    out, d, i = [], start, 0
    while d <= end:
        if d.weekday() < 5:
            out.append((d.isoformat(), float(f(i))))
            i += 1
        d += timedelta(days=1)
    return out


class FakeProvider(Provider):
    """Returns fixed series, raises DataError for chosen symbols, returns nothing for `empty`. Symbols that
    are not configured fall back to the CSV folder (when given) and otherwise return nothing. Counts calls."""
    name = "fake"

    def __init__(self, series=None, errors=None, empty=(), csvdir=None, hits=None):
        self.series = dict(series or {})
        self.errors = dict(errors or {})
        self.empty = set(empty)
        self.csv = CSVProvider(csvdir) if csvdir else None
        self.hits = dict(hits or {})  # query -> symbol the provider knows for that name
        self.calls: list[tuple[str, str]] = []
        self.searches: list[str] = []

    def search(self, query):
        self.searches.append(query)
        symbol = self.hits.get(query)
        return [Match(symbol, query, "FAKE", "EUR")] if symbol else []

    def history(self, symbol, start):
        self.calls.append((symbol, start.isoformat()))
        if symbol in self.errors:
            raise DataError(self.errors[symbol])
        if symbol in self.series:
            return [p for p in self.series[symbol] if p[0] >= start.isoformat()]
        if symbol in self.empty or self.csv is None or not self.csv._file(symbol).exists():
            return []
        return self.csv.history(symbol, start)

    def quote(self, symbol):
        if self.csv is None:
            raise DataError(f"fake: no quote for {symbol}")
        return self.csv.quote(symbol)

    def calls_for(self, symbol):
        return [c for c in self.calls if c[0] == symbol]


def universe_rows(names):
    return [{"list": "CH", "list_rank": i + 1, "name": n, "rs": 100.0, "ht": "T", "kuv": 1.0, "kbv": 1.0}
            for i, n in enumerate(names)]


class BackfillBase(unittest.TestCase):
    """Temp folder, one store, a fake provider, and an agent. The universe of the latest issue is set per test."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.cfg = config.load(None)
        self.cfg.data_dir, self.cfg.reports_dir, self.cfg.provider = root / "data", root / "reports", "fake"
        self.cfg.ai_enabled = False
        self.store = Store(self.cfg.db_path)
        self.provider = FakeProvider(series={"ALPHA": series_between(date(2023, 1, 1), END)})
        self.market = Market(self.store, self.provider, 3, today=END)
        self.agent = Agent(self.cfg, self.store, self.market, None, datetime(2026, 11, 5, 18, 0))

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def set_universe(self, names, symbols=None):
        iss = issue()
        iss.universe = universe_rows(names)
        self.store.save_issue(iss, None, "2026-11-05T18:00:00")
        for name, sym in (symbols or {}).items():
            self.store.set_name_symbol(name_key(name), name, sym, "user", True)

    def add_holding(self, isin, symbol, name, asset="stock", quantity=10.0):
        self.store.add_transaction(date="2026-01-05", kind="initial", isin=isin, symbol=symbol, name=name,
                                   quantity=quantity, price=50.0, currency="EUR", asset=asset)

    def count(self, table):
        return self.store.db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]


class DryRunTests(BackfillBase):
    def test_dry_run_makes_no_provider_call_and_no_write(self):
        self.set_universe(["Alpha AG", "Beta AG"], {"Alpha AG": "ALPHA"})
        self.provider.calls.clear()
        prices_before = self.count("prices")
        counts = backfill.dry_run(self.agent)
        self.assertEqual(self.provider.calls, [])
        self.assertEqual(counts, {"would fetch": 1, "no symbol": 1})
        self.assertEqual(self.count("prices"), prices_before)
        self.assertEqual(self.count("fetch_log"), 0)
        self.assertEqual(self.count("price_status"), 0)
        self.assertFalse((self.cfg.reports_dir / backfill.FILE_NAME).exists())

    def test_dry_run_reports_complete_series_without_fetching_them(self):
        self.set_universe(["Alpha AG"], {"Alpha AG": "ALPHA"})
        backfill.apply(self.agent)
        self.provider.calls.clear()
        self.assertEqual(backfill.dry_run(self.agent), {"complete": 1})
        self.assertEqual(self.provider.calls, [])


class ApplyTests(BackfillBase):
    def test_apply_fetches_from_market_start_and_writes_series_with_fetch_log(self):
        self.set_universe(["Alpha AG", "Beta AG"], {"Alpha AG": "ALPHA"})
        result = backfill.apply(self.agent)
        self.assertEqual(result["counts"], {"fetched": 1, "no symbol": 1})
        self.assertEqual(self.provider.calls_for("ALPHA"), [("ALPHA", self.market.start.isoformat())])
        stored = self.store.prices("fake:ALPHA")
        # the provider's first trading day on or after the start, never earlier than the start
        self.assertGreaterEqual(stored[0][0], self.market.start.isoformat())
        self.assertLessEqual(stored[0][0], (self.market.start + timedelta(days=10)).isoformat())
        self.assertEqual(self.store.fetched_on("fake:ALPHA"), END.isoformat())

    def test_second_apply_makes_no_call_for_complete_series(self):
        self.set_universe(["Alpha AG"], {"Alpha AG": "ALPHA"})
        backfill.apply(self.agent)
        self.provider.calls.clear()
        result = backfill.apply(self.agent)
        self.assertEqual(self.provider.calls, [])
        self.assertEqual(result["counts"], {"complete": 1})

    def test_a_stock_with_no_symbol_is_recorded_and_skipped(self):
        self.set_universe(["Beta AG"])
        backfill.apply(self.agent)
        self.assertEqual(self.provider.calls, [])
        rows = self.store.price_status_rows()
        self.assertEqual(rows["nosymbol:name:" + name_key("Beta AG")]["reason"], "no symbol set")

    def test_one_failing_series_does_not_stop_the_rest(self):
        self.provider.errors["GAMMA"] = "yahoo: no data for GAMMA"
        self.provider.series["DELTA"] = series_between(date(2023, 1, 1), END)
        self.set_universe(["Gamma AG", "Alpha AG", "Delta AG"],
                          {"Gamma AG": "GAMMA", "Alpha AG": "ALPHA", "Delta AG": "DELTA"})
        result = backfill.apply(self.agent)
        self.assertEqual(result["counts"], {"error": 1, "fetched": 2})
        rows = self.store.price_status_rows()
        self.assertEqual(rows["fake:GAMMA"]["reason"], "provider error: yahoo: no data for GAMMA")
        self.assertTrue(self.store.prices("fake:DELTA"))
        self.assertTrue(self.store.prices("fake:ALPHA"))

    def test_changing_history_years_from_1_to_3_extends_the_series(self):
        self.provider.series["ALPHA"] = series_between(date(2022, 6, 1), END)
        self.set_universe(["Alpha AG"], {"Alpha AG": "ALPHA"})
        one_year = Market(self.store, self.provider, 1, today=END)
        self.assertEqual(one_year.backfill("ALPHA"), "fetched")
        first_short = self.store.prices("fake:ALPHA")[0][0]
        three_years = Market(self.store, self.provider, 3, today=END)
        self.assertEqual(three_years.backfill("ALPHA"), "fetched")
        first_long = self.store.prices("fake:ALPHA")[0][0]
        self.assertLess(first_long, first_short)
        self.assertEqual(self.provider.calls_for("ALPHA")[-1], ("ALPHA", three_years.start.isoformat()))


class AutomaticPathTests(BackfillBase):
    def test_auto_backfill_fetches_only_series_without_prices(self):
        self.provider.series["BETA"] = series_between(date(2023, 1, 1), END)
        self.set_universe(["Alpha AG", "Beta AG"], {"Alpha AG": "ALPHA", "Beta AG": "BETA"})
        self.store.save_prices("fake:BETA", [("2026-11-02", 99.0)], "2026-11-02")  # already has a price
        self.provider.calls.clear()
        backfill.auto_backfill(self.agent)
        self.assertEqual([c[0] for c in self.provider.calls], ["ALPHA"])
        self.assertEqual(self.provider.calls[0][1], self.market.start.isoformat())

    def test_a_new_newsletter_stock_without_a_symbol_is_listed_and_does_not_stop_the_run(self):
        self.set_universe(["Alpha AG", "Omega AG"], {"Alpha AG": "ALPHA"})
        backfill.auto_backfill(self.agent)  # must not raise
        self.assertEqual(self.provider.calls_for("ALPHA")[0][1], self.market.start.isoformat())
        text = (self.cfg.reports_dir / backfill.FILE_NAME).read_text(encoding="utf-8")
        self.assertIn("| Omega AG | no ISIN | no symbol set |", text)


class BackfillListTests(BackfillBase):
    def test_watchlist_stock_appears_in_the_next_backfill_list(self):
        backfill.watchlist_add(self.store, "de0005140008", "DBK.DE", "Deutsche Bank", END)
        self.provider.series["DBK.DE"] = series_between(date(2023, 1, 1), END)
        items = backfill.backfill_items(self.agent, lookup=False)
        self.assertEqual([(i.isin, i.symbol, i.source) for i in items], [("DE0005140008", "DBK.DE", "watchlist")])
        backfill.apply(self.agent)
        self.assertTrue(self.provider.calls_for("DBK.DE"))

    def test_config_stock_is_in_the_backfill_list(self):
        self.cfg.market_stocks = [{"isin": "DE0005140008", "symbol": "DBK.DE", "name": "Deutsche Bank"}]
        items = backfill.backfill_items(self.agent, lookup=False)
        self.assertEqual([i.source for i in items], ["config"])

    def test_holding_outside_the_universe_is_in_the_backfill_list(self):
        self.set_universe(["Alpha AG"], {"Alpha AG": "ALPHA"})
        self.add_holding("CH0000000017", "TW.SW", "Testwerk")
        items = {i.name: i for i in backfill.backfill_items(self.agent, lookup=False)}
        self.assertEqual(set(items), {"Alpha AG", "Testwerk"})
        self.assertEqual(items["Testwerk"].source, "holding")

    def test_a_fund_holding_is_not_in_the_backfill_list(self):
        self.add_holding("LU0288759672", "WZF2.F", "BS Best", asset="fund")
        self.assertEqual(backfill.backfill_items(self.agent, lookup=False), [])
        self.assertEqual([i.name for i in backfill.tracked_items(self.agent, lookup=False)], ["BS Best"])

    def test_symbols_set_still_works(self):
        self.add_holding("CH0000000017", None, "Testwerk")
        self.store.set_symbol("CH0000000017", "TW.SW", "Testwerk", "CHF", "user", True)
        self.assertEqual(self.agent.symbol_for("CH0000000017", "Testwerk", lookup=False)[0], "TW.SW")

    def test_dropped_stock_leaves_the_backfill_list(self):
        self.set_universe(["Alpha AG", "Beta AG"], {"Alpha AG": "ALPHA"})
        backfill.drop(self.agent, "Beta AG")
        self.assertEqual([i.name for i in backfill.backfill_items(self.agent, lookup=False)], ["Alpha AG"])


class LookupBudgetTests(BackfillBase):
    """The backfill's own search allowance and the per-run miss cache (#154 review, round 1)."""

    def test_a_name_the_provider_knows_on_the_30th_lookup_is_still_found(self):
        # 30 unresolved names with distinct keys (name_key drops digits, so no numbers here): more than LOOKUP_BUDGET
        names = [f"Werk {chr(97 + i // 26)}{chr(97 + i % 26)}x AG" for i in range(30)]
        self.cfg.auto_lookup = True
        self.provider.hits = {names[-1]: "LATE"}
        self.provider.series["LATE"] = series_between(date(2023, 1, 1), END)
        self.set_universe(names)
        result = backfill.apply(self.agent)
        self.assertEqual(len(self.provider.searches), 30)  # every name searched once
        self.assertEqual(result["counts"], {"fetched": 1, "no symbol": 29})
        self.assertEqual(self.store.symbol_for_name(name_key(names[-1]))["symbol"], "LATE")
        self.assertTrue(self.store.prices("fake:LATE"))

    def test_a_name_without_a_match_is_searched_once_per_run(self):
        self.cfg.auto_lookup = True
        self.set_universe(["Omega AG"])
        backfill.apply(self.agent)
        backfill.apply(self.agent)
        self.assertEqual(self.provider.searches, ["Omega AG"])

    def test_a_fund_without_a_symbol_is_not_recorded_or_listed_by_apply(self):
        self.add_holding("LU0288759672", None, "BS Best", asset="fund")
        backfill.apply(self.agent)
        self.assertEqual(self.store.price_status_rows(), {})
        text = (self.cfg.reports_dir / backfill.FILE_NAME).read_text(encoding="utf-8")
        self.assertNotIn("BS Best", text)

    def test_watchlist_rejects_an_isin_with_a_wrong_check_digit(self):
        with self.assertRaisesRegex(ValueError, "not a valid ISIN"):
            backfill.watchlist_add(self.store, "DE0005140001", "DBK.DE", "Deutsche Bank", END)
        self.assertEqual(self.count("watchlist"), 0)


class DailyRunHelpers:
    """The daily run with generated data: the fake provider (S1, S2 series) and run_day, which runs Agent.run
    with a patched newsletter PDF. Mixed into test classes that extend AgentFixture."""

    def setUp(self):
        super().setUp()
        self.cfg.ai_enabled = False
        self.cfg.upload_reports = False
        self.cfg.provider = "fake"
        csvdir = self.cfg.data_dir / "csv"
        self.provider = FakeProvider(
            series={"S1": series_between(date(2023, 1, 1), END), "S2": series_between(date(2023, 1, 1), END)},
            csvdir=csvdir)
        self.market = Market(self.store, self.provider, 3, today=END)

    def run_day(self, docs, issues_for_parse, now):
        class Docs:
            def list_correspondents(self):
                return [{"id": 9, "name": "Börsen Signale"}]

            def iter_documents(self, **kw):
                return iter([{"id": i, "created": c} for i, c in docs])

            def download_document(self, doc_id, dest, original=False):
                Path(dest).write_bytes(b"%PDF-fake")
                return Path(dest)

        def make(names, number, when):
            iss = issue(number=number, when=when)
            iss.universe = universe_rows(names)
            return iss

        with mock.patch.dict(marketdata.RATE_SOURCES, rates()), \
             mock.patch.object(agent_mod, "parse_pdf", side_effect=[make(*x) for x in issues_for_parse]), \
             mock.patch.object(Agent, "biweekly", autospec=True, side_effect=lambda self, *a, **k: Path("x.pdf")) as bw:
            a = Agent(self.cfg, self.store, self.market, Docs(), now)
            paths = a.run()
        return paths, bw


class FakeEnvironmentRun(DailyRunHelpers, AgentFixture):
    """Two newsletter issues (A, then B with a new stock S2)."""

    def test_new_newsletter_stock_gets_history_on_the_next_daily_run(self):
        self.store.set_name_symbol(name_key("S1 AG"), "S1 AG", "S1", "user", True)
        self.store.set_name_symbol(name_key("S2 AG"), "S2 AG", "S2", "user", True)
        self.provider.calls.clear()
        # run 1: issue A (universe S1 only)
        self.run_day([(1, "2026-10-26")], [(["S1 AG"], 22, "2026-10-26")], datetime(2026, 11, 5, 18, 0))
        self.assertEqual(self.provider.calls_for("S1"), [("S1", self.market.start.isoformat())])
        self.provider.calls.clear()
        # run 2: issue B adds S2; S1 already has its history and must not be fetched again by the backfill path
        self.run_day([(1, "2026-10-26"), (2, "2026-11-09")], [(["S1 AG", "S2 AG"], 23, "2026-11-09")],
                     datetime(2026, 11, 9, 18, 0))
        s2 = self.provider.calls_for("S2")
        self.assertEqual(s2[0][1], self.market.start.isoformat())
        self.assertEqual(self.provider.calls_for("S1"), [])

    def test_a_new_stock_without_a_symbol_is_listed_and_the_run_still_writes_reports(self):
        self.store.set_name_symbol(name_key("S1 AG"), "S1 AG", "S1", "user", True)
        self.run_day([(1, "2026-10-26")], [(["S1 AG"], 22, "2026-10-26")], datetime(2026, 11, 5, 18, 0))
        paths, _ = self.run_day([(1, "2026-10-26"), (2, "2026-11-09")],
                                [(["S1 AG", "Omega AG"], 23, "2026-11-09")], datetime(2026, 11, 9, 18, 0))
        self.assertTrue(paths)
        text = (self.cfg.reports_dir / backfill.FILE_NAME).read_text(encoding="utf-8")
        self.assertIn("| Omega AG | no ISIN | no symbol set |", text)



class DailyRefreshTests(DailyRunHelpers, AgentFixture):
    """The daily run refreshes every stock on the backfill list (#154 owner decision). Generated data only."""

    def setUp(self):
        super().setUp()  # the mixin: fake provider with S1 and S2, the market, and run_day

    def daily_only(self, now):
        """A daily run with no new newsletter issue, so only the daily path (not auto_backfill) can fetch."""
        with mock.patch.dict(marketdata.RATE_SOURCES, rates()):
            return Agent(self.cfg, self.store, self.market, None, now).daily()

    def watch_s1_and_s2(self):
        # Two valid ISINs on the watchlist. No holding and no newsletter issue asks for either: only the list does.
        backfill.watchlist_add(self.store, "IE00BF0M2Z96", "S1", None, END)
        backfill.watchlist_add(self.store, "DE0005140008", "S2", None, END)

    def test_daily_run_fetches_each_listed_stock_once_then_not_again_the_same_day(self):
        self.watch_s1_and_s2()
        self.provider.calls.clear()
        self.daily_only(datetime(2026, 11, 5, 18, 0))
        self.assertEqual(self.provider.calls_for("S2"), [("S2", self.market.start.isoformat())])
        self.assertEqual(len(self.provider.calls_for("S1")), 1)
        self.assertEqual(self.store.fetched_on("fake:S2"), END.isoformat())
        self.provider.calls.clear()
        self.daily_only(datetime(2026, 11, 5, 21, 0))
        self.assertEqual(self.provider.calls, [])  # same day: fetch_log skip, no provider call for either stock

    def test_a_provider_error_on_one_listed_stock_does_not_stop_the_daily_run(self):
        self.watch_s1_and_s2()
        self.provider.errors["S2"] = "yahoo: no data for S2"
        path = self.daily_only(datetime(2026, 11, 5, 18, 0))
        self.assertTrue(path.exists())  # the run finished and wrote its outputs
        self.assertTrue(self.store.prices("fake:S1"))
        rows = self.store.price_status_rows()
        self.assertEqual(rows["fake:S2"]["reason"], "provider error: yahoo: no data for S2")
        text = (self.cfg.reports_dir / backfill.FILE_NAME).read_text(encoding="utf-8")
        self.assertIn("provider error: yahoo: no data for S2", text)

    def test_an_unexpected_exception_on_one_listed_stock_does_not_stop_the_refresh(self):
        self.watch_s1_and_s2()
        real = self.provider.history

        def flaky(symbol, start):
            if symbol == "S2":
                raise RuntimeError("connection reset")
            return real(symbol, start)

        with mock.patch.object(self.provider, "history", side_effect=flaky):
            backfill.refresh_daily(self.agent_for_refresh())
        self.assertTrue(self.store.prices("fake:S1"))
        self.assertEqual(self.store.price_status_rows()["fake:S2"]["reason"], "provider error: connection reset")

    def test_a_dropped_held_stock_is_still_priced_by_the_daily_run(self):
        self.store.add_transaction(date="2026-01-05", kind="initial", isin="IE00BF0M2Z96", symbol="S2",
                                   name="Held AG", quantity=10.0, price=50.0, currency="EUR", asset="stock")
        self.assertIn("S2", [i.symbol for i in backfill.backfill_items(self.agent_for_refresh(), lookup=False)])
        self.store.history_drop("IE00BF0M2Z96", END.isoformat())  # what `history drop` writes
        self.assertNotIn("S2", [i.symbol for i in backfill.backfill_items(self.agent_for_refresh(), lookup=False)])
        self.provider.calls.clear()
        self.daily_only(datetime(2026, 11, 5, 18, 0))
        self.assertTrue(self.provider.calls_for("S2"))  # off the backfill list, but the holding is still priced

    def agent_for_refresh(self):
        return Agent(self.cfg, self.store, self.market, None, datetime(2026, 11, 5, 18, 0))


if __name__ == "__main__":
    unittest.main()
