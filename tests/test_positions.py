"""Positions table (phase 3a): /api/positions, the /positions page, and the strategy shares."""
import re
import unittest

from fastapi.testclient import TestClient

from boersen_agent.store import Store
from tests import web_support as ws

DASH = '<span class="muted">–</span>'  # the muted dash for a missing value

ROWS = [
    {"key": "DE0000000001", "name": "Beispiel AG", "cash": False, "asset": "stock", "symbol": "BSP.DE",
     "quantity": 10, "price": 50.0, "currency": "EUR", "value_eur": 500.0, "pnl_pct": 12.5,
     "exposure_eur": {"high_risk": 0.0, "stocks": 500.0, "diversified": 0.0, "safe": 0.0, "unclassified": 0.0}},
    {"key": "LU0000000002", "name": "Testfonds", "cash": False, "asset": "fund", "symbol": None,
     "quantity": 4, "price": 50.0, "currency": "EUR", "value_eur": 200.0, "pnl_pct": -3.0,
     "exposure_eur": {"high_risk": 0.0, "stocks": 0.0, "diversified": 0.0, "safe": 0.0, "unclassified": 200.0}},
    {"key": "DE0000000003", "name": "Testanleihe", "cash": False, "asset": "bond", "symbol": None,
     "quantity": 2, "price": 100.0, "currency": "EUR", "value_eur": 200.0, "pnl_pct": 0.0,
     "exposure_eur": {"high_risk": 0.0, "stocks": 0.0, "diversified": 0.0, "safe": 200.0, "unclassified": 0.0}},
    {"key": "CASH:EUR", "name": "Cash EUR", "cash": True, "asset": "cash", "value_eur": 100.0,
     "currency": "EUR", "quantity": 100},
]


def fund_with_stock_exposure():
    """ROWS with the fund's 200 EUR split as its stock share (diversified), not unclassified."""
    rows = [dict(r) for r in ROWS]
    rows[1] = dict(ROWS[1], exposure_eur={"high_risk": 0.0, "stocks": 0.0, "diversified": 200.0,
                                          "safe": 0.0, "unclassified": 0.0})
    return rows


class PositionsTestCase(unittest.TestCase):
    def setUp(self):
        self.root = ws.make_root()
        self.addCleanup(ws.cleanup, self.root)
        self.client = TestClient(ws.make_app(self.root))

    def seed_snapshot(self, rows=ROWS, total=1000.0):
        ws.seed(self.root)
        store = Store(self.root / "data" / "agent.db")
        store.save_snapshot(ws.DAILY_DATE, total, {"rows": rows, "equity_share": 0.5})
        store.close()
        self.client.post("/login", data={"password": ws.PASSWORD})


