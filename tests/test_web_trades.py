"""The web trade pages (#69): sign-in and CSRF, the review step, one write per confirmation, edits, and the
missing or locked database. Generated data only, in throwaway folders; nothing touches data/agent.db.
"""
import dataclasses
import re
import sqlite3
import unittest
from datetime import date
from unittest import mock

from fastapi.testclient import TestClient

from boersen_agent import i18n
from boersen_agent.portfolio import record_split, record_trade
from boersen_agent.store import Store
from boersen_agent.web import auth
from boersen_agent.web import trades as web_trades
from boersen_agent.web.app import create_app
from tests import web_support as ws

ISIN = "DE0000000001"
NEW_BUY = {"kind": "buy", "security": "new", "isin": "DE0000000009", "symbol": "NEU.DE", "name": "Neuwert",
           "quantity": "3", "price": "10", "currency": "EUR", "fee": "1", "date": "2026-10-02"}


def _field(html: str, name: str) -> str:
    return re.search(rf'name="{name}" value="([^"]*)"', html).group(1)


class TradeWebBase(unittest.TestCase):
    def setUp(self):
        self.root = ws.make_root()
        self.cfg = ws.make_cfg(self.root)
        self.db = self.root / "data" / "agent.db"
        store = Store(self.db)
        record_trade(store, "buy", 10, 5, "EUR", date(2026, 11, 5), isin=ISIN, symbol="TST.DE", name="Testwert",
                     when="2026-10-01")
        store.close()
        self.app = create_app(self.cfg, password_hash=auth.hash_password(ws.PASSWORD, n=2 ** 10),
                              secret=ws.TEST_SECRET, cookie_secure=False)
        self.client = TestClient(self.app)
        self.client.post("/login", data={"password": ws.PASSWORD})

    def tearDown(self):
        ws.cleanup(self.root)

    def rows(self) -> list[dict]:
        store = Store.open_existing(self.db)
        try:
            return store.transactions()
        finally:
            store.close()

    def csrf(self, path: str = "/trades/record") -> str:
        return _field(self.client.get(path).text, "csrf")

    def review(self, form: dict, path: str = "/trades/record/review"):
        return self.client.post(path, data=dict(form, csrf=self.csrf()))

    def token_from(self, response) -> str:
        return _field(response.text, "token")

    def save(self, token: str, path: str = "/trades/record/save", csrf: str | None = None):
        return self.client.post(path, data={"csrf": csrf or self.csrf(), "token": token},
                                follow_redirects=False)


class SignInTests(TradeWebBase):
    def test_pages_and_saves_need_sign_in(self):
        anonymous = TestClient(self.app)
        for path in ("/trades", "/trades/record"):
            with self.subTest(path=path):
                r = anonymous.get(path, follow_redirects=False)
                self.assertEqual(r.status_code, 303)
                self.assertEqual(r.headers["location"], "/login")
        r = anonymous.post("/trades/record/save", data={"csrf": "x", "token": "x"}, follow_redirects=False)
        self.assertEqual(r.status_code, 303)
        self.assertEqual(len(self.rows()), 1)

    def test_signed_out_cookie_with_old_tokens_writes_nothing(self):
        cookie = self.client.cookies.get(auth.COOKIE)
        review = self.review(NEW_BUY)
        csrf = _field(review.text, "csrf")
        token = self.token_from(review)
        self.assertEqual(self.client.post("/logout", follow_redirects=False).status_code, 303)

        replay = TestClient(self.app, cookies={auth.COOKIE: cookie})
        r_rev = replay.post("/trades/record/review", data=dict(NEW_BUY, csrf=csrf), follow_redirects=False)
        self.assertEqual(r_rev.status_code, 303)
        self.assertEqual(r_rev.headers["location"], "/login")
        r_save = replay.post("/trades/record/save", data={"csrf": csrf, "token": token}, follow_redirects=False)
        self.assertEqual(r_save.status_code, 303)
        self.assertEqual(r_save.headers["location"], "/login")
        self.assertEqual(len(self.rows()), 1)


