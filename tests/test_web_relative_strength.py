"""The calculated relative strength on the stock page and in GET /api/stocks/{key} (#161): rules.relative_strength on
the stored closes from Market.start, shown as a muted note under the newsletter RS. Generated data only, in a temporary
root: no data/agent.db, no provider, no network. The service checks pass a fixed "today"; the page checks use the
real one, as the price-flag and chart tests do."""
import dataclasses
import hashlib
import re
import sqlite3
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

from boersen_agent import i18n, marketdata, rules, settings_override as so
from boersen_agent.newsletter import name_key
from boersen_agent.web import auth, formats, stocks
from boersen_agent.web.app import create_app
from boersen_agent.web.store_ro import ReadOnlyStore
from tests import web_support as ws
from tests.price_flag_support import today as real_today
from tests.test_stocks import DISPO_LIST, LIST_700, seed_stocks

TODAY = date(2026, 12, 13)  # the fixed "today" of the service checks
WINDOW = int(15 * 30.44)  # 456 days: the 15-month window of rules.relative_strength
SHORT = "Calculated: not enough price history."
OLD = "Calculated: no recent price."
ALL_BSP = "BSP.DE"
BEISPIEL, OHNE_RS, HENKEL_VZ = "DE0000000001", "DE0000000003", "DE0000000002"
NOTE_RE = re.compile(r'<span class="rs-calc">Calculated: ([\d,.]+) \((BSP\.DE), close of ([^,]+), price ÷ '
                     r'15-month median × 100\)</span>')


def db_file(root: Path) -> Path:
    return root / "data" / "agent.db"


def closes_between(start: date, end: date, n: int, base: float = 10.0, newest: float = 12.0) -> list[tuple[date, float]]:
    """n closes from start to end (both included), evenly spaced, oldest first. Every close is base, the newest newest:
    so with n closes in the window the median is base and the value is newest * 100 / base."""
    span = (end - start).days
    days = sorted({start + timedelta(days=round(i * span / (n - 1))) for i in range(n)})
    assert len(days) == n, "the dates must be distinct"
    out = [(day, base) for day in days]
    out[-1] = (days[-1], newest)
    return out


def make_app(root: Path, **changes):
    """The web view with the history of 3 years (the default), so Market.start reaches back far enough for a 15-month
    window. ws.make_app uses 1 year."""
    cfg = dataclasses.replace(ws.make_cfg(root), history_years=3, **changes)
    return create_app(cfg, password_hash=auth.hash_password(ws.PASSWORD, n=2 ** 10), secret=ws.TEST_SECRET)


def insert_symbol(root: Path, isin: str, name: str, symbol: str) -> None:
    db = sqlite3.connect(db_file(root))
    with db:
        db.execute("INSERT INTO symbols (isin, name, symbol, currency, source, verified) VALUES (?,?,?,?,?,?)",
                   (isin, name, symbol, "EUR", "lookup", 0))
    db.close()


def insert_name_symbol(root: Path, name: str, symbol: str) -> None:
    db = sqlite3.connect(db_file(root))
    with db:
        db.execute("INSERT INTO name_symbols (name_key, name, symbol, source, verified) VALUES (?,?,?,?,?)",
                   (name_key(name), name, symbol, "lookup", 0))
    db.close()


def put_closes(root: Path, series: str, closes) -> None:
    db = sqlite3.connect(db_file(root))
    with db:
        for day, close in closes:
            db.execute("INSERT INTO prices (series, date, close) VALUES (?,?,?)", (series, day.isoformat(), close))
    db.close()


