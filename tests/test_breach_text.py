"""The breach text of the overview's attention row (#197): "✕ 3.3 % below the broken low (since 2 wks)", its age
rule, the three states, German, the API field and the pinned tile. Generated data only."""
import re
import unittest

from fastapi.testclient import TestClient

from boersen_agent import i18n
from boersen_agent.stop_view import breach_age, shown_stop
from tests import positions_support as ps
from tests import web_support as ws
from tests.overview_support import live, save_daily
from tests.test_broken_stop import BROKEN, NEAR

THIN = " "


def broken(price, weeks="unset", level=100.0):
    """A stored live dict of a confirmed breach at `level`; weeks is breach_weeks_ago (left out when "unset")."""
    d = {"price": price, "stop": 95.0, "dist_to_stop_pct": 1.7, "stop_breach_confirmed": True, "breach_level": level}
    if weeks != "unset":
        d["breach_weeks_ago"] = weeks
    return d


class BreachAgeTests(unittest.TestCase):
    def test_age_of_a_broken_security(self):
        for weeks in (0, 1, 5):
            self.assertEqual(breach_age(broken(96.6, weeks)), weeks)

    def test_none_when_not_broken(self):
        self.assertIsNone(breach_age(None))
        self.assertIsNone(breach_age({}))
        self.assertIsNone(breach_age(dict(broken(96.6, 2), stop_breach_confirmed=False)))  # no confirmed breach
        self.assertIsNone(breach_age(dict(broken(96.6, 2), price=None)))  # no live price
        self.assertIsNone(breach_age(dict(broken(96.6, 2), breach_level=None)))  # no broken low
        self.assertIsNone(breach_age(NEAR))

    def test_none_when_the_value_is_missing_negative_or_not_a_whole_number(self):
        for bad in ("unset", None, -1, 1.5, 2.0, "2", True):
            self.assertIsNone(breach_age(broken(96.6, bad)), bad)

    def test_shown_stop_keeps_its_keys_and_values(self):
        view = shown_stop(broken(96.6, 3))
        self.assertEqual(set(view), {"stop", "dist_to_stop_pct", "stop_broken"})
        self.assertEqual((view["stop"], view["stop_broken"]), (100.0, True))
        self.assertEqual(shown_stop(NEAR), {"stop": 10.2, "dist_to_stop_pct": 2.9, "stop_broken": False})


class Base(unittest.TestCase):
    def setUp(self):
        self.root = ws.make_root()
        self.addCleanup(ws.cleanup, self.root)
        i18n.set_lang("en")
        self.addCleanup(i18n.set_lang, "en")

    def client(self):
        client = TestClient(ws.make_app(self.root))
        self.assertEqual(client.post("/login", data={"password": ws.PASSWORD}).status_code, 200)
        return client

    def dist_cell(self, calls, key_name="Alpha"):
        """The attention row's distance cell (the whole span) of the named row."""
        save_daily(self.root, calls)
        html = self.client().get("/").text
        row = re.search(rf"<li>\s*<div class=\"attn\">(?:(?!</li>).)*?>{key_name}</a>.*?</li>", html, re.S).group(0)
        return re.search(r'<span class="attn-dist[^"]*">.*?</span>(?=\s*</div>)', row, re.S).group(0)

    def cell(self, live_dict):
        return self.dist_cell([("A", "Alpha", "SELL", 70, live_dict)])


class AttentionTextTests(Base):
    def test_below_the_low_with_each_age(self):
        for weeks, bracket in ((0, "since last week"), (1, "since 1 wks"), (3, "since 3 wks")):
            cell = self.cell(broken(96.7, weeks))
            self.assertIn('class="attn-dist breach breach-below"', cell)
            self.assertIn(f'<span aria-hidden="true">✕</span> 3.3{THIN}% below the broken low ({bracket})</span>', cell)

    def test_above_the_low_in_the_open_week(self):
        cell = self.cell(broken(101.4, 2))
        self.assertIn('class="attn-dist breach breach-above"', cell)
        self.assertIn(f'✕</span> 1.4{THIN}% above the broken low (since 2 wks)</span>', cell)

    def test_a_distance_that_rounds_to_zero_is_at_the_low(self):
        for price in (100.0, 100.04, 99.96):
            cell = self.cell(broken(price, 2))
            self.assertIn("✕</span> at the broken low (since 2 wks)</span>", cell, price)
            self.assertIn("breach-above", cell)
            self.assertNotIn("0.0", cell)

    def test_an_unknown_age_leaves_the_bracket_out(self):
        for weeks in ("unset", None, -2, 1.5):
            cell = self.cell(broken(96.7, weeks))
            self.assertIn(f"✕</span> 3.3{THIN}% below the broken low</span>", cell, weeks)
            self.assertNotIn("(", cell)

    def test_no_stop_words_in_a_broken_row(self):
        for lv in (broken(96.7, 2), broken(101.4, 0), broken(100.0, 1)):
            cell = self.cell(lv)
            for word in ("to stop", "Near", "Caution", "from broken low"):
                self.assertNotIn(word, cell)
        html = self.client().get("/").text
        self.assertIn("Low broken at 100.00", html)  # the price cell is unchanged

    def test_not_broken_rows_are_unchanged(self):
        cells = {}
        save_daily(self.root, [("A", "Alpha", "SELL", 70, live(10.5, 9.0, 3.0)), ("C", "Gamma", "REVIEW", 55, live(30.0, 27.0, 7.5)),
                               ("B", "Beta", "BUY", 60, live(20.0, 18.0, 12.0))])
        html = self.client().get("/").text
        self.assertIn(f'<span class="attn-dist stop-near">Near · 3.0{THIN}% to stop</span>', html)
        self.assertIn(f'<span class="attn-dist stop-caution">Caution · 7.5{THIN}% to stop</span>', html)
        self.assertIn(f'<span class="attn-dist">12.0{THIN}% to stop</span>', html)
        self.assertNotIn("✕", html)

    def test_german(self):
        i18n.set_lang("de")
        cases = [(broken(96.7, 2), "3,3 % unter dem gebrochenen Tief (seit 2 Wo.)"),
                 (broken(96.7, 0), "3,3 % unter dem gebrochenen Tief (seit letzter Woche)"),
                 (broken(101.4, 2), "1,4 % über dem gebrochenen Tief (seit 2 Wo.)"),
                 (broken(100.0, 2), "auf dem gebrochenen Tief (seit 2 Wo.)"),
                 (broken(96.7, None), "3,3 % unter dem gebrochenen Tief")]
        for lv, text in cases:
            save_daily(self.root, [("A", "Alpha", "SELL", 70, lv)])
            client = self.client()
            client.app.state.cfg = __import__("dataclasses").replace(client.app.state.cfg, report_language="de")
            html = client.get("/").text
            self.assertIn(f"✕</span> {text}", html)
            row = html[html.index("attn-dist"):]
            for word in ("below", "above", "since", "broken low", "wks"):
                self.assertNotIn(word, row.split("</span>")[1] + row.split("</span>")[2], word)


