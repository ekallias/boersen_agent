"""The Positions page as a table and phone cards (#76): figures, filter links with counts, columns, stop bands,
empty states, the security page's stop price, and the additive API fields. Generated data only (tests/positions_support)."""
import re
import unittest

from fastapi.testclient import TestClient

from boersen_agent.store import Store
from tests import positions_support as ps
from tests import web_support as ws

THIN = " "
DASH = '<span class="muted">–</span>'


def row_of(html: str, name: str) -> str:
    """The <tr> of one security on the Positions page. The name is a link only when its security page exists
    (#95), so it is matched as the text between a tag's > and the next <."""
    return next(r for r in html.split("<tr")[1:] if f">{name}<" in r)  # [1:] skips the text before the table


def cell(row: str, cell_class: str) -> str:
    """The inner HTML of one cell of a row, found by its class."""
    match = re.search(rf'<td class="[^"]*{cell_class}[^"]*"[^>]*>(.*?)</td>', row, re.S)
    return match.group(1) if match else None


def text_of(html: str) -> str:
    return re.sub(r"<[^>]+>", "", html).strip()


class PositionsTableTestCase(unittest.TestCase):
    def setUp(self):
        self.root = ws.make_root()
        self.addCleanup(ws.cleanup, self.root)
        ps.seed_positions(self.root)
        self.client = self.new_client()

    def new_client(self):
        client = TestClient(ws.make_app(self.root))
        client.post("/login", data={"password": ws.PASSWORD})
        return client

    def page(self, query=""):
        return self.client.get(f"/positions{query}").text


class FigureTests(PositionsTableTestCase):
    def test_total_is_incomplete_while_a_holding_has_no_price_and_names_the_priced_sum(self):
        text = self.page()
        self.assertIn('<div class="value incomplete-value">incomplete</div>', text)
        self.assertIn("6 positions, partial 1,100 EUR", text)
        self.assertIn("Incomplete: no price for Epsilon AG", text)

    def test_one_holding_says_one_position_in_the_singular(self):
        root = ws.make_root()
        self.addCleanup(ws.cleanup, root)
        ps.seed_positions(root, rows=[r for r in ps.ROWS if r["key"] == ps.ALPHA], total=400.0)
        client = TestClient(ws.make_app(root))
        client.post("/login", data={"password": ws.PASSWORD})
        text = client.get("/positions").text
        self.assertIn('<div class="sub muted">1 position</div>', text)
        self.assertNotIn("1 positions", text)

    def test_largest_weight_is_the_heaviest_security_over_the_whole_portfolio(self):
        text = self.page("?asset=bond")  # a filter does not narrow the figures
        self.assertIn(f'<div class="value">36.4{THIN}%</div>', text)
        self.assertIn('<div class="sub muted">Alpha AG</div>', text)

    def test_nearest_stop_is_red_under_five_percent_and_names_its_security(self):
        text = self.page()
        self.assertIn(f'<div class="value stop-near">3.0{THIN}%</div>', text)
        self.assertIn('<div class="sub muted">Alpha AG</div>', text.split("Nearest stop", 1)[1])

    def test_calls_open_counts_each_open_action_and_ignores_hold_and_no_call(self):
        self.assertIn("1 sell · 0 reduce · 1 review · 1 buy", self.page())
        summary = self.client.get("/api/positions").json()["summary"]
        self.assertEqual(summary["calls_open"], {"SELL": 1, "REDUCE": 0, "REVIEW": 1, "BUY": 1})
        self.assertEqual(summary["positions"], 6)

    def test_figures_are_the_same_whatever_the_filter(self):
        everything = self.client.get("/api/positions").json()["summary"]
        for asset in ("stock", "fund", "bond", "cash"):
            self.assertEqual(self.client.get(f"/api/positions?asset={asset}").json()["summary"], everything, asset)

    def test_no_stop_price_anywhere_gives_a_dash_and_says_so(self):
        root = ws.make_root()
        self.addCleanup(ws.cleanup, root)
        ps.seed_positions(root, live=False)
        client = TestClient(ws.make_app(root))
        client.post("/login", data={"password": ws.PASSWORD})
        text = client.get("/positions").text
        self.assertIn("No stop price yet", text)
        self.assertIsNone(client.get("/api/positions").json()["summary"]["nearest_stop"])


