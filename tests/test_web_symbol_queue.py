"""The symbol queue (#208): /symbols lists the unverified symbol rows; Confirm and Change write one row each. Generated
data only, in a throwaway folder."""
import dataclasses
import os
import re
import sqlite3
import unittest
from unittest import mock

from fastapi.testclient import TestClient

from boersen_agent.store import Store
from boersen_agent.web import symbol_queue
from boersen_agent.web.store_ro import ReadOnlyStore
from boersen_agent.web.trades import WRITE_MESSAGE
from tests import web_support as ws

CSRF = re.compile(r'name="csrf" value="([^"]*)"')
CSRF_TEXT = "This form is out of date or was not sent from this page. Reload the page and try again."
CHANGED = "This row changed. Reload the page."
SYMBOL_TEXT = "A symbol is 1 to 20 letters, digits or . ^ = - _, with no space. Nothing was saved."


class SymbolQueueBase(unittest.TestCase):
    def setUp(self):
        self.root = ws.make_root()
        self.addCleanup(ws.cleanup, self.root)
        self.db = self.root / "data" / "agent.db"
        store = Store(self.db)
        store.set_symbol("DE0000000001", "ALPHA.DE", "Alpha AG", "EUR", "lookup", False)   # unverified
        store.set_symbol("DE0000000002", "BETA.DE", "Beta AG", "EUR", "user", True)        # verified
        store.set_symbol("DE0000000003", "GAMMA.DE", "<script>x</script> \"Q\" AG", "EUR", "lookup", False)
        store.set_name_symbol("gamma inc", "Gamma Inc", "GAMMA", "lookup", False)           # unverified, no ISIN
        store.set_name_symbol("delta ltd", "Delta Ltd", "DELTA", "user", True)              # verified
        store.close()
        self.app = ws.make_app(self.root)
        self.client = self.signed_in()

    def signed_in(self):
        client = TestClient(self.app, follow_redirects=False)
        self.assertEqual(client.post("/api/login", json={"password": ws.PASSWORD}).status_code, 200)
        return client

    def page(self, client=None):
        r = (client or self.client).get("/symbols")
        self.assertEqual(r.status_code, 200)
        return r.text

    def csrf(self, client=None):
        return CSRF.search(self.page(client)).group(1)

    def confirm(self, kind, key, expected, csrf=None, client=None):
        token = self.csrf(client) if csrf is None else csrf  # "" stays "" (a refused token), not a fresh one
        data = {"kind": kind, "key": key, "expected": expected, "csrf": token}
        return (client or self.client).post("/symbols/confirm", data=data)

    def change(self, kind, key, expected, symbol, csrf=None, client=None):
        token = self.csrf(client) if csrf is None else csrf
        data = {"kind": kind, "key": key, "expected": expected, "symbol": symbol, "csrf": token}
        return (client or self.client).post("/symbols/change", data=data)

    def snapshot(self):
        db = sqlite3.connect(self.db)
        try:
            return (db.execute("SELECT * FROM symbols ORDER BY isin").fetchall(),
                    db.execute("SELECT * FROM name_symbols ORDER BY name_key").fetchall())
        finally:
            db.close()

    def row(self, table, column, key):
        db = sqlite3.connect(self.db)
        try:
            db.row_factory = sqlite3.Row
            return dict(db.execute(f"SELECT * FROM {table} WHERE {column}=?", (key,)).fetchone())
        finally:
            db.close()

    def set_db(self, sql, args=()):
        db = sqlite3.connect(self.db)
        try:
            db.execute(sql, args)
            db.commit()
        finally:
            db.close()


class ListingTests(SymbolQueueBase):
    def test_only_unverified_rows_of_both_tables_are_listed(self):
        html = self.page()
        self.assertIn("ALPHA.DE", html)
        self.assertIn("Gamma Inc", html)
        self.assertIn("no ISIN", html)
        self.assertIn("ISIN DE0000000001", html)
        self.assertNotIn("BETA.DE", html)
        self.assertNotIn("Delta Ltd", html)

    def test_an_empty_queue_shows_one_sentence_and_no_list(self):
        self.confirm("isin", "DE0000000001", "ALPHA.DE")
        self.confirm("isin", "DE0000000003", "GAMMA.DE")
        self.confirm("name", "gamma inc", "GAMMA")
        html = self.page()
        self.assertIn("All symbols are confirmed.", html)
        self.assertNotIn('class="symbol-queue"', html)

    def test_signed_out_is_sent_to_sign_in_and_nothing_is_written(self):
        stranger = TestClient(self.app, follow_redirects=False)
        before = self.snapshot()
        r = stranger.get("/symbols")
        self.assertEqual((r.status_code, r.headers["location"]), (303, "/login"))
        for path, data in [("/symbols/confirm", {"kind": "isin", "key": "DE0000000001", "expected": "ALPHA.DE",
                                                 "csrf": "x"}),
                           ("/symbols/change", {"kind": "isin", "key": "DE0000000001", "expected": "ALPHA.DE",
                                                "symbol": "NEW", "csrf": "x"})]:
            with self.subTest(path=path):
                r = stranger.post(path, data=data)
                self.assertEqual((r.status_code, r.headers["location"]), (303, "/login"))
        self.assertEqual(self.snapshot(), before)