class CsrfTests(TradeWebBase):
    def test_review_with_forged_token_is_refused_and_writes_nothing(self):
        r = self.client.post("/trades/record/review", data=dict(NEW_BUY, csrf="forged"))
        self.assertEqual(r.status_code, 400)
        self.assertIn("out of date", r.text)
        self.assertEqual(len(self.rows()), 1)

    def test_save_with_forged_csrf_is_refused_and_keeps_the_review(self):
        review = self.review(NEW_BUY)
        token = self.token_from(review)
        r = self.client.post("/trades/record/save", data={"csrf": "forged", "token": token})
        self.assertEqual(r.status_code, 400)
        self.assertEqual(len(self.rows()), 1)
        ok = self.save(token)  # the genuine form still works: the token was not used up
        self.assertEqual(ok.status_code, 303)
        self.assertEqual(len(self.rows()), 2)


class RecordFlowTests(TradeWebBase):
    def test_review_writes_nothing_and_confirmation_writes_exactly_one_trade(self):
        review = self.review(NEW_BUY)
        self.assertEqual(review.status_code, 200)
        self.assertIn("Save trade", review.text)
        self.assertIn("Effect on the holding", review.text)
        self.assertEqual(len(self.rows()), 1)

        token = self.token_from(review)
        first = self.save(token)
        self.assertEqual(first.status_code, 303)
        self.assertEqual(first.headers["location"], "/trades?notice=recorded")
        self.assertEqual(len(self.rows()), 2)

        again = self.save(token)  # double click, reload or back with the same review
        self.assertEqual(again.headers["location"], "/trades?notice=already")
        self.assertEqual(len(self.rows()), 2)

    def test_recorded_security_shows_its_new_holding(self):
        token = self.token_from(self.review(NEW_BUY))
        self.save(token)
        page = self.client.get("/trades?notice=recorded")
        self.assertIn("Trade recorded", page.text)
        self.assertIn("Holdings now", page.text)
        self.assertIn("Neuwert", page.text)
        self.assertIn("3.0000", page.text)  # the new holding: 3 units, shown with its average price

    def test_rule_violation_shows_reason_and_keeps_entries(self):
        r = self.review(dict(NEW_BUY, quantity="0"))
        self.assertEqual(r.status_code, 400)
        self.assertIn("Quantity must be above 0", r.text)
        self.assertIn('value="Neuwert"', r.text)
        self.assertEqual(len(self.rows()), 1)

    def test_sale_above_holding_is_refused_with_its_reason(self):
        sale = dict(NEW_BUY, kind="sell", security=ISIN, quantity="11", date="2026-10-20")
        r = self.review(sale)
        self.assertEqual(r.status_code, 400)
        self.assertIn("sale of 11", r.text)
        self.assertEqual(len(self.rows()), 1)

    def test_held_security_buy_uses_stored_identity(self):
        token = self.token_from(self.review(dict(NEW_BUY, security=ISIN, isin="", symbol="", name="")))
        self.save(token)
        held = [r for r in self.rows() if r["kind"] == "buy" and r["isin"] == ISIN]
        self.assertEqual(len(held), 2)
        self.assertEqual(held[-1]["symbol"], "TST.DE")

    def test_new_form_defaults_to_buy_today_and_zero_fee(self):
        page = self.client.get("/trades/record").text
        self.assertIn('value="0"', page)
        self.assertIn(f'value="{date.today().isoformat()}"', page)

    def test_unknown_kind_shows_the_form_with_a_reason_not_a_crash(self):  # #182
        for kind in ("foo", "", "BUY", "initial", "split"):
            with self.subTest(kind=kind):
                r = self.review(dict(NEW_BUY, kind=kind))
                self.assertEqual(r.status_code, 400)
                self.assertEqual(r.headers["content-type"].split(";")[0], "text/html")
                self.assertIn("Choose Buy or Sell.", r.text)
                self.assertNotIn('name="token"', r.text)
                self.assertEqual(len(self.rows()), 1)

    def test_unknown_kind_keeps_the_typed_values(self):  # #182
        r = self.review(dict(NEW_BUY, kind="foo", quantity="x"))
        self.assertEqual(r.status_code, 400)
        self.assertIn("Choose Buy or Sell.", r.text)
        self.assertIn("Quantity must be a number.", r.text)
        for value in ('value="Neuwert"', 'value="DE0000000009"', 'value="NEU.DE"', 'value="x"', 'value="10"',
                      'value="EUR"', 'value="1"', 'value="2026-10-02"'):
            with self.subTest(value=value):
                self.assertIn(value, r.text)
        self.assertNotIn('name="token"', r.text)
        self.assertEqual(len(self.rows()), 1)

    def test_missing_kind_still_counts_as_a_buy(self):  # #182
        form = {k: v for k, v in NEW_BUY.items() if k != "kind"}
        r = self.review(form)
        self.assertEqual(r.status_code, 200)
        self.assertIn("Save trade", r.text)
        self.assertEqual(len(self.rows()), 1)


