"""The no-data list (#154): the file, `history missing`, symbols set, drop, accept, and the daily run.
Generated data only: CSV folders in a temp dir, a temp config.toml, no network, no data/agent.db."""
import contextlib
import io
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

from boersen_agent import backfill, cli, config
from boersen_agent.marketdata import NO_DATA, CSVProvider, Market
from boersen_agent.newsletter import name_key
from boersen_agent.store import Store
from tests.helpers import write_csv
from tests.test_agent import AgentFixture, issue


def business_days(start: date, end: date, f=lambda i: 100.0 + i * 0.01):
    out, d, i = [], start, 0
    while d <= end:
        if d.weekday() < 5:
            out.append((d.isoformat(), float(f(i))))
            i += 1
        d += timedelta(days=1)
    return out


def universe_rows(names):
    return [{"list": "CH", "list_rank": i + 1, "name": n, "rs": 100.0, "ht": "T", "kuv": 1.0, "kbv": 1.0}
            for i, n in enumerate(names)]


class NoDataCliBase(unittest.TestCase):
    """A temp config (csv provider) with a universe of four stocks: one healthy, one without a symbol, one with a
    symbol but no data, and one with a symbol whose file is missing (a provider error)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.csvdir = self.root / "data" / "csv"
        self.csvdir.mkdir(parents=True)
        self.config = self.root / "config.toml"
        self.config.write_text('[paths]\ndata_dir = "data"\nreports_dir = "reports"\n'
                               '[market]\nprovider = "csv"\nhistory_years = 3\n', encoding="utf-8")
        self.cfg = config.load(str(self.config))
        self.store = Store(self.cfg.db_path)
        self.addCleanup(self.store.close)
        today = date.today()
        write_csv(self.csvdir, "GOOD", business_days(today - timedelta(days=1500), today))
        write_csv(self.csvdir, "EMPTY", business_days(date(2019, 1, 2), date(2020, 1, 31)))  # all before the start
        iss = issue()
        iss.universe = universe_rows(["Good AG", "Nosym AG", "Empty AG", "Broken AG"])
        self.store.save_issue(iss, None, "2026-11-05T18:00:00")
        self.store.set_name_symbol(name_key("Good AG"), "Good AG", "GOOD", "user", True)
        self.store.set_name_symbol(name_key("Empty AG"), "Empty AG", "EMPTY", "user", True)
        self.store.set_name_symbol(name_key("Broken AG"), "Broken AG", "MISSING", "user", True)

    def tearDown(self):
        self.tmp.cleanup()

    def cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(["--config", str(self.config), *argv])
        self.assertEqual(code, 0, err.getvalue())
        return out.getvalue()

    def file_text(self) -> str:
        return (self.cfg.reports_dir / backfill.FILE_NAME).read_text(encoding="utf-8")

    def add_fund_holding(self):
        self.store.add_transaction(date="2026-01-05", kind="initial", isin="LU0288759672", symbol=None,
                                   name="BS Best", quantity=10.0, price=50.0, currency="EUR", asset="fund")
        self.store.set_symbol("LU0288759672", "FUND.F", "BS Best", "EUR", "user", True)

    def ask_for_fund(self):
        """A run asks for the fund's price, which is what puts a fund on the list."""
        Market(self.store, CSVProvider(self.csvdir), 3).history("FUND.F")