class PositionsApiTests(PositionsTestCase):
    def test_requires_a_session(self):
        self.seed_snapshot()
        fresh = TestClient(ws.make_app(self.root))
        self.assertEqual(fresh.get("/api/positions").status_code, 401)

    def test_rows_carry_weight_call_and_isin(self):
        self.seed_snapshot()
        body = self.client.get("/api/positions").json()
        self.assertEqual(body["as_of"], ws.DAILY_DATE)
        self.assertEqual(body["total_eur"], 1000.0)
        by_name = {r["name"]: r for r in body["rows"]}
        self.assertEqual(by_name["Beispiel AG"]["weight_pct"], 50.0)
        self.assertEqual(by_name["Beispiel AG"]["isin"], "DE0000000001")
        self.assertEqual(by_name["Beispiel AG"]["action"], "SELL")
        self.assertEqual(by_name["Beispiel AG"]["confidence"], 70)
        self.assertIsNone(by_name["Testfonds"]["action"])
        self.assertEqual(by_name["Cash EUR"]["asset"], "cash")

    def test_isin_is_the_key_for_a_bare_isin_and_null_for_symbol_or_cash(self):
        # Holding keys are the bare ISIN, or the symbol when there is none; cash is CASH:<currency> (issue #46).
        symbol_only = {"key": "XYZ.DE", "name": "Symbolwert", "cash": False, "asset": "stock", "symbol": "XYZ.DE",
                       "quantity": 1, "price": 50.0, "currency": "EUR", "value_eur": 50.0, "pnl_pct": 0.0,
                       "exposure_eur": {"high_risk": 0.0, "stocks": 50.0, "diversified": 0.0, "safe": 0.0,
                                        "unclassified": 0.0}}
        self.seed_snapshot(rows=ROWS + [symbol_only])
        by_key = {r["key"]: r for r in self.client.get("/api/positions").json()["rows"]}
        self.assertEqual(by_key["DE0000000001"]["isin"], "DE0000000001")
        self.assertEqual(by_key["LU0000000002"]["isin"], "LU0000000002")
        self.assertIsNone(by_key["XYZ.DE"]["isin"])
        self.assertIsNone(by_key["CASH:EUR"]["isin"])

    def test_asset_filter_narrows_rows_but_keeps_weights(self):
        self.seed_snapshot()
        body = self.client.get("/api/positions?asset=bond").json()
        self.assertEqual([r["name"] for r in body["rows"]], ["Testanleihe"])
        self.assertEqual(body["rows"][0]["weight_pct"], 20.0)

    def test_unknown_asset_is_400(self):
        self.seed_snapshot()
        r = self.client.get("/api/positions?asset=gold")
        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.json()["error"], "bad_request")

    def test_strategy_shares_sum_exposures_and_show_targets(self):
        self.seed_snapshot()
        strategy = self.client.get("/api/positions").json()["strategy"]
        actual = strategy["actual_pct"]
        self.assertEqual(actual["stocks"], 50.0)
        self.assertEqual(actual["unclassified"], 20.0)
        self.assertEqual(actual["safe"], 30.0)   # bond 200 + cash 100
        self.assertEqual(actual["high_risk"], 0.0)
        self.assertEqual(strategy["target_pct"], {"high_risk": 10.0, "stocks": 40.0, "diversified": None,
                                                  "safe": 50.0, "unclassified": None})

    def test_configured_zero_target_is_zero_and_missing_target_is_null(self):
        self.seed_snapshot()
        self.client.app.state.cfg.strategy_targets = {"high_risk": 0.0, "stocks": 50.0, "safe": 50.0}
        target = self.client.get("/api/positions").json()["strategy"]["target_pct"]
        self.assertEqual(target, {"high_risk": 0.0, "stocks": 50.0, "diversified": None,
                                  "safe": 50.0, "unclassified": None})

    def test_empty_database_gives_null_targets_for_buckets_without_one(self):
        Store(self.root / "data" / "agent.db").close()  # schema only: no snapshot, no analysis
        fresh = TestClient(ws.make_app(self.root))
        fresh.post("/login", data={"password": ws.PASSWORD})
        strategy = fresh.get("/api/positions").json()["strategy"]
        self.assertEqual(strategy["target_pct"], {"high_risk": 10.0, "stocks": 40.0, "diversified": None,
                                                  "safe": 50.0, "unclassified": None})
        self.assertEqual(set(strategy["target_pct"]), {"high_risk", "stocks", "diversified", "safe", "unclassified"})

    def test_stocks_share_counts_the_funds_weighted_stock_share(self):
        self.seed_snapshot(rows=fund_with_stock_exposure())
        cfg = self.client.app.state.cfg
        for weight, stocks in ((0.5, 60.0), (0.0, 50.0), (1.0, 70.0)):
            cfg.diversified_weight = weight
            actual = self.client.get("/api/positions").json()["strategy"]["actual_pct"]
            self.assertAlmostEqual(actual["stocks"], stocks, msg=f"weight {weight}")
            self.assertEqual(actual["diversified"], 20.0)   # the funds' full stock share, unchanged
            self.assertEqual(actual["safe"], 30.0)
            self.assertEqual(actual["unclassified"], 0.0)
            filtered = self.client.get("/api/positions?asset=fund").json()["strategy"]["actual_pct"]
            self.assertEqual(filtered, actual)              # the asset filter leaves the shares unchanged

    def test_no_snapshot_gives_an_empty_table(self):
        Store(self.root / "data" / "agent.db").close()  # schema only: no snapshot, no analysis
        fresh = TestClient(ws.make_app(self.root))
        fresh.post("/login", data={"password": ws.PASSWORD})
        body = fresh.get("/api/positions").json()
        self.assertEqual(body["rows"], [])
        self.assertIsNone(body["as_of"])

    def test_snapshot_without_rows_says_so(self):
        self.seed_snapshot(rows=[])
        body = self.client.get("/api/positions").json()
        self.assertEqual(body["rows"], [])
        self.assertIn("no position rows", " ".join(body["notes"]))


