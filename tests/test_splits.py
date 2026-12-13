"""Stock split math, refusals, preview and apply for `portfolio split` (#168). Temporary store only; no network."""
import io
import tempfile
import unittest
from argparse import Namespace
from contextlib import redirect_stdout
from datetime import date
from pathlib import Path
from types import SimpleNamespace

from boersen_agent.cli import _print_splits, _split_command
from boersen_agent.portfolio import (holdings, holdings_from, import_csv, parse_ratio, plan_remove_split, plan_split,
                                     record_split, record_trade, sale_problems, valuation)
from boersen_agent.splits import scan
from boersen_agent.store import Store

TODAY = date(2026, 12, 13)
ISIN = "DE0000000001"


class SplitTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / "a.db")

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def buy(self, day, qty, price, kind="buy", isin=ISIN, symbol="ALPHA", asset="stock"):
        self.store.add_transaction(date=day, kind=kind, isin=isin, symbol=symbol, name="Alpha Corp",
                                   quantity=qty, price=price, currency="EUR", asset=asset)

    def sell(self, day, qty, price, isin=ISIN, symbol="ALPHA"):
        self.store.add_transaction(date=day, kind="sell", isin=isin, symbol=symbol, name="Alpha Corp",
                                   quantity=qty, price=price, currency="EUR", asset="stock")

    def held(self, rows=None, splits=None):
        rows = self.store.transactions() if rows is None else rows
        splits = self.store.splits() if splits is None else splits
        return {h.key: h for h in holdings_from(rows, splits)}[ISIN]

    def split(self, ratio, day, isin=ISIN, symbol="ALPHA"):
        return record_split(self.store, ratio=ratio, when=day, today=TODAY, isin=isin, symbol=symbol)

    # ---- split math
    def test_ten_for_one_multiplies_shares_and_divides_price(self):
        self.buy("2026-01-05", 10, 50)
        self.split("10:1", "2026-02-02")
        h = self.held()
        self.assertEqual(h.quantity, 100)
        self.assertAlmostEqual(h.avg_price, 5)
        self.assertAlmostEqual(h.quantity * h.avg_price, 500)  # cost unchanged

    def test_one_for_ten_divides_shares_and_multiplies_price(self):
        self.buy("2026-01-05", 10, 50)
        self.split("1:10", "2026-02-02")
        h = self.held()
        self.assertAlmostEqual(h.quantity, 1)
        self.assertAlmostEqual(h.avg_price, 500)

    def test_three_for_two_keeps_fractions(self):
        self.buy("2026-01-05", 10, 30)
        self.split("3:2", "2026-02-02")
        h = self.held()
        self.assertAlmostEqual(h.quantity, 15)
        self.assertAlmostEqual(h.avg_price, 20)

    def test_stored_trades_are_not_changed(self):
        self.buy("2026-01-05", 10, 50)
        before = self.store.transactions()
        self.split("10:1", "2026-02-02")
        self.assertEqual(self.store.transactions(), before)
        self.assertEqual(len(self.store.splits()), 1)

    def test_trade_on_split_date_is_already_on_new_scale(self):
        self.buy("2026-01-05", 10, 50)
        self.buy("2026-02-02", 20, 5)  # bought on the split day, on the new scale
        self.split("10:1", "2026-02-02")
        h = self.held()
        self.assertAlmostEqual(h.quantity, 100 + 20)  # 10 old shares -> 100, plus 20 new ones, not multiplied again

    def test_only_earlier_trades_are_adjusted_whatever_the_entry_order(self):
        self.buy("2026-03-01", 4, 5)     # entered first, but later than the split
        self.buy("2026-01-05", 10, 50)
        self.split("10:1", "2026-02-02")
        h = self.held()
        self.assertAlmostEqual(h.quantity, 100 + 4)

    def test_several_splits_apply_in_date_order(self):
        self.buy("2026-01-05", 10, 60)
        self.split("2:1", "2026-02-02")
        self.split("3:1", "2026-06-01")
        h = self.held()
        self.assertAlmostEqual(h.quantity, 60)
        self.assertAlmostEqual(h.avg_price, 10)

    def test_other_securities_are_not_split(self):
        self.buy("2026-01-05", 10, 50)
        self.buy("2026-01-06", 7, 9, isin="DE0000000002", symbol="BETA")
        self.split("10:1", "2026-02-02")
        other = {h.key: h for h in holdings_from(self.store.transactions(), self.store.splits())}["DE0000000002"]
        self.assertEqual(other.quantity, 7)

    def test_realized_gain_uses_adjusted_average(self):
        self.buy("2026-01-05", 10, 50)
        self.split("10:1", "2026-02-02")
        self.sell("2026-02-10", 50, 6)
        h = self.held()
        self.assertAlmostEqual(h.realized, (6 - 5) * 50)  # 50 at a 5 average, not 10 at 50
        self.assertAlmostEqual(h.quantity, 50)

    # ---- sales against the adjusted count
    def test_sales_before_and_after_split_use_the_right_count(self):
        self.buy("2026-01-05", 10, 50)
        self.split("10:1", "2026-02-02")
        self.sell("2026-02-10", 100, 6)
        self.assertEqual(sale_problems(self.store.transactions(), self.store.splits()), [])

    def test_sale_of_more_than_adjusted_holding_is_a_problem(self):
        self.buy("2026-01-05", 10, 50)
        self.split("10:1", "2026-02-02")
        self.sell("2026-02-10", 101, 6)
        self.assertEqual(len(sale_problems(self.store.transactions(), self.store.splits())), 1)

    def test_sale_before_split_of_more_than_old_count_is_a_problem(self):
        self.buy("2026-01-05", 10, 50)
        self.split("10:1", "2026-02-02")
        self.sell("2026-01-20", 100, 6)  # before the split: 10 old shares held, not 100
        self.assertEqual(len(sale_problems(self.store.transactions(), self.store.splits())), 1)

    def test_split_that_would_leave_a_later_sale_above_holding_is_refused(self):
        self.buy("2026-01-05", 10, 50)
        self.sell("2026-02-10", 10, 60)  # sold after the split date: 10 shares -> 1 share would not cover it
        with self.assertRaisesRegex(ValueError, "would leave a recorded sale above"):
            plan_split(self.store, isin=ISIN, ratio="1:10", when="2026-02-02", today=TODAY)
        self.assertEqual(self.store.splits(), [])

    # ---- refusals: nothing written
    def test_bad_ratios_are_refused(self):
        self.buy("2026-01-05", 10, 50)
        for bad in ["0:1", "1:0", "10:10", "ten:1", "2.5:1", "", "-2:1"]:
            with self.assertRaises(ValueError, msg=bad):
                plan_split(self.store, isin=ISIN, ratio=bad, when="2026-02-02", today=TODAY)
        self.assertEqual(parse_ratio("10:1"), (10.0, 1.0))
        self.assertEqual(self.store.splits(), [])

    def test_bad_or_future_dates_are_refused(self):
        self.buy("2026-01-05", 10, 50)
        for bad in ["2026-02-30", "02/02/2026", "", "2026-12-14", "20260202", "2026-W06-1"]:
            with self.assertRaises(ValueError, msg=bad):
                plan_split(self.store, isin=ISIN, ratio="10:1", when=bad, today=TODAY)
        self.assertEqual(self.store.splits(), [])

    def test_duplicate_is_refused_when_typed_with_the_other_identifier(self):
        # the split was recorded by ISIN; the same split typed by symbol is the same security (#168 blocking 4)
        self.buy("2026-01-05", 10, 50)
        self.split("10:1", "2026-02-02", isin=ISIN, symbol=None)
        with self.assertRaisesRegex(ValueError, "already recorded"):
            plan_split(self.store, symbol="ALPHA", ratio="2:1", when="2026-02-02", today=TODAY)
        self.assertEqual(len(self.store.splits()), 1)

    def test_symbol_typed_split_finds_an_isin_holding_through_the_symbol_map(self):
        self.store.add_transaction(date="2026-01-05", kind="buy", isin=ISIN, symbol=None, name="Alpha Corp",
                                   quantity=10, price=50, currency="EUR", asset="stock")
        self.store.set_symbol(ISIN, "ALPHA", "Alpha Corp", "EUR", "user", True)
        self.split("10:1", "2026-02-02", isin=None, symbol="ALPHA")
        self.assertAlmostEqual(self.held().quantity, 100)
        self.assertEqual(self.store.splits()[0]["isin"], ISIN)  # stored with the holding's own ISIN

    def test_not_held_the_day_before_is_refused(self):
        self.buy("2026-02-02", 10, 50)  # bought on the split day itself
        with self.assertRaisesRegex(ValueError, "not held on 2026-02-01"):
            plan_split(self.store, isin=ISIN, ratio="10:1", when="2026-02-02", today=TODAY)
        self.assertEqual(self.store.splits(), [])

    def test_unknown_security_is_refused(self):
        self.buy("2026-01-05", 10, 50)
        with self.assertRaises(ValueError):
            plan_split(self.store, isin="DE9999999999", ratio="10:1", when="2026-02-02", today=TODAY)

    def test_needs_isin_or_symbol(self):
        self.buy("2026-01-05", 10, 50)
        with self.assertRaisesRegex(ValueError, "--isin or --symbol"):
            plan_split(self.store, ratio="10:1", when="2026-02-02", today=TODAY)

    def test_cash_and_bonds_are_refused(self):
        self.buy("2026-01-05", 10, 1, isin="XS0000000003", symbol="BOND", asset="bond")
        with self.assertRaisesRegex(ValueError, "cash and bonds"):
            plan_split(self.store, isin="XS0000000003", ratio="2:1", when="2026-02-02", today=TODAY)
        self.store.add_transaction(date="2026-01-05", kind="cash", isin=None, symbol=None, name="Cash EUR",
                                   quantity=1000, price=1, currency="EUR", asset="cash")
        with self.assertRaisesRegex(ValueError, "cash and bonds"):
            plan_split(self.store, symbol="CASH", ratio="2:1", when="2026-02-02", today=TODAY)
        with self.assertRaisesRegex(ValueError, "cash and bonds"):
            plan_split(self.store, isin="CASH:EUR", ratio="2:1", when="2026-02-02", today=TODAY)
        self.assertEqual(self.store.splits(), [])

    def test_duplicate_split_is_refused(self):
        self.buy("2026-01-05", 10, 50)
        self.split("10:1", "2026-02-02")
        with self.assertRaisesRegex(ValueError, "already recorded"):
            plan_split(self.store, isin=ISIN, ratio="2:1", when="2026-02-02", today=TODAY)
        self.assertEqual(len(self.store.splits()), 1)

    # ---- preview and apply
    def test_preview_lists_affected_trades_and_before_after(self):
        self.buy("2026-01-05", 10, 50)
        self.buy("2026-02-03", 2, 6)
        self.store.add_transaction(date="2026-01-06", kind="buy", isin=ISIN, symbol="ALPHA", name="Alpha Corp",
                                   quantity=1, price=50, currency="EUR", asset="stock", note="import")
        plan = plan_split(self.store, isin=ISIN, ratio="10:1", when="2026-02-02", today=TODAY)
        self.assertEqual(plan["factor"], 10)
        self.assertEqual([(x["date"], x["imported"]) for x in plan["affected"]],
                         [("2026-01-05", False), ("2026-01-06", True), ("2026-02-03", False)])
        self.assertAlmostEqual(plan["before"]["quantity"], 13)   # 10 + 1 + 2 held now, unadjusted
        self.assertAlmostEqual(plan["after"]["quantity"], 112)   # 100 + 10 (the import lot) + 2 (bought after)
        self.assertEqual(self.store.splits(), [])  # preview writes nothing

    def test_apply_adds_one_split_and_no_trade_row(self):
        self.buy("2026-01-05", 10, 50)
        before = self.store.transactions()
        sid = self.split("10:1", "2026-02-02")
        self.assertEqual(self.store.transactions(), before)
        rows = self.store.splits()
        self.assertEqual([r["id"] for r in rows], [sid])
        self.assertEqual((rows[0]["ratio_new"], rows[0]["ratio_old"], rows[0]["date"]), (10.0, 1.0, "2026-02-02"))

    def test_split_is_found_by_symbol(self):
        self.buy("2026-01-05", 10, 50)
        self.split("10:1", "2026-02-02", isin=None, symbol="ALPHA")
        self.assertAlmostEqual(self.held().quantity, 100)

    # ---- remove
    def test_remove_restores_the_old_count(self):
        self.buy("2026-01-05", 10, 50)
        sid = self.split("10:1", "2026-02-02")
        plan = plan_remove_split(self.store, sid)
        self.assertAlmostEqual(plan["after"]["quantity"], 10)
        self.assertAlmostEqual(self.store.split(sid)["ratio_new"], 10)  # preview did not remove it
        self.store.remove_split(sid)
        self.assertAlmostEqual(self.held().quantity, 10)

    def test_remove_is_refused_when_a_sale_would_exceed_the_holding(self):
        self.buy("2026-01-05", 10, 50)
        sid = self.split("10:1", "2026-02-02")
        self.sell("2026-02-10", 100, 6)
        with self.assertRaisesRegex(ValueError, "would leave a recorded sale above"):
            plan_remove_split(self.store, sid)

    def test_remove_unknown_id_is_refused(self):
        with self.assertRaisesRegex(ValueError, "no split with id 99"):
            plan_remove_split(self.store, 99)

    # ---- criterion 6: a sale through record_trade is checked against the adjusted count
    def test_sale_through_record_trade_uses_the_adjusted_count(self):
        self.buy("2026-01-05", 10, 50)
        self.split("10:1", "2026-02-02")
        sale = dict(isin=ISIN, symbol="ALPHA", name="Alpha Corp")
        with self.assertRaisesRegex(ValueError, "cannot sell 101"):
            record_trade(self.store, "sell", 101, 6, "EUR", TODAY, when="2026-02-10", **sale)
        with self.assertRaisesRegex(ValueError, "sale of 100"):  # before the split the old count is 10
            record_trade(self.store, "sell", 100, 6, "EUR", TODAY, when="2026-01-20", **sale)
        self.assertEqual(len(self.store.transactions()), 1)  # neither refused sale was written
        record_trade(self.store, "sell", 100, 6, "EUR", TODAY, when="2026-02-10", **sale)
        self.assertEqual([h for h in holdings(self.store) if h.key == ISIN], [])  # the whole adjusted holding is sold

    # ---- cash and position value
    def test_split_leaves_cash_unchanged(self):
        self.store.add_transaction(date="2026-01-01", kind="cash", isin=None, symbol=None, name="Cash EUR",
                                   quantity=1000, price=1, currency="EUR", asset="cash")
        self.buy("2026-01-05", 10, 50)

        def cash_eur():
            return [h.quantity for h in holdings_from(self.store.transactions(), self.store.splits()) if h.is_cash]

        before = cash_eur()
        self.assertEqual(before, [500])  # 1000 less the 500 paid
        self.split("10:1", "2026-02-02")
        self.assertEqual(cash_eur(), before)

    def test_position_value_uses_the_adjusted_count_and_average_price(self):
        self.buy("2026-01-05", 10, 50)
        self.split("10:1", "2026-02-02")
        market = SimpleNamespace(quote=lambda symbol: SimpleNamespace(price=6.0, currency="EUR"))
        result = valuation(holdings_from(self.store.transactions(), self.store.splits()), market, SimpleNamespace(),
                           lambda h: (h.symbol, True))
        row = next(r for r in result["rows"] if r["key"] == ISIN)
        self.assertAlmostEqual(row["quantity"], 100)
        self.assertAlmostEqual(row["value_eur"], 600.0)  # 100 shares at 6
        self.assertAlmostEqual(row["cost_eur"], 500.0)   # cost is unchanged: 100 shares at 5

    # ---- import --replace drops split entries
    def test_import_replace_drops_splits(self):
        p = Path(self.tmp.name) / "p.csv"
        p.write_text("isin,symbol,name,quantity,avg_price,currency,buy_date\n"
                     f"{ISIN},ALPHA,Alpha Corp,10,50,EUR,2026-01-05\n")
        import_csv(self.store, p, TODAY)
        self.split("10:1", "2026-02-02")
        import_csv(self.store, p, TODAY, replace=True)
        self.assertEqual(self.store.splits(), [])
        self.assertAlmostEqual(self.held().quantity, 10)


