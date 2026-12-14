import contextlib
import io
import tempfile
import unittest
from datetime import date
from pathlib import Path

from boersen_agent import cli, config
from boersen_agent.portfolio import holdings, import_csv, record_trade
from boersen_agent.store import Store

CSV = """isin,symbol,name,quantity,avg_price,currency,buy_date
CH0000000017,TW.SW,Testwerk,10,50,CHF,2025-12-05
,BSP,Beispiel Corp,5,100,USD,2026-01-16
,CASH,Cash,1000,1,EUR,
"""


class PortfolioTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / "a.db")
        p = Path(self.tmp.name) / "p.csv"
        p.write_text(CSV)
        self.n = import_csv(self.store, p, date(2026, 11, 5))

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def test_import(self):
        self.assertEqual(self.n, 3)
        hs = {h.key: h for h in holdings(self.store)}
        self.assertEqual(hs["CH0000000017"].quantity, 10)
        self.assertEqual(hs["CASH:EUR"].quantity, 1000)
        self.assertEqual(self.store.symbol_for_isin("CH0000000017")["symbol"], "TW.SW")

    def test_double_import_is_refused(self):
        p = Path(self.tmp.name) / "p.csv"
        with self.assertRaises(ValueError):
            import_csv(self.store, p, date(2026, 11, 5))

    def test_trades_update_cost_and_cash(self):
        record_trade(self.store, "buy", 10, 70, "CHF", date(2026, 11, 5), isin="CH0000000017")
        record_trade(self.store, "sell", 5, 80, "CHF", date(2026, 11, 6), isin="CH0000000017")
        h = {x.key: x for x in holdings(self.store)}["CH0000000017"]
        self.assertEqual(h.quantity, 15)
        self.assertAlmostEqual(h.avg_price, 60)
        self.assertAlmostEqual(h.realized, 100)

    def test_overselling_is_refused(self):
        with self.assertRaises(ValueError):
            record_trade(self.store, "sell", 50, 1, "USD", date(2026, 11, 5), symbol="BSP")

    def test_buy_in_cash_currency_reduces_cash(self):
        record_trade(self.store, "buy", 2, 100, "EUR", date(2026, 11, 5), symbol="XYZ.DE")
        self.assertEqual({x.key: x for x in holdings(self.store)}["CASH:EUR"].quantity, 800)


if __name__ == "__main__":
    unittest.main()


BROKER = ("﻿Bezeichnung;WKN;ISIN;Währung;Einstandskurs;Bestand\r\n"
          "BEISPIEL AG NAMENS-AKTIEN O.N.;123456;DE0000000001;EUR;120,54321;40\r\n"
          "TEST WORLD 1C FUNDS;A1B2C3;IE0000000002;EUR;88,12345;1.250,00\r\n"
          "1,0% BUNDESANLEIHE TEST 15.2.30;999999;DE0000000003;EUR;99,25;25.000,00\r\n")


