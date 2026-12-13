"""Recording and correcting trades from the web (#69): the rules, the write paths, and their effect on holdings.

Generated data only, in throwaway folders. Nothing here touches data/agent.db.
"""
import sqlite3
import tempfile
import unittest
from datetime import date
from pathlib import Path

from boersen_agent import portfolio, trades
from boersen_agent.portfolio import holdings_from, record_trade
from boersen_agent.store import Store

TODAY = date(2026, 11, 5)
ISIN = "DE0000000001"
FORM_BUY = {"kind": "buy", "security": "new", "isin": ISIN, "symbol": "TST.DE", "name": "Testwert",
            "quantity": "10", "price": "5", "currency": "EUR", "fee": "1", "date": "2026-10-01"}


def state(store) -> list[tuple]:
    """Holdings as a comparable list: the same for two databases holding the same trades."""
    out = []
    for h in holdings_from(store.transactions()):
        out.append((h.key, round(h.quantity, 6), round(h.avg_price, 6), round(h.realized, 6), h.currency))
    return sorted(out)


def held_map(store) -> dict:
    return {h.key: h for h in holdings_from(store.transactions()) if not h.is_cash}


class TradeTestBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "agent.db"
        self.store = Store(self.path)
        record_trade(self.store, "buy", 10, 5, "EUR", TODAY, isin=ISIN, symbol="TST.DE", name="Testwert",
                     when="2026-10-01")

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def entry(self, kind: str, **over) -> tuple[dict, list]:
        form = dict(FORM_BUY, kind=kind, **over)
        if kind == "sell":
            form["security"] = ISIN
        return trades.parse(form, kind, TODAY, held_map(self.store))

    def record(self, kind: str, **over) -> None:
        values, errors = self.entry(kind, **over)
        if errors:
            raise errors[0]
        trades.record(self.store, kind, values, TODAY)


