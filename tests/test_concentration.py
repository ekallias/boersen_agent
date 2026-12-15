"""The concentration warning, pure (#209): holdings above a set share of the portfolio, with the look-through for
funds. Generated numbers only; no database, no config."""
import unittest

from boersen_agent import concentration


def row(key, name, asset, value, exposure=None, split=False):
    return {"key": key, "name": name, "asset": asset, "value_eur": value,
            "exposure_eur": exposure, "split": split}


def cash(value):
    return {"key": "CASH:EUR", "name": "Testkonto", "asset": "cash", "value_eur": value, "exposure_eur": None}


STOCK_BIG = row("S1", "Beispiel AG", "stock", 354.0, {"stocks": 354.0})
STOCK_SMALL = row("S2", "Kleinwert", "stock", 100.0, {"stocks": 100.0})
ROWS = [STOCK_BIG, STOCK_SMALL, cash(546.0)]   # total 1000: Beispiel 35.4 %, Kleinwert 10 %, cash 54.6 %


class AboveTests(unittest.TestCase):
    def test_above_the_limit_is_returned_with_its_weight(self):
        got = concentration.holdings_above(ROWS, 1000.0, 25.0)
        self.assertEqual([g["key"] for g in got], ["S1"])
        self.assertAlmostEqual(got[0]["weight_pct"], 35.4)
        self.assertEqual(got[0]["limit_pct"], 25.0)
        self.assertEqual(got[0]["value_eur"], 354.0)
        self.assertEqual(got[0]["name"], "Beispiel AG")

    def test_equal_to_the_limit_is_not_above(self):
        rows = [row("E", "Genau", "stock", 250.0, {"stocks": 250.0})]
        self.assertEqual(concentration.holdings_above(rows, 1000.0, 25.0), [])

    def test_just_above_the_limit_is_returned(self):
        rows = [row("E", "Knapp", "stock", 250.01, {"stocks": 250.01})]
        self.assertEqual([g["key"] for g in concentration.holdings_above(rows, 1000.0, 25.0)], ["E"])

    def test_cash_is_never_returned_even_when_it_is_the_largest(self):
        rows = [cash(900.0), row("S", "Klein", "stock", 100.0, {"stocks": 100.0})]
        self.assertEqual(concentration.holdings_above(rows, 1000.0, 25.0), [])

    def test_rows_without_a_value_are_skipped(self):
        rows = [row("N", "Ohne Kurs", "stock", None, None), STOCK_BIG]
        self.assertEqual([g["key"] for g in concentration.holdings_above(rows, 1000.0, 25.0)], ["S1"])

    def test_no_total_or_zero_total_or_limit_zero_gives_nothing(self):
        self.assertEqual(concentration.holdings_above(ROWS, None, 25.0), [])
        self.assertEqual(concentration.holdings_above(ROWS, 0.0, 25.0), [])
        self.assertEqual(concentration.holdings_above(ROWS, 1000.0, 0.0), [])

    def test_largest_first(self):
        rows = [row("A", "Alpha", "stock", 300.0, {"stocks": 300.0}),
                row("B", "Beta", "stock", 400.0, {"stocks": 400.0}),
                row("C", "Gamma", "stock", 350.0, {"stocks": 350.0})]
        self.assertEqual([g["key"] for g in concentration.holdings_above(rows, 1000.0, 25.0)], ["B", "C", "A"])


class LookthroughTests(unittest.TestCase):
    def test_fund_with_a_split_gives_three_amounts_that_add_up(self):
        fund = row("F1", "Testfonds", "fund", 400.0,
                   {"high_risk": 0.0, "stocks": 0.0, "diversified": 176.0, "safe": 212.0, "unclassified": 12.0},
                   split=True)
        (got,) = concentration.holdings_above([fund], 1000.0, 25.0)
        lt = got["lookthrough"]
        self.assertAlmostEqual(lt["stocks_eur"], 176.0)
        self.assertAlmostEqual(lt["safe_eur"], 212.0)
        self.assertAlmostEqual(lt["other_eur"], 12.0)
        self.assertAlmostEqual(lt["stocks_eur"] + lt["safe_eur"] + lt["other_eur"], 400.0)
        self.assertAlmostEqual(lt["stocks_pct"], 44.0)
        self.assertAlmostEqual(lt["safe_pct"], 53.0)
        self.assertAlmostEqual(lt["other_pct"], 3.0)

    def test_fund_without_a_split_is_unknown(self):
        fund = row("F2", "Ohne Aufteilung", "fund", 400.0,
                   {"high_risk": 0.0, "stocks": 0.0, "diversified": 0.0, "safe": 0.0, "unclassified": 400.0},
                   split=False)
        (got,) = concentration.holdings_above([fund], 1000.0, 25.0)
        self.assertEqual(got["lookthrough"], {"unknown": True})

    def test_stock_and_bond_have_no_lookthrough(self):
        rows = [row("S", "Aktie", "stock", 300.0, {"stocks": 300.0}),
                row("B", "Anleihe", "bond", 300.0, {"safe": 300.0})]
        got = concentration.holdings_above(rows, 1000.0, 25.0)
        self.assertEqual({g["key"]: g["lookthrough"] for g in got}, {"S": None, "B": None})


class TotalTests(unittest.TestCase):
    def test_stored_total_when_every_row_has_a_value(self):
        self.assertEqual(concentration.known_total(ROWS, 1000.0), 1000.0)

    def test_sum_of_priced_rows_while_a_row_has_no_value(self):
        rows = ROWS + [row("N", "Ohne Kurs", "stock", None, None)]
        self.assertEqual(concentration.known_total(rows, None), 1000.0)

    def test_none_when_nothing_is_priced(self):
        self.assertIsNone(concentration.known_total([row("N", "Ohne Kurs", "stock", None, None)], None))

    def test_limit_from_defaults_to_off_when_missing(self):
        self.assertEqual(concentration.limit_from({}), 0.0)
        self.assertEqual(concentration.limit_from({"max_position_weight_pct": 25.0}), 25.0)
