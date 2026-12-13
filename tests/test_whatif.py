"""Strategy what-if (phase 3c): display only, checked against the latest snapshot."""
import re
import unittest

from fastapi.testclient import TestClient

from boersen_agent.store import Store
from tests import web_support as ws
from tests.test_positions import ROWS, all_unpriced_rows, unpriced_bond_rows


class WhatIfTestCase(unittest.TestCase):
    def setUp(self):
        self.root = ws.make_root()
        self.addCleanup(ws.cleanup, self.root)
        self.client = TestClient(ws.make_app(self.root))
        ws.seed(self.root)
        store = Store(self.root / "data" / "agent.db")
        store.save_snapshot(ws.DAILY_DATE, 1000.0, {"rows": ROWS, "equity_share": 0.5})
        store.close()
        self.client.post("/login", data={"password": ws.PASSWORD})


class WhatIfApiTests(WhatIfTestCase):
    def test_requires_a_session(self):
        fresh = TestClient(ws.make_app(self.root))
        self.assertEqual(fresh.get("/api/strategy/whatif?stocks=50&bonds=30&cash=20").status_code, 401)

    def test_compares_targets_with_actual_asset_classes(self):
        body = self.client.get("/api/strategy/whatif?stocks=50&bonds=20&cash=30").json()
        self.assertEqual(body["as_of"], ws.DAILY_DATE)
        self.assertEqual(body["actual_pct"], {"stocks": 50.0, "bonds": 20.0, "cash": 10.0, "funds": 20.0})
        self.assertEqual(body["delta_pct"], {"stocks": 0.0, "bonds": 0.0, "cash": 20.0})
        self.assertEqual(body["target_pct"], {"stocks": 50.0, "bonds": 20.0, "cash": 30.0})

    def test_targets_must_add_up_to_100(self):
        r = self.client.get("/api/strategy/whatif?stocks=50&bonds=30&cash=10")
        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.json()["error"], "bad_request")

    def test_negative_targets_are_400(self):
        r = self.client.get("/api/strategy/whatif?stocks=120&bonds=-10&cash=-10")
        self.assertEqual(r.status_code, 400)

    def test_missing_or_non_numeric_inputs_are_400(self):
        self.assertEqual(self.client.get("/api/strategy/whatif?stocks=50&bonds=50").status_code, 400)
        self.assertEqual(self.client.get("/api/strategy/whatif?stocks=x&bonds=50&cash=50").status_code, 400)

    def test_nan_and_infinite_targets_are_400_with_one_message(self):
        # #181: nan and infinity used to pass the checks and fail later as a 500.
        bad = ["nan", "NaN", "inf", "-inf", "infinity", "1e999"]
        messages = set()
        for field in ("stocks", "bonds", "cash"):
            for value in bad:
                params = {"stocks": "34", "bonds": "33", "cash": "33"}
                params[field] = value
                r = self.client.get("/api/strategy/whatif", params=params)
                self.assertEqual(r.status_code, 400, (field, value))
                self.assertEqual(r.json()["error"], "bad_request", (field, value))
                messages.add(r.json()["message"])
        self.assertEqual(messages, {"stocks, bonds and cash must be numbers."})

    def test_no_snapshot_gives_no_actual_shares(self):
        fresh_root = ws.make_root()
        self.addCleanup(ws.cleanup, fresh_root)
        Store(fresh_root / "data" / "agent.db").close()
        fresh = TestClient(ws.make_app(fresh_root))
        fresh.post("/login", data={"password": ws.PASSWORD})
        body = fresh.get("/api/strategy/whatif?stocks=50&bonds=30&cash=20").json()
        self.assertIsNone(body["as_of"])
        self.assertIsNone(body["delta_pct"]["stocks"])


class WhatIfIncompleteTests(WhatIfTestCase):
    def save_rows(self, rows, total):
        store = Store(self.root / "data" / "agent.db")
        store.save_snapshot(ws.DAILY_DATE, total, {"rows": rows, "equity_share": 0.5})
        store.close()

    def test_shares_use_the_priced_sum_and_say_so(self):
        self.save_rows(unpriced_bond_rows(), None)
        body = self.client.get("/api/strategy/whatif?stocks=50&bonds=20&cash=30").json()
        self.assertEqual(body["actual_pct"], {"stocks": 62.5, "bonds": 0.0, "cash": 12.5, "funds": 25.0})
        self.assertEqual(body["notes"][0], "Incomplete: no price for Testanleihe. "
                                           "The total and the shares cover the priced holdings only.")

    def test_no_priced_holding_gives_no_shares_and_no_error(self):
        self.save_rows(all_unpriced_rows(), None)
        r = self.client.get("/api/strategy/whatif?stocks=50&bonds=20&cash=30")
        self.assertEqual(r.status_code, 200)
        self.assertTrue(all(v is None for v in r.json()["actual_pct"].values()))


class WhatIfPageTests(WhatIfTestCase):
    def test_form_shows_the_comparison(self):
        r = self.client.get("/positions?stocks=50&bonds=20&cash=30")
        self.assertEqual(r.status_code, 200)
        self.assertIn("Strategy what-if", r.text)
        self.assertIn("+20.0 pts", r.text)

    def test_invalid_inputs_show_a_message(self):
        r = self.client.get("/positions?stocks=50&bonds=30&cash=5")
        self.assertIn("must add up to 100", r.text)
        r = self.client.get("/positions?stocks=abc&bonds=30&cash=70")
        self.assertIn("Enter numbers for all three.", r.text)

    def test_page_without_inputs_has_no_comparison(self):
        self.assertNotIn("+", self.client.get("/positions").text.split("Strategy what-if")[1].split("</form>")[1])


