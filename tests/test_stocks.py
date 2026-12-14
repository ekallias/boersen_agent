"""The stock view (#30): every stock of the latest newsletter issue, Dispo and RS list. Generated data only."""
import hashlib
import unittest
from types import SimpleNamespace

from fastapi.testclient import TestClient

from boersen_agent.newsletter import name_key
from boersen_agent.store import Store
from boersen_agent.web.stocks import rs_key
from tests import web_support as ws

DASH = '<span class="muted">–</span>'  # the muted dash for a missing value

NEW_KEY, NEW_DATE = "2026-30", "2026-12-03"
OLD_KEY, OLD_DATE = "2026-10", "2026-02-01"
RUN_DATE = "2026-12-05"
DISPO_LIST, LIST_700, LIST_EU, LIST_MASS = "Dispo", "700er-Liste", "Europa-Liste", "Massenliste"


def dispo(isin, name, **kw):
    row = {"isin": isin, "name": name, "list": DISPO_LIST, "sector": "Chemie", "rec_date": "2026-11-20",
           "rec_price": 40.5, "price_today": 45.0, "kgv": 12.3, "stop_9m": 38.0, "rec": "K"}
    row.update(kw)
    return row


def rs(list_name, rank, name, **kw):
    row = {"list": list_name, "list_rank": rank, "name": name, "rs": 50.0, "ht": "", "kuv": 1.0, "kbv": 1.5}
    row.update(kw)
    return row


DISPO_ROWS = [
    dispo("DE0000000001", "Beispiel AG"),                                       # joined to a RS row
    dispo("DE0000000002", "Henkel Vz", rec="H", rec_price=None, kgv=None, sector="Konsumgüter"),
    dispo("DE0000000003", "Ohne RS AG", rec="V", sector="", stop_9m=0.0, kgv=None),   # missing and real zero
    dispo("DE0000000004", "Doppelt AG", rec="K"),                               # two RS rows: no join
]
RS_ROWS = [
    rs(LIST_700, 1, "Beispiel AG", rs=88.0, ht="H", kuv=1.2, kbv=2.1),
    rs(LIST_700, 2, "Henkel", rs=70.0),                                        # not 'Henkel Vz': no join
    rs(LIST_700, 3, "Nur RS SE", rs=60.0),
    rs(LIST_700, 4, "SIEMENS AG NAMENS-AKTIEN O.N.", rs=55.0),
    rs(LIST_700, 5, "Doppelt AG", rs=50.0),
    rs(LIST_EU, 2, "Doppelt AG", rs=30.0),
    rs(LIST_EU, 3, "Europa Only", rs=20.0),
] + [rs(LIST_MASS, i, f"Massen AG {i:03d}", rs=10.0 + i / 1000) for i in range(1, 521)]

# Unjoined RS rows: Henkel, Nur RS SE, Siemens, both Doppelt AG rows, Europa Only (6), and 520 mass rows
UNJOINED_RS = 6 + 520
TOTAL_ITEMS = len(DISPO_ROWS) + UNJOINED_RS


def save_issue(store, key, date, dispo_rows, universe_rows):
    store.save_issue(SimpleNamespace(key=key, date=date, dashboard={}, depot={}, warnings=[], dispo=dispo_rows,
                                     universe=universe_rows, sectors=[], calls={}), None, f"{date}T08:00:00+01:00")


def seed_stocks(root):
    store = Store(root / "data" / "agent.db")
    save_issue(store, OLD_KEY, OLD_DATE, [dispo("DE0000000009", "Altalt AG")], [])
    save_issue(store, NEW_KEY, NEW_DATE, DISPO_ROWS, RS_ROWS)
    # Stored calls of one run: an exact-name call for Massen AG 001, and two calls with the same name (ambiguous)
    store.save_suggestions(RUN_DATE, f"issue:{NEW_KEY}", [
        {"key": "name:massen001", "name": "Massen AG 001", "action": "BUY", "confidence": 40, "isin": None},
        {"key": "name:doppelt-a", "name": "Doppelt AG", "action": "WATCH", "confidence": 50, "isin": None},
        {"key": "name:doppelt-b", "name": "Doppelt AG", "action": "WATCH", "confidence": 50, "isin": None},
    ])
    store.close()