class ConfirmChangeTests(SymbolQueueBase):
    def test_confirm_marks_one_row_verified_and_keeps_its_fields(self):
        r = self.confirm("isin", "DE0000000001", "ALPHA.DE")
        self.assertEqual((r.status_code, r.headers["location"]), (303, "/symbols"))
        row = self.row("symbols", "isin", "DE0000000001")
        self.assertEqual((row["symbol"], row["verified"], row["name"], row["currency"], row["source"]),
                         ("ALPHA.DE", 1, "Alpha AG", "EUR", "lookup"))
        self.assertNotIn("ALPHA.DE", self.page())

    def test_confirm_of_a_name_row(self):
        r = self.confirm("name", "gamma inc", "GAMMA")
        self.assertEqual((r.status_code, r.headers["location"]), (303, "/symbols"))
        row = self.row("name_symbols", "name_key", "gamma inc")
        self.assertEqual((row["symbol"], row["verified"], row["name"], row["source"]),
                         ("GAMMA", 1, "Gamma Inc", "lookup"))

    def test_change_stores_upper_case_as_user_verified_and_touches_only_that_row(self):
        before = self.snapshot()
        r = self.change("isin", "DE0000000001", "ALPHA.DE", "alpha.new.de")
        self.assertEqual((r.status_code, r.headers["location"]), (303, "/symbols"))
        row = self.row("symbols", "isin", "DE0000000001")
        self.assertEqual((row["symbol"], row["source"], row["verified"], row["name"], row["currency"]),
                         ("ALPHA.NEW.DE", "user", 1, "Alpha AG", "EUR"))
        after = self.snapshot()
        self.assertEqual([r for r in after[0] if r[0] != "DE0000000001"],
                         [r for r in before[0] if r[0] != "DE0000000001"])
        self.assertEqual(after[1], before[1])

    def test_change_of_a_name_row(self):
        r = self.change("name", "gamma inc", "GAMMA", "gamma=x")
        self.assertEqual((r.status_code, r.headers["location"]), (303, "/symbols"))
        row = self.row("name_symbols", "name_key", "gamma inc")
        self.assertEqual((row["symbol"], row["source"], row["verified"], row["name"]),
                         ("GAMMA=X", "user", 1, "Gamma Inc"))


class SymbolCheckTests(SymbolQueueBase):
    def test_the_check_accepts_the_shapes_of_the_spec_and_refuses_the_rest(self):
        ok = {"SAP.DE": "SAP.DE", "sap.de": "SAP.DE", "^GSPC": "^GSPC", "EURUSD=X": "EURUSD=X", "A" * 20: "A" * 20,
              "BRK-B": "BRK-B", "a_b": "A_B"}
        for value, want in ok.items():
            with self.subTest(value=value):
                self.assertEqual(symbol_queue.checked_symbol(value), want)
        for value in ["", None, "A" * 21, "SAP DE", " SAP", "SAP;DE", 'SA"P', "SAP/DE", "SAP\n", "ÄÖ"]:
            with self.subTest(value=value):
                self.assertIsNone(symbol_queue.checked_symbol(value))

    def test_a_refused_symbol_writes_nothing_and_keeps_the_typed_value(self):
        before = self.snapshot()
        for value in ["", "A" * 21, "SAP DE", "SAP;DE", 'SA"P']:
            with self.subTest(value=value):
                r = self.change("isin", "DE0000000001", "ALPHA.DE", value)
                self.assertEqual(r.status_code, 400)
                self.assertIn(SYMBOL_TEXT, r.text)
                self.assertEqual(self.snapshot(), before)
        r = self.change("isin", "DE0000000001", "ALPHA.DE", "SAP DE")
        self.assertIn('value="SAP DE"', r.text)


class ReloadTests(SymbolQueueBase):
    def test_a_row_whose_symbol_changed_is_not_overwritten(self):
        self.set_db("UPDATE symbols SET symbol='OTHER.DE' WHERE isin='DE0000000001'")
        before = self.snapshot()
        r = self.change("isin", "DE0000000001", "ALPHA.DE", "NEW.DE")
        self.assertEqual(r.status_code, 409)
        self.assertIn(CHANGED, r.text)
        self.assertEqual(self.snapshot(), before)
        r = self.confirm("isin", "DE0000000001", "ALPHA.DE")
        self.assertEqual(r.status_code, 409)
        self.assertEqual(self.snapshot(), before)

    def test_an_already_verified_row_and_a_missing_row_are_not_saved(self):
        self.set_db("UPDATE symbols SET verified=1 WHERE isin='DE0000000001'")
        before = self.snapshot()
        self.assertIn(CHANGED, self.change("isin", "DE0000000001", "ALPHA.DE", "NEW.DE").text)
        self.assertIn(CHANGED, self.confirm("isin", "DE9999999999", "X").text)
        self.assertEqual(self.snapshot(), before)