class FilterTests(PositionsTableTestCase):
    def test_all_is_selected_and_every_class_shows_its_count(self):
        text = self.page()
        self.assertIn('<a href="/positions" class="selected" aria-current="page">All <span class="count">6</span></a>',
                      text)
        for asset, label, count in (("stock", "Stocks", 3), ("fund", "Funds", 1), ("bond", "Bonds", 1),
                                    ("cash", "Cash", 1)):
            self.assertIn(f'<a href="/positions?asset={asset}">{label} <span class="count">{count}</span></a>', text)

    def test_the_chosen_class_is_filled_and_marked_current(self):
        text = self.page("?asset=fund")
        self.assertIn('<a href="/positions?asset=fund" class="selected" aria-current="page">Funds', text)
        self.assertNotIn('aria-current="page">All', text)

    def test_the_filter_narrows_the_rows_but_not_the_counts(self):
        text = self.page("?asset=bond")
        self.assertIn("Delta Anleihe", text)
        self.assertNotIn('href="/securities/DE0000000011"', text)
        self.assertIn('<span class="count">6</span></a>', text)  # All still counts the whole portfolio

    def test_an_empty_class_is_muted_but_still_a_link(self):
        ps.seed_without_cash(self.root)
        client = self.new_client()
        text = client.get("/positions").text
        self.assertIn('<a href="/positions?asset=cash" class="zero">Cash <span class="count zero">0</span></a>', text)

    def test_an_empty_filter_says_so_and_offers_every_position(self):
        ps.seed_without_cash(self.root)
        client = self.new_client()
        text = client.get("/positions?asset=cash").text
        self.assertIn("No cash positions", text)
        self.assertIn('<a href="/positions">Show all positions</a>', text)
        self.assertNotIn('<table class="positions"', text)  # no table for an empty class

    def test_api_counts_include_cash_and_are_zero_without_it(self):
        counts = self.client.get("/api/positions").json()["counts"]
        self.assertEqual(counts, {"all": 6, "stock": 3, "fund": 1, "bond": 1, "cash": 1})
        ps.seed_without_cash(self.root)
        counts = self.new_client().get("/api/positions").json()["counts"]
        self.assertEqual(counts["cash"], 0)