class StaleAndTokenTests(TradeWebBase):
    def test_each_review_saves_once_and_unknown_tokens_write_nothing(self):
        first = self.token_from(self.review(NEW_BUY))
        second = self.token_from(self.review(dict(NEW_BUY, quantity="4")))
        self.assertEqual(self.save(first).headers["location"], "/trades?notice=recorded")
        self.assertEqual(self.save(second).headers["location"], "/trades?notice=recorded")
        self.assertEqual(len(self.rows()), 3)
        self.assertEqual(self.save(first).headers["location"], "/trades?notice=already")
        self.assertEqual(self.save("never-issued").headers["location"], "/trades?notice=already")
        self.assertEqual(len(self.rows()), 3)


class EditFlowTests(TradeWebBase):
    def buy_id(self) -> int:
        return next(r["id"] for r in self.rows() if r["kind"] == "buy")

    def test_list_shows_buys_with_edit_links_and_no_links_for_other_rows(self):
        store = Store(self.db)
        record_trade(store, "sell", 2, 6, "EUR", date(2026, 11, 5), isin=ISIN, symbol="TST.DE", name="Testwert",
                     when="2026-10-05")
        store.close()
        page = self.client.get("/trades").text
        self.assertIn(f'href="/trades/edit/{self.buy_id()}"', page)
        sale_id = next(r["id"] for r in self.rows() if r["kind"] == "sell")
        self.assertNotIn(f'href="/trades/edit/{sale_id}"', page)

    def test_edit_form_starts_with_stored_values_and_review_writes_only_on_save(self):
        bid = self.buy_id()
        form = self.client.get(f"/trades/edit/{bid}").text
        self.assertIn('value="10.0"', form)
        self.assertIn('value="TST.DE"', form)
        version = _field(form, "version")
        review = self.client.post(f"/trades/edit/{bid}/review",
                                  data={"csrf": self.csrf(f"/trades/edit/{bid}"), "version": version,
                                        "isin": ISIN, "symbol": "TST.DE", "name": "Testwert", "quantity": "12",
                                        "price": "5", "currency": "EUR", "fee": "0", "date": "2026-10-01"})
        self.assertEqual(review.status_code, 200)
        self.assertEqual(self.rows()[0]["quantity"], 10)
        save = self.client.post(f"/trades/edit/{bid}/save",
                                data={"csrf": self.csrf(), "token": self.token_from(review)},
                                follow_redirects=False)
        self.assertEqual(save.headers["location"], "/trades?notice=edited")
        self.assertEqual(len(self.rows()), 1)
        self.assertEqual(self.rows()[0]["quantity"], 12)

    def test_sales_and_missing_rows_redirect_without_writing(self):
        store = Store(self.db)
        record_trade(store, "sell", 2, 6, "EUR", date(2026, 11, 5), isin=ISIN, symbol="TST.DE", name="Testwert",
                     when="2026-10-05")
        store.close()
        sale_id = next(r["id"] for r in self.rows() if r["kind"] == "sell")
        for path in (f"/trades/edit/{sale_id}", "/trades/edit/9999"):
            with self.subTest(path=path):
                r = self.client.get(path, follow_redirects=False)
                self.assertEqual(r.headers["location"], "/trades?notice=not_editable")
                post = self.client.post(path + "/review", data={"csrf": self.csrf(), "version": "x"},
                                        follow_redirects=False)
                self.assertEqual(post.headers["location"], "/trades?notice=not_editable")
        self.assertEqual(len(self.rows()), 2)

    def test_edit_review_shows_stored_values_next_to_the_new_ones(self):
        bid = self.buy_id()
        version = _field(self.client.get(f"/trades/edit/{bid}").text, "version")
        review = self.client.post(f"/trades/edit/{bid}/review",
                                  data={"csrf": self.csrf(f"/trades/edit/{bid}"), "version": version,
                                        "isin": ISIN, "symbol": "TST.DE", "name": "Testwert", "quantity": "12",
                                        "price": "5", "currency": "EUR", "fee": "0", "date": "2026-10-01"})
        self.assertEqual(review.status_code, 200)
        self.assertIn("Stored (old)", review.text)
        self.assertRegex(review.text, r"<td[^>]*>10\.0</td>")  # stored quantity
        self.assertRegex(review.text, r"<td[^>]*>12\.0</td>")  # new quantity
        self.assertIn("50.00 EUR", review.text)  # stored total: 10 x 5
        self.assertIn("60.00 EUR", review.text)  # new total: 12 x 5

    def test_bond_review_total_uses_the_bond_price_unit(self):
        store = Store(self.db)
        store.add_transaction(date="2026-09-01", kind="buy", isin="XS0000000004", symbol=None, name="Testanleihe",
                              quantity=100, price=98, currency="EUR", fee=0, note=None, asset="bond")
        store.close()
        review = self.review(dict(NEW_BUY, security="XS0000000004", isin="", symbol="", name="", quantity="10",
                                  price="98", fee="0", date="2026-10-02"))
        self.assertEqual(review.status_code, 200)
        self.assertIn("9.80 EUR", review.text)
        self.assertNotIn("980.00 EUR", review.text)

    def test_record_save_refuses_a_correction_token_and_keeps_it_usable(self):
        bid = self.buy_id()
        version = _field(self.client.get(f"/trades/edit/{bid}").text, "version")
        review = self.client.post(f"/trades/edit/{bid}/review",
                                  data={"csrf": self.csrf(f"/trades/edit/{bid}"), "version": version,
                                        "isin": ISIN, "symbol": "TST.DE", "name": "Testwert", "quantity": "12",
                                        "price": "5", "currency": "EUR", "fee": "0", "date": "2026-10-01"})
        token = self.token_from(review)
        before = self.rows()
        refused = self.save(token, path="/trades/record/save")  # a correction token sent to the record save
        self.assertEqual(refused.status_code, 400)
        self.assertIn("correction", refused.text)
        self.assertIn("nothing was saved", refused.text)
        self.assertEqual(self.rows(), before)  # no new row, no changed row
        self.assertEqual(Store.open_existing(self.db).symbol_for_isin(ISIN)["symbol"], "TST.DE")
        # The refused token is not used up: the correction review still saves once with its own Save button.
        save = self.client.post(f"/trades/edit/{bid}/save", data={"csrf": self.csrf(), "token": token},
                                follow_redirects=False)
        self.assertEqual(save.headers["location"], "/trades?notice=edited")
        self.assertEqual(len(self.rows()), 1)
        self.assertEqual(self.rows()[0]["quantity"], 12)

    def test_outdated_form_is_refused(self):
        bid = self.buy_id()
        version = _field(self.client.get(f"/trades/edit/{bid}").text, "version")
        store = Store(self.db)
        store.update_transaction(bid, quantity=7)  # the trade changes after the form was opened
        store.close()
        r = self.client.post(f"/trades/edit/{bid}/review",
                             data={"csrf": self.csrf(f"/trades/edit/{bid}"), "version": version, "isin": ISIN,
                                   "symbol": "TST.DE", "name": "Testwert", "quantity": "9", "price": "5",
                                   "currency": "EUR", "fee": "0", "date": "2026-10-01"})
        self.assertEqual(r.status_code, 400)
        self.assertIn("changed or was removed", r.text)
        self.assertEqual(self.rows()[0]["quantity"], 7)

    def test_only_the_untouched_new_form_fee_is_quiet_until_typed(self):  # #311
        fee = lambda html: re.search(r'<input[^>]*id="fee"[^>]*>', html).group(0)
        self.assertIn("data-quiet-until-typed", fee(self.client.get("/trades/record").text))
        form = self.client.get(f"/trades/edit/{self.buy_id()}").text
        self.assertNotIn("data-quiet-until-typed", fee(form))