class DistanceToStopTests(PositionsTestCase):
    """Stop and distance come from the live numbers of the daily suggestion (issue #32)."""

    def save_live(self, by_key):
        """Replace the daily suggestions; by_key: key -> live dict, or None for no price history."""
        store = Store(self.root / "data" / "agent.db")
        store.save_suggestions(ws.DAILY_DATE, "daily", [
            {"key": key, "name": key, "action": "HOLD", "confidence": 55, "live": live}
            for key, live in by_key.items()])
        store.close()

    def rows(self):
        return {r["name"]: r for r in self.client.get("/api/positions").json()["rows"]}

    def page_to_stop(self, name):
        """The To stop cell of one security's row on the Positions page, as text (the stop price is not on the table)."""
        html = self.client.get("/positions").text
        row = next(r for r in html.split("<tr")[1:] if f">{name}<" in r)  # a link only when the security page exists (#95)
        cell = re.search(r'<td class="num c-stop"[^>]*>(.*?)</td>', row, re.S).group(1)
        return re.sub(r"<[^>]+>", "", cell)

    def test_holding_without_an_action_card_has_stop_and_distance(self):
        self.seed_snapshot()  # no chart inputs at all, as for a holding without a card
        self.save_live({"LU0000000002": {"stop": 45.5, "dist_to_stop_pct": 9.89}})
        row = self.rows()["Testfonds"]
        self.assertEqual((row["stop"], row["dist_to_stop_pct"]), (45.5, 9.89))
        self.assertEqual(self.page_to_stop("Testfonds"), "Caution \u00b7 9.9\u2009%")  # caution band (#136)

    def test_distance_of_exactly_zero_is_not_unknown(self):
        self.seed_snapshot()
        self.save_live({"DE0000000001": {"stop": 50.0, "dist_to_stop_pct": 0.0}})
        self.assertEqual(self.rows()["Beispiel AG"]["dist_to_stop_pct"], 0.0)
        self.assertEqual(self.page_to_stop("Beispiel AG"), "Near · 0.0\u2009%")
        daily = self.client.get(f"/api/daily/{ws.DAILY_DATE}").json()
        self.assertEqual(daily["calls"][0]["dist_to_stop_pct"], 0.0)

    def test_without_suggestion_or_live_data_the_values_are_null(self):
        self.seed_snapshot()
        self.save_live({"DE0000000001": None})  # the other rows have no suggestion
        rows = self.rows()
        for name in ("Beispiel AG", "Testfonds", "Cash EUR"):
            self.assertIsNone(rows[name]["stop"], name)
            self.assertIsNone(rows[name]["dist_to_stop_pct"], name)
            self.assertEqual(self.page_to_stop(name), "–", name)
        daily = self.client.get(f"/api/daily/{ws.DAILY_DATE}").json()
        self.assertIsNone(daily["calls"][0]["dist_to_stop_pct"])

    def test_issue_and_security_responses_carry_the_suggestion_distance(self):
        self.seed_snapshot()
        store = Store(self.root / "data" / "agent.db")
        store.save_suggestions(ws.ISSUE_RUN, f"issue:{ws.ISSUE_KEY}", [
            {"key": "name:testwert", "name": "Testwert", "action": "WATCH", "confidence": 55,
             "live": {"stop": 20.0, "dist_to_stop_pct": 2.5}},
            {"key": "name:testpick", "name": "Testpick", "action": "BUY", "confidence": 60, "live": None}])
        store.close()
        issue = self.client.get(f"/api/issues/{ws.ISSUE_KEY}").json()
        self.assertEqual(issue["new_ideas"][0]["dist_to_stop_pct"], 2.5)
        self.assertIsNone(issue["newsletter_picks"][0]["dist_to_stop_pct"])
        security = self.client.get("/api/securities/name:testwert").json()
        self.assertEqual(security["call"]["dist_to_stop_pct"], 2.5)