class StocksTestCase(unittest.TestCase):
    def setUp(self):
        self.root = ws.make_root()
        self.addCleanup(ws.cleanup, self.root)
        ws.seed(self.root)
        seed_stocks(self.root)
        self.app = ws.make_app(self.root)
        self.client = TestClient(self.app)
        self.client.post("/api/login", json={"password": ws.PASSWORD})
        self.anon = TestClient(self.app)


class StockListTests(StocksTestCase):
    def test_list_returns_every_stock_of_the_latest_issue_without_a_limit(self):
        body = self.client.get("/api/stocks").json()
        self.assertEqual(body["issue_key"], NEW_KEY)
        self.assertEqual(body["issue_date"], NEW_DATE)
        self.assertEqual(len(body["items"]), TOTAL_ITEMS)
        self.assertEqual(len({i["key"] for i in body["items"]}), TOTAL_ITEMS)  # no two stocks merged

    def test_older_issue_stocks_are_not_listed(self):
        keys = {i["key"] for i in self.client.get("/api/stocks").json()["items"]}
        self.assertNotIn("DE0000000009", keys)
        self.assertEqual(self.client.get("/api/stocks/DE0000000009").status_code, 404)

    def test_stock_keys_are_isin_or_rs_key_from_list_and_name(self):
        keys = {i["key"] for i in self.client.get("/api/stocks").json()["items"]}
        self.assertIn("DE0000000001", keys)
        self.assertIn(rs_key(LIST_700, "Henkel"), keys)
        self.assertNotEqual(rs_key(LIST_700, "Doppelt AG"), rs_key(LIST_EU, "Doppelt AG"))

    def test_search_ignores_case_and_matches_isin(self):
        names = [i["name"] for i in self.client.get("/api/stocks?q=HENKEL").json()["items"]]
        self.assertEqual(sorted(names), ["Henkel", "Henkel Vz"])          # two stocks, not merged
        self.assertEqual([i["key"] for i in self.client.get("/api/stocks?q=DE0000000002").json()["items"]],
                         ["DE0000000002"])

    def test_search_without_match_is_empty_with_200(self):
        r = self.client.get("/api/stocks?q=nichtda")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["items"], [])

    def test_list_filter_narrows_by_newsletter_list(self):
        items = self.client.get(f"/api/stocks?list={LIST_EU}").json()["items"]
        self.assertEqual([i["name"] for i in items], ["Doppelt AG", "Europa Only"])
        items = self.client.get(f"/api/stocks?list={LIST_MASS}").json()["items"]
        self.assertEqual(len(items), 520)

    def test_list_and_search_combine(self):
        items = self.client.get(f"/api/stocks?q=doppelt&list={LIST_700}").json()["items"]
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["key"], rs_key(LIST_700, "Doppelt AG"))

    def test_list_page_has_nav_link_search_and_filter_without_javascript(self):
        text = self.client.get("/stocks").text
        self.assertIn('href="/stocks"', self.client.get("/").text)
        self.assertIn('name="q"', text)
        self.assertIn(f'<option value="{LIST_EU}"', text)
        self.assertIn(f"Latest issue {NEW_KEY} (3 Dec 2026)", text)

    def test_list_page_says_when_nothing_matches(self):
        self.assertIn("No stocks match “nichtda”.", self.client.get("/stocks?q=nichtda").text)

    def test_names_are_tidied_like_elsewhere(self):
        names = {i["name"] for i in self.client.get("/api/stocks").json()["items"]}
        self.assertIn("Siemens AG", names)


