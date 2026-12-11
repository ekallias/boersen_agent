"""Foreign cash without an exchange rate leaves the web view's total incomplete (#56). Generated data only:
snapshots are built with portfolio.valuation() and a fake market, so the stored shape is the real one."""
import unittest
from types import SimpleNamespace

from fastapi.testclient import TestClient

from boersen_agent.portfolio import Holding, valuation
from boersen_agent.store import Store
from tests import web_support as ws

DASH = '<span class="muted">–</span>'  # the muted dash for a missing value

OLDER, LATEST = "2026-11-04", ws.DAILY_DATE


def market(prices):
    """prices: symbol -> (price, currency). Any other symbol has no quote, e.g. EURCHF=X without a rate."""
    def quote(symbol):
        if symbol not in prices:
            return None
        price, currency = prices[symbol]
        return SimpleNamespace(price=price, currency=currency)
    return SimpleNamespace(quote=quote)


STOCK = Holding("DE0000000001", "DE0000000001", "BSP.DE", "Beispiel AG", 10, 40.0, "EUR", "2026-11-05", asset="stock")
CASH_CHF = Holding("CASH:CHF", None, "CASH", "Cash CHF", 300, 1.0, "CHF", "2026-11-05", asset="cash")
CASH_EUR = Holding("CASH:EUR", None, "CASH", "Cash EUR", 100, 1.0, "EUR", "2026-11-05", asset="cash")
STOCK_PRICES = {"BSP.DE": (50.0, "EUR")}


def snapshot(holdings, prices=STOCK_PRICES):
    """valuation() of the holdings with the given quotes; its total and rows are what a run stores."""
    return valuation(holdings, market(prices), SimpleNamespace(symbols={}), lambda h: (h.symbol, True))


class ForeignCashTestCase(unittest.TestCase):
    def setUp(self):
        self.root = ws.make_root()
        self.addCleanup(ws.cleanup, self.root)
        ws.seed(self.root)  # the seed's latest snapshot (1000, no rows) is replaced by each test's snapshot
        self.client = TestClient(ws.make_app(self.root))
        self.client.post("/api/login", json={"password": ws.PASSWORD})

    def store_snapshot(self, date, v):
        store = Store(self.root / "data" / "agent.db")
        store.save_snapshot(date, v["total_eur"], {"rows": v["rows"], "equity_share": 0.0})
        store.close()


class ForeignCashPositionsTests(ForeignCashTestCase):
    def setUp(self):
        super().setUp()
        self.v = snapshot([STOCK, CASH_CHF])  # 500 EUR stock; CHF cash has no rate, so no EUR value
        self.store_snapshot(LATEST, self.v)

    def test_valuation_counts_the_cash_as_unpriced(self):
        # #58: the cash is unpriced like a security without a quote, so the run stores no total for the day.
        self.assertIsNone(self.v["total_eur"])
        self.assertEqual(self.v["known_total_eur"], 500.0)
        self.assertEqual(self.v["missing"], ["Cash CHF"])
        self.assertFalse(self.v["strategy"]["complete"])
        self.assertIsNone(next(r for r in self.v["rows"] if r["key"] == "CASH:CHF")["value_eur"])

    def test_total_is_null_and_known_total_is_the_priced_sum(self):
        body = self.client.get("/api/positions").json()
        self.assertIsNone(body["total_eur"])
        self.assertEqual(body["known_total_eur"], 500.0)

    def test_note_names_the_cash_row(self):
        body = self.client.get("/api/positions").json()
        self.assertTrue(body["notes"][0].startswith("Incomplete: no price for "))
        self.assertIn("Cash CHF", body["notes"][0])

    def test_weights_and_shares_use_the_priced_rows(self):
        body = self.client.get("/api/positions").json()
        stock = next(r for r in body["rows"] if r["key"] == "DE0000000001")
        self.assertEqual(stock["weight_pct"], 100.0)
        self.assertEqual(body["strategy"]["actual_pct"]["stocks"], 100.0)

    def test_page_says_partial_total_incomplete(self):
        text = self.client.get("/positions").text
        self.assertIn("partial total 500.00 EUR, incomplete", text)
        self.assertNotIn("· total 500.00 EUR", text)

    def test_what_if_uses_the_priced_rows_and_keeps_the_note(self):
        body = self.client.get("/api/strategy/whatif?stocks=60&bonds=20&cash=20").json()
        self.assertEqual(body["actual_pct"]["stocks"], 100.0)
        self.assertTrue(body["notes"][0].startswith("Incomplete: no price for "))


class ForeignCashOnlyTests(ForeignCashTestCase):
    def setUp(self):
        super().setUp()
        self.store_snapshot(LATEST, snapshot([CASH_CHF]))  # only CHF cash, no rate: the stored total is 0

    def test_total_and_known_total_are_null_not_zero(self):
        body = self.client.get("/api/positions").json()
        self.assertIsNone(body["total_eur"])
        self.assertIsNone(body["known_total_eur"])
        self.assertTrue(all(v is None for v in body["strategy"]["actual_pct"].values()))

    def test_page_shows_a_dash_not_zero(self):
        text = self.client.get("/positions").text
        self.assertIn("· total " + DASH, text)
        self.assertNotIn("total 0.00 EUR", text)

    def test_zero_cash_balance_without_a_rate_is_unpriced_too(self):
        zero = Holding("CASH:CHF", None, "CASH", "Cash CHF", 0, 1.0, "CHF", "2026-11-05", asset="cash")
        self.store_snapshot(LATEST, snapshot([zero]))
        body = self.client.get("/api/positions").json()
        self.assertIsNone(body["total_eur"])
        self.assertIn("Cash CHF", body["notes"][0])