class RecordRuleTests(TradeTestBase):
    def assertRefused(self, kind: str, **over) -> None:
        """Refused by a field check or by the timeline check; the database keeps its rows either way."""
        before = self.store.transactions()
        values, errors = self.entry(kind, **over)
        if not errors:
            with self.assertRaises(ValueError):
                trades.record(self.store, kind, values, TODAY)
        self.assertEqual(self.store.transactions(), before)

    def test_unknown_kind_is_a_reason_in_the_list_not_an_exception(self):  # #182
        before = self.store.transactions()
        for kind in ("foo", "", "BUY", "initial", "split"):
            with self.subTest(kind=kind):
                _values, errors = self.entry(kind)  # must not raise
                self.assertIn("Choose Buy or Sell.", [e.reason for e in errors])
        self.assertEqual(self.store.transactions(), before)

    def test_quantity_must_be_finite_and_positive(self):
        for bad in ("0", "-2", "nan", "inf", "abc", ""):
            with self.subTest(quantity=bad):
                self.assertRefused("buy", quantity=bad)

    def test_price_and_fee_cannot_be_negative_or_infinite(self):
        for field, bad in (("price", "-1"), ("price", "inf"), ("fee", "-0.5"), ("fee", "nan")):
            with self.subTest(field=field, value=bad):
                self.assertRefused("buy", **{field: bad})

    def test_fee_defaults_to_zero(self):
        values, errors = self.entry("buy", fee="")
        self.assertEqual(errors, [])
        self.assertEqual(values["fee"], 0.0)

    def test_date_must_be_valid_and_not_future(self):
        for bad in ("2026-13-01", "01.10.2026", "2026-11-06", "soon"):
            with self.subTest(date=bad):
                self.assertRefused("buy", date=bad)

    def test_isin_must_be_well_formed_and_is_stored_upper_case(self):
        self.assertRefused("buy", isin="DE12345", symbol="")
        values, errors = trades.parse(dict(FORM_BUY, isin="de0000000001"), "buy", TODAY, {})
        self.assertEqual(errors, [])
        self.assertEqual(values["isin"], ISIN)

    def test_currency_must_match_the_holding(self):
        self.assertRefused("buy", currency="USD")

    def test_cash_rows_cannot_be_entered(self):
        self.assertRefused("buy", isin="", symbol="CASH", name="Cash")

    def test_sale_above_holding_is_refused_and_named(self):
        self.record("buy", date="2026-10-02", quantity="5")
        self.assertRefused("sell", quantity="16", date="2026-11-01")
        values, errors = self.entry("sell", quantity="16", date="2026-11-01")
        found = trades.problems(self.store.transactions(), values, "sell")
        self.assertTrue(found)
        self.assertIn("sale of 16", found[0].reason)

    def test_sale_before_the_buy_date_is_refused(self):
        self.assertRefused("sell", quantity="1", date="2026-09-30")

    def test_web_record_matches_command_line(self):
        other = Store(Path(self.tmp.name) / "cli.db")
        try:
            record_trade(other, "buy", 10, 5, "EUR", TODAY, isin=ISIN, symbol="TST.DE", name="Testwert",
                         fee=0, when="2026-10-01")
            record_trade(other, "sell", 4, 6, "EUR", TODAY, isin=ISIN, symbol="TST.DE", name="Testwert",
                         fee=0, when="2026-11-02")
            self.record("sell", quantity="4", price="6", fee="0", date="2026-11-02")
            self.assertEqual(state(self.store), state(other))
            self.assertEqual(self.store.symbol_for_isin(ISIN)["symbol"], other.symbol_for_isin(ISIN)["symbol"])
        finally:
            other.close()

    def test_new_security_with_isin_and_symbol_sets_price_symbol(self):
        self.record("buy", isin="US0000000002", symbol="NEW.US", name="Neuwert", currency="EUR")
        self.assertEqual(self.store.symbol_for_isin("US0000000002")["symbol"], "NEW.US")

    def test_buy_of_held_security_keeps_existing_price_symbol(self):
        self.store.set_symbol(ISIN, "OLD.DE", "Testwert", "EUR", "user", True)
        self.record("buy", security=ISIN, quantity="2", date="2026-10-03")
        self.assertEqual(self.store.symbol_for_isin(ISIN)["symbol"], "OLD.DE")
        self.assertEqual(held_map(self.store)[ISIN].quantity, 12)

    def test_new_security_with_a_held_isin_keeps_its_price_symbol(self):
        self.store.set_symbol(ISIN, "OLD.DE", "Testwert", "EUR", "user", True)
        self.record("buy", symbol="NEW.DE", quantity="2", date="2026-10-03")  # security "new", ISIN already held
        self.assertEqual(self.store.symbol_for_isin(ISIN)["symbol"], "OLD.DE")
        self.assertEqual(held_map(self.store)[ISIN].quantity, 12)

    def test_sale_of_held_security_reduces_holding_and_adds_cash(self):
        self.store.add_transaction(date="2026-09-01", kind="cash", isin=None, symbol="CASH", name="Cash",
                                   quantity=1000, price=1, currency="EUR", fee=0, note="", asset="cash")
        self.record("sell", quantity="4", price="6", fee="0", date="2026-11-02")
        hs = held_map(self.store)
        self.assertEqual(hs[ISIN].quantity, 6)
        cash = {h.key: h for h in holdings_from(self.store.transactions()) if h.is_cash}
        self.assertAlmostEqual(cash["CASH:EUR"].quantity, 1000 - 50 + 24)  # opening cash, buy, sale

    def test_refused_entry_leaves_database_file_unchanged(self):
        before = self.path.read_bytes()
        self.assertRefused("buy", quantity="0")
        self.assertRefused("sell", quantity="99", date="2026-11-01")
        self.store.close()
        self.assertEqual(self.path.read_bytes(), before)
        self.store = Store(self.path)