class BondFeeTests(unittest.TestCase):
    """#189: a bond's fee is money in the trade's currency, so a buy adds fee / 0.01 to its total in percent of
    nominal. The cash, the sale and the stored rows keep their figures; stocks and funds are unchanged."""
    BOND = "XS0000000004"
    BOND_NAME = "1,0% Testanleihe 2030"

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / "a.db")
        self.store.add_transaction(date="2026-11-01", kind="cash", isin=None, symbol="CASH", name="Cash EUR",
                                   quantity=50000, price=1, currency="EUR", fee=0, note=None, asset="cash")

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def buy(self, isin, quantity, price, fee, name=BOND_NAME, currency="EUR", day="2026-11-05"):
        record_trade(self.store, "buy", quantity, price, currency, date.fromisoformat(day), isin=isin,
                     name=name, fee=fee, when=day)

    def holding(self, key):
        return {h.key: h for h in holdings(self.store)}[key]

    def cash(self, currency="EUR"):
        return {h.key: h for h in holdings(self.store)}[f"CASH:{currency}"].quantity

    def test_buy_with_fee_moves_the_average_to_the_cash_paid(self):  # criterion 1
        self.buy(self.BOND, 10000, 98, 50)
        h = self.holding(self.BOND)
        self.assertAlmostEqual(h.avg_price, 98.5)
        self.assertAlmostEqual(h.avg_price * h.quantity * 0.01, 9850)
        self.assertAlmostEqual(self.cash(), 50000 - 9850)

    def test_second_buy_then_part_sale(self):  # criteria 2 and 3
        self.buy(self.BOND, 10000, 98, 50)
        self.buy(self.BOND, 10000, 100, 30, day="2026-11-06")
        h = self.holding(self.BOND)
        self.assertAlmostEqual(h.avg_price, 99.4)
        self.assertAlmostEqual(h.avg_price * h.quantity * 0.01, 19880)
        self.assertAlmostEqual(self.cash(), 50000 - 9850 - 10030)
        record_trade(self.store, "sell", 5000, 101, "EUR", date(2026, 11, 7), isin=self.BOND, fee=10,
                     when="2026-11-07")
        h = self.holding(self.BOND)
        self.assertAlmostEqual(h.realized, 70)
        self.assertAlmostEqual(h.avg_price, 99.4)
        self.assertAlmostEqual(h.avg_price * h.quantity * 0.01, 14910)
        self.assertAlmostEqual(self.cash(), 50000 - 9850 - 10030 + 5050 - 10)

    def test_sale_at_the_average_price_without_fee_realises_nothing(self):  # criterion 4
        self.buy(self.BOND, 10000, 98, 50)
        record_trade(self.store, "sell", 4000, 98.5, "EUR", date(2026, 11, 6), isin=self.BOND, fee=0,
                     when="2026-11-06")
        h = self.holding(self.BOND)
        self.assertAlmostEqual(h.realized, 0)
        self.assertAlmostEqual(h.avg_price, 98.5)

    def test_bond_in_another_currency_follows_the_same_rule(self):  # criterion 5
        self.store.add_transaction(date="2026-11-01", kind="cash", isin=None, symbol="CASH", name="Cash USD",
                                   quantity=20000, price=1, currency="USD", fee=0, note=None, asset="cash")
        self.buy("XS0000000009", 10000, 98, 50, currency="USD")
        self.assertAlmostEqual(self.holding("XS0000000009").avg_price, 98.5)
        self.assertAlmostEqual(self.cash("USD"), 20000 - 9850)
        self.assertAlmostEqual(self.cash("EUR"), 50000)

    def test_valuation_with_and_without_a_quote_and_the_total_is_unchanged(self):  # criteria 6 and 7
        from types import SimpleNamespace

        from boersen_agent.portfolio import valuation
        cfg = SimpleNamespace(symbols={})
        resolve = lambda h: (h.symbol, True)  # noqa: E731
        before = valuation(holdings(self.store), SimpleNamespace(quote=lambda s: None), cfg, resolve)
        self.buy(self.BOND, 10000, 98, 50)
        no_quote = valuation(holdings(self.store), SimpleNamespace(quote=lambda s: None), cfg, resolve)
        bond = next(r for r in no_quote["rows"] if r["key"] == self.BOND)
        self.assertAlmostEqual(bond["value_eur"], 9850)
        self.assertEqual(no_quote["at_cost"], [self.BOND_NAME])
        self.assertAlmostEqual(no_quote["total_eur"], before["total_eur"])
        quoted = valuation(holdings(self.store), SimpleNamespace(
            quote=lambda s: SimpleNamespace(price=98.5, currency="EUR") if s == self.BOND else None),
            cfg, lambda h: (self.BOND if h.key == self.BOND else None, True))
        bond = next(r for r in quoted["rows"] if r["key"] == self.BOND)
        self.assertAlmostEqual(bond["pnl_pct"], 0.0)

    def test_bond_without_fee_and_stock_or_fund_with_fee_are_unchanged(self):  # criterion 8
        self.buy(self.BOND, 10000, 98, 0)
        self.assertAlmostEqual(self.holding(self.BOND).avg_price, 98)
        self.buy("DE0000000001", 10, 50, 5, name="Beispiel AG")
        self.assertAlmostEqual(self.holding("DE0000000001").avg_price, 50.5)
        self.buy("IE0000000002", 4, 100, 8, name="Test World UCITS ETF")
        self.assertAlmostEqual(self.holding("IE0000000002").avg_price, 102)

    def test_stored_trade_rows_are_not_changed_by_the_holdings(self):  # criterion 10
        self.buy(self.BOND, 10000, 98, 50)
        rows = self.store.transactions()
        holdings(self.store)
        self.assertEqual(self.store.transactions(), rows)