class ForeignCashOverviewTests(ForeignCashTestCase):
    def setUp(self):
        super().setUp()
        self.store_snapshot(OLDER, snapshot([STOCK, CASH_EUR], prices=STOCK_PRICES))  # complete: 600 EUR
        self.store_snapshot(LATEST, snapshot([STOCK, CASH_CHF]))  # incomplete: CHF cash has no rate

    def test_latest_total_is_null_and_older_dates_keep_their_values(self):
        body = self.client.get("/api/overview").json()
        self.assertIsNone(body["total_eur"])
        history = {h["date"]: h["total_eur"] for h in body["value_history"]}
        self.assertEqual(history[OLDER], 600.0)
        self.assertIsNone(history[LATEST])

    def test_page_shows_incomplete_instead_of_a_value_and_unknown_in_history(self):
        text = self.client.get("/").text
        self.assertIn('<div class="label">Portfolio value</div>', text)
        self.assertIn('<div class="value incomplete-value">incomplete</div>', text)
        self.assertIn(f'<td class="num">{DASH}</td>', text)  # the history row's Total cell, not any dash

    def test_a_complete_latest_snapshot_keeps_its_value(self):
        store = Store(self.root / "data" / "agent.db")
        store.save_snapshot(LATEST, 815.79, {"rows": [r for r in snapshot([STOCK, CASH_CHF],
                                                                           {**STOCK_PRICES, "EURCHF=X": (0.95, "CHF")})["rows"]],
                                              "equity_share": 0.0})
        store.close()
        body = self.client.get("/api/overview").json()
        self.assertIsNotNone(body["total_eur"])
        self.assertIsNotNone(dict((h["date"], h["total_eur"]) for h in body["value_history"])[LATEST])
        self.assertIn("Portfolio value", self.client.get("/").text)


class OldStoredSnapshotTests(ForeignCashTestCase):
    """Snapshots stored before #58 keep a number that leaves the cash out, next to a null cash row.
    The web view must still show them as incomplete."""

    def setUp(self):
        super().setUp()
        v = snapshot([STOCK, CASH_CHF])
        store = Store(self.root / "data" / "agent.db")
        store.save_snapshot(LATEST, 500.0, {"rows": v["rows"], "equity_share": 0.0})
        store.close()

    def test_old_number_is_not_shown_as_a_total(self):
        body = self.client.get("/api/positions").json()
        self.assertIsNone(body["total_eur"])
        self.assertEqual(body["known_total_eur"], 500.0)
        self.assertIn("Cash CHF", body["notes"][0])

    def test_page_says_partial_total_incomplete(self):
        self.assertIn("partial total 500.00 EUR, incomplete", self.client.get("/positions").text)


class ValuationUnpricedCashTests(unittest.TestCase):
    def test_foreign_cash_without_a_rate_is_missing(self):
        v = snapshot([STOCK, CASH_CHF])
        self.assertEqual(v["missing"], ["Cash CHF"])
        self.assertIsNone(v["total_eur"])
        self.assertEqual(v["known_total_eur"], 500.0)
        self.assertFalse(v["strategy"]["complete"])

    def test_zero_foreign_balance_without_a_rate_is_missing(self):
        zero = Holding("CASH:CHF", None, "CASH", "Cash CHF", 0, 1.0, "CHF", "2026-11-05", asset="cash")
        v = snapshot([STOCK, zero])
        self.assertEqual(v["missing"], ["Cash CHF"])
        self.assertIsNone(v["total_eur"])

    def test_eur_cash_and_foreign_cash_with_a_rate_are_priced(self):
        prices = {**STOCK_PRICES, "EURCHF=X": (0.95, "CHF")}
        v = snapshot([STOCK, CASH_EUR, CASH_CHF], prices)
        self.assertEqual(v["missing"], [])
        self.assertIsNotNone(v["total_eur"])
        self.assertTrue(v["strategy"]["complete"])


class CompleteSnapshotTests(ForeignCashTestCase):
    def test_cash_with_a_rate_keeps_the_stored_total_and_no_note(self):
        prices = {**STOCK_PRICES, "EURCHF=X": (0.95, "CHF")}
        v = snapshot([STOCK, CASH_CHF], prices)
        self.assertIsNotNone(v["total_eur"])
        self.store_snapshot(LATEST, v)
        body = self.client.get("/api/positions").json()
        self.assertEqual(body["total_eur"], v["total_eur"])
        self.assertEqual(body["known_total_eur"], v["total_eur"])
        self.assertFalse(any(n.startswith("Incomplete") for n in body["notes"]))
        self.assertIn(f"total {v['total_eur']:,.2f} EUR", self.client.get("/positions").text)

    def test_no_stored_rows_keeps_the_stored_total(self):
        body = self.client.get("/api/positions").json()  # the seed's snapshot: total 1000, no rows
        self.assertEqual(body["total_eur"], 1000.0)
        self.assertEqual(body["known_total_eur"], 1000.0)


if __name__ == "__main__":
    unittest.main()