class DatabaseStateTests(TradeWebBase):
    def test_missing_database_is_not_created_by_pages_or_saves(self):
        (self.root / "data" / "agent.db").unlink()
        self.assertEqual(self.client.get("/trades").status_code, 200)
        self.assertEqual(self.client.get("/trades/record").status_code, 200)
        token = self.token_from(self.review(NEW_BUY))
        r = self.save(token)
        self.assertEqual(r.status_code, 400)
        self.assertIn("There is no database yet", r.text)
        self.assertFalse(self.db.exists())

    def test_locked_database_saves_nothing_and_the_review_can_be_saved_later(self):
        token = self.token_from(self.review(NEW_BUY))
        csrf = self.csrf()
        holder = sqlite3.connect(self.db, isolation_level=None)
        holder.execute("BEGIN EXCLUSIVE")
        try:
            locked = self.client.post("/trades/record/save", data={"csrf": csrf, "token": token})
            self.assertEqual(locked.status_code, 409)
            self.assertIn("locked by another program", locked.text)
            page = self.client.get("/trades")
            self.assertEqual(page.status_code, 409)
            self.assertIn("locked by another program", page.text)
        finally:
            holder.execute("ROLLBACK")
            holder.close()
        self.assertEqual(len(self.rows()), 1)
        retry = self.save(token)
        self.assertEqual(retry.headers["location"], "/trades?notice=recorded")
        self.assertEqual(len(self.rows()), 2)

    def test_existing_read_pages_still_open_the_database_read_only(self):
        before = self.db.read_bytes()
        for path in ("/positions", "/trades", "/"):
            with self.subTest(path=path):
                self.assertEqual(self.client.get(path).status_code, 200)
        self.assertEqual(self.db.read_bytes(), before)