class BrokerImportTests(unittest.TestCase):
    def test_broker_export_is_detected_and_classified(self):
        from boersen_agent.portfolio import classify  # noqa: F401
        with tempfile.TemporaryDirectory() as d:
            st = Store(Path(d) / "a.db")
            p = Path(d) / "b.csv"
            p.write_text(BROKER, encoding="utf-8")
            self.assertEqual(import_csv(st, p, date(2026, 11, 5)), 3)
            hs = {h.key: h for h in holdings(st)}
            self.assertEqual(hs["DE0000000001"].quantity, 40)
            self.assertAlmostEqual(hs["DE0000000001"].avg_price, 120.54321)
            self.assertEqual(hs["IE0000000002"].asset, "fund")
            self.assertEqual(hs["IE0000000002"].quantity, 1250)
            bond = hs["DE0000000003"]
            self.assertEqual((bond.asset, bond.quantity), ("bond", 25000))
            self.assertTrue(bond.cash_like)
            self.assertIn("buy date unknown", st.transactions()[0]["note"])
            st.close()

    def test_bond_valued_at_cost_in_percent_of_nominal(self):
        from types import SimpleNamespace

        from boersen_agent.portfolio import Holding, valuation
        bond = Holding("B", "DE0000000003", None, "Bund", 100000, 97.5, "EUR", "2026-11-05", asset="bond")
        fund = Holding("F", "IE0000000002", "F.DE", "Fund", 10, 100, "EUR", "2026-11-05", asset="fund")
        mkt = SimpleNamespace(quote=lambda s: SimpleNamespace(price=110.0, currency="EUR") if s == "F.DE" else None)
        v = valuation([bond, fund], mkt, SimpleNamespace(symbols={}), lambda h: (h.symbol, True),
                      {"F": {"stock": 0.6, "bond": 0.2, "cash": 0.1, "other": 0.1}})
        self.assertAlmostEqual(v["rows"][0]["value_eur"], 97500)
        self.assertEqual(v["at_cost"], ["Bund"])
        self.assertAlmostEqual(v["equity_share"], 660 / 98600 * 100)
        self.assertAlmostEqual(v["asset_exposure_eur"]["safe"], 97500 + 330)
        self.assertAlmostEqual(v["asset_exposure_eur"]["unclassified"], 110)
        self.assertEqual(v["strategy"]["targets_pct"], {"high_risk": 10.0, "stocks": 40.0, "safe": 50.0})

    def test_fund_without_allocation_is_unclassified_not_equity(self):
        from types import SimpleNamespace

        from boersen_agent.portfolio import Holding, valuation
        fund = Holding("F", "IE0000000002", "F.DE", "Fund", 10, 100, "EUR", "2026-01-01", asset="fund")
        market = SimpleNamespace(quote=lambda s: SimpleNamespace(price=110.0, currency="EUR"))
        v = valuation([fund], market, SimpleNamespace(symbols={}), lambda h: (h.symbol, True))
        self.assertEqual(v["equity_share"], 0)
        self.assertEqual(v["unknown_allocation"], ["Fund"])
        self.assertEqual(v["strategy"]["unclassified_pct"], 100)
        self.assertFalse(v["strategy"]["complete"])

    def test_fund_stock_share_is_diversified_and_weighted_in_stock_quota(self):
        from types import SimpleNamespace

        from boersen_agent.portfolio import Holding, valuation
        fund = Holding("FUND", "IE0000000001", "FUND", "Index fund", 1, 100, "EUR", "2026-01-01", asset="fund")
        stock = Holding("STOCK", "US0000000002", "STOCK", "Other stock", 1, 100, "EUR", "2026-01-01")
        market = SimpleNamespace(quote=lambda s: SimpleNamespace(price=100.0, currency="EUR"))
        cfg = SimpleNamespace(symbols={}, high_risk_isins=[], diversified_weight=0.5,
                              strategy_targets={"high_risk": 10, "stocks": 40, "safe": 50})
        alloc = {"FUND": {"stock": 0.8, "bond": 0.2, "cash": 0.0, "other": 0.0}}
        v = valuation([fund, stock], market, cfg, lambda h: (h.symbol, True), alloc)
        act = v["strategy"]["actual_pct"]
        self.assertAlmostEqual(act["diversified"], 40.0)     # 80 of 200 EUR is fund stock exposure
        self.assertAlmostEqual(act["stocks_direct"], 50.0)   # 100 of 200 EUR is single stocks
        self.assertAlmostEqual(act["stocks"], 70.0)          # 50 single + half of 40 fund

    def test_strategy_separates_configured_high_risk_positions(self):
        from types import SimpleNamespace

        from boersen_agent.portfolio import Holding, valuation
        high_risk = Holding("RISK", "US0000000001", "RISK", "Risk stock", 1, 100, "EUR", "2026-01-01")
        stock = Holding("STOCK", "US0000000002", "STOCK", "Other stock", 1, 100, "EUR", "2026-01-01")
        market = SimpleNamespace(quote=lambda s: SimpleNamespace(price=100.0, currency="EUR"))
        cfg = SimpleNamespace(symbols={}, high_risk_isins=["US0000000001"],
                              strategy_targets={"high_risk": 10, "stocks": 40, "safe": 50})
        v = valuation([high_risk, stock], market, cfg, lambda h: (h.symbol, True))
        self.assertEqual(v["asset_exposure_eur"]["high_risk"], 100)
        self.assertEqual(v["asset_exposure_eur"]["stocks"], 100)
        self.assertEqual(v["strategy"]["actual_pct"],
                         {"high_risk": 50, "stocks": 50, "safe": 0.0, "stocks_direct": 50, "diversified": 0.0})


