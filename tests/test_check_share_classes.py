"""Read-only check for wrong share-class matches (issue #63): tools/check_share_classes.py.
Generated data only, with made-up company names. The check must never write to the database."""
import contextlib
import io
import os
import sqlite3
import tempfile
import unittest
import importlib.util
from pathlib import Path

from boersen_agent.store import Store

_TOOL = Path(__file__).resolve().parent.parent / "tools" / "check_share_classes.py"
_spec = importlib.util.spec_from_file_location("check_share_classes", _TOOL)
csc = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(csc)

ISIN_ORD = "DE0000000008"
ISIN_PREF = "DE0000000009"


def make_db(root: Path) -> Path:
    path = root / "agent.db"
    Store(path).close()  # creates the schema; the check itself never does this
    return path


class CheckTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.db = make_db(self.root)
        self.store = Store(self.db)
        self.addCleanup(self.store.close)

    def sql(self, statement, params=()):
        conn = sqlite3.connect(self.db)
        try:
            with conn:
                conn.execute(statement, params)
        finally:
            conn.close()

    def run_check(self, *extra):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = csc.main(["--db", str(self.db), *extra])
        return code, out.getvalue()

    def suggestion(self, run_date, scope, key, name, action="BUY", confidence=60, **detail):
        self.store.save_suggestions(run_date, scope, [{
            "key": key, "name": name, "action": action, "confidence": confidence, **detail}])


class FindingTests(CheckTestCase):
    def test_r1_preference_matched_to_ordinary_stock_list_row_is_reported(self):
        self.suggestion("2026-11-05", "daily", ISIN_PREF, "Muster Vz",
                        universe={"name": "Muster", "list": "DAX", "rs": 1.0})
        code, out = self.run_check()
        self.assertEqual(code, 1, out)
        self.assertIn('[R1] stock list match: "Muster Vz" (preference) matched to stock list "Muster" (ordinary)', out)
        self.assertIn("seen in: suggestions 2026-11-05 daily", out)
        self.assertIn("Findings per rule: R1 1, R2 0, R3 0", out.splitlines()[-1])

    def test_r1_reverse_direction_is_reported(self):
        self.suggestion("2026-11-05", "daily", ISIN_ORD, "Muster",
                        universe={"name": "Muster Vz", "list": "DAX", "rs": 1.0})
        code, out = self.run_check()
        self.assertEqual(code, 1, out)
        self.assertIn('"Muster" (ordinary) matched to stock list "Muster Vz" (preference)', out)

    def test_r2_holding_with_recommendation_and_only_the_other_class_in_dispo_is_reported(self):
        self.suggestion("2026-11-05", "daily", ISIN_PREF, "Muster Vz", in_portfolio=True, newsletter_rec="K")
        self.sql("INSERT INTO dispo (issue_key, isin, name) VALUES (?,?,?)", ("2026-22", ISIN_ORD, "Muster"))
        code, out = self.run_check()
        self.assertEqual(code, 1, out)
        self.assertIn('[R2] holding in dispo: holding "Muster Vz" (preference), dispo has "Muster" (ordinary)', out)
        self.assertIn("seen in: suggestions 2026-11-05 daily; dispo 2026-22", out)
        self.assertIn("Findings per rule: R1 0, R2 1, R3 0", out.splitlines()[-1])

    def test_r3_same_symbol_for_both_classes_is_reported(self):
        self.store.set_name_symbol("muster", "Muster", "MUS.DE", "user", True)
        self.suggestion("2026-11-05", "daily", ISIN_PREF, "Muster Vz", symbol="MUS.DE")
        code, out = self.run_check()
        self.assertEqual(code, 1, out)
        self.assertIn('[R3] shared market symbol: same symbol for "Muster" (ordinary) and "Muster Vz" (preference)', out)
        self.assertIn("name_symbols", out)
        self.assertIn("suggestions 2026-11-05 daily (symbol MUS.DE)", out)
        self.assertIn("Findings per rule: R1 0, R2 0, R3 1", out.splitlines()[-1])


