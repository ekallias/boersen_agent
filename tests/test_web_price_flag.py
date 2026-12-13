"""The price-data flag (#155): which stocks are flagged and why, the symbol mapping shared with the pipeline, the
warning icon on each web page, and a read-only web connection. All data is generated (tests/price_flag_support.py)."""
import re
import sqlite3
import unittest
from datetime import timedelta
from types import SimpleNamespace

from fastapi.testclient import TestClient

from boersen_agent import i18n
from boersen_agent.agent import Agent
from boersen_agent.newsletter import name_key
from boersen_agent.store import Store
from boersen_agent.symbols import stored_symbol
from boersen_agent.web import pages
from boersen_agent.web.store_ro import HISTORY_START_TOLERANCE_DAYS, SHORT_HISTORY, PriceFlags, ReadOnlyStore
from tests import price_flag_support as pfs
from tests import web_support as ws

# The reason per case, as the flag module gives it (None: not flagged).
EXPECTED = {"A": "no symbol set", "B": "provider returned no data", "C": "provider error: timeout",
            "D": None, "E": SHORT_HISTORY, "F": None}
BY_CASE = {c["case"]: c for c in pfs.CASES}


class FlagCaseTests(unittest.TestCase):
    """PriceFlags.reason for the generated stocks, read through the read-only connection."""

    def setUp(self):
        self.root = ws.make_root()
        self.addCleanup(ws.cleanup, self.root)
        pfs.seed_flag_stocks(self.root)
        self.path = self.root / "data" / "agent.db"
        self.ro = ReadOnlyStore.open(self.path)
        self.addCleanup(self.ro.db.close)
        self.flags = PriceFlags(self.ro, pfs.PROVIDER, pfs.HISTORY_YEARS, pfs.today())

    def write(self, sql, args=()):
        db = sqlite3.connect(self.path)
        try:
            db.execute(sql, args)
            db.commit()
        finally:
            db.close()

    def test_each_case_is_flagged_with_its_reason(self):
        for case in pfs.CASES:
            with self.subTest(case=case["case"]):
                self.assertEqual(self.flags.reason(case["name"], case["isin"]), EXPECTED[case["case"]])

    def test_flagged_cases_are_a_b_c_and_e(self):
        flagged = {c["case"] for c in pfs.CASES if self.flags.reason(c["name"], c["isin"])}
        self.assertEqual(flagged, pfs.FLAGGED)

    def test_no_stored_series_and_no_status_row_is_not_flagged(self):
        self.assertEqual(self.flags.reason(BY_CASE["F"]["name"], BY_CASE["F"]["isin"]), None)
        self.assertEqual(self.ro.first_price_date(pfs.series_of(BY_CASE["F"])), None)

    def test_history_that_starts_within_the_tolerance_is_not_flagged(self):
        """The first stored date may be up to HISTORY_START_TOLERANCE_DAYS after Market.start (the first trading day
        on or after the start). One day later is flagged."""
        start = pfs.start_date()
        ok_day = start + timedelta(days=HISTORY_START_TOLERANCE_DAYS)
        late_day = ok_day + timedelta(days=1)
        self.write("INSERT INTO name_symbols (name_key, name, symbol, source, verified) VALUES (?,?,?,?,?)",
                   (name_key("Golf AG"), "Golf AG", "GOLF.DE", "lookup", 0))
        self.write("INSERT INTO name_symbols (name_key, name, symbol, source, verified) VALUES (?,?,?,?,?)",
                   (name_key("Hotel AG"), "Hotel AG", "HOT.DE", "lookup", 0))
        for symbol, day in (("GOLF.DE", ok_day), ("HOT.DE", late_day)):
            self.write("INSERT INTO prices (series, date, close) VALUES (?,?,?)",
                       (f"{pfs.PROVIDER}:{symbol}", day.isoformat(), 10.0))
        flags = PriceFlags(ReadOnlyStore.open(self.path), pfs.PROVIDER, pfs.HISTORY_YEARS, pfs.today())
        self.assertIsNone(flags.reason("Golf AG"))
        self.assertEqual(flags.reason("Hotel AG"), SHORT_HISTORY)

    def test_without_a_price_status_table_nothing_is_flagged(self):
        pfs.drop_price_status(self.root)
        ro = ReadOnlyStore.open(self.path)
        self.addCleanup(ro.db.close)
        flags = PriceFlags(ro, pfs.PROVIDER, pfs.HISTORY_YEARS, pfs.today())
        self.assertFalse(flags.enabled)
        for case in pfs.CASES:
            with self.subTest(case=case["case"]):
                self.assertIsNone(flags.reason(case["name"], case["isin"]))

    def test_the_web_connection_cannot_write(self):
        with self.assertRaises(sqlite3.OperationalError):
            self.ro.db.execute("DELETE FROM price_status")
        with self.assertRaises(sqlite3.OperationalError):
            self.ro.db.execute("INSERT INTO symbols (isin, name, symbol, source) VALUES ('x','x','x','user')")


