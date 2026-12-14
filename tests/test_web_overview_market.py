"""The market strip on the Overview page (#146). Generated data only: made-up symbols and closes, a throwaway
folder. The provider is never reached: every test injects a fake fetch function, and the real provider
constructor is patched to fail if anything asks for it."""
import dataclasses
import hashlib
import time
import unittest
from datetime import date, datetime, timedelta
from unittest import mock

from fastapi.testclient import TestClient

from boersen_agent import brief, i18n, marketdata
from boersen_agent.web import market_strip
from tests import web_support as ws

ITEMS = [  # the same shape as [[brief.market_items]]: one row of each kind, plus one row with no closes
    {"label": "Index A", "symbol": "^AAA", "kind": "index"},
    {"label": "Index B", "symbol": "^BBB", "kind": "index"},
    {"label": "Commodity", "symbol": "CC=F", "kind": "usd"},
    {"label": "Currency", "symbol": "XX=X", "kind": "fx"},
    {"label": "Yield", "symbol": "^YYY", "kind": "yield"},
    {"label": "Empty", "symbol": "^EMP", "kind": "index"},
]
CLOSES = {  # (date, close), oldest first; made up
    "^AAA": [("2026-12-10", 5000.0), ("2026-12-11", 5100.0)],
    "^BBB": [("2026-12-10", 20000.0), ("2026-12-11", 19800.0)],
    "CC=F": [("2026-12-10", 80.0), ("2026-12-11", 82.0)],
    "XX=X": [("2026-12-10", 1.1), ("2026-12-11", 1.099)],
    "^YYY": [("2026-12-10", 4.2), ("2026-12-11", 4.25)],
    "^EMP": [],
}
NOW = datetime(2026, 12, 12, 9, 5)


def fake_fetch(table):
    """A fetch function for tests: returns table[symbol]; an exception instance in the table is raised."""
    calls = []

    def fetch(symbol):
        calls.append(symbol)
        if symbol not in table:
            raise AssertionError(f"unexpected symbol in a test: {symbol}")
        value = table[symbol]
        if isinstance(value, BaseException):
            raise value
        return list(value)
    return fetch, calls


def brief_strip(items, closes_by_symbol, lang):
    """What brief.market_quotes gives for the same closes: the reference for the strip's formats."""
    quotes = {}
    for symbol, series in closes_by_symbol.items():
        if series and series[-1][1]:
            prev = series[-2][1] if len(series) > 1 else None
            quotes[symbol] = marketdata.Quote(symbol, series[-1][1], series[-1][0] + "T00:00:00+00:00", prev)
    previous = i18n.LANG
    try:
        i18n.set_lang(lang)
        return brief.market_quotes(lambda s: quotes.get(s), NOW, items)
    finally:
        i18n.set_lang(previous)


class NoRealProviderCase(unittest.TestCase):
    def setUp(self):
        patch = mock.patch.object(marketdata, "make_provider",
                                  side_effect=AssertionError("a test must not reach a real provider"))
        patch.start()
        self.addCleanup(patch.stop)


class StripFormatTests(NoRealProviderCase):
    def strip(self, lang="en", table=CLOSES):
        fetch, _ = fake_fetch(table)
        return market_strip.overview_strip(ITEMS, fetch, lang, NOW)

    def test_one_cell_per_row_in_the_configured_order(self):
        s = self.strip()
        self.assertEqual([c["label"] for c in s["items"]], [i["label"] for i in ITEMS])
        self.assertFalse(s["unavailable"])

    def test_values_and_changes_in_english(self):
        cells = {c["label"]: c for c in self.strip()["items"]}
        self.assertEqual(cells["Index A"], {"label": "Index A", "value": "5 100", "chg": "+2.00%", "dir": "up"})
        self.assertEqual(cells["Index B"], {"label": "Index B", "value": "19 800", "chg": "−1.00%", "dir": "down"})
        self.assertEqual(cells["Commodity"]["value"], "82.00 $")
        self.assertEqual(cells["Currency"]["value"], "1.0990")
        self.assertEqual(cells["Currency"]["chg"], "−0.09%")
        self.assertEqual(cells["Yield"], {"label": "Yield", "value": "4.25%", "chg": "+1.19%", "dir": "up"})

    def test_values_and_changes_in_german(self):
        cells = {c["label"]: c for c in self.strip("de")["items"]}
        self.assertEqual(cells["Index A"]["value"], "5.100")
        self.assertEqual(cells["Index A"]["chg"], "+2,00 %")
        self.assertEqual(cells["Commodity"]["value"], "82,00 $")
        self.assertEqual(cells["Currency"]["value"], "1,0990")
        self.assertEqual(cells["Yield"]["value"], "4,25 %")

    def test_matches_the_formats_of_the_daily_brief_in_both_languages(self):
        for lang in ("en", "de"):
            with self.subTest(lang=lang):
                ours = self.strip(lang)
                theirs = brief_strip(ITEMS, CLOSES, lang)
                self.assertEqual(ours["items"], theirs["items"])
                self.assertEqual(ours["title"], theirs["title"])

    def test_the_title_is_the_brief_title(self):
        self.assertEqual(self.strip()["title"], "Markets today")
        self.assertEqual(self.strip("de")["title"], "Märkte heute")

    def test_the_note_is_the_load_time_in_brief_format(self):
        self.assertEqual(self.strip()["note"], "12.12.2026 09:05")

    def test_a_row_with_no_closes_shows_dashes_and_no_direction(self):
        cell = {c["label"]: c for c in self.strip()["items"]}["Empty"]
        self.assertEqual(cell, {"label": "Empty", "value": "–", "chg": "–", "dir": None})

    def test_one_close_gives_a_value_and_a_dash_for_the_change(self):
        table = dict(CLOSES, **{"^AAA": [("2026-12-11", 5100.0)]})
        cell = {c["label"]: c for c in self.strip(table=table)["items"]}["Index A"]
        self.assertEqual(cell, {"label": "Index A", "value": "5 100", "chg": "–", "dir": None})

    def test_the_load_time_is_used_for_the_note(self):
        fetch, _ = fake_fetch(CLOSES)
        self.assertEqual(market_strip.overview_strip(ITEMS, fetch, "en", datetime(2026, 1, 2, 3, 4))["note"],
                         "02.01.2026 03:04")