class StockPageTests(StocksTestCase):
    def test_joined_stock_shows_both_lists(self):
        body = self.client.get("/api/stocks/DE0000000001").json()
        self.assertEqual(body["dispo"]["list"], DISPO_LIST)
        self.assertEqual(body["dispo"]["rec"], "K")
        self.assertEqual(body["universe"]["list"], LIST_700)
        self.assertEqual(body["universe"]["rs"], 88.0)
        self.assertEqual(body["universe"]["ht"], "H")

    def test_price_is_labelled_as_price_in_issue_on_the_page(self):
        text = self.client.get("/stocks/DE0000000001").text
        self.assertIn("Price in issue 3 Dec 2026", text)
        self.assertIn("88.00", text)

    def test_missing_values_show_dash_and_a_real_zero_shows_zero(self):
        body = self.client.get("/api/stocks/DE0000000003").json()
        self.assertIsNone(body["dispo"]["kgv"])
        self.assertEqual(body["dispo"]["stop_9m"], 0.0)
        self.assertIsNone(body["dispo"]["sector"])
        text = self.client.get("/stocks/DE0000000003").text
        self.assertIn(f'KGV</th><td class="num">{DASH}</td>', text)
        self.assertIn('9-month stop</th><td class="num">0.00</td>', text)

    def test_dispo_only_stock_says_no_rs_row_matches(self):
        body = self.client.get("/api/stocks/DE0000000002").json()
        self.assertIsNone(body["universe"])
        self.assertIsNone(body["dispo"]["rec_price"])
        self.assertIn("No RS list row has this exact full name", self.client.get("/stocks/DE0000000002").text)

    def test_name_vz_and_name_stay_separate(self):
        vz = self.client.get("/api/stocks/DE0000000002").json()
        plain = self.client.get(f"/api/stocks/{rs_key(LIST_700, 'Henkel')}").json()
        self.assertEqual(vz["name"], "Henkel Vz")
        self.assertIsNone(vz["universe"])
        self.assertEqual(plain["name"], "Henkel")
        self.assertIsNone(plain["dispo"])
        self.assertEqual(plain["universe"]["rs"], 70.0)

    def test_rs_only_stock_has_no_dispo_data(self):
        body = self.client.get(f"/api/stocks/{rs_key(LIST_700, 'Nur RS SE')}").json()
        self.assertIsNone(body["dispo"])
        self.assertIsNone(body["isin"])
        self.assertEqual(body["universe"]["list_rank"], 3)

    def test_duplicate_name_on_two_rs_lists_is_not_joined_and_not_merged(self):
        body = self.client.get("/api/stocks/DE0000000004").json()
        self.assertIsNone(body["universe"])
        in_700 = self.client.get(f"/api/stocks/{rs_key(LIST_700, 'Doppelt AG')}").json()
        in_eu = self.client.get(f"/api/stocks/{rs_key(LIST_EU, 'Doppelt AG')}").json()
        self.assertEqual(in_700["universe"]["rs"], 50.0)
        self.assertEqual(in_eu["universe"]["rs"], 30.0)
        self.assertIsNone(in_700["call"])                                   # two calls with this name

    def test_stored_call_with_the_same_isin_links_to_securities(self):
        body = self.client.get("/api/stocks/DE0000000001").json()
        self.assertEqual(body["call"], {"key": "DE0000000001", "name": "Beispiel AG"})
        self.assertIn('href="/securities/DE0000000001"', self.client.get("/stocks/DE0000000001").text)

    def test_stored_call_with_the_exact_name_links_to_securities(self):
        body = self.client.get(f"/api/stocks/{rs_key(LIST_MASS, 'Massen AG 001')}").json()
        self.assertEqual(body["call"], {"key": "name:massen001", "name": "Massen AG 001"})

    def test_unknown_stock_is_404(self):
        r = self.client.get("/api/stocks/DE9999999999")
        self.assertEqual(r.status_code, 404)
        self.assertEqual(r.json()["error"], "not_found")
        page = self.client.get("/stocks/DE9999999999")
        self.assertEqual(page.status_code, 404)
        self.assertIn("No stock in the latest issue here.", page.text)

    def test_rs_only_stock_page_loads(self):
        self.assertEqual(self.client.get(f"/stocks/{rs_key(LIST_700, 'SIEMENS AG NAMENS-AKTIEN O.N.')}").status_code,
                         200)


class SignInAndEmptyTests(StocksTestCase):
    def test_pages_and_api_need_a_sign_in(self):
        self.assertEqual(self.anon.get("/api/stocks").json()["error"], "unauthorized")
        self.assertEqual(self.anon.get("/api/stocks/DE0000000001").status_code, 401)
        for url in ("/stocks", "/stocks/DE0000000001"):
            r = self.anon.get(url, follow_redirects=False)
            self.assertEqual(r.status_code, 303)
            self.assertEqual(r.headers["location"], "/login")

    def test_no_database_gives_an_empty_list_with_200(self):
        root = ws.make_root()
        self.addCleanup(ws.cleanup, root)
        client = TestClient(ws.make_app(root))
        client.post("/api/login", json={"password": ws.PASSWORD})
        body = client.get("/api/stocks").json()
        self.assertIsNone(body["issue_key"])
        self.assertEqual(body["items"], [])
        self.assertEqual(client.get("/stocks").status_code, 200)
        self.assertEqual(client.get("/api/stocks/DE0000000001").status_code, 404)

    def test_database_without_issues_gives_an_empty_list_with_200(self):
        root = ws.make_root()
        self.addCleanup(ws.cleanup, root)
        Store(root / "data" / "agent.db").close()
        client = TestClient(ws.make_app(root))
        client.post("/api/login", json={"password": ws.PASSWORD})
        body = client.get("/api/stocks").json()
        self.assertIsNone(body["issue_key"])
        self.assertEqual(body["items"], [])
        self.assertIn("No newsletter issue has been ingested yet.", client.get("/stocks").text)