class ApiFieldTests(Base):
    def test_attention_positions_and_security_call_carry_the_age(self):
        ps.seed_positions(self.root, calls=[(ps.ALPHA, "Alpha", "SELL", 70, broken(96.7, 2)),
                                            (ps.BETA, "Beta", "HOLD", 50, NEAR)])
        client = self.client()
        att = {r["key"]: r for r in client.get("/api/overview").json()["attention"]}
        self.assertEqual(att[ps.ALPHA]["breach_weeks_ago"], 2)
        rows = {r["key"]: r for r in client.get("/api/positions").json()["rows"]}
        self.assertEqual(rows[ps.ALPHA]["breach_weeks_ago"], 2)
        self.assertIsNone(rows[ps.BETA]["breach_weeks_ago"])
        self.assertEqual(client.get(f"/api/securities/{ps.ALPHA}").json()["call"]["breach_weeks_ago"], 2)
        self.assertIsNone(client.get(f"/api/securities/{ps.BETA}").json()["call"]["breach_weeks_ago"])

    def test_a_not_broken_security_is_null_even_with_a_stored_age(self):
        save_daily(self.root, [("A", "Alpha", "SELL", 70, dict(broken(96.7, 2), stop_breach_confirmed=False))])
        self.assertIsNone(self.client().get("/api/overview").json()["attention"][0]["breach_weeks_ago"])

    def test_a_stored_run_without_the_value_is_null(self):
        save_daily(self.root, [("A", "Alpha", "SELL", 70, broken(96.7))])
        row = self.client().get("/api/overview").json()["attention"][0]
        self.assertTrue(row["stop_broken"])
        self.assertIsNone(row["breach_weeks_ago"])

    def test_contract_describes_the_field(self):
        text = (ws.Path(__file__).parent.parent / "docs" / "api-contract.md").read_text(encoding="utf-8")
        self.assertGreaterEqual(text.count("breach_weeks_ago"), 3)


class PinnedTests(Base):
    def test_tile_and_column_are_unchanged(self):
        ps.seed_positions(self.root, calls=[(ps.ALPHA, "Alpha", "SELL", 70, broken(96.7, 2)),
                                            (ps.BETA, "Beta", "HOLD", 50, NEAR)])
        body = self.client().get("/api/positions").json()
        self.assertEqual(body["summary"]["nearest_stop"]["key"], ps.BETA)
        page = self.client().get("/positions").text
        self.assertRegex(page, r"Broken · −3\.3 %")
        self.assertNotIn("✕", page)
        self.assertNotIn("below the broken low", page)

    def test_tile_with_only_broken_rows_and_with_no_stops(self):
        ps.seed_positions(self.root, calls=[(ps.ALPHA, "Alpha", "SELL", 70, broken(96.7, 2))])
        page = self.client().get("/positions").text
        self.assertIn("All lows broken", page)
        self.assertNotIn("below the broken low", page)

    def test_security_card_is_unchanged(self):
        ps.seed_positions(self.root, calls=[(ps.ALPHA, "Alpha", "SELL", 70, broken(96.7, 2))])
        page = self.client().get(f"/securities/{ps.ALPHA}").text
        self.assertRegex(page, r"−3\.3 % from broken low")
        self.assertNotIn("✕", page)


class StaticTests(unittest.TestCase):
    def test_german_strings(self):
        i18n.set_lang("de")
        self.addCleanup(i18n.set_lang, "en")
        self.assertEqual(i18n._("below the broken low"), "unter dem gebrochenen Tief")
        self.assertEqual(i18n._("above the broken low"), "über dem gebrochenen Tief")
        self.assertEqual(i18n._("at the broken low"), "auf dem gebrochenen Tief")
        self.assertEqual(i18n._("since {n} wks").format(n=2), "seit 2 Wo.")
        self.assertEqual(i18n._("since last week"), "seit letzter Woche")


if __name__ == "__main__":
    unittest.main()