class TableTests(PositionsTableTestCase):
    def test_columns_are_security_value_weight_pnl_call_and_to_stop_only(self):
        text = self.page()
        positions = re.search(r'<table class="positions">(.*?)</table>', text, re.S).group(1)  # not the Strategy table
        headers = re.findall(r'<th scope="col"[^>]*>(.*?)</th>', positions)
        self.assertEqual(headers, ["Security", "Value EUR", "Weight", "P&amp;L", "Call", "To stop"])
        self.assertNotIn("Confidence", text)
        self.assertNotIn(">Stop<", text)

    def test_security_cell_is_the_name_link_then_asset_and_isin_muted(self):
        row = row_of(self.page(), "Alpha AG")
        self.assertIn(f'<a href="/securities/{ps.ALPHA}">Alpha AG</a>', row)
        self.assertIn(f'<span class="muted">Stock · {ps.ALPHA}</span>', row)
        self.assertEqual(row.count("<a "), 1)  # one link per row

    def test_rows_are_sorted_by_value_largest_first_and_unpriced_last(self):
        names = re.findall(r'<td class="c-security">(?:<a href="[^"]+">)?([^<]+)', self.page())
        self.assertEqual(names, ["Alpha AG", "Beta AG", "Gamma Fonds", "Delta Anleihe", "Cash EUR", "Epsilon AG"])

    def test_a_name_is_a_link_only_when_its_security_page_exists(self):
        # Delta has no stored call or suggestion and Cash is not a security: both stay plain text (#95).
        text = self.page()
        self.assertNotIn(f'href="/securities/{ps.DELTA}"', text)
        self.assertNotIn(f'href="/securities/{ps.CASH}"', text)
        self.assertNotIn("Delta Anleihe</a>", text)
        self.assertNotIn("Cash EUR</a>", text)
        self.assertIn(f'<a href="/securities/{ps.EPSILON}">Epsilon AG</a>', text)

    def test_a_sell_row_is_marked_and_the_others_are_not(self):
        text = self.page()
        self.assertIn('<tr class="sell">', text)
        self.assertEqual(text.count('<tr class="sell">'), 1)
        self.assertIn('class="sell"', row_of(text, "Alpha AG"))
        self.assertNotIn('class="sell"', row_of(text, "Beta AG"))

    def test_hold_shows_its_badge_and_no_call_is_muted_text(self):
        text = self.page()
        self.assertIn('<span class="badge HOLD">HOLD</span>', row_of(text, "Beta AG"))
        self.assertIn(f'<span class="muted">No call</span>', row_of(text, "Delta Anleihe"))

    def test_unpriced_row_shows_dashes_for_value_weight_and_pnl(self):
        row = row_of(self.page(), "Epsilon AG")
        self.assertEqual(cell(row, "c-value"), DASH)
        self.assertEqual(cell(row, "c-weight"), DASH)
        self.assertEqual(cell(row, "c-pnl"), DASH)
        self.assertIn('<span class="badge BUY">BUY</span>', row)

    def test_weight_has_a_number_and_a_thin_bar_only_when_priced(self):
        text = self.page()
        alpha = row_of(text, "Alpha AG")
        self.assertIn(f'<span class="weight-num">36.4{THIN}%</span>', alpha)
        self.assertIn('<progress class="weight-bar" max="100"', alpha)
        self.assertNotIn("weight-bar", row_of(text, "Epsilon AG"))

    def test_pnl_is_signed_and_coloured(self):
        text = self.page()
        self.assertIn('class="num c-pnl up"', row_of(text, "Alpha AG"))
        self.assertIn('class="num c-pnl down"', row_of(text, "Beta AG"))
        self.assertIn('class="num c-pnl up"', row_of(text, "Gamma Fonds"))
        delta = row_of(text, "Delta Anleihe")
        self.assertIn('<td class="num c-pnl">', delta)  # zero is neither up nor down

    def test_stops_in_each_band(self):
        text = self.page()
        near = cell(row_of(text, "Alpha AG"), "c-stop")
        caution = cell(row_of(text, "Beta AG"), "c-stop")
        plain = cell(row_of(text, "Gamma Fonds"), "c-stop")
        self.assertEqual(near, f'<span class="stop-near">Near · 3.0{THIN}%</span>')
        self.assertEqual(caution, f'<span class="stop-caution">Caution · 7.5{THIN}%</span>')
        self.assertEqual(plain, f"12.0{THIN}%")
        self.assertEqual(cell(row_of(text, "Delta Anleihe"), "c-stop"), DASH)

    def test_the_stop_band_limits_follow_the_shared_constant(self):
        from boersen_agent.web import formats
        self.assertEqual(formats.STOP_DISTANCE_PCT, {"near": 5.0, "caution": 10.0})
        self.assertEqual(formats.stop_zone(4.99), "near")
        self.assertEqual(formats.stop_zone(5.0), "caution")
        self.assertEqual(formats.stop_zone(10.0), "caution")
        self.assertIsNone(formats.stop_zone(10.01))

    def test_empty_snapshot_has_no_table_and_a_plain_line(self):
        empty_root = ws.make_root()
        self.addCleanup(ws.cleanup, empty_root)
        Store(empty_root / "data" / "agent.db").close()
        client = TestClient(ws.make_app(empty_root))
        client.post("/login", data={"password": ws.PASSWORD})
        text = client.get("/positions").text
        self.assertIn("No positions.", text)
        self.assertNotIn('<table class="positions"', text)


class SecurityStopTests(PositionsTableTestCase):
    def test_security_card_shows_the_stop_price_and_distance(self):
        text = self.client.get(f"/securities/{ps.ALPHA}").text
        self.assertIn('<span class="muted">Stop price</span> 9.00', text)
        self.assertIn(f'<span class="muted">· 3.0{THIN}% to stop</span>', text)

    def test_stop_price_is_additive_and_not_on_other_call_shapes(self):
        body = self.client.get(f"/api/securities/{ps.ALPHA}").json()
        self.assertEqual(body["call"]["stop"], 9.0)
        daily = self.client.get(f"/api/daily/{ws.DAILY_DATE}").json()
        self.assertNotIn("stop", daily["calls"][0])


class ApiFieldTests(PositionsTableTestCase):
    def test_rows_keep_their_shape_and_gain_nothing_per_row(self):
        row = self.client.get("/api/positions").json()["rows"][0]
        self.assertEqual(set(row), {"key", "name", "isin", "symbol", "asset", "quantity", "price", "currency",
                                    "value_eur", "weight_pct", "pnl_pct", "action", "confidence", "source",
                                    "stop", "dist_to_stop_pct", "stop_broken", "breach_weeks_ago"})


if __name__ == "__main__":
    unittest.main()