class SplitWebTests(TradeWebBase):
    """A recorded split (#168): Holdings now is adjusted, the splits are listed, the buy keeps its stored values with a
    note, and sales are checked against the adjusted count."""

    def setUp(self):
        super().setUp()
        store = Store(self.db)
        record_split(store, ratio="10:1", when="2026-10-05", today=date(2026, 11, 5), isin=ISIN)
        store.close()

    def test_holdings_now_shows_the_adjusted_count_and_the_split_is_listed(self):
        page = self.client.get("/trades").text
        self.assertIn("Holdings now", page)
        self.assertIn("100", page)
        self.assertIn("Splits recorded", page)
        self.assertIn("10:1", page)
        self.assertIn("2026-10-05", page)

    def test_recorded_buy_keeps_stored_values_with_a_note(self):
        page = self.client.get("/trades").text
        self.assertIn("as recorded, before the 10:1 split on 2026-10-05", page)
        self.assertEqual(self.rows()[0]["quantity"], 10)  # the stored trade is unchanged

    def test_edit_form_of_a_buy_before_the_split_says_its_values_are_pre_split(self):
        buy_id = next(r["id"] for r in self.rows() if r["kind"] == "buy")
        page = self.client.get(f"/trades/edit/{buy_id}").text
        self.assertIn("as recorded, before the 10:1 split on 2026-10-05", page)

    def test_sale_of_the_adjusted_count_after_the_split_is_accepted(self):
        r = self.review(dict(NEW_BUY, kind="sell", security=ISIN, quantity="100", date="2026-10-20"))
        self.assertEqual(r.status_code, 200)

    def test_sale_above_the_adjusted_count_after_the_split_is_refused(self):
        r = self.review(dict(NEW_BUY, kind="sell", security=ISIN, quantity="101", date="2026-10-20"))
        self.assertEqual(r.status_code, 400)
        self.assertIn("sale of 101", r.text)

    def test_sale_of_the_adjusted_count_before_the_split_is_refused(self):
        r = self.review(dict(NEW_BUY, kind="sell", security=ISIN, quantity="100", date="2026-10-02"))
        self.assertEqual(r.status_code, 400)
        self.assertIn("sale of 100", r.text)
        self.assertEqual(len(self.rows()), 1)