class SplitCommandTests(unittest.TestCase):
    """The `portfolio split` command helper: dry run by default, --apply writes (#168). Temporary store only."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / "a.db")
        self.store.add_transaction(date="2026-01-05", kind="buy", isin=ISIN, symbol="ALPHA", name="Alpha Corp",
                                   quantity=10, price=50, currency="EUR", asset="stock")

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def args(self, **kw):
        base = dict(isin=ISIN, symbol=None, ratio="10:1", date="2026-02-02", remove=None, dismiss=False, apply=False)
        return Namespace(**{**base, **kw})

    def test_dry_run_writes_nothing(self):
        lines = _split_command(self.store, self.args(), TODAY)
        self.assertTrue(any("Dry run" in x for x in lines))
        self.assertEqual(self.store.splits(), [])

    def test_apply_records_one_split(self):
        lines = _split_command(self.store, self.args(apply=True), TODAY)
        self.assertTrue(any("Recorded as split #1" in x for x in lines))
        self.assertEqual(len(self.store.splits()), 1)

    def test_show_lists_the_recorded_split_with_its_id(self):
        _split_command(self.store, self.args(apply=True), TODAY)
        out = io.StringIO()
        with redirect_stdout(out):
            _print_splits(self.store)
        self.assertIn("#1  2026-02-02  10:1", out.getvalue())

    def test_refusal_is_raised_and_nothing_written(self):
        with self.assertRaises(ValueError):
            _split_command(self.store, self.args(ratio="10:10", apply=True), TODAY)
        self.assertEqual(self.store.splits(), [])

    def test_remove_dry_run_then_apply(self):
        _split_command(self.store, self.args(apply=True), TODAY)
        _split_command(self.store, self.args(remove=1), TODAY)
        self.assertEqual(len(self.store.splits()), 1)
        _split_command(self.store, self.args(remove=1, apply=True), TODAY)
        self.assertEqual(self.store.splits(), [])

    def test_dismiss_needs_a_suspected_split(self):
        with self.assertRaisesRegex(ValueError, "no open suspected split"):
            _split_command(self.store, self.args(dismiss=True, apply=True), TODAY)

    def test_other_date_forms_are_refused_and_nothing_written(self):
        for bad in ["20260202", "2026-W06-1"]:
            with self.assertRaises(ValueError, msg=bad):
                _split_command(self.store, self.args(date=bad, apply=True), TODAY)
        self.assertEqual(self.store.splits(), [])

    def test_remove_and_dismiss_together_are_refused(self):
        with self.assertRaisesRegex(ValueError, "cannot be used together"):
            _split_command(self.store, self.args(remove=1, dismiss=True, apply=True), TODAY)


class ScanWatchlistTests(unittest.TestCase):
    """The split warning covers every stock in the symbol map, held or not (owner decision on #168)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / "a.db")

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def test_jump_on_a_symbol_never_held_is_a_finding(self):
        self.store.set_symbol("DE0000000002", "GAMMA", "Gamma Ltd", "EUR", "user", True)
        self.store.save_prices("fake:GAMMA", [("2026-01-02", 100.0), ("2026-01-05", 10.0), ("2026-01-06", 10.1)],
                               "2026-01-06")
        self.assertEqual(scan(self.store, "fake", TODAY), 1)
        self.assertEqual([(f["series"], f["symbol"], f["date"], f["ratio"]) for f in self.store.split_findings()],
                         [("fake:GAMMA", "GAMMA", "2026-01-05", 10.0)])
        self.assertEqual(self.store.transactions(), [])  # never held: no holding changed


if __name__ == "__main__":
    unittest.main()