class StripFetchTests(NoRealProviderCase):
    def test_one_fetch_per_row_in_each_strip_call(self):
        fetch, calls = fake_fetch(CLOSES)
        market_strip.overview_strip(ITEMS, fetch, "en", NOW)
        self.assertEqual(calls, [row["symbol"] for row in ITEMS])

    def test_a_failed_row_shows_a_dash_and_the_others_still_show(self):
        table = dict(CLOSES, **{"CC=F": marketdata.DataError("yahoo: no data for CC=F")})
        fetch, _ = fake_fetch(table)
        cells = {c["label"]: c for c in market_strip.overview_strip(ITEMS, fetch, "en", NOW)["items"]}
        self.assertEqual(cells["Commodity"]["value"], "–")
        self.assertEqual(cells["Index A"]["value"], "5 100")

    def test_every_row_failing_is_unavailable_with_no_cells(self):
        table = {row["symbol"]: TimeoutError("timed out") for row in ITEMS}
        fetch, _ = fake_fetch(table)
        s = market_strip.overview_strip(ITEMS, fetch, "en", NOW)
        self.assertTrue(s["unavailable"])
        self.assertEqual(s["items"], [])

    def test_a_call_past_the_per_call_limit_is_dropped_within_the_total_limit(self):
        def slow(symbol):
            if symbol == "^AAA":
                time.sleep(2.0)
            return CLOSES[symbol]
        with mock.patch.object(market_strip, "CALL_TIMEOUT_S", 0.2), \
                mock.patch.object(market_strip, "TOTAL_TIMEOUT_S", 0.5):
            started = time.monotonic()
            s = market_strip.overview_strip(ITEMS, slow, "en", NOW)
            elapsed = time.monotonic() - started
        self.assertLess(elapsed, 1.5)
        self.assertEqual({c["label"]: c for c in s["items"]}["Index A"]["value"], "–")

    def test_each_call_is_cut_at_its_own_limit_from_its_own_start(self):
        # The first slow row is cut at 0.3 s. The second slow row takes 0.5 s, so it must be cut at its own 0.3 s
        # too. Counting its limit from when the loop reached it would let it pass (up to 0.6 s).
        items = [{"label": "Slow A", "symbol": "^SLA", "kind": "index"},
                 {"label": "Slow B", "symbol": "^SLB", "kind": "index"},
                 {"label": "Quick", "symbol": "^QCK", "kind": "index"}]

        def fetch(symbol):
            if symbol == "^SLA":
                time.sleep(0.9)
            elif symbol == "^SLB":
                time.sleep(0.5)
            return [("2026-12-10", 100.0), ("2026-12-11", 101.0)]
        with mock.patch.object(market_strip, "CALL_TIMEOUT_S", 0.3), \
                mock.patch.object(market_strip, "TOTAL_TIMEOUT_S", 1.0):
            s = market_strip.overview_strip(items, fetch, "en", NOW)
        cells = {c["label"]: c for c in s["items"]}
        self.assertEqual(cells["Slow A"]["value"], "–")
        self.assertEqual(cells["Slow B"]["value"], "–")
        self.assertEqual(cells["Quick"]["value"], "101")

    def test_every_call_timing_out_stays_within_the_total_limit(self):
        def stuck(symbol):
            time.sleep(2.0)
            return []
        with mock.patch.object(market_strip, "CALL_TIMEOUT_S", 0.2), \
                mock.patch.object(market_strip, "TOTAL_TIMEOUT_S", 0.5):
            started = time.monotonic()
            s = market_strip.overview_strip(ITEMS, stuck, "en", NOW)
            elapsed = time.monotonic() - started
        self.assertTrue(s["unavailable"])
        self.assertLess(elapsed, 1.5)

    def test_the_limits_are_the_ticket_values(self):
        self.assertEqual(market_strip.CALL_TIMEOUT_S, 5.0)
        self.assertEqual(market_strip.TOTAL_TIMEOUT_S, 10.0)