class SharedMappingTests(unittest.TestCase):
    """The web view and the pipeline (Agent.symbol_for, lookup off) resolve the same symbol."""

    def setUp(self):
        self.root = ws.make_root()
        self.addCleanup(ws.cleanup, self.root)
        pfs.seed_flag_stocks(self.root)
        self.write_name_row()
        self.ro = ReadOnlyStore.open(self.root / "data" / "agent.db")
        self.addCleanup(self.ro.db.close)

    def write_name_row(self):
        db = sqlite3.connect(self.root / "data" / "agent.db")
        try:
            db.execute("INSERT INTO name_symbols (name_key, name, symbol, source, verified) VALUES (?,?,?,?,?)",
                       (name_key("Golf AG"), "Golf AG", "GOLF.DE", "lookup", 1))
            db.commit()
        finally:
            db.close()

    def pipeline_symbol(self, isin, name):
        """Agent.symbol_for on a stand-in agent with the read connection; lookup=False, so no provider call."""
        fake = SimpleNamespace(store=SimpleNamespace(db=self.ro.db), cfg=SimpleNamespace(auto_lookup=False),
                               _lookups=0, _lookup_limit=0, _misses=set())
        fake._lookup = Agent._lookup.__get__(fake)
        return Agent.symbol_for(fake, isin, name, lookup=False)

    def test_isin_match(self):
        case = BY_CASE["B"]
        self.assertEqual(stored_symbol(self.ro.db, case["isin"], case["name"])[0], "BRV.DE")
        self.assertEqual(self.pipeline_symbol(case["isin"], case["name"])[0], "BRV.DE")

    def test_name_match(self):
        self.assertEqual(stored_symbol(self.ro.db, None, "Golf AG")[0], "GOLF.DE")
        self.assertEqual(self.pipeline_symbol(None, "Golf AG")[0], "GOLF.DE")

    def test_no_match(self):
        self.assertEqual(stored_symbol(self.ro.db, "DE0000000099", "Nowhere AG"), (None, False))
        self.assertEqual(self.pipeline_symbol("DE0000000099", "Nowhere AG"), (None, False))