class NoFalseFindingTests(CheckTestCase):
    def assert_clean(self):
        code, out = self.run_check()
        self.assertEqual(code, 0, out)
        self.assertIn("Findings per rule: R1 0, R2 0, R3 0", out.splitlines()[-1])

    def test_same_class_on_both_sides_is_clean(self):
        self.suggestion("2026-11-05", "daily", ISIN_ORD, "Muster", universe={"name": "Muster St"})
        self.suggestion("2026-11-05", "daily", ISIN_PREF, "Muster Vz", universe={"name": "Muster VZO"})
        self.assert_clean()

    def test_spelling_variants_of_one_class_count_as_the_same_class(self):
        for name in ("Muster Vz", "Muster VZO"):
            self.assertEqual(csc.share_class(name), csc.PREFERENCE)
            self.assertEqual(csc.company(name), "muster")
        for name in ("Muster", "Muster St", "Muster Stammaktien"):
            self.assertEqual(csc.share_class(name), csc.ORDINARY)
            self.assertEqual(csc.company(name), "muster")
        self.suggestion("2026-11-05", "daily", ISIN_ORD, "Muster St", universe={"name": "Muster Stammaktien"})
        self.assert_clean()

    def test_both_classes_with_their_own_symbols_are_clean(self):
        self.store.set_name_symbol("muster", "Muster", "MUS.DE", "user", True)
        self.store.set_name_symbol("muster vz", "Muster Vz", "MUSV.DE", "user", True)
        self.suggestion("2026-11-05", "daily", ISIN_ORD, "Muster", symbol="MUS.DE")
        self.suggestion("2026-11-05", "daily", ISIN_PREF, "Muster Vz", symbol="MUSV.DE")
        self.assert_clean()

    def test_holding_whose_isin_is_in_dispo_is_clean_even_when_dispo_has_the_other_class(self):
        self.suggestion("2026-11-05", "daily", ISIN_PREF, "Muster Vz", in_portfolio=True, newsletter_rec="K")
        self.sql("INSERT INTO dispo (issue_key, isin, name) VALUES (?,?,?)", ("2026-22", ISIN_PREF, "Muster Vz"))
        self.sql("INSERT INTO dispo (issue_key, isin, name) VALUES (?,?,?)", ("2026-22", ISIN_ORD, "Muster"))
        self.assert_clean()


class ReadOnlyAndErrorTests(CheckTestCase):
    def test_database_bytes_and_folder_listing_are_unchanged(self):
        self.suggestion("2026-11-05", "daily", ISIN_PREF, "Muster Vz", universe={"name": "Muster"})
        before = self.db.read_bytes()
        listing = sorted(os.listdir(self.root))
        code, _ = self.run_check()
        self.assertEqual(code, 1)
        self.assertEqual(self.db.read_bytes(), before)
        self.assertEqual(sorted(os.listdir(self.root)), listing)

    def test_without_db_it_stops_with_a_usage_message(self):
        err = io.StringIO()
        with contextlib.redirect_stderr(err), self.assertRaises(SystemExit) as cm:
            csc.main([])
        self.assertEqual(cm.exception.code, 2)
        self.assertIn("usage:", err.getvalue())
        self.assertIn("--db", err.getvalue())

    def test_missing_path_gives_a_clear_message_and_creates_no_file(self):
        missing = self.root / "nope" / "agent.db"
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = csc.main(["--db", str(missing)])
        self.assertEqual(code, 2)
        self.assertIn("No database file", out.getvalue())
        self.assertFalse(missing.exists())
        self.assertFalse(missing.parent.exists())

    def test_file_that_is_not_a_database_is_refused_and_unchanged(self):
        junk = self.root / "junk.db"
        junk.write_bytes(b"this is not an sqlite database" * 64)
        before = junk.read_bytes()
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = csc.main(["--db", str(junk)])
        self.assertEqual(code, 2)
        self.assertEqual(junk.read_bytes(), before)

    def test_unreadable_stored_row_is_counted_and_makes_the_exit_code_2(self):
        # save_suggestions replaces the whole run and scope, so the broken row goes in after it.
        self.suggestion("2026-11-05", "daily", ISIN_PREF, "Muster Vz", universe={"name": "Muster"})
        self.sql("INSERT INTO suggestions (run_date, scope, key, name, action, confidence, detail) "
                 "VALUES (?,?,?,?,?,?,?)", ("2026-11-05", "daily", ISIN_ORD, "Muster", "BUY", 60, "{broken"))
        code, out = self.run_check()
        self.assertEqual(code, 2, out)
        self.assertIn("Could not read 1 stored row(s) in suggestions", out)
        self.assertIn("[R1]", out)  # the findings that could be checked are still shown
        self.assertIn("Findings per rule: R1 1, R2 0, R3 0", out.splitlines()[-1])

    def test_unreadable_snapshot_row_is_counted(self):
        self.sql("INSERT INTO snapshots (date, total_eur, detail) VALUES (?,?,?)", ("2026-11-05", 1.0, "[1,2"))
        code, out = self.run_check()
        self.assertEqual(code, 2)
        self.assertIn("Could not read 1 stored row(s) in snapshots", out)


