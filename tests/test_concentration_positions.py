"""The concentration warning on the Positions page and in the API (#209). Generated holdings, totals and splits
only. The API key, the notice (German and English, escaped name), the absent notice, and the page and the brief
taking the same holdings from the same rows."""
import dataclasses
import re
import unittest

from fastapi.testclient import TestClient

from boersen_agent import concentration
from boersen_agent.store import Store
from boersen_agent.web import api
from tests import web_support as ws

# Total 1000 EUR. "Beispiel AG" 50 % (above 25), the fund "Testfonds" 20 % (not above, split 44/53/3),
# the bond 20 %, cash 10 %.
ROWS = [
    {"key": "DE0000000001", "name": "Beispiel AG", "cash": False, "asset": "stock", "symbol": "BSP.DE",
     "quantity": 10, "price": 50.0, "currency": "EUR", "value_eur": 500.0, "pnl_pct": 12.5,
     "exposure_eur": {"high_risk": 0.0, "stocks": 500.0, "diversified": 0.0, "safe": 0.0, "unclassified": 0.0}},
    {"key": "LU0000000002", "name": "Testfonds", "cash": False, "asset": "fund", "symbol": None,
     "quantity": 4, "price": 50.0, "currency": "EUR", "value_eur": 200.0, "pnl_pct": -3.0,
     "exposure_eur": {"high_risk": 0.0, "stocks": 0.0, "diversified": 88.0, "safe": 106.0, "unclassified": 6.0}},
    {"key": "DE0000000003", "name": "Testanleihe", "cash": False, "asset": "bond", "symbol": None,
     "quantity": 2, "price": 100.0, "currency": "EUR", "value_eur": 200.0, "pnl_pct": 0.0,
     "exposure_eur": {"high_risk": 0.0, "stocks": 0.0, "diversified": 0.0, "safe": 200.0, "unclassified": 0.0}},
    {"key": "CASH:EUR", "name": "Cash EUR", "cash": True, "asset": "cash", "value_eur": 100.0,
     "currency": "EUR", "quantity": 100},
]
SPLIT = {"LU0000000002": {"stock": 0.44, "bond": 0.53, "cash": 0.0, "other": 0.03}}
ESCAPED_NAME = "<b>Fett</b> AG"


def with_name(rows, key, name):
    return [dict(r, name=name) if r["key"] == key else r for r in rows]


class ConcentrationApiTests(unittest.TestCase):
    def setUp(self):
        self.root = ws.make_root()
        self.addCleanup(ws.cleanup, self.root)
        self.app = ws.make_app(self.root)
        self.client = TestClient(self.app)

    def seed(self, rows=ROWS, total=1000.0, limit=None, split=SPLIT):
        ws.seed(self.root)
        store = Store(self.root / "data" / "agent.db")
        store.save_snapshot(ws.DAILY_DATE, total, {"rows": rows, "equity_share": 0.5})
        store.close()
        cfg = self.app.state.cfg
        rules = dict(cfg.rules)
        if limit is not None:
            rules["max_position_weight_pct"] = limit
        self.app.state.cfg = dataclasses.replace(cfg, rules=rules, fund_allocations=split)
        self.client.post("/login", data={"password": ws.PASSWORD})

    def test_one_holding_above_with_its_lookthrough(self):
        self.seed()
        block = self.client.get("/api/positions").json()["concentration"]
        self.assertEqual(block["limit_pct"], 25.0)
        self.assertEqual([i["key"] for i in block["items"]], ["DE0000000001"])
        item = block["items"][0]
        self.assertAlmostEqual(item["weight_pct"], 50.0)
        self.assertEqual(item["lookthrough"], None)  # a stock has no look-through

    def test_a_fund_above_the_limit_shows_its_split(self):
        self.seed(limit=15.0)
        items = {i["key"]: i for i in self.client.get("/api/positions").json()["concentration"]["items"]}
        self.assertEqual(set(items), {"DE0000000001", "LU0000000002", "DE0000000003"})  # the bond is 20 % too
        lt = items["LU0000000002"]["lookthrough"]
        self.assertAlmostEqual(lt["stocks_pct"], 44.0)
        self.assertAlmostEqual(lt["safe_pct"], 53.0)
        self.assertAlmostEqual(lt["other_pct"], 3.0)

    def test_a_fund_without_a_split_is_unknown(self):
        self.seed(limit=15.0, split={})
        items = {i["key"]: i for i in self.client.get("/api/positions").json()["concentration"]["items"]}
        self.assertEqual(items["LU0000000002"]["lookthrough"], {"unknown": True})

    def test_none_above_gives_an_empty_list(self):
        self.seed(limit=60.0)
        block = self.client.get("/api/positions").json()["concentration"]
        self.assertEqual(block, {"limit_pct": 60.0, "items": []})

    def test_limit_zero_gives_null(self):
        self.seed(limit=0.0)
        self.assertIsNone(self.client.get("/api/positions").json()["concentration"])

    def test_existing_keys_unchanged_and_the_cash_row_never_listed(self):
        self.seed(limit=5.0)
        body = self.client.get("/api/positions").json()
        self.assertEqual(body["total_eur"], 1000.0)
        self.assertEqual(body["summary"]["largest_weight"]["name"], "Beispiel AG")
        keys = {i["key"] for i in self.client.get("/api/positions").json()["concentration"]["items"]}
        self.assertNotIn("CASH:EUR", keys)