class FlagPageTests(unittest.TestCase):
    """The icon and reason on each web page, from the same generated stocks."""

    def setUp(self):
        self.root = ws.make_root()
        self.addCleanup(ws.cleanup, self.root)
        pfs.seed_flag_stocks(self.root)
        self.client = TestClient(ws.make_app(self.root))
        self.client.post("/login", data={"password": ws.PASSWORD})

    def get(self, path):
        r = self.client.get(path)
        self.assertEqual(r.status_code, 200, path)
        return r.text

    def assert_case(self, html, case):
        name, reason = case["name"], EXPECTED[case["case"]]
        with self.subTest(case=case["case"], name=name):
            count = pfs.flag_after(html, name)
            if reason is None:
                self.assertEqual(count, 0, f"{name} has a flag but should not")
                return
            self.assertGreaterEqual(count, 1, f"{name} has no flag")
            text = i18n.price_reason(reason)
            self.assertIn(f'title="{text}"', html)  # the hover tooltip
            self.assertIn(f'<span class="sr-only">{i18n._("Price data:")} {text}</span>', html)  # the tap summary

    def assert_all_cases(self, html):
        for case in pfs.CASES:
            self.assert_case(html, case)

    def test_stock_list(self):
        html = self.get("/stocks")
        self.assert_all_cases(html)
        self.assertIn(f'href="/stocks/{pfs.CASES[0]["isin"]}"', html)

    def test_positions(self):
        self.assert_all_cases(self.get("/positions"))

    def test_overview(self):
        self.assert_all_cases(self.get("/"))

    def test_overview_flag_is_a_summary_beside_the_name_link(self):
        """#155 review B1: the overview row is a list row, not a link, so the flagged name keeps its link and the
        icon is a <details> with the reason in its <summary>, outside the link."""
        html = self.get("/")
        a = BY_CASE["A"]
        text = i18n.price_reason(EXPECTED["A"])
        link = re.escape(f'<a class="attn-link" href="/securities/{a["isin"]}">{a["name"]}</a>')
        summary = (r'<details class="price-flag"><summary title="' + re.escape(text) + r'">.*?<span class="sr-only">'
                   + re.escape(f'{i18n._("Price data:")} {text}') + "</span></summary>")
        self.assertRegex(html, link + summary)
        self.assertNotRegex(html, r'<a class="attn-link"[^>]*>(?:(?!</a>).)*<details')  # the icon is not in the link

    def test_daily_page(self):
        self.assert_all_cases(self.get(f"/daily/{ws.DAILY_DATE}"))

    def test_issue_page(self):
        html = self.get(f"/issues/{ws.ISSUE_KEY}")
        self.assert_all_cases(html)

    def test_trades_list(self):
        self.assert_all_cases(self.get("/trades"))

    def test_security_page_of_a_flagged_and_an_unflagged_stock(self):
        for letter in ("A", "D"):
            case = BY_CASE[letter]
            with self.subTest(case=letter):
                self.assert_case(self.get(f"/securities/{case['isin']}"), case)

    def test_stock_page_shows_the_reason_line_only_when_flagged(self):
        a = BY_CASE["A"]
        html = self.get(f"/stocks/{a['isin']}")
        text = i18n.price_reason(EXPECTED["A"])
        self.assertRegex(html, r'(?s)<div class="price-flag-line">.*?<span>' + re.escape(text) + r"</span>")
        self.assert_case(html, a)
        d = self.get(f"/stocks/{BY_CASE['D']['isin']}")
        self.assertNotIn("price-flag-line", d)

    def test_the_icon_is_an_inline_svg_with_no_image_file(self):
        html = self.get("/stocks")
        self.assertRegex(html, r'<svg class="price-flag-icon"[^>]*aria-hidden="true"')
        self.assertNotIn("<img", html)

    def test_a_flagged_name_is_still_a_link(self):
        html = self.get("/stocks")
        a = BY_CASE["A"]
        self.assertIn(f'>{a["name"]}</a>', html)

    def test_the_issue_chart_is_the_same_with_and_without_the_flag(self):
        html = self.get(f"/issues/{ws.ISSUE_KEY}")
        series = re.findall(r"data-series='([^']*)'", html)
        self.assertTrue(series, "the issue page has no chart")
        self.assertGreaterEqual(pfs.flag_after(html, "Testpick"), 1)
        pfs.drop_price_status(self.root)
        plain = TestClient(ws.make_app(self.root))
        plain.post("/login", data={"password": ws.PASSWORD})
        html_off = plain.get(f"/issues/{ws.ISSUE_KEY}").text
        self.assertEqual(re.findall(r"data-series='([^']*)'", html_off), series)
        self.assertEqual(pfs.flag_after(html_off, "Testpick"), 0)


class NoPriceStatusTableTests(unittest.TestCase):
    """An agent.db older than #154: every page renders, with no flag and no error."""

    def setUp(self):
        self.root = ws.make_root()
        self.addCleanup(ws.cleanup, self.root)
        pfs.seed_flag_stocks(self.root)
        pfs.drop_price_status(self.root)
        self.client = TestClient(ws.make_app(self.root))
        self.client.post("/login", data={"password": ws.PASSWORD})

    def test_every_page_renders_without_a_flag(self):
        a = BY_CASE["A"]["isin"]
        paths = ["/", "/stocks", f"/stocks/{a}", "/positions", f"/securities/{a}",
                 f"/daily/{ws.DAILY_DATE}", f"/issues/{ws.ISSUE_KEY}", "/trades"]
        for path in paths:
            with self.subTest(path=path):
                r = self.client.get(path)
                self.assertEqual(r.status_code, 200)
                self.assertNotIn("price-flag", r.text)
                self.assertNotIn("Traceback", r.text)