class OverviewPageTests(NoRealProviderCase):
    """The Overview through the app, with a daily run, the strip's fetch injected."""

    def setUp(self):
        super().setUp()
        self.root = ws.make_root()
        self.addCleanup(ws.cleanup, self.root)
        ws.seed(self.root)

    def client(self, table=CLOSES):
        self.fetch, self.calls = fake_fetch(table)
        patch = mock.patch.object(market_strip, "provider_closes", return_value=self.fetch)
        patch.start()
        self.addCleanup(patch.stop)
        app = ws.make_app(self.root)
        app.state.cfg = dataclasses.replace(app.state.cfg, market_items=[dict(i) for i in ITEMS])
        client = TestClient(app)
        self.assertEqual(client.post("/api/login", json={"password": ws.PASSWORD}).status_code, 200)
        return app, client

    def test_the_strip_sits_after_the_updated_line_and_before_the_figures(self):
        _, client = self.client()
        html = client.get("/").text
        self.assertEqual(html.count('class="market-strip"'), 1)
        updated = html.index("Updated ")
        strip = html.index('class="market-strip"')
        figures = html.index('class="figures"')
        self.assertLess(updated, strip)
        self.assertLess(strip, figures)

    def test_the_page_shows_the_cells_in_order_with_their_values(self):
        _, client = self.client()
        html = client.get("/").text
        positions = [html.index(f'<span class="market-label">{i["label"]}</span>') for i in ITEMS]
        self.assertEqual(positions, sorted(positions))
        self.assertIn('<span class="market-value">5 100</span>', html)
        self.assertIn('<li class="market-cell up">', html)
        self.assertIn('<li class="market-cell down">', html)

    def test_a_row_with_no_closes_has_no_direction_class(self):
        _, client = self.client()
        html = client.get("/").text
        start = html.index('<span class="market-label">Empty</span>')
        cell = html[html.rindex("<li", 0, start):html.index("</li>", start)]
        self.assertEqual(cell.count("market-cell"), 1)
        self.assertNotIn(" up", cell)
        self.assertNotIn(" down", cell)
        self.assertIn('<span class="market-value">–</span>', cell)

    def test_each_load_fetches_again_and_a_settings_change_shows_on_the_next_load(self):
        app, client = self.client()
        client.get("/")
        self.assertEqual(len(self.calls), len(ITEMS))
        client.get("/")
        self.assertEqual(len(self.calls), 2 * len(ITEMS))
        self.fetch_table = dict(CLOSES, **{"GC=F": [("2026-12-10", 2000.0), ("2026-12-11", 2010.0)]})
        self.fetch, self.calls = fake_fetch(self.fetch_table)
        app.state.cfg = dataclasses.replace(
            app.state.cfg, market_items=[{"label": "Gold", "symbol": "GC=F", "kind": "usd"}])
        with mock.patch.object(market_strip, "provider_closes", return_value=self.fetch):
            html = client.get("/").text
        self.assertEqual(self.calls, ["GC=F"])
        self.assertIn('<span class="market-label">Gold</span>', html)
        self.assertNotIn('<span class="market-label">Index A</span>', html)

    def test_only_an_odd_last_cell_is_marked_for_the_full_width_on_phones(self):
        app, client = self.client()
        self.assertEqual(client.get("/").text.count("odd-last"), 0)  # six rows: the last one has a partner
        app.state.cfg = dataclasses.replace(app.state.cfg, market_items=[dict(i) for i in ITEMS[:5]])
        r = client.get("/")
        self.assertEqual(r.text.count("odd-last"), 1)
        self.assertIn('class="market-cell up odd-last"', r.text)  # the fifth row, Yield (4.20 to 4.25), is the lone last cell

    def test_every_call_failing_renders_the_page_with_the_unavailable_line(self):
        _, client = self.client({row["symbol"]: TimeoutError("timed out") for row in ITEMS})
        r = client.get("/")
        self.assertEqual(r.status_code, 200)
        self.assertIn("Quotes unavailable right now.", r.text)
        self.assertNotIn('class="market-cell', r.text)
        self.assertIn("Portfolio value", r.text)
        self.assertIn("Needs attention", r.text)
        self.assertNotIn("Traceback", r.text)

    def test_a_timeout_on_the_page_still_returns_within_the_bound(self):
        def stuck(symbol):
            time.sleep(2.0)
            return []
        patch = mock.patch.object(market_strip, "provider_closes", return_value=stuck)
        patch.start()
        self.addCleanup(patch.stop)
        client = TestClient(ws.make_app(self.root))
        client.post("/api/login", json={"password": ws.PASSWORD})
        with mock.patch.object(market_strip, "CALL_TIMEOUT_S", 0.2), \
                mock.patch.object(market_strip, "TOTAL_TIMEOUT_S", 0.5):
            started = time.monotonic()
            r = client.get("/")
            elapsed = time.monotonic() - started
        self.assertEqual(r.status_code, 200)
        self.assertIn("Quotes unavailable right now.", r.text)
        self.assertLess(elapsed, 1.5)

    def test_no_daily_run_means_no_strip_and_no_fetch(self):
        root = ws.make_root()
        self.addCleanup(ws.cleanup, root)
        fetch, calls = fake_fetch(CLOSES)
        with mock.patch.object(market_strip, "provider_closes", return_value=fetch):
            client = TestClient(ws.make_app(root))
            client.post("/api/login", json={"password": ws.PASSWORD})
            r = client.get("/")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(calls, [])
        self.assertNotIn('class="market-strip"', r.text)

    def test_the_fetch_writes_nothing_to_the_database(self):
        db = self.root / "data" / "agent.db"
        before = hashlib.sha256(db.read_bytes()).hexdigest()
        _, client = self.client()
        client.get("/")
        client.get("/")
        self.assertEqual(hashlib.sha256(db.read_bytes()).hexdigest(), before)

    def test_the_daily_page_has_no_strip(self):
        _, client = self.client()
        r = client.get(f"/daily/{ws.DAILY_DATE}")
        self.assertEqual(r.status_code, 200)
        self.assertNotIn("market-strip", r.text)

    def test_the_api_overview_keys_are_unchanged(self):
        _, client = self.client()
        body = client.get("/api/overview").json()
        self.assertNotIn("market_strip", body)
        self.assertEqual(self.calls, [])  # the JSON API does not fetch quotes