class WhatIfFormTests(WhatIfTestCase):
    def page(self, query=""):
        return self.client.get(f"/positions?{query}" if query else "/positions").text

    @staticmethod
    def input_tag(html, name):
        return re.search(rf'<input id="whatif-{name}"[^>]*>', html).group(0)

    def test_the_form_has_three_labelled_fields_and_a_compare_button(self):
        html = self.page()
        self.assertIn('action="/positions#what-if"', html)
        self.assertIn('<h2 id="what-if">', html)
        for name, text in (("stocks", "Stocks"), ("bonds", "Bonds"), ("cash", "Cash")):
            self.assertIn(f'<label for="whatif-{name}">{text}</label>', html)
            self.assertIn('<span class="input-suffix" aria-hidden="true">%</span>', html)
        self.assertIn('<button type="submit" class="btn-primary">Compare</button>', html)  # the primary button

    def test_a_total_of_95_names_the_total(self):
        html = self.page("stocks=50&bonds=30&cash=15")
        self.assertIn("Shares must add up to 100.0 %. Now 95.0 %.", html)
        for name in ("stocks", "bonds", "cash"):
            tag = self.input_tag(html, name)
            self.assertIn('aria-invalid="true"', tag)
            self.assertIn('aria-describedby="whatif-total-error"', tag)
        self.assertIn('<p id="whatif-total-error" class="error whatif-total">', html)

    def test_a_total_of_105_names_the_total(self):
        self.assertIn("Shares must add up to 100.0 %. Now 105.0 %.", self.page("stocks=50&bonds=30&cash=25"))

    def test_a_total_just_outside_the_tolerance_shows_one_decimal(self):
        # 100.06 is refused (the tolerance is 0.05 points) and rounds to 100.1, never to a false 100.0
        self.assertIn("Shares must add up to 100.0 %. Now 100.1 %.", self.page("stocks=50&bonds=30&cash=20.06"))

    def test_no_percent_on_the_page_has_a_plain_space_before_the_sign(self):
        self.assertNotRegex(self.page("stocks=50&bonds=30&cash=15"), r"\d % ")
        self.assertNotRegex(self.page(), r"\d %")

    def test_a_total_one_point_off_within_the_tolerance_is_valid(self):
        html = self.page("stocks=50&bonds=30&cash=20.04")
        self.assertNotIn("aria-invalid", html)
        self.assertIn('<th class="num">Target</th>', html)  # the comparison table is shown

    def test_text_marks_only_its_field_and_links_the_message(self):
        html = self.page("stocks=abc&bonds=30&cash=70")
        self.assertIn('aria-invalid="true"', self.input_tag(html, "stocks"))
        self.assertIn('aria-describedby="whatif-stocks-error"', self.input_tag(html, "stocks"))
        self.assertIn('<span id="whatif-stocks-error" class="error">Enter numbers for all three.</span>', html)
        self.assertNotIn('aria-invalid', self.input_tag(html, "bonds"))
        self.assertNotIn('aria-invalid', self.input_tag(html, "cash"))
        self.assertNotIn("whatif-total-error", html)

    def test_an_empty_field_gets_the_not_a_number_message(self):
        html = self.page("stocks=&bonds=50&cash=50")
        self.assertEqual(html.count("Enter numbers for all three."), 1)
        self.assertIn('aria-describedby="whatif-stocks-error"', self.input_tag(html, "stocks"))

    def test_nan_and_infinity_are_not_numbers(self):
        self.assertIn("Enter numbers for all three.", self.page("stocks=nan&bonds=30&cash=70"))
        self.assertIn("Enter numbers for all three.", self.page("stocks=inf&bonds=30&cash=70"))

    def test_a_compare_with_all_fields_empty_shows_the_message_three_times(self):
        self.assertEqual(self.page("stocks=&bonds=&cash=").count("Enter numbers for all three."), 3)

    def test_a_negative_field_gets_the_negative_message(self):
        html = self.page("stocks=120&bonds=-10&cash=-10")
        self.assertEqual(html.count("Targets cannot be negative."), 2)
        self.assertNotIn("Shares must add up", html)
        self.assertIn('aria-describedby="whatif-bonds-error"', self.input_tag(html, "bonds"))
        self.assertNotIn("aria-invalid", self.input_tag(html, "stocks"))

    def test_the_values_are_kept_after_an_error(self):
        html = self.page("stocks=abc&bonds=30&cash=70")
        self.assertIn('value="abc"', html)
        self.assertIn('value="30"', html)
        self.assertIn('value="70"', html)
        html = self.page("stocks=50&bonds=30&cash=5")
        self.assertIn('value="50"', html)
        self.assertIn('value="5"', html)

    def test_a_valid_comparison_has_no_errors_and_the_plain_table(self):
        html = self.page("stocks=50&bonds=20&cash=30")
        self.assertNotIn("aria-invalid", html)
        self.assertNotIn("What-if</th>", html)
        self.assertIn('<th class="num">Target</th>', html)
        self.assertIn("+20.0 pts", html)

    def test_nothing_is_shown_before_a_compare(self):
        html = self.page()
        self.assertNotIn("aria-invalid", html)
        self.assertNotIn("Enter numbers", html)
        self.assertNotIn("Shares must add up", html)


if __name__ == "__main__":
    unittest.main()