class ConcentrationPageTests(unittest.TestCase):
    def setUp(self):
        self.root = ws.make_root()
        self.addCleanup(ws.cleanup, self.root)
        self.app = ws.make_app(self.root)
        self.client = TestClient(self.app)

    def seed(self, rows=ROWS, lang="en", limit=None, split=SPLIT):
        ws.seed(self.root)
        store = Store(self.root / "data" / "agent.db")
        store.save_snapshot(ws.DAILY_DATE, 1000.0, {"rows": rows, "equity_share": 0.5})
        store.close()
        cfg = self.app.state.cfg
        rules = dict(cfg.rules)
        if limit is not None:
            rules["max_position_weight_pct"] = limit
        self.app.state.cfg = dataclasses.replace(cfg, rules=rules, fund_allocations=split, report_language=lang)
        self.client.post("/login", data={"password": ws.PASSWORD})
        return self.client.get("/positions").text

    def notice(self, html):
        m = re.search(r'<div class="notice concentration" role="status">(.*?)</div>', html, re.S)
        return m.group(1) if m else None

    def test_english_notice_with_the_look_through_line(self):
        html = self.seed(limit=15.0)
        text = re.sub(r"<[^>]+>", " ", self.notice(html) or "")
        self.assertIn("Concentration:", text)
        self.assertIn("Beispiel AG is 50.0 % of the portfolio (limit 15 %)", " ".join(text.split()))
        self.assertIn("of which stocks 44.0 %, bonds and cash 53.0 %, other 3.0 %", " ".join(text.split()))

    def test_german_notice_uses_the_german_number_format(self):
        html = self.seed(lang="de", limit=15.0)
        text = " ".join(re.sub(r"<[^>]+>", " ", self.notice(html) or "").split())
        self.assertIn("Konzentration: Beispiel AG hat 50,0 % des Depots (Grenze 15 %)", text)
        self.assertIn("davon Aktien 44,0 %, Anleihen und Kasse 53,0 %, Sonstiges 3,0 %", text)

    def test_unknown_split_says_so_in_both_languages(self):
        for lang, phrase in (("en", "split unknown"), ("de", "Aufteilung unbekannt")):
            with self.subTest(lang=lang):
                self.setUp()
                html = self.seed(lang=lang, limit=15.0, split={})
                self.assertIn(phrase, self.notice(html) or "")

    def test_no_notice_when_nothing_is_above(self):
        html = self.seed(limit=60.0)
        self.assertIsNone(self.notice(html))
        self.assertNotIn("Konzentration", html)
        self.assertNotIn('role="status"', html)

    def test_the_holding_name_is_escaped(self):
        rows = with_name(ROWS, "DE0000000001", ESCAPED_NAME)
        html = self.seed(rows=rows)
        notice = self.notice(html) or ""
        self.assertIn("&lt;b&gt;Fett&lt;/b&gt; AG", notice)
        self.assertNotIn("<b>Fett</b>", html)


class SameHoldingsTests(unittest.TestCase):
    """The page and the brief read the same rows through one function, so they name the same holdings."""

    def test_api_block_and_the_brief_rule_pick_the_same_holdings(self):
        plain = [{"key": r["key"], "name": r["name"], "asset": r["asset"], "value_eur": r["value_eur"],
                  "exposure_eur": r.get("exposure_eur"), "split": r["key"] in SPLIT} for r in ROWS]
        total = concentration.known_total(plain, 1000.0)
        for limit in (10.0, 25.0, 60.0):
            with self.subTest(limit=limit):
                from_page = api._concentration(ROWS, total, _Cfg(limit))
                from_brief = concentration.holdings_above(plain, total, limit)
                self.assertEqual([i["key"] for i in from_page["items"]], [i["key"] for i in from_brief])


class _Cfg:
    def __init__(self, limit):
        self.rules = {"max_position_weight_pct": limit}
        self.fund_allocations = SPLIT


if __name__ == "__main__":
    unittest.main()