class ReadOnlyTests(StocksTestCase):
    def test_requests_do_not_change_the_database_file(self):
        db = self.root / "data" / "agent.db"
        before = hashlib.sha256(db.read_bytes()).hexdigest()
        for url in ("/api/stocks", "/api/stocks?q=henkel&list=Dispo", "/api/stocks/DE0000000001",
                    "/stocks", "/stocks/DE0000000001", "/api/stocks/DE9999999999"):
            self.client.get(url)
        self.assertEqual(hashlib.sha256(db.read_bytes()).hexdigest(), before)


ISIN_KEY, ISIN_DATE = "2026-40", "2026-12-10"
WARNING = "Test warning: price data check"  # a stored price-status reason, shown as is
SIEMENS_ISIN = "DE0000000101"  # the symbols row of 'Siemens AG' (RS-only) and of 'Siemens Dispo AG' (Dispo)


def seed_isin_by_name(root):
    """Generated data only (#159): an RS-only stock gets the ISIN of its one exact-name symbols row, no more."""
    store = Store(root / "data" / "agent.db")
    save_issue(store, ISIN_KEY, ISIN_DATE, [
        dispo("DE0000000002", "Henkel Vz"),                       # its symbols row (other ISIN) must not be used
        dispo("DE0000000003", "Ohne RS AG"),                      # its own symbols row (other ISIN) must not win
        dispo(SIEMENS_ISIN, "Siemens Dispo AG"),                  # same ISIN as the RS-only 'Siemens AG'
    ], [
        rs(LIST_700, 1, "Siemens AG", rs=45.0),
        rs(LIST_700, 2, "Henkel", rs=70.0),
        rs(LIST_700, 3, "Nur RS SE", rs=60.0),
        rs(LIST_700, 4, "Doppelt AG", rs=50.0),
        rs(LIST_EU, 1, "Doppelt AG", rs=30.0),
        rs(LIST_EU, 2, "Europa Nur", rs=20.0),
    ])
    store.set_symbol(SIEMENS_ISIN, "SIE.DE", "siemens  ag", "EUR", "lookup", True)   # case and spaces ignored
    store.set_symbol("DE0000000202", "HEN3.DE", "Henkel Vz", "EUR", "user", False)
    store.set_symbol("DE0000000303", "OHN.DE", "Ohne RS AG", "EUR", "user", False)
    store.set_symbol("DE0000000401", "DOP1.DE", "Doppelt AG", "EUR", "user", False)  # two rows of one name: none
    store.set_symbol("DE0000000402", "DOP2.DE", "Doppelt AG", "EUR", "user", False)
    store.set_symbol("DE0000000501", "EUN.DE", "EUROPA   nur", "EUR", "user", True)
    store.set_name_symbol(name_key("Nur RS SE"), "Nur RS SE", "NRS.DE", "user", True)  # name_symbols: no ISIN
    store.set_name_symbol(name_key("Siemens AG"), "Siemens AG", "NAME.DE", "user", True)
    store.save_suggestions(RUN_DATE, f"issue:{ISIN_KEY}", [
        {"key": SIEMENS_ISIN, "name": "Siemens Dispo AG", "action": "BUY", "confidence": 40, "isin": SIEMENS_ISIN},
    ])
    store.close()