class DirectionTests(CheckTestCase):
    def save_items(self, *items):
        """Several suggestions in one run: save_suggestions replaces the whole run and scope."""
        self.store.save_suggestions("2026-11-05", "daily", [
            {"action": "BUY", "confidence": 60, **item} for item in items])

    def test_opposite_r1_mix_ups_are_two_findings(self):
        self.save_items(
            {"key": ISIN_PREF, "name": "Muster Vz", "universe": {"name": "Muster"}},
            {"key": ISIN_ORD, "name": "Muster", "universe": {"name": "Muster Vz"}})
        code, out = self.run_check()
        self.assertEqual(code, 1, out)
        self.assertIn('"Muster Vz" (preference) matched to stock list "Muster" (ordinary)', out)
        self.assertIn('"Muster" (ordinary) matched to stock list "Muster Vz" (preference)', out)
        self.assertEqual(out.splitlines()[-1], "Findings per rule: R1 2, R2 0, R3 0")

    def test_opposite_r2_mix_ups_are_two_findings_each_with_its_dispo_issue_key(self):
        isin_ord_holding, isin_pref_dispo = "DE0000000010", "DE0000000011"
        self.save_items(
            {"key": ISIN_PREF, "name": "Muster Vz", "in_portfolio": True, "newsletter_rec": "K"},
            {"key": isin_ord_holding, "name": "Muster", "in_portfolio": True, "newsletter_rec": "K"})
        self.sql("INSERT INTO dispo (issue_key, isin, name) VALUES (?,?,?)", ("2026-22", ISIN_ORD, "Muster"))
        self.sql("INSERT INTO dispo (issue_key, isin, name) VALUES (?,?,?)",
                 ("2026-23", isin_pref_dispo, "Muster Vz"))
        code, out = self.run_check()
        self.assertEqual(code, 1, out)
        self.assertIn('holding "Muster Vz" (preference), dispo has "Muster" (ordinary)', out)
        self.assertIn('holding "Muster" (ordinary), dispo has "Muster Vz" (preference)', out)
        self.assertIn("dispo 2026-22", out)
        self.assertIn("dispo 2026-23", out)
        self.assertEqual(out.splitlines()[-1], "Findings per rule: R1 0, R2 2, R3 0")

    def test_r3_takes_sources_from_symbols_and_transactions(self):
        self.sql("INSERT INTO symbols (isin, name, symbol, currency, source, verified) VALUES (?,?,?,?,?,?)",
                 (ISIN_ORD, "Muster", "MUS.DE", "EUR", "user", 1))
        self.sql("INSERT INTO transactions (date, kind, isin, symbol, name, quantity, price, currency, asset) "
                 "VALUES (?,?,?,?,?,?,?,?,?)",
                 ("2026-10-01", "buy", ISIN_PREF, "MUS.DE", "Muster Vz", 10, 5, "EUR", "stock"))
        code, out = self.run_check()
        self.assertEqual(code, 1, out)
        self.assertIn("seen in: symbols DE0000000008 (symbol MUS.DE); transactions 2026-10-01 (symbol MUS.DE)", out)
        self.assertEqual(out.splitlines()[-1], "Findings per rule: R1 0, R2 0, R3 1")

    def test_one_symbol_shared_by_two_different_companies_is_not_reported(self):
        self.store.set_name_symbol("muster", "Muster", "SHR.DE", "user", True)
        self.store.set_name_symbol("other vz", "Other Vz", "SHR.DE", "user", True)
        code, out = self.run_check()
        self.assertEqual(code, 0, out)

    def test_path_with_hash_question_mark_and_percent_is_opened_as_given(self):
        folder = self.root / "a#b?c%d"
        folder.mkdir()
        db = folder / "agent.db"
        store = Store(db)
        store.save_suggestions("2026-11-05", "daily", [{
            "key": ISIN_PREF, "name": "Muster Vz", "action": "BUY", "confidence": 60,
            "universe": {"name": "Muster"}}])
        store.close()
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = csc.main(["--db", str(db)])
        self.assertEqual(code, 1, out.getvalue())
        self.assertIn("[R1]", out.getvalue())