class FakeFetchTests(NoRealProviderCase):
    def test_the_fake_fetch_refuses_unknown_symbols(self):
        fetch, _ = fake_fetch(CLOSES)
        with self.assertRaises(AssertionError):
            fetch("NOT-IN-TABLE")


class OfflineProviderPageTests(unittest.TestCase):
    """The real Provider.history path (the offline CSV provider, generated files in a throwaway folder) on the
    Overview. The network is patched to fail, so a Yahoo or EODHD call would show up as an error here."""

    def setUp(self):
        self.root = ws.make_root()
        self.addCleanup(ws.cleanup, self.root)
        ws.seed(self.root)
        folder = self.root / "data" / "csv"
        folder.mkdir(parents=True)
        today = date.today()
        for symbol, closes in {"^AAA": (5000.0, 5100.0), "^BBB": (20000.0, 19800.0)}.items():
            rows = [f"{(today - timedelta(days=2 - i)).isoformat()},{c}" for i, c in enumerate(closes)]
            (folder / (symbol.replace("^", "_") + ".csv")).write_text("date,close\n" + "\n".join(rows) + "\n")
        network = mock.patch.object(marketdata, "http_get",
                                    side_effect=AssertionError("a test must not reach the network"))
        network.start()
        self.addCleanup(network.stop)

    def test_the_strip_shows_the_csv_closes_and_the_database_is_unchanged(self):
        items = [{"label": "Index A", "symbol": "^AAA", "kind": "index"},
                 {"label": "Index B", "symbol": "^BBB", "kind": "index"}]
        app = ws.make_app(self.root)
        app.state.cfg = dataclasses.replace(app.state.cfg, provider="csv", data_dir=self.root / "data",
                                            market_items=items)
        client = TestClient(app)
        self.assertEqual(client.post("/api/login", json={"password": ws.PASSWORD}).status_code, 200)
        db = self.root / "data" / "agent.db"
        before = hashlib.sha256(db.read_bytes()).hexdigest()
        r = client.get("/")
        self.assertEqual(r.status_code, 200)
        self.assertIn('class="market-strip"', r.text)
        self.assertIn("5 100", r.text)   # last close of ^AAA
        self.assertIn("+2.00%", r.text)  # against the close before
        self.assertIn("19 800", r.text)
        self.assertIn("−1.00%", r.text)  # 19 800 against 20 000
        self.assertEqual(hashlib.sha256(db.read_bytes()).hexdigest(), before)


if __name__ == "__main__":
    unittest.main()