def set_rs(root: Path, name: str, rs) -> None:
    db = sqlite3.connect(db_file(root))
    with db:
        db.execute("UPDATE universe SET rs=? WHERE name=?", (rs, name))
    db.close()


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class CalculatedRsServiceTests(unittest.TestCase):
    """stocks.stock_payload with a fixed today: the arithmetic, the boundaries and the reasons."""

    def setUp(self):
        self.root = ws.make_root()
        self.addCleanup(ws.cleanup, self.root)
        seed_stocks(self.root)
        self.cfg = dataclasses.replace(ws.make_cfg(self.root), history_years=3)
        self.store = ReadOnlyStore.open(db_file(self.root))
        self.addCleanup(self.store.close)
        insert_symbol(self.root, BEISPIEL, "Beispiel AG", ALL_BSP)

    def calc(self, key: str, today: date = TODAY, cfg=None) -> dict:
        payload = stocks.stock_payload(self.store, key, cfg or self.cfg, today)
        self.assertIsNotNone(payload)
        return payload["calculated_rs"]

    def window_end_close(self, days_before_today: int = 0) -> date:
        return TODAY - timedelta(days=days_before_today)

    def test_value_is_rules_relative_strength_on_the_stored_closes(self):
        closes = closes_between(TODAY - timedelta(days=WINDOW), TODAY, 60)
        put_closes(self.root, f"test:{ALL_BSP}", closes)
        c = self.calc(BEISPIEL)
        expected = rules.relative_strength([(d.isoformat(), v) for d, v in closes], 15)
        self.assertEqual(c, {"value": expected, "as_of": TODAY.isoformat(), "symbol": ALL_BSP, "reason": None})
        self.assertEqual(c["value"], 120.0)  # the newest close 12 over the median 10, not the newest close itself

    def test_sixty_closes_in_the_window_give_a_value_and_fifty_nine_do_not(self):
        put_closes(self.root, f"test:{ALL_BSP}", closes_between(TODAY - timedelta(days=WINDOW), TODAY, 60))
        self.assertEqual(self.calc(BEISPIEL)["value"], 120.0)
        db = sqlite3.connect(db_file(self.root))
        with db:
            db.execute("DELETE FROM prices")
        db.close()
        put_closes(self.root, f"test:{ALL_BSP}", closes_between(TODAY - timedelta(days=WINDOW), TODAY, 59))
        c = self.calc(BEISPIEL)
        self.assertIsNone(c["value"])
        self.assertEqual(c["reason"], "short_history")

    def test_first_close_31_days_after_window_start_counts_32_does_not(self):
        start = TODAY - timedelta(days=WINDOW)
        put_closes(self.root, f"test:{ALL_BSP}", closes_between(start + timedelta(days=31), TODAY, 70))
        self.assertEqual(self.calc(BEISPIEL)["value"], 120.0)
        db = sqlite3.connect(db_file(self.root))
        with db:
            db.execute("DELETE FROM prices")
        db.close()
        put_closes(self.root, f"test:{ALL_BSP}", closes_between(start + timedelta(days=32), TODAY, 70))
        c = self.calc(BEISPIEL)
        self.assertIsNone(c["value"])
        self.assertEqual(c["reason"], "short_history")

    def test_newest_close_10_days_old_counts_11_days_gives_no_recent_price(self):
        ten = self.window_end_close(10)
        put_closes(self.root, f"test:{ALL_BSP}", closes_between(ten - timedelta(days=WINDOW), ten, 60))
        self.assertEqual(self.calc(BEISPIEL)["value"], 120.0)
        db = sqlite3.connect(db_file(self.root))
        with db:
            db.execute("DELETE FROM prices")
        db.close()
        eleven = self.window_end_close(11)
        put_closes(self.root, f"test:{ALL_BSP}", closes_between(eleven - timedelta(days=WINDOW), eleven, 60))
        c = self.calc(BEISPIEL)
        self.assertIsNone(c["value"])
        self.assertEqual(c, {"value": None, "as_of": eleven.isoformat(), "symbol": ALL_BSP, "reason": "old_price"})

    def test_no_symbol_and_a_symbol_without_closes_are_not_enough_history(self):
        no_symbol = self.calc(HENKEL_VZ)  # no symbol row for this name
        self.assertEqual(no_symbol, {"value": None, "as_of": None, "symbol": None, "reason": "short_history"})
        without_closes = self.calc(BEISPIEL)  # the symbol is stored, but no closes
        self.assertEqual(without_closes, {"value": None, "as_of": None, "symbol": ALL_BSP, "reason": "short_history"})

    def test_henkel_does_not_take_the_prices_of_henkel_vz(self):
        # Bug #39 direction: the symbol is stored under the name "Henkel Vz" (name_symbols), Henkel must not get it.
        insert_name_symbol(self.root, "Henkel Vz", "HVZ.DE")
        put_closes(self.root, "test:HVZ.DE", closes_between(TODAY - timedelta(days=WINDOW), TODAY, 60))
        plain = self.calc(rs_key_for("Henkel"))
        self.assertEqual(plain, {"value": None, "as_of": None, "symbol": None, "reason": "short_history"})
        vz = self.calc(HENKEL_VZ)
        self.assertEqual(vz["value"], 120.0)
        self.assertEqual(vz["symbol"], "HVZ.DE")
        self.assertEqual(vz["as_of"], TODAY.isoformat())

    def test_henkel_vz_does_not_take_the_prices_of_henkel(self):
        insert_name_symbol(self.root, "Henkel", "HEN3.DE")
        put_closes(self.root, "test:HEN3.DE", closes_between(TODAY - timedelta(days=WINDOW), TODAY, 60))
        plain = self.calc(rs_key_for("Henkel"))
        self.assertEqual(plain["value"], 120.0)
        self.assertEqual(plain["symbol"], "HEN3.DE")
        vz = self.calc(HENKEL_VZ)
        self.assertEqual(vz, {"value": None, "as_of": None, "symbol": None, "reason": "short_history"})

    def test_changed_rs_months_changes_the_window_and_the_number(self):
        # 100 older closes at 20 (outside the 15-month window, inside 30 months), then the 60 recent closes.
        older = [(TODAY - timedelta(days=900 - 4 * i), 20.0) for i in range(100)]
        put_closes(self.root, f"test:{ALL_BSP}", older + closes_between(TODAY - timedelta(days=WINDOW), TODAY, 60))
        self.assertEqual(self.calc(BEISPIEL)["value"], 120.0)  # 15 months: only the recent closes, median 10
        thirty = dataclasses.replace(self.cfg, rules={**self.cfg.rules, "rs_months": 30})
        c = self.calc(BEISPIEL, cfg=thirty)
        self.assertEqual(c["value"], 60.0)  # 30 months: the older 20s are the median, 12 * 100 / 20

    def test_stock_without_rs_row_still_gets_its_calculated_value(self):
        insert_symbol(self.root, OHNE_RS, "Ohne RS AG", "OHN.DE")
        put_closes(self.root, "test:OHN.DE", closes_between(TODAY - timedelta(days=WINDOW), TODAY, 60))
        c = self.calc(OHNE_RS)
        self.assertEqual((c["value"], c["symbol"]), (120.0, "OHN.DE"))