class IsinByNameTests(unittest.TestCase):
    def setUp(self):
        self.root = ws.make_root()
        self.addCleanup(ws.cleanup, self.root)
        seed_isin_by_name(self.root)
        self.client = TestClient(ws.make_app(self.root))
        self.client.post("/api/login", json={"password": ws.PASSWORD})

    def stock(self, key):
        return self.client.get(f"/api/stocks/{key}").json()

    def items_by_key(self):
        return {i["key"]: i for i in self.client.get("/api/stocks").json()["items"]}

    def test_rs_only_stock_shows_the_isin_of_its_exact_name_match(self):
        key = rs_key(LIST_700, "Siemens AG")
        body = self.stock(key)
        self.assertEqual(body["isin"], SIEMENS_ISIN)
        self.assertEqual(body["key"], key)                                  # the key does not change
        self.assertIsNone(body["dispo"])
        self.assertIn(SIEMENS_ISIN, self.client.get(f"/stocks/{key}").text)
        self.assertEqual(self.items_by_key()[key]["isin"], SIEMENS_ISIN)
        self.assertEqual(body["call"], {"key": SIEMENS_ISIN, "name": "Siemens Dispo AG"})  # via the found ISIN

    def test_case_and_extra_spaces_are_ignored_in_the_name_match(self):
        self.assertEqual(self.items_by_key()[rs_key(LIST_EU, "Europa Nur")]["isin"], "DE0000000501")

    def test_search_by_the_found_isin_finds_the_rs_only_stock(self):
        keys = {i["key"] for i in self.client.get(f"/api/stocks?q={SIEMENS_ISIN}").json()["items"]}
        self.assertEqual(keys, {SIEMENS_ISIN, rs_key(LIST_700, "Siemens AG")})

    def test_two_symbols_rows_with_the_same_name_give_no_isin(self):
        self.assertIsNone(self.stock(rs_key(LIST_700, "Doppelt AG"))["isin"])
        self.assertIsNone(self.stock(rs_key(LIST_EU, "Doppelt AG"))["isin"])

    def test_a_name_symbols_row_gives_no_isin(self):
        key = rs_key(LIST_700, "Nur RS SE")
        self.assertIsNone(self.stock(key)["isin"])
        self.assertIn('<p class="muted">Latest issue 2026-40', self.client.get(f"/stocks/{key}").text)  # no ISIN shown

    def test_henkel_does_not_take_the_henkel_vz_symbols_row(self):
        self.assertIsNone(self.stock(rs_key(LIST_700, "Henkel"))["isin"])          # bug #39: no name_key merge
        self.assertEqual(self.stock("DE0000000002")["isin"], "DE0000000002")
        self.assertNotIn("DE0000000202", self.items_by_key())

    def test_dispo_isin_wins_over_a_symbols_row_with_the_same_name(self):
        self.assertEqual(self.stock("DE0000000003")["isin"], "DE0000000003")
        self.assertNotIn("DE0000000303", self.items_by_key())

    def test_found_isin_changes_no_price_series(self):
        # The RS-only stock keeps the name_symbols series ('NAME.DE'), not the symbols row of its found ISIN.
        self.assertEqual(self.stock(rs_key(LIST_700, "Siemens AG"))["calculated_rs"]["symbol"], "NAME.DE")
        # The Dispo stock keeps the series of its own ISIN.
        self.assertEqual(self.stock(SIEMENS_ISIN)["calculated_rs"]["symbol"], "SIE.DE")

    def test_chart_and_warning_follow_the_name_series_not_the_found_isin(self):
        # Closes and a warning sit on 'test:NAME.DE' only. Keyed by the found ISIN, the stock would look at
        # 'test:SIE.DE', which has nothing: the chart would be missing and the warning gone.
        key = rs_key(LIST_700, "Siemens AG")
        store = Store(self.root / "data" / "agent.db")
        closes = [(f"2026-11-{day:02d}", 10.0 + day) for day in range(1, 21)]
        store.save_prices("test:NAME.DE", closes, "2026-12-10T08:00:00+01:00")
        store.price_status_set("test:NAME.DE", WARNING, "2026-12-10")
        store.close()
        page = self.client.get(f"/stocks/{key}").text
        self.assertNotIn("No price history stored", page)           # the chart is drawn from the name series
        self.assertIn(WARNING, page)
        self.assertIn(WARNING, self.client.get("/stocks").text)     # the list warning too

    def test_security_page_links_to_the_dispo_entry_when_the_isins_match(self):
        text = self.client.get(f"/securities/{SIEMENS_ISIN}").text
        self.assertIn(f'<a href="/stocks/{SIEMENS_ISIN}">Newsletter data</a>', text)
        self.assertNotIn(rs_key(LIST_700, "Siemens AG"), text)


if __name__ == "__main__":
    unittest.main()