class WrongTypeTests(CheckTestCase):
    """Valid JSON or a value of the wrong type is counted as unreadable, never a crash or a silent skip."""

    def assert_counted(self, table):
        code, out = self.run_check()
        self.assertEqual(code, 2, out)
        self.assertIn(f"Could not read 1 stored row(s) in {table}", out)
        self.assertEqual(out.splitlines()[-1], "Findings per rule: R1 0, R2 0, R3 0")

    def test_number_as_stock_list_name_is_counted(self):
        self.suggestion("2026-11-05", "daily", ISIN_PREF, "Muster Vz", universe={"name": 42})
        self.assert_counted("suggestions")

    def test_universe_that_is_not_an_object_is_counted(self):
        self.suggestion("2026-11-05", "daily", ISIN_PREF, "Muster Vz", universe=["Muster"])
        self.assert_counted("suggestions")

    def test_snapshot_rows_that_are_not_a_list_are_counted(self):
        self.store.save_snapshot("2026-11-05", 1.0, {"rows": "Muster Vz"})
        self.assert_counted("snapshots")

    def test_snapshot_row_that_is_not_an_object_is_counted(self):
        self.store.save_snapshot("2026-11-05", 1.0, {"rows": ["Muster Vz"]})
        self.assert_counted("snapshots")


class OutputTests(CheckTestCase):
    def test_findings_show_names_classes_and_sources_but_no_money_or_quantities(self):
        self.store.save_snapshot("2026-11-05", 1000.0, {"rows": [
            {"name": "Muster Vz", "symbol": "MUSV.DE", "quantity": 123.5, "price": 77.25, "value_eur": 9531.38}]})
        self.store.set_name_symbol("muster", "Muster", "MUSV.DE", "user", True)
        code, out = self.run_check()
        self.assertEqual(code, 1, out)
        self.assertIn("snapshots 2026-11-05", out)
        for secret_like in ("123.5", "77.25", "9531.38"):
            self.assertNotIn(secret_like, out)

    def test_output_ends_with_the_count_per_rule(self):
        _, out = self.run_check()
        self.assertEqual(out.splitlines()[-1], "Findings per rule: R1 0, R2 0, R3 0")

    def test_empty_database_is_clean(self):
        code, out = self.run_check()
        self.assertEqual(code, 0, out)


if __name__ == "__main__":
    unittest.main()