class PositionsPageTests(PositionsTestCase):
    def test_page_redirects_without_session(self):
        self.seed_snapshot()
        fresh = TestClient(ws.make_app(self.root))
        r = fresh.get("/positions", follow_redirects=False)
        self.assertEqual(r.status_code, 303)
        self.assertEqual(r.headers["location"], "/login")

    def test_page_lists_positions_and_strategy(self):
        self.seed_snapshot()
        r = self.client.get("/positions")
        self.assertEqual(r.status_code, 200)
        self.assertIn("Beispiel AG", r.text)
        self.assertIn("Strategy", r.text)

    def test_page_shows_the_isin_next_to_the_name(self):
        self.seed_snapshot()
        text = self.client.get("/positions").text
        self.assertIn('<span class="muted">Stock · DE0000000001</span>', text)

    def test_asset_page_filters_and_unknown_value_shows_all(self):
        self.seed_snapshot()
        only_bonds = self.client.get("/positions?asset=bond").text
        self.assertIn("Testanleihe", only_bonds)
        self.assertNotIn('href="/securities/DE0000000001"', only_bonds)  # the figures name the largest weight
        everything = self.client.get("/positions?asset=gold").text
        self.assertIn("Beispiel AG", everything)

    def test_page_notes_the_weight_of_the_funds_stock_share(self):
        self.seed_snapshot(rows=fund_with_stock_exposure())
        self.client.app.state.cfg.diversified_weight = 0.5
        text = self.client.get("/positions").text
        self.assertIn("counts at 50.0 % in the stocks bucket", text)
        self.assertIn("60.0 %", text)

    def target_cells(self, text):
        """Target cell of each bucket in the Strategy table, keyed by bucket name."""
        cells = {}
        rows = re.findall(r"<tr>\s*<th[^>]*>([^<]+)</th>\s*<td[^>]*>.*?</td>\s*<td[^>]*>.*?</td>\s*<td[^>]*>(.*?)</td>",
                          text, re.S)
        for bucket, target in rows:
            target = re.sub(r'<span class="cell-label"[^>]*>.*?</span>', "", target)  # the hidden "Target" word
            cells.setdefault(bucket, target)  # the Strategy table comes first; the what-if table follows
        return cells

    def test_page_shows_dash_for_buckets_without_a_target(self):
        self.seed_snapshot()
        cells = self.target_cells(self.client.get("/positions").text)
        self.assertEqual(cells["Diversified"], DASH)
        self.assertEqual(cells["Unclassified"], DASH)
        self.assertEqual(cells["Stocks"], "40.0 %")
        self.assertEqual(cells["High risk"], "10.0 %")
        self.assertEqual(cells["Safe"], "50.0 %")

    def test_page_shows_zero_percent_for_a_configured_zero_target(self):
        self.seed_snapshot()
        self.client.app.state.cfg.strategy_targets = {"high_risk": 0.0, "stocks": 50.0, "safe": 50.0}
        cells = self.target_cells(self.client.get("/positions").text)
        self.assertEqual(cells["High risk"], "0.0 %")
        self.assertEqual(cells["Diversified"], DASH)

    def test_empty_database_page_renders_with_dash_targets(self):
        Store(self.root / "data" / "agent.db").close()  # schema only: no snapshot, no analysis
        fresh = TestClient(ws.make_app(self.root))
        fresh.post("/login", data={"password": ws.PASSWORD})
        r = fresh.get("/positions")
        self.assertEqual(r.status_code, 200)
        cells = self.target_cells(r.text)
        self.assertEqual(cells["Diversified"], DASH)
        self.assertEqual(cells["Unclassified"], DASH)

    def test_nav_links_to_positions(self):
        self.seed_snapshot()
        self.assertIn('href="/positions"', self.client.get("/").text)