class NumberRuleTests(unittest.TestCase):
    """Number rules for quantity and avg_price (#175). Generated CSV files and a temporary database only."""
    BROKER_HEAD = "Bezeichnung;WKN;ISIN;Währung;Einstandskurs;Bestand\n"
    GENERIC_HEAD = "isin,symbol,name,quantity,avg_price,currency,buy_date\n"

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / "a.db")

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def load(self, text, replace=True):
        p = Path(self.tmp.name) / "in.csv"
        p.write_text(text, encoding="utf-8")
        return import_csv(self.store, p, date(2026, 11, 5), replace)

    def broker(self, price="50", qty="10"):
        return self.BROKER_HEAD + f"TEST AG;123456;DE0000000001;EUR;{price};{qty}\n"

    def generic(self, qty="10", price="50"):
        # values are quoted: the generic layout is comma-separated, so "1,200" needs quotes
        return self.GENERIC_HEAD + f'DE0000000001,,Test AG,"{qty}","{price}",EUR,2026-01-02\n'

    def initial(self):
        return [t for t in self.store.transactions() if t["kind"] == "initial"][0]

    def test_broker_dot_is_thousands_separator(self):
        cases = {"1.200": 1200, "12.500": 12500, "1.200.000": 1200000, "1.200,000": 1200,
                 "1.200,50": 1200.5, "40": 40, "120,54321": 120.54321, "1,200": 1.2}
        for text, expected in cases.items():
            with self.subTest(bestand=text):
                self.load(self.broker(qty=text))
                self.assertEqual(self.initial()["quantity"], expected)
            with self.subTest(einstandskurs=text):
                self.load(self.broker(price=text))
                self.assertEqual(self.initial()["price"], expected)

    def test_broker_refuses_decimal_point_numbers(self):
        for text in ["12.5", "0.500", "1,200.50"]:
            for field, kwargs in [("quantity", {"qty": text}), ("avg_price", {"price": text})]:
                with self.subTest(field=field, value=text):
                    with self.assertRaises(ValueError) as ctx:
                        self.load(self.broker(**kwargs))
                    msg = str(ctx.exception)
                    self.assertIn("line 2", msg)
                    self.assertIn(field, msg)
                    self.assertIn(repr(text), msg)
                    self.assertIn("Write", msg)

    def test_generic_refuses_ambiguous_numbers(self):
        for text in ["1.200", "1,200", "12.345", "1,200.50"]:
            for field, kwargs in [("quantity", {"qty": text}), ("avg_price", {"price": text})]:
                with self.subTest(field=field, value=text):
                    with self.assertRaises(ValueError) as ctx:
                        self.load(self.generic(**kwargs))
                    msg = str(ctx.exception)
                    self.assertIn("line 2", msg)
                    self.assertIn(field, msg)
                    self.assertIn(repr(text), msg)
                    self.assertIn("Write", msg)
        # the hint is built from the refused value (#221)
        with self.assertRaises(ValueError) as ctx:
            self.load(self.generic(qty="12.345"))
        self.assertIn("12345", str(ctx.exception))
        self.assertIn("12.3450", str(ctx.exception))
        with self.assertRaises(ValueError) as ctx:
            self.load(self.generic(qty="1,200"))
        self.assertIn("1200", str(ctx.exception))
        self.assertIn("1,2000", str(ctx.exception))

    def test_generic_reads_unambiguous_numbers(self):
        cases = {"1200": 1200, "12.5": 12.5, "12,5": 12.5, "41.50": 41.5, "0.500": 0.5,
                 "1.2000": 1.2, "1.200,50": 1200.5}
        for text, expected in cases.items():
            with self.subTest(value=text):
                self.load(self.generic(qty=text))
                self.assertEqual(self.initial()["quantity"], expected)
                self.load(self.generic(price=text))
                self.assertEqual(self.initial()["price"], expected)

    def test_rejected_value_keeps_existing_transactions(self):
        self.load(self.generic())
        before = self.store.transactions()
        self.assertEqual(len(before), 1)
        with self.assertRaises(ValueError):
            self.load(self.generic(qty="1.200"), replace=True)
        self.assertEqual(self.store.transactions(), before)

    def test_rejected_file_imports_nothing(self):
        with self.assertRaises(ValueError):
            self.load(self.broker(price="12.5"), replace=False)
        self.assertEqual(self.store.transactions(), [])