class SplitWarningFlagTests(unittest.TestCase):
    """The suspected-split warning (#168) shows on the price-data flag. It replaces other reasons, ends after a
    recorded split within 7 days or a dismissal, and the web connection only reads it."""

    def setUp(self):
        self.root = ws.make_root()
        self.addCleanup(ws.cleanup, self.root)
        pfs.seed_flag_stocks(self.root)
        self.path = self.root / "data" / "agent.db"
        self.day = (pfs.today() - timedelta(days=20)).isoformat()

    def write(self, sql, args=()):
        db = sqlite3.connect(self.path)
        try:
            db.execute(sql, args)
            db.commit()
        finally:
            db.close()

    def flags(self):
        ro = ReadOnlyStore.open(self.path)
        self.addCleanup(ro.db.close)
        return PriceFlags(ro, pfs.PROVIDER, pfs.HISTORY_YEARS, pfs.today())

    def finding(self, case, dismissed=None):
        c = BY_CASE[case]
        self.write("INSERT INTO split_findings (series, isin, symbol, name, date, ratio, source, found, dismissed)"
                   " VALUES (?,?,?,?,?,?,?,?,?)",
                   (pfs.series_of(c), c["isin"], c.get("symbol"), c["name"], self.day, 10.0, "jump",
                    self.day, dismissed))
        return c

    def test_open_finding_shows_the_warning_on_a_stock_that_was_not_flagged(self):
        c = self.finding("D")  # stock D has clean history: no reason without the finding
        text = self.flags().reason(c["name"], c["isin"])
        self.assertIn("10:1", text)
        self.assertIn(self.day, text)

    def test_warning_replaces_another_price_data_reason(self):
        c = self.finding("B")  # provider returned no data
        self.assertIn("Suspected unrecorded split", self.flags().reason(c["name"], c["isin"]))

    def test_recorded_split_within_seven_days_ends_the_warning(self):
        c = self.finding("D")
        self.write("INSERT INTO splits (isin, symbol, name, ratio_new, ratio_old, date, recorded)"
                   " VALUES (?,?,?,?,?,?,?)", (c["isin"], c.get("symbol"), c["name"], 10.0, 1.0,
                                              (pfs.today() - timedelta(days=17)).isoformat(), self.day))
        self.assertIsNone(self.flags().reason(c["name"], c["isin"]))

    def test_dismissed_finding_is_not_shown(self):
        c = self.finding("D", dismissed=self.day)
        self.assertIsNone(self.flags().reason(c["name"], c["isin"]))

    def test_symbol_only_holding_shows_its_warning(self):
        # a holding recorded by symbol only: no ISIN, no symbol-map row, so the finding is under its trade symbol (#168)
        store = Store(self.path)
        store.add_transaction(date=self.day, kind="buy", isin=None, symbol="ZETA", name="Zeta Only",
                              quantity=5, price=20, currency="EUR", asset="stock")
        store.close()
        self.write("INSERT INTO split_findings (series, isin, symbol, name, date, ratio, source, found)"
                   " VALUES (?,?,?,?,?,?,?,?)",
                   (f"{pfs.PROVIDER}:ZETA", None, "ZETA", "Zeta Only", self.day, 10.0, "jump", self.day))
        self.assertIn("10:1", self.flags().reason("Zeta Only", None))

    def test_symbol_only_buy_with_no_name_shows_its_warning_under_recorded_buys(self):
        # recorded with `portfolio buy --symbol ZETA` and no --name: transactions.name is NULL (#168, review round 2)
        store = Store(self.path)
        store.add_transaction(date=self.day, kind="buy", isin=None, symbol="ZETA", name=None,
                              quantity=5, price=20, currency="EUR", asset="stock")
        store.close()
        self.write("INSERT INTO split_findings (series, isin, symbol, name, date, ratio, source, found)"
                   " VALUES (?,?,?,?,?,?,?,?)",
                   (f"{pfs.PROVIDER}:ZETA", None, "ZETA", None, self.day, 10.0, "jump", self.day))
        client = TestClient(ws.make_app(self.root))
        client.post("/login", data={"password": ws.PASSWORD})
        r = client.get("/trades")
        self.assertEqual(r.status_code, 200)
        sections = r.text.split("<h2>Recorded buys</h2>", 1)
        self.assertEqual(len(sections), 2, "the Recorded buys section is missing")
        self.assertIn("10:1", sections[1])

    def test_web_connection_reads_findings_and_writes_nothing(self):
        c = self.finding("D")
        flags = self.flags()
        flags.reason(c["name"], c["isin"])
        db = sqlite3.connect(self.path)
        try:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM splits").fetchone()[0], 0)
        finally:
            db.close()


if __name__ == "__main__":
    unittest.main()