def unpriced_bond_rows():
    """ROWS with the bond without a price: value, price and exposure are None, as the snapshot stores it."""
    rows = [dict(r) for r in ROWS]
    rows[2] = dict(ROWS[2], price=None, value_eur=None, pnl_pct=None, exposure_eur=None)
    return rows


def all_unpriced_rows():
    return [dict(r, price=None, value_eur=None, pnl_pct=None, exposure_eur=None) for r in ROWS]


class IncompleteTotalTests(PositionsTestCase):
    def test_total_stays_null_and_known_total_is_the_priced_sum(self):
        self.seed_snapshot(rows=unpriced_bond_rows(), total=None)
        body = self.client.get("/api/positions").json()
        self.assertIsNone(body["total_eur"])
        self.assertEqual(body["known_total_eur"], 800.0)

    def test_weights_and_shares_use_the_priced_sum(self):
        self.seed_snapshot(rows=unpriced_bond_rows(), total=None)
        body = self.client.get("/api/positions").json()
        by_name = {r["name"]: r for r in body["rows"]}
        self.assertEqual(by_name["Beispiel AG"]["weight_pct"], 62.5)
        self.assertIsNone(by_name["Testanleihe"]["value_eur"])
        self.assertIsNone(by_name["Testanleihe"]["weight_pct"])
        self.assertEqual(body["strategy"]["actual_pct"]["stocks"], 62.5)
        self.assertEqual(body["strategy"]["actual_pct"]["safe"], 12.5)

    def test_note_names_the_unpriced_holding_and_it_stays_in_the_table(self):
        self.seed_snapshot(rows=unpriced_bond_rows(), total=None)
        body = self.client.get("/api/positions").json()
        self.assertEqual(body["notes"][0], "Incomplete: no price for Testanleihe. "
                                           "The total and the shares cover the priced holdings only.")
        self.assertIn("Testanleihe", [r["name"] for r in body["rows"]])

    def test_page_shows_the_partial_total_marked_incomplete(self):
        self.seed_snapshot(rows=unpriced_bond_rows(), total=None)
        text = self.client.get("/positions").text
        self.assertIn("partial total 800.00 EUR, incomplete", text)
        self.assertNotIn("total 0.00 EUR", text)
        self.assertIn("Incomplete: no price for Testanleihe", text)

    def test_no_priced_holding_gives_null_shares_and_a_dash_total(self):
        self.seed_snapshot(rows=all_unpriced_rows(), total=None)
        response = self.client.get("/api/positions")
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertIsNone(body["known_total_eur"])
        self.assertTrue(all(v is None for v in body["strategy"]["actual_pct"].values()))
        self.assertTrue(all(r["weight_pct"] is None for r in body["rows"]))
        text = self.client.get("/positions").text
        self.assertIn("total " + DASH, text)
        self.assertNotIn("total 0.00 EUR", text)

    def test_fully_priced_snapshot_has_no_note_and_known_total_equals_total(self):
        self.seed_snapshot()
        body = self.client.get("/api/positions").json()
        self.assertEqual(body["total_eur"], 1000.0)
        self.assertEqual(body["known_total_eur"], 1000.0)
        self.assertFalse(any("Incomplete" in n for n in body["notes"]))
        self.assertIn("total 1,000.00 EUR", self.client.get("/positions").text)


if __name__ == "__main__":
    unittest.main()