def rs_key_for(name: str) -> str:
    return stocks.rs_key(LIST_700, name)


class CalculatedRsPageTests(unittest.TestCase):
    """The stock page and the API with the real today: the note's place, its texts and the no-call rule."""

    def setUp(self):
        self.root = ws.make_root()
        self.addCleanup(ws.cleanup, self.root)
        ws.seed(self.root)
        seed_stocks(self.root)
        insert_symbol(self.root, BEISPIEL, "Beispiel AG", ALL_BSP)
        self.today = real_today()
        self.app = make_app(self.root)
        self.client = TestClient(self.app)
        self.client.post("/login", data={"password": ws.PASSWORD})
        self.addCleanup(i18n.set_lang, "en")

    def give_closes(self, series=f"test:{ALL_BSP}", end=None, n=60):
        end = end or self.today
        put_closes(self.root, series, closes_between(end - timedelta(days=WINDOW), end, n))

    def stock_html(self, key=BEISPIEL, client=None) -> str:
        r = (client or self.client).get(f"/stocks/{key}")
        self.assertEqual(r.status_code, 200)
        return r.text

    def test_rs_row_shows_the_newsletter_value_first_and_the_note_beneath_in_the_same_cell(self):
        self.give_closes()
        html = self.stock_html()
        cell = re.search(r'<td class="num">88\.00(<span class="rs-calc">.*?</span>)</td>', html)
        self.assertIsNotNone(cell, "the RS cell must hold 88.00 followed by the note")
        self.assertRegex(cell.group(1), NOTE_RE.pattern)
        self.assertIn(f"close of {formats.date_short(self.today.isoformat())}", html)
        self.assertIn("Calculated: 120.00 (BSP.DE,", html)

    def test_the_note_follows_a_stored_rs_months_at_once(self):
        self.give_closes(n=200)  # the 12-month window still holds the 60 closes the median needs
        self.assertRegex(self.stock_html(), NOTE_RE)
        token = re.search(r'name="csrf" value="([^"]*)"', self.client.get("/settings").text).group(1)
        form = {name: f"{self.app.state.cfg.rule(name):g}" for name in so.RULES}
        form.update(rs_months="12", csrf=token)
        r = self.client.post("/settings/rules", data=form, follow_redirects=False)
        self.assertEqual(r.status_code, 303)
        html = self.stock_html()
        self.assertIn("price ÷ 12-month median × 100", html)
        self.assertNotRegex(html, NOTE_RE)  # the fixed text of the methods list is not the calculated note
        self.assertIn("Calculated: 120.00 (BSP.DE,", html)

    def test_api_gives_the_same_value_and_the_newsletter_value_is_unchanged(self):
        self.give_closes()
        body = self.client.get(f"/api/stocks/{BEISPIEL}").json()
        self.assertEqual(body["universe"]["rs"], 88.0)
        self.assertEqual(body["calculated_rs"], {"value": 120.0, "as_of": self.today.isoformat(),
                                                 "symbol": ALL_BSP, "reason": None})

    def test_no_rs_row_shows_the_note_under_no_rs_data_with_or_without_a_dispo_row(self):
        insert_symbol(self.root, OHNE_RS, "Ohne RS AG", "OHN.DE")
        self.give_closes("test:OHN.DE")
        html = self.stock_html(OHNE_RS)
        box = html.index("No RS data")
        note = html.index("Calculated: 120.00 (OHN.DE,")
        self.assertGreater(note, box)
        self.assertIn('</div><p class="rs-calc">Calculated: 120.00 (OHN.DE,', html)
        self.assertIn("Dispo list", html)  # the Dispo row is still there
        none = self.stock_html(HENKEL_VZ)  # Dispo only, no symbol
        self.assertIn(f'</div><p class="rs-calc">{SHORT}</p>', none)

    def test_rs_row_without_a_newsletter_value_shows_the_marker_and_the_note(self):
        insert_name_symbol(self.root, "Henkel", "HEN3.DE")
        self.give_closes("test:HEN3.DE")
        set_rs(self.root, "Henkel", None)
        html = self.stock_html(rs_key_for("Henkel"))
        self.assertIn('<td class="num"><span class="muted">–</span><span class="rs-calc">Calculated: 120.00 (HEN3.DE,',
                      html)

    def test_an_old_price_shows_no_number(self):
        self.give_closes(end=self.today - timedelta(days=11))
        html = self.stock_html()
        self.assertIn(f'<span class="rs-calc">{OLD}</span>', html)
        self.assertIsNone(re.search(r"Calculated: [\d,.]+ \(", html))

    def test_german_page_shows_the_german_note(self):
        client = TestClient(make_app(self.root, report_language="de"))
        client.post("/login", data={"password": ws.PASSWORD})
        self.give_closes()
        html = self.stock_html(client=client)
        self.assertIn(f"Berechnet: 120,00 (BSP.DE, Schlusskurs vom {self.today:%d.%m.%Y}, "
                      "Kurs ÷ 15-Monats-Median × 100)", html)
        self.assertNotIn("Calculated:", html)

    def test_stock_list_has_no_calculated_value(self):
        self.give_closes()
        html = self.client.get("/stocks").text
        self.assertNotIn("Calculated", html)
        self.assertNotIn("rs-calc", html)

    def test_page_and_api_make_no_provider_call_and_no_write(self):
        self.give_closes()
        db = db_file(self.root)
        before = digest(db)
        with mock.patch.object(marketdata.Market, "history", side_effect=AssertionError("provider call")), \
                mock.patch.object(marketdata.Market, "quote", side_effect=AssertionError("provider call")), \
                mock.patch.object(marketdata.Market, "_refresh", side_effect=AssertionError("provider call")), \
                mock.patch("urllib.request.urlopen", side_effect=AssertionError("network call")):
            self.assertIn("Calculated: 120.00", self.stock_html())
            self.assertEqual(self.client.get(f"/api/stocks/{BEISPIEL}").status_code, 200)
        self.assertEqual(digest(db), before, "agent.db changed by a read")


if __name__ == "__main__":
    unittest.main()