class NoDataListTests(NoDataCliBase):
    def test_list_shows_the_unpriced_stocks_and_the_fund_but_not_the_healthy_stock(self):
        self.add_fund_holding()
        self.ask_for_fund()
        self.cli("history", "backfill", "--apply")
        self.cli("history", "missing")
        text = self.file_text()
        stocks, funds = text.split("## Funds")[0], text.split("## Funds")[1].split("## Accepted")[0]
        self.assertIn("| Nosym AG | no ISIN | no symbol set |", stocks)
        self.assertIn(f"| Empty AG | EMPTY | {NO_DATA} |", stocks)
        self.assertIn("| Broken AG | MISSING | provider error: csv: no file for MISSING |", stocks)
        self.assertNotIn("Good AG", text)
        self.assertIn("| BS Best | LU0288759672 | provider error: csv: no file for FUND.F |", funds)
        self.assertNotIn("BS Best", stocks)

    def test_history_missing_prints_the_file(self):
        self.cli("history", "backfill", "--apply")
        printed = self.cli("history", "missing")
        self.assertEqual(printed, self.file_text() + "\n")

    def test_symbols_set_and_a_successful_fetch_remove_the_row(self):
        self.cli("history", "backfill", "--apply")
        self.assertIn("| Nosym AG |", self.file_text())
        write_csv(self.csvdir, "NOSYM", business_days(date.today() - timedelta(days=1500), date.today()))
        self.cli("symbols", "set", "Nosym AG", "NOSYM")
        out = self.cli("history", "backfill", "--apply")
        self.assertIn("fetched 1, already complete 1, no data 1, errors 1", out)  # NOSYM fetched; GOOD was complete
        self.assertTrue(self.store.prices("csv:NOSYM"))
        self.assertNotIn("Nosym AG", self.file_text())

    def test_symbols_set_rejects_a_mistyped_isin_and_saves_nothing(self):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(["--config", str(self.config), "symbols", "set", "DE0005140001", "DBK.DE"])
        self.assertEqual(code, 1)
        self.assertIn("not a valid ISIN", err.getvalue())
        self.assertIsNone(self.store.symbol_for_name(name_key("DE0005140001")))
        self.assertIsNone(self.store.symbol_for_isin("DE0005140001"))

    def test_a_bad_isin_in_the_config_is_an_error_line_not_a_traceback(self):
        bad = self.root / "bad.toml"
        bad.write_text(self.config.read_text(encoding="utf-8")
                       + '[[market.stocks]]\nisin = "DE0005140001"\nsymbol = "DBK.DE"\n', encoding="utf-8")
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(["--config", str(bad), "history", "backfill"])
        self.assertEqual(code, 1)
        self.assertIn("error: [[market.stocks]] entry 1: not a valid ISIN", err.getvalue())
        self.assertNotIn("Traceback", err.getvalue())

    def test_history_drop_removes_the_row_and_the_stock_from_the_list(self):
        self.cli("history", "backfill", "--apply")
        self.assertIn("Broken AG", self.file_text())
        self.assertEqual(self.cli("history", "drop", "Broken AG").strip(), "dropped Broken AG")
        self.assertNotIn("Broken AG", self.cli("history", "missing"))
        self.assertNotIn("csv:MISSING", self.store.price_status_rows())
        self.assertNotIn("Broken AG", self.file_text())

    def test_history_accept_moves_the_row_and_a_later_apply_makes_no_call(self):
        self.cli("history", "backfill", "--apply")
        self.cli("history", "accept", "Broken AG")
        text = self.file_text()
        accepted = text.split("## Accepted")[1]
        self.assertIn("| Broken AG | MISSING |", accepted)
        self.assertNotIn("Broken AG", text.split("## Accepted")[0])
        # the file now exists; if the accepted series were retried, the apply would store its prices
        write_csv(self.csvdir, "MISSING", business_days(date.today() - timedelta(days=1500), date.today()))
        out = self.cli("history", "backfill", "--apply")
        self.assertIn("accepted 1", out)
        self.assertEqual(self.store.prices("csv:MISSING"), [])


class DailyRunNoDataTests(AgentFixture):
    """The daily run (through Agent.run) rewrites the file. The fixture's universe has two stocks with no symbol."""

    def test_the_daily_run_rewrites_the_no_data_file(self):
        path = self.cfg.reports_dir / backfill.FILE_NAME
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("stale\n", encoding="utf-8")
        self.run_agent()
        text = path.read_text(encoding="utf-8")
        self.assertNotIn("stale", text)
        self.assertIn("| Kandidat AG | no ISIN | no symbol set |", text)
        self.assertIn("| Teuer AG | no ISIN | no symbol set |", text)
        self.assertNotIn("| Testwerk |", text)  # held, and it has its price file
        self.assertNotIn("Beispiel Corp", text)  # held, with its price file (csv BSP)


if __name__ == "__main__":
    unittest.main()