class OlderDatabaseWebTests(TradeWebBase):
    """An agent.db from before the split tables (#168): a trade can still be reviewed and saved."""

    def setUp(self):
        super().setUp()
        db = sqlite3.connect(self.db)
        try:
            db.execute("DROP TABLE splits")
            db.execute("DROP TABLE split_findings")
            db.commit()
        finally:
            db.close()

    def test_trade_is_saved_without_the_split_tables(self):
        token = self.token_from(self.review(NEW_BUY))
        self.assertEqual(self.save(token).headers["location"], "/trades?notice=recorded")
        self.assertEqual(len(self.rows()), 2)


class TradeContractTests(unittest.TestCase):
    def test_documented_trade_routes_are_the_only_trade_writes(self):
        from pathlib import Path
        from boersen_agent.web import pages
        from boersen_agent.web import trades as web_trades
        routes = {(r.path, tuple(sorted(r.methods))) for r in web_trades.router.routes}
        self.assertIn(("/trades/record/review", ("POST",)), routes)
        self.assertIn(("/trades/record/save", ("POST",)), routes)
        self.assertIn(("/trades/edit/{edit_id}/review", ("POST",)), routes)
        self.assertIn(("/trades/edit/{edit_id}/save", ("POST",)), routes)
        self.assertFalse(any(r.path.startswith("/trades") for r in pages.router.routes))
        contract = (Path(__file__).resolve().parents[1] / "docs" / "api-contract.md").read_text(encoding="utf-8")
        for path in ("POST /trades/record/review", "POST /trades/record/save",
                     "POST /trades/edit/{id}/review", "POST /trades/edit/{id}/save"):
            self.assertIn(path, contract)




def _value(html: str, name: str) -> str:
    """Value of the input called `name`, whatever attributes sit between name and value."""
    return re.search(rf'name="{name}"[^>]*?value="([^"]*)"', html).group(1)


class WebNumberTests(TradeWebBase):
    """Typed numbers in the trade pages (#176): refused values, German messages, a thousands-dot buy and an
    unchanged Edit save. Generated data only, in throwaway folders."""
    OTHER = "DE0000000007"

    def setUp(self):
        super().setUp()
        store = Store(self.db)
        record_trade(store, "buy", 12.345, 1.234, "EUR", date(2026, 11, 5), isin=self.OTHER, symbol="ZW.DE",
                     name="Zwoelf", fee=1.125, when="2026-10-03")
        store.close()

    def tearDown(self):
        i18n.set_lang("en")
        super().tearDown()

    def german_client(self) -> TestClient:
        cfg = dataclasses.replace(self.app.state.cfg, report_language="de")
        app = create_app(cfg, password_hash=auth.hash_password(ws.PASSWORD, n=2 ** 10),
                         secret=ws.TEST_SECRET, cookie_secure=False)
        client = TestClient(app)
        client.post("/login", data={"password": ws.PASSWORD})
        return client

    def test_ambiguous_values_are_refused_in_each_field_and_the_typed_text_stays(self):
        for field in ("quantity", "price", "fee"):
            with self.subTest(field=field):
                r = self.review(dict(NEW_BUY, **{field: "1,000"}))
                self.assertEqual(r.status_code, 400)
                self.assertIn('value="1,000"', r.text)
                self.assertIn("is ambiguous", r.text)
                self.assertNotIn('name="token"', r.text)
        self.assertEqual(len(self.rows()), 2)  # the setUp trade and the stored buy; nothing new

    def test_german_message_names_the_field_and_both_readings(self):
        client = self.german_client()
        csrf = _field(client.get("/trades/record").text, "csrf")  # the German client's own token (review #176)
        r = client.post("/trades/record/review", data=dict(NEW_BUY, quantity="1,234", csrf=csrf))
        self.assertEqual(r.status_code, 400)
        self.assertIn("ist mehrdeutig", r.text)
        self.assertIn("1234", r.text)
        self.assertIn("1,2340", r.text)

    def test_thousands_dot_buy_is_reviewed_and_saved_as_read(self):
        r = self.review(dict(NEW_BUY, quantity="1.234,56", price="10"))
        self.assertEqual(r.status_code, 200)
        save = self.save(self.token_from(r))
        self.assertEqual(save.headers["location"], "/trades?notice=recorded")
        saved = next(row for row in self.rows() if row["isin"] == "DE0000000009")
        self.assertEqual(saved["quantity"], 1234.56)

    def test_unchanged_edit_saves_the_same_numbers_in_both_languages(self):
        for label, client in [("en", self.client), ("de", self.german_client())]:
            with self.subTest(lang=label):
                row = next(r for r in self.rows() if r["isin"] == self.OTHER)
                bid = row["id"]
                page = client.get(f"/trades/edit/{bid}").text
                form = {name: _value(page, name) for name in
                        ("isin", "symbol", "name", "quantity", "price", "currency", "fee", "date", "version",
                         "csrf")}
                review = client.post(f"/trades/edit/{bid}/review", data=form)
                self.assertEqual(review.status_code, 200)
                csrf = _field(client.get("/trades/record").text, "csrf")
                save = client.post(f"/trades/edit/{bid}/save",
                                   data={"csrf": csrf, "token": _field(review.text, "token")},
                                   follow_redirects=False)
                self.assertEqual(save.headers["location"], "/trades?notice=edited")
                after = next(r for r in self.rows() if r["id"] == bid)
                self.assertEqual((after["quantity"], after["price"], after["fee"]), (12.345, 1.234, 1.125))