class TotalTests(unittest.TestCase):
    def test_bond_total_is_in_percent_of_nominal(self):
        values = {"quantity": 10, "price": 98, "fee": 0.5}
        self.assertAlmostEqual(trades.total_of(values, "buy", "bond"), 10 * 98 * 0.01 + 0.5)
        self.assertAlmostEqual(trades.total_of(values, "buy", "stock"), 10 * 98 + 0.5)
        self.assertAlmostEqual(trades.total_of(values, "sell", "stock"), 10 * 98 - 0.5)


class PreviewTests(TradeTestBase):
    def test_preview_shows_before_and_after_without_writing(self):
        values, errors = self.entry("buy", quantity="10", price="7", fee="0", date="2026-10-02")
        self.assertEqual(errors, [])
        preview = trades.preview_record(self.store.transactions(), values, "buy")
        self.assertEqual(preview["before"]["quantity"], 10)
        self.assertEqual(preview["after"]["quantity"], 20)
        self.assertAlmostEqual(preview["after"]["avg_price"], 6)
        self.assertEqual(len(self.store.transactions()), 1)


class EditTests(TradeTestBase):
    def setUp(self):
        super().setUp()
        self.record("buy", quantity="5", price="7", fee="0", date="2026-10-05")
        self.record("sell", quantity="12", price="8", fee="0", date="2026-10-20")
        self.first = self.store.transactions()[0]
        self.version = trades.version(self.first)

    def edit(self, **over):
        fields = dict(trades.edit_values_from_row(self.first), **over)
        form = {k: str(v) for k, v in fields.items()}
        form.update(kind="buy", security="new")
        values, errors = trades.parse(form, "buy", TODAY, {}, edit=True)
        if errors:
            raise errors[0]
        trades.edit(self.store, self.first["id"], values, self.version)

    def expected(self, **over) -> list[tuple]:
        """What recording the corrected values from scratch gives, for comparison."""
        other = Store(Path(self.tmp.name) / "fresh.db")
        try:
            base = dict(isin=ISIN, symbol="TST.DE", name="Testwert", quantity=10, price=5, fee=0, currency="EUR",
                        when="2026-10-01")
            rows = [r for r in self.store.transactions() if r["id"] != self.first["id"]]
            first = dict(base, **over)
            record_trade(other, "buy", first["quantity"], first["price"], "EUR", TODAY, isin=ISIN, symbol="TST.DE",
                         name="Testwert", fee=first["fee"], when=first.get("date", "2026-10-01"))
            for r in rows:
                if r["kind"] == "buy":
                    record_trade(other, "buy", r["quantity"], r["price"], r["currency"], TODAY, isin=r["isin"],
                                 symbol=r["symbol"], name=r["name"], fee=r["fee"], when=r["date"])
                else:
                    record_trade(other, "sell", r["quantity"], r["price"], r["currency"], TODAY, isin=r["isin"],
                                 symbol=r["symbol"], name=r["name"], fee=r["fee"], when=r["date"])
            return state(other)
        finally:
            other.close()

    def test_edit_quantity_price_fee_date_recomputes_like_recording(self):
        self.edit(quantity="12", price="6", fee="2", date="2026-09-30")
        self.assertEqual(len(self.store.transactions()), 3)
        self.assertEqual(state(self.store), self.expected(quantity=12, price=6, fee=2, date="2026-09-30"))

    def test_edit_currency_must_match_other_trades(self):
        with self.assertRaises(trades.TradeError):
            self.edit(currency="USD")

    def test_edit_refused_when_a_sale_would_exceed_the_holding(self):
        before = self.store.transactions()
        with self.assertRaises(trades.TradeError) as ctx:
            self.edit(quantity="4")  # 4 + 5 bought before the sale of 12 on 2026-10-20: not enough
        self.assertIn("sale of 12", ctx.exception.reason)
        self.assertEqual(self.store.transactions(), before)

    def test_edit_refused_when_form_is_outdated(self):
        self.version = "stale"
        before = self.store.transactions()
        with self.assertRaises(ValueError) as ctx:
            self.edit(quantity="6")
        self.assertIn("Nothing was saved", str(ctx.exception))
        self.assertEqual(self.store.transactions(), before)

    def test_edit_symbol_change_updates_price_symbol_when_both_given(self):
        self.edit(symbol="NEW.DE")  # same ISIN, new symbol: identity changed, both given
        self.assertEqual(self.store.symbol_for_isin(ISIN)["symbol"], "NEW.DE")

    def test_edit_to_other_security_is_checked_for_the_old_one_too(self):
        # Moving the buy to another ISIN leaves the sale of 12 uncovered for the old security: refused.
        with self.assertRaises(trades.TradeError) as ctx:
            self.edit(isin="US0000000002", symbol="NEW.US", name="Neuwert")
        self.assertIn("sale of 12", ctx.exception.reason)
        self.assertIsNone(self.store.symbol_for_isin("US0000000002"))

    def test_edit_moving_buy_onto_held_isin_keeps_its_price_symbol(self):
        self.record("buy", isin=ISIN, symbol="TST.DE", quantity="20", price="7", fee="0", date="2026-10-06")
        self.record("buy", isin="US0000000002", symbol="OTHER.US", name="Anderer", currency="EUR",
                    quantity="1", price="3", fee="0", date="2026-10-07")
        self.edit(isin="US0000000002", symbol="NEW.US", name="Neuwert")  # ISIN already held by another row
        self.assertEqual(self.store.symbol_for_isin("US0000000002")["symbol"], "OTHER.US")

    def test_edit_without_identity_change_leaves_mapping(self):
        self.store.set_symbol(ISIN, "OLD.DE", "Testwert", "EUR", "user", True)
        self.edit(quantity="11")
        self.assertEqual(self.store.symbol_for_isin(ISIN)["symbol"], "OLD.DE")

    def test_sales_and_opening_rows_are_not_editable(self):
        self.store.add_transaction(date="2026-09-01", kind="initial", isin="US0000000003", symbol="OPEN.US",
                                   name="Eröffnung", quantity=2, price=50, currency="USD", fee=0, note="", asset="stock")
        opening = next(r for r in self.store.transactions() if r["kind"] == "initial")
        sale = next(r for r in self.store.transactions() if r["kind"] == "sell")
        before = self.store.transactions()
        for row in (sale, opening):
            with self.subTest(kind=row["kind"]), self.assertRaises(ValueError) as ctx:
                trades.edit(self.store, row["id"], {}, trades.version(row))
            self.assertIn("Only recorded buys", str(ctx.exception))
        self.assertEqual(self.store.transactions(), before)

    def test_edit_form_starts_with_stored_values(self):
        values = trades.edit_values_from_row(self.first)
        self.assertEqual(values["isin"], ISIN)
        self.assertEqual(values["quantity"], 10)
        self.assertEqual(values["date"], "2026-10-01")


class DatabaseAccessTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_missing_database_is_not_created(self):
        path = self.root / "none.db"
        with self.assertRaises(FileNotFoundError):
            Store.open_existing(path)
        self.assertFalse(path.exists())

    def test_file_without_transactions_table_is_refused(self):
        path = self.root / "other.db"
        con = sqlite3.connect(path)
        con.execute("CREATE TABLE other (x)")
        con.commit()
        con.close()
        with self.assertRaises(sqlite3.DatabaseError):
            Store.open_existing(path)

    def test_locked_database_saves_nothing(self):
        path = self.root / "agent.db"
        store = Store(path)
        record_trade(store, "buy", 10, 5, "EUR", TODAY, isin=ISIN, symbol="TST.DE", name="Testwert",
                     when="2026-10-01")
        store.close()
        holder = sqlite3.connect(path, isolation_level=None)
        holder.execute("BEGIN EXCLUSIVE")
        try:
            values, errors = trades.parse(FORM_BUY, "buy", TODAY, {})
            self.assertEqual(errors, [])

            def attempt():
                writer = Store.open_existing(path, timeout=0.1)  # may fail here or in the write: both count
                try:
                    trades.record(writer, "buy", values, TODAY)
                finally:
                    writer.close()

            with self.assertRaises(sqlite3.OperationalError):
                attempt()
        finally:
            holder.execute("ROLLBACK")
            holder.close()
        check = Store(path)
        try:
            self.assertEqual(len(check.transactions()), 1)
        finally:
            check.close()


