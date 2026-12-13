"""The stock page's price-history chart (#160): the stored closes of the stock's series, drawn on the server by
pricechart.price_svg, or the line "No price history stored" with no chart. Generated data only, in a temporary root:
no data/agent.db, no provider, no network."""
import dataclasses
import hashlib
import re
import sqlite3
import unittest
from datetime import date, timedelta

from fastapi.testclient import TestClient

from boersen_agent import i18n, pricechart
from tests import web_support as ws
from tests.browser_support import STOCK_ISIN, seed_all
from tests.price_flag_support import start_date

SERIES = "test:BSP.DE"  # the stock's series: web_support.make_cfg provider 'test', the symbol set below
SYMBOL = "BSP.DE"
NAME = "Beispiel AG"  # the Dispo name in browser_support.seed_lists
CHART_W, CHART_H = 720, 240
NO_HISTORY_EN = "No price history stored"
NO_HISTORY_DE = "Keine Kurshistorie gespeichert"
CHART_MARK = 'class="card stock-chart"'
NAVY_STROKE_WIDTH = 'stroke-width="1.8"'  # pricechart: the closes' polyline


def db_file(root):
    return root / "data" / "agent.db"


def digest(path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class StockChartTests(unittest.TestCase):
    def setUp(self):
        self.root = ws.make_root()
        self.addCleanup(ws.cleanup, self.root)
        seed_all(self.root)
        db = sqlite3.connect(db_file(self.root))
        with db:  # the ISIN row makes stored_symbol() return the symbol
            db.execute("INSERT INTO symbols (isin, name, symbol, currency, source, verified) VALUES (?,?,?,?,?,?)",
                       (STOCK_ISIN, NAME, SYMBOL, "EUR", "lookup", 0))
        db.close()
        self.app = ws.make_app(self.root)
        self.client = TestClient(self.app)
        self.client.post("/login", data={"password": ws.PASSWORD})
        self.addCleanup(i18n.set_lang, "en")

    def add_closes(self, closes, series=SERIES):
        """closes: (date, close) pairs, inserted in the order given."""
        db = sqlite3.connect(db_file(self.root))
        with db:
            for d, c in closes:
                db.execute("INSERT INTO prices (series, date, close) VALUES (?,?,?)", (series, d.isoformat(), c))
        db.close()

    def add_status(self, reason, series=SERIES):
        db = sqlite3.connect(db_file(self.root))
        with db:
            db.execute("INSERT INTO price_status (series, reason, checked, accepted) VALUES (?,?,?,0)",
                       (series, reason, date(2026, 12, 1).isoformat()))
        db.close()

    def stock_html(self) -> str:
        r = self.client.get(f"/stocks/{STOCK_ISIN}")
        self.assertEqual(r.status_code, 200)
        return r.text

    def series_closes(self, n, start=None):
        """n generated closes, one a week, rising with some dips, oldest first. The default start is Market.start,
        so the stored history reaches back far enough and the price flag does not add a second reason."""
        start = start or start_date()
        return [(start + timedelta(weeks=i), 10.0 + (i % 7) * 0.8 + i * 0.1) for i in range(n)]

    def chart_closes_points(self, html: str) -> list[str]:
        """The 'x,y' points of the closes' polyline in the stock chart."""
        m = re.search(r'<polyline points="([^"]*)" fill="none" stroke="[^"]*" ' + re.escape(NAVY_STROKE_WIDTH), html)
        return m.group(1).split() if m else []

    def test_chart_draws_every_stored_close_in_date_order(self):
        rows = self.series_closes(40)
        self.add_closes(list(reversed(rows)))  # stored out of order: the chart must still run oldest first
        html = self.stock_html()
        self.assertIn(CHART_MARK, html)
        expected = pricechart.price_svg([c for _d, c in rows], [], dates=[d.isoformat() for d, _c in rows],
                                        w=CHART_W, h=CHART_H, label=NAME)
        self.assertIn(expected, html)  # the same SVG as pricechart.price_svg in date order, no other chart
        self.assertEqual(len(self.chart_closes_points(html)), 40)  # every stored close, one point each

    def test_chart_is_server_drawn_with_no_script_or_plotly(self):
        self.add_closes(self.series_closes(5))
        html = self.stock_html()
        section = html[html.index(CHART_MARK):]
        section = section[:section.index("</div>")]
        self.assertTrue(section.startswith(CHART_MARK))
        self.assertIn("<svg", section)
        self.assertNotIn("<script", section)  # the chart itself is plain SVG
        self.assertNotIn("plotly", html.lower())  # the base layout has its own inline scripts; no chart script
        self.assertNotIn("charts.js", html)
        self.assertNotIn("chart-loading", html)

    def test_flagged_stock_keeps_the_reliability_line_above_the_chart(self):
        self.add_closes(self.series_closes(5))
        self.add_status("provider error: timeout")
        html = self.stock_html()
        line = html.index('<div class="price-flag-line">')
        chart = html.index(CHART_MARK)
        self.assertLess(line, chart)  # the reliability line stays above the chart
        self.assertIn(f"<span>{i18n.price_reason('provider error: timeout')}</span>", html)
        self.assertIn(CHART_MARK, html)

    def test_unflagged_stock_has_the_chart_and_no_reason_line(self):
        self.add_closes(self.series_closes(5))
        html = self.stock_html()
        self.assertIn(CHART_MARK, html)
        self.assertNotIn("price-flag-line", html)

    def test_no_stored_series_shows_the_line_and_no_chart(self):
        html = self.stock_html()
        self.assertIn(NO_HISTORY_EN, html)
        self.assertNotIn(CHART_MARK, html)
        self.assertNotIn(f'aria-label="{NAME}"', html)

    def test_exactly_one_close_shows_the_line_and_no_chart(self):
        self.add_closes([(date(2026, 12, 1), 12.5)])
        html = self.stock_html()
        self.assertIn(NO_HISTORY_EN, html)
        self.assertNotIn(CHART_MARK, html)
        self.assertNotIn("<svg", html[html.index("<h2>" + i18n._("Price history")):html.index(NO_HISTORY_EN)])

    def test_other_series_does_not_feed_the_chart(self):
        self.add_closes(self.series_closes(6, date(2026, 3, 2)), series="test:OTHER.DE")
        html = self.stock_html()
        self.assertNotIn(CHART_MARK, html)
        self.assertIn(NO_HISTORY_EN, html)

    def test_german_page_shows_the_german_line(self):
        self.app.state.cfg = dataclasses.replace(self.app.state.cfg, report_language="de")
        html = self.stock_html()
        self.assertIn(NO_HISTORY_DE, html)
        self.assertIn("Kurshistorie", html)
        self.assertNotIn(NO_HISTORY_EN, html)

    def test_stock_list_and_stock_page_return_200_signed_in(self):
        self.add_closes(self.series_closes(5))
        self.assertEqual(self.client.get("/stocks").status_code, 200)
        self.assertEqual(self.client.get(f"/stocks/{STOCK_ISIN}").status_code, 200)

    def test_signed_out_stock_page_redirects_to_sign_in(self):
        anon = TestClient(self.app)
        r = anon.get(f"/stocks/{STOCK_ISIN}", follow_redirects=False)
        self.assertEqual(r.status_code, 303)
        self.assertEqual(r.headers["location"], "/login")

    def test_viewing_the_chart_does_not_change_the_database(self):
        self.add_closes(self.series_closes(12))
        before = digest(db_file(self.root))
        self.stock_html()
        self.client.get("/stocks")
        self.assertEqual(digest(db_file(self.root)), before)


class ChartLabelTests(unittest.TestCase):
    def test_quotes_and_ampersands_in_the_label_are_escaped(self):
        svg = pricechart.price_svg([10.0, 11.0], [], w=CHART_W, h=CHART_H, label='Say "Hi" & <Co>')
        self.assertIn('aria-label="Say &quot;Hi&quot; &amp; &lt;Co&gt;"', svg)
        self.assertNotIn('aria-label="Say "', svg)  # the quote no longer ends the attribute


class OlderDatabaseTests(unittest.TestCase):
    """An agent.db from before the symbols and prices tables: the stock page still renders, with no chart."""

    def test_stock_page_renders_without_symbol_or_price_tables(self):
        root = ws.make_root()
        self.addCleanup(ws.cleanup, root)
        seed_all(root)
        db = sqlite3.connect(db_file(root))
        with db:
            for table in ("symbols", "name_symbols", "prices"):
                db.execute(f"DROP TABLE IF EXISTS {table}")
        db.close()
        client = TestClient(ws.make_app(root))
        client.post("/login", data={"password": ws.PASSWORD})
        r = client.get(f"/stocks/{STOCK_ISIN}")
        self.assertEqual(r.status_code, 200)
        self.assertIn(NO_HISTORY_EN, r.text)
        self.assertNotIn(CHART_MARK, r.text)


if __name__ == "__main__":
    unittest.main()