class NumberEchoRouteTests(TradeWebBase):
    """#202: GET /trades/read-number gives the live reading under the number fields. It uses trades._number, the rule
    the submit uses. Generated values and a throwaway database only."""
    READ = [("1.234,56", "1,234.56", "1.234,56"), ("12,5", "12.5", "12,5"), ("12.5", "12.5", "12,5"),
            ("1000", "1,000", "1.000"), ("0,125", "0.125", "0,125"), ("1.2340", "1.234", "1,234"),
            ("1.234.567", "1,234,567", "1.234.567"), ("-5", "-5", "-5"), ("0", "0", "0")]
    AMBIGUOUS = [("1,000", "1 or 1,000", "1 oder 1.000"), ("1.000", "1 or 1,000", "1 oder 1.000"),
                 ("1,234", "1.234 or 1,234", "1,234 oder 1.234"), ("1.234", "1.234 or 1,234", "1,234 oder 1.234"),
                 ("12,345", "12.345 or 12,345", "12,345 oder 12.345")]
    ERRORS = ["abc", "1,234.56", "12.5,3", "nan", "inf", "-inf", "1,234,567", "1e999", "<b>1</b>", "12 5", "--1"]

    def tearDown(self):
        i18n.set_lang("en")
        super().tearDown()

    def german(self):
        return WebNumberTests.german_client(self)

    def read(self, value, client=None):
        return (client or self.client).get("/trades/read-number", params={"value": value})

    def test_read_values_in_english_and_german(self):
        german = self.german()
        for typed, en, de in self.READ:
            with self.subTest(typed=typed):
                self.assertEqual(self.read(typed).json(), {"state": "ok", "text": f"✓ read as {en}"})
                self.assertEqual(self.read(typed, german).json(), {"state": "ok", "text": f"✓ gelesen als {de}"})

    def test_ambiguous_values_name_the_decimal_reading_first(self):
        german = self.german()
        for typed, en, de in self.AMBIGUOUS:
            with self.subTest(typed=typed):
                self.assertEqual(self.read(typed).json(), {"state": "ambiguous", "text": f"? Ambiguous: {en}?"})
                self.assertEqual(self.read(typed, german).json(), {"state": "ambiguous", "text": f"? Mehrdeutig: {de}?"})

    def test_not_a_number(self):
        german = self.german()
        for typed in self.ERRORS:
            with self.subTest(typed=typed):
                self.assertEqual(self.read(typed).json(), {"state": "error", "text": "✗ Not a number"})
                self.assertEqual(self.read(typed, german).json(), {"state": "error", "text": "✗ Keine Zahl"})

    def test_an_empty_value_has_no_text(self):
        for typed in ("", "   "):
            self.assertEqual(self.read(typed).json(), {"state": "empty", "text": ""})

    def test_the_state_agrees_with_what_submit_does(self):
        from boersen_agent import trades
        values = [t for t, _, _ in self.READ + self.AMBIGUOUS] + self.ERRORS + ["1.234,5", "0,5", "+1,5", "1_000", "1e3"]
        for typed in values:
            with self.subTest(typed=typed):
                state = self.read(typed).json()["state"]
                try:
                    trades._number({"q": typed}, "q", "Quantity")
                    expected = "ok"
                except trades.TradeError as e:
                    expected = "ambiguous" if "ambiguous" in str(e) else "error"
                self.assertEqual(state, expected)

    def test_a_refusal_message_of_the_form_names_the_same_two_readings(self):
        response = self.review(dict(NEW_BUY, quantity="1,234"))
        self.assertIn("1,234 is ambiguous", response.text)
        self.assertEqual(self.read("1,234").json()["text"], "? Ambiguous: 1.234 or 1,234?")

    def test_needs_sign_in_and_gives_no_reading(self):
        anonymous = TestClient(self.app)
        response = anonymous.get("/trades/read-number", params={"value": "12"})
        self.assertEqual(response.status_code, 401)
        self.assertNotIn("read as", response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertNotIn("state", response.json())

    def test_the_answer_is_json_and_never_cached(self):
        response = self.read("12")
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertTrue(response.headers["content-type"].startswith("application/json"))

    def test_a_value_longer_than_40_characters_is_an_error(self):
        self.assertEqual(self.read("1" * 41).json(), {"state": "error", "text": "✗ Not a number"})
        self.assertEqual(self.read("1" * 40).json()["state"], "ok")

    def test_no_database_access_no_write_and_no_review_token(self):
        before = self.rows()
        with mock.patch("sqlite3.connect", side_effect=AssertionError("database opened")), \
             mock.patch.object(web_trades.Pending, "put", side_effect=AssertionError("token created")):
            for typed, *_ in self.READ + self.AMBIGUOUS:
                self.assertEqual(self.read(typed).status_code, 200)
        self.assertEqual(self.rows(), before)

    def test_a_value_with_html_is_returned_as_plain_text(self):
        self.assertEqual(self.read("<b>1</b>").json()["text"], "✗ Not a number")

    def test_the_form_pages_have_three_echo_elements_and_the_script(self):
        edit_id = self.rows()[0]["id"]
        for path in ("/trades/record", f"/trades/edit/{edit_id}"):
            html = self.client.get(path).text
            with self.subTest(path=path):
                for name in ("quantity", "price", "fee"):
                    self.assertRegex(html, rf'<input[^>]*id="{name}"[^>]*aria-describedby="{name}-echo"')
                    self.assertIn(f'<span class="number-echo" id="{name}-echo" aria-live="polite"></span>', html)
                self.assertEqual(html.count('<script src="/static/trade_form.js" defer></script>'), 1)

    def test_other_pages_do_not_load_the_script(self):
        for path in ("/trades", "/", "/positions"):
            self.assertNotIn("trade_form.js", self.client.get(path).text)

    def test_the_script_file_is_served_and_parses_nothing(self):
        response = self.client.get("/static/trade_form.js")
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.headers["content-type"].startswith("application/javascript"))
        self.assertIn("/trades/read-number", response.text)
        self.assertIn("textContent", response.text)
        self.assertNotIn("innerHTML", response.text)
        self.assertNotIn("parseFloat", response.text)

    def test_the_form_without_the_script_posts_and_refuses_as_before(self):
        refused = self.review(dict(NEW_BUY, quantity="1,000"))
        self.assertEqual(refused.status_code, 400)
        self.assertIn("1,000 is ambiguous", refused.text)
        self.assertEqual(self.review(dict(NEW_BUY, quantity="1.234,5")).status_code, 200)


class BondFeeReviewTests(TradeWebBase):
    """#189, criterion 9: the review of a bond buy with a fee shows the average price the trade leaves."""

    def test_bond_buy_with_fee_shows_the_average_of_98_5(self):
        review = self.review({"kind": "buy", "security": "new", "isin": "XS0000000004", "symbol": "",
                              "name": "1,0% Testanleihe 2030", "quantity": "10000", "price": "98", "currency": "EUR",
                              "fee": "50", "date": "2026-10-02"})
        self.assertEqual(review.status_code, 200)
        self.assertIn("98.5000", review.text)
        self.assertNotIn("98.0050", review.text)


if __name__ == "__main__":
    unittest.main()