if __name__ == "__main__":
    unittest.main()


class NumberRuleTests(TradeTestBase):
    """Typed numbers in the trade forms (#176): one rule for quantity, price and fee, in both languages.
    Generated values only; nothing is written here."""

    FIELDS = ("quantity", "price", "fee")

    def refusal(self, field: str, text: str) -> list:
        _, errors = self.entry("buy", **{field: text})
        return [e for e in errors if e.field == field]

    def test_ambiguous_values_are_refused_in_each_field(self):
        for field in self.FIELDS:
            for text in ["1,000", "1.000", "1.200", "1,234", "12.345", "123,456"]:
                with self.subTest(field=field, value=text):
                    errs = self.refusal(field, text)
                    self.assertEqual(len(errs), 1)
                    self.assertIn(text, errs[0].reason)
                    self.assertIn("ambiguous", errs[0].reason)
                    self.assertIn("Write", errs[0].reason)

    def test_ambiguous_message_gives_both_readings(self):
        self.assertIn("Write 1000 for the large number, or 1 for the decimal.",
                      self.refusal("quantity", "1,000")[0].reason)
        self.assertIn("Write 1234 for the large number, or 1.2340 for the decimal.",
                      self.refusal("price", "1,234")[0].reason)
        self.assertIn("Write 12345 for the large number, or 12.3450 for the decimal.",
                      self.refusal("fee", "12.345")[0].reason)

    def test_unambiguous_values_are_read_for_each_field(self):
        cases = {"1000": 1000, "12.5": 12.5, "12,5": 12.5, "1,50": 1.5, "0.125": 0.125, "0,125": 0.125,
                 "1.2340": 1.234, "12345,678": 12345.678, "1.234,56": 1234.56, "1.000,00": 1000,
                 "1.234.567": 1234567, "1.234.567,89": 1234567.89}
        for text, expected in cases.items():
            for field, key in [("quantity", "quantity"), ("price", "price"), ("fee", "fee")]:
                with self.subTest(field=field, value=text):
                    values, errors = self.entry("buy", **{field: text})
                    self.assertEqual(values[key], expected)
                    self.assertEqual([e for e in errors if e.field == field], [])

    def test_empty_fee_is_zero(self):
        values, _ = self.entry("buy", fee="")
        self.assertEqual(values["fee"], 0.0)

    def test_english_grouping_and_mixed_separators_are_refused(self):
        for text in ["1,234.56", "1,234,567", "12.5,3", "1.23,4", "abc"]:
            with self.subTest(value=text):
                errs = self.refusal("price", text)
                self.assertEqual(len(errs), 1)
                self.assertEqual(errs[0].reason, "Price must be a number.")

    def test_negative_value_is_refused_by_the_sign_rule(self):
        errs = self.refusal("quantity", "-1.234,56")
        self.assertEqual(errs[0].reason, "Quantity must be above 0.")

    def test_stored_numbers_round_trip_through_the_form_in_both_languages(self):
        from boersen_agent import i18n
        stored = [10.0, 12.345, 1.234, 1.125, 120.54321, 0.1 + 0.2, 1234.5678, 1e-05]
        try:
            for lang in ("en", "de"):
                i18n.set_lang(lang)
                for value in stored:
                    with self.subTest(lang=lang, value=value):
                        text = trades.form_number(value)
                        self.assertIsNone(trades.AMBIGUOUS_RE.fullmatch(text))
                        self.assertEqual(trades._number({"quantity": text}, "quantity", "Quantity"), value)
        finally:
            i18n.set_lang("en")
        i18n.set_lang("de")
        self.assertEqual(trades.form_number(1.234), "1,2340")
        i18n.set_lang("en")
        self.assertEqual(trades.form_number(1.234), "1.2340")