class CsrfTests(SymbolQueueBase):
    def test_a_wrong_or_empty_token_is_refused_and_writes_nothing(self):
        before = self.snapshot()
        for token in ("wrong", ""):
            with self.subTest(csrf=token):
                r = self.confirm("isin", "DE0000000001", "ALPHA.DE", csrf=token)
                self.assertEqual(r.status_code, 400)
                self.assertIn(CSRF_TEXT, r.text)
                r = self.change("isin", "DE0000000001", "ALPHA.DE", "NEW.DE", csrf=token)
                self.assertEqual(r.status_code, 400)
                self.assertEqual(self.snapshot(), before)

    def test_a_missing_token_field_is_refused_and_writes_nothing(self):
        before = self.snapshot()
        data = {"kind": "isin", "key": "DE0000000001", "expected": "ALPHA.DE", "symbol": "NEW.DE"}
        for path in ("/symbols/confirm", "/symbols/change"):
            with self.subTest(path=path):
                r = self.client.post(path, data=data)
                self.assertEqual(r.status_code, 400)
                self.assertIn(CSRF_TEXT, r.text)
        self.assertEqual(self.snapshot(), before)


class DatabaseProblemTests(SymbolQueueBase):
    def test_a_missing_database_gives_one_message_and_no_path(self):
        token = self.csrf()
        self.db.unlink()
        r = self.change("isin", "DE0000000001", "ALPHA.DE", "NEW.DE", csrf=token)
        self.assertEqual(r.status_code, 409)
        self.assertIn(WRITE_MESSAGE, r.text)
        self.assertNotIn(str(self.root), r.text)
        self.assertNotIn("Traceback", r.text)
        self.assertEqual(self.client.get("/symbols").status_code, 200)

    @unittest.skipIf(hasattr(os, "geteuid") and os.geteuid() == 0, "root ignores file permissions")
    def test_a_read_only_database_gives_the_message(self):
        token = self.csrf()
        self.db.chmod(0o444)
        self.addCleanup(self.db.chmod, 0o644)
        before = self.snapshot()
        r = self.confirm("isin", "DE0000000001", "ALPHA.DE", csrf=token)
        self.assertEqual(r.status_code, 409)
        self.assertIn(WRITE_MESSAGE, r.text)
        self.assertNotIn(str(self.root), r.text)
        self.assertEqual(self.snapshot(), before)

    def test_a_locked_database_gives_the_message_and_nothing_is_written(self):
        token = self.csrf()
        holder = sqlite3.connect(self.db, isolation_level=None)
        self.addCleanup(holder.close)
        holder.execute("BEGIN EXCLUSIVE")
        self.addCleanup(lambda: holder.execute("ROLLBACK") if holder.in_transaction else None)
        r = self.change("isin", "DE0000000001", "ALPHA.DE", "NEW.DE", csrf=token)
        self.assertEqual(r.status_code, 409)
        self.assertIn(WRITE_MESSAGE, r.text)
        self.assertNotIn(str(self.root), r.text)


class EscapingAndReadTests(SymbolQueueBase):
    def test_names_are_shown_as_text(self):
        html = self.page()
        self.assertNotIn("<script>x</script>", html)
        self.assertIn("&lt;script&gt;x&lt;/script&gt;", html)

    def test_the_get_page_never_opens_a_write_connection(self):
        with mock.patch.object(Store, "open_existing", side_effect=AssertionError("write connection")):
            self.assertEqual(self.client.get("/symbols").status_code, 200)

    def test_the_read_only_store_lists_the_unverified_rows_and_cannot_write(self):
        store = ReadOnlyStore.open(self.db)
        try:
            found = {(r["kind"], r["key"]) for r in store.unverified_symbols()}
            with self.assertRaises(sqlite3.OperationalError):
                store.db.execute("UPDATE symbols SET verified=1")
        finally:
            store.close()
        self.assertEqual(found, {("isin", "DE0000000001"), ("isin", "DE0000000003"), ("name", "gamma inc")})


class GermanAndLinkTests(SymbolQueueBase):
    def test_the_stocks_page_links_to_the_queue_in_english(self):
        self.assertIn('href="/symbols"', self.client.get("/stocks").text)
        self.assertIn("Symbols to confirm", self.client.get("/stocks").text)

    def test_the_queue_and_the_stocks_link_are_german_with_report_language_de(self):
        self.app.state.cfg = dataclasses.replace(self.app.state.cfg, report_language="de")
        try:
            html = self.page()
            self.assertIn("Bestätigen", html)
            self.assertIn("Neues Symbol", html)
            self.assertIn("Ein neues Symbol wird erst im nächsten Tageslauf verwendet.", html)
            self.assertNotIn("New symbol", html)
            self.assertIn("Symbole bestätigen", self.client.get("/stocks").text)
        finally:
            self.app.state.cfg = dataclasses.replace(self.app.state.cfg, report_language="en")