GOOD_GENERIC = ("isin,symbol,name,quantity,avg_price,currency,buy_date\n"
                "CH0000000017,TW.SW,Testwerk,10,50,CHF,2025-12-05\n"
                ",BSP,Beispiel Corp,5,100,USD,2026-01-16\n"
                ",CASH,Cash,1000,1,EUR,\n")


class RowLengthTests(unittest.TestCase):
    """Row length and value shape (#221). Generated CSV files and a temporary database only."""
    GENERIC_HEAD = "isin,symbol,name,quantity,avg_price,currency,buy_date\n"
    BROKER_HEAD = "Bezeichnung;WKN;ISIN;Währung;Einstandskurs;Bestand\n"
    BROKER_GOOD = "BEISPIEL AG;123456;DE0000000001;EUR;120,54321;40\n"

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / "a.db")

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def load(self, text, replace=True):
        p = Path(self.tmp.name) / "in.csv"
        p.write_text(text, encoding="utf-8")
        return import_csv(self.store, p, date(2026, 11, 5), replace)

    def assertRefused(self, text, *parts, replace=True):
        with self.assertRaises(ValueError) as ctx:
            self.load(text, replace)
        for part in parts:
            self.assertIn(part, str(ctx.exception))
        return str(ctx.exception)

    def test_short_row_is_refused(self):
        text = self.GENERIC_HEAD + "DE0000000002,,Test AG 2,10,50,EUR\n"
        self.assertRefused(text, "line 2", "expected 7", "found 6", "Put a field that contains a comma in quotes")
        self.assertEqual(self.store.transactions(), [])
        text = self.GENERIC_HEAD + GOOD_GENERIC.split("\n", 1)[1] + "DE0000000002,,Test AG 2,10,50,EUR\n"
        self.assertRefused(text, "line 5", "expected 7", "found 6")
        self.assertEqual(self.store.transactions(), [])

    def test_short_broker_row_is_refused_with_semicolon_hint(self):
        text = self.BROKER_HEAD + self.BROKER_GOOD + "TEST WORLD;A1B2C3;IE0000000002;EUR;88,12345\n"
        msg = self.assertRefused(text, "line 3", "expected 6", "found 5", "semicolon in quotes")
        self.assertNotIn("comma in quotes", msg)
        self.assertEqual(self.store.transactions(), [])

    def test_short_row_with_optional_columns_missing_is_refused(self):
        text = self.GENERIC_HEAD + "DE0000000002,,Test AG 2,10,50\n"
        self.assertRefused(text, "line 2", "expected 7", "found 5")
        self.assertEqual(self.store.transactions(), [])

    def test_long_row_from_unquoted_comma_is_refused_not_a_traceback(self):
        text = self.GENERIC_HEAD + "DE0000000002,,Test AG, Inc,10,50,EUR,2026-01-02\n"
        with self.assertRaises(ValueError) as ctx:  # AttributeError or any other error fails here
            self.load(text)
        self.assertIn("line 2", str(ctx.exception))
        self.assertIn("expected 7", str(ctx.exception))
        self.assertIn("found 8", str(ctx.exception))
        self.assertEqual(self.store.transactions(), [])

    def test_quoted_comma_and_blank_lines_are_fine(self):
        text = (self.GENERIC_HEAD + 'DE0000000002,,"Test AG, Inc",10,50,EUR,2026-01-02\n\n   \n'
                + "CH0000000017,TW.SW,Testwerk,10,50,CHF,2025-12-05\n")
        self.assertEqual(self.load(text), 2)
        names = {t["name"] for t in self.store.transactions()}
        self.assertEqual(names, {"Test AG, Inc", "Testwerk"})

    def test_rejected_row_length_keeps_existing_transactions(self):
        self.load(GOOD_GENERIC)
        before = self.store.transactions()
        self.assertEqual(len(before), 3)
        self.assertRefused(self.GENERIC_HEAD + "DE0000000002,,Test AG 2,10,50\n", "found 5")
        self.assertEqual(self.store.transactions(), before)

    def test_files_with_full_rows_import_as_before(self):
        self.assertEqual(self.load(GOOD_GENERIC), 3)
        by_name = {t["name"]: t for t in self.store.transactions()}
        self.assertEqual(by_name["Testwerk"]["currency"], "CHF")
        self.assertEqual(by_name["Testwerk"]["date"], "2025-12-05")
        self.assertEqual(by_name["Testwerk"]["quantity"], 10)
        self.assertEqual(by_name["Beispiel Corp"]["currency"], "USD")
        self.assertEqual(by_name["Beispiel Corp"]["date"], "2026-01-16")
        self.assertEqual(by_name["Cash"]["date"], "2026-11-05")  # blank buy_date: today, with the note
        self.assertIn("buy date unknown", by_name["Cash"]["note"])

    def test_shifted_row_with_equal_count_is_refused(self):
        cases = [
            # an unquoted comma in the name shifts the rest; the seven fields still match the header
            ("DE0000000002,,Test AG, Inc,10,50,2026-01-02", "currency", "'50'"),
            ("DE0000000002,,Test AG,10,50,Test AG Inc,2026-01-02", "currency", "'Test AG Inc'"),
            ("DE0000000002,,Test AG,10,50,EUR,text", "buy_date", "'text'"),
            ("DE00000001,,Test AG,10,50,EUR,2026-01-02", "isin", "'DE00000001'"),
        ]
        for row, field, value in cases:
            with self.subTest(field=field, row=row):
                text = self.GENERIC_HEAD + row + "\n"
                msg = self.assertRefused(text, "line 2", field, value, "unquoted comma")
                self.assertTrue(msg.startswith("line 2: "))
                self.assertEqual(self.store.transactions(), [])

    def test_blank_optional_cells_stay_allowed(self):
        text = self.GENERIC_HEAD + ",BSP,Beispiel Corp,5,100,,\n"
        self.assertEqual(self.load(text), 1)
        t = self.store.transactions()[0]
        self.assertEqual(t["currency"], "EUR")
        self.assertEqual(t["date"], "2026-11-05")

    def test_import_command_exit_status(self):
        root = Path(self.tmp.name)
        (root / "data").mkdir()
        (root / "reports").mkdir()
        toml = root / "config.toml"
        toml.write_text(f'[paths]\ndata_dir = "{root / "data"}"\nreports_dir = "{root / "reports"}"\n'
                        '[market]\nprovider = "csv"\nhistory_years = 3\n[ai]\nmode = "handoff"\n', encoding="utf-8")
        db = config.load(str(toml)).db_path
        bad = root / "bad.csv"
        bad.write_text(GOOD_GENERIC + "DE0000000002,,Test AG 2,10,50\n", encoding="utf-8")
        good = root / "good.csv"
        good.write_text(GOOD_GENERIC, encoding="utf-8")

        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(["--config", str(toml), "portfolio", "import", str(bad)])
        self.assertEqual(code, 1)
        self.assertTrue(err.getvalue().startswith("error: line 5: expected 7 columns, found 5"), err.getvalue())
        self.assertEqual(out.getvalue(), "")
        store = Store(db)
        self.assertEqual(store.transactions(), [])
        store.close()

        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(["--config", str(toml), "portfolio", "import", str(good)])
        self.assertEqual(code, 0, err.getvalue())
        self.assertEqual(out.getvalue().strip(), "imported 3 rows")
        self.assertEqual(err.getvalue(), "")
