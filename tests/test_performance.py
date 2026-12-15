"""Time-weighted performance against a benchmark (#206). Pure module: generated numbers only, no database."""
import unittest

from boersen_agent import performance as perf

D1, D2, D3, D4 = "2026-11-02", "2026-11-04", "2026-11-06", "2026-11-09"   # a Monday, Wednesday, Friday, Monday


def tx(kind, date, **kw):
    return {"kind": kind, "date": date, "isin": kw.pop("isin", "DE0000000001"), "symbol": None, "name": "X",
            "quantity": 0.0, "price": 0.0, "currency": "EUR", "fee": 0.0, "asset": "stock", **kw}


def run(snaps, txs=(), bench=(), rate=None):
    return perf.compute(snaps, list(txs), list(bench), rate or {})


def values(result, key="portfolio"):
    return [p[key] for p in result["points"]]


class IndexTests(unittest.TestCase):
    def test_without_flows_the_index_is_total_over_first_total(self):
        r = run([(D1, 1000.0), (D2, 1100.0), (D3, 990.0)])
        self.assertEqual(r["start_date"], D1)
        self.assertEqual(values(r), [100.0, 110.0, 99.0])
        self.assertEqual((r["portfolio_return_pct"], r["benchmark_return_pct"], r["difference_pp"]), (-1.0, None, None))

    def test_a_cash_deposit_equal_to_the_value_change_leaves_the_index_at_100(self):
        r = run([(D1, 1000.0), (D2, 1500.0)], [tx("cash", D2, quantity=500.0, isin=None)])
        self.assertEqual(values(r), [100.0, 100.0])

    def test_a_withdrawal_is_a_negative_flow(self):
        r = run([(D1, 1000.0), (D2, 700.0)], [tx("cash", D2, quantity=-300.0, isin=None)])
        self.assertEqual(values(r), [100.0, 100.0])

    def test_flows_on_or_before_the_first_snapshot_are_ignored_and_one_on_the_last_date_counts(self):
        txs = [tx("cash", D1, quantity=900.0, isin=None), tx("cash", D2, quantity=100.0, isin=None)]
        r = run([(D1, 1000.0), (D2, 1100.0)], txs)
        self.assertEqual(values(r), [100.0, 100.0])

    def test_the_index_is_the_running_product_of_the_interval_returns(self):
        r = run([(D1, 1000.0), (D2, 1100.0), (D3, 1210.0 + 50.0)], [tx("cash", D3, quantity=50.0, isin=None)])
        self.assertEqual(values(r), [100.0, 110.0, 121.0])

    def test_initial_rows_are_not_a_flow(self):
        r = run([(D1, 1000.0), (D2, 1100.0)], [tx("initial", D2, quantity=5.0, price=10.0)])
        self.assertEqual(values(r), [100.0, 110.0])


class FlowTests(unittest.TestCase):
    def test_a_buy_without_a_cash_row_is_a_deposit_with_the_fee(self):
        r = run([(D1, 1000.0), (D2, 1105.0)], [tx("buy", D2, quantity=10.0, price=10.0, fee=5.0)])
        self.assertEqual(values(r), [100.0, 100.0])

    def test_a_sell_without_a_cash_row_is_a_withdrawal_net_of_the_fee(self):
        r = run([(D1, 1000.0), (D2, 905.0)], [tx("sell", D2, quantity=10.0, price=10.0, fee=5.0)])
        self.assertEqual(values(r), [100.0, 100.0])

    def test_a_buy_or_sell_with_an_earlier_cash_row_in_that_currency_is_no_flow(self):
        txs = [tx("cash", "2026-10-01", quantity=500.0, isin=None),
               tx("buy", D2, quantity=10.0, price=10.0), tx("sell", D3, quantity=5.0, price=10.0)]
        r = run([(D1, 1000.0), (D2, 1100.0), (D3, 1200.0)], txs)
        self.assertEqual(values(r), [100.0, 110.0, 120.0])

    def test_a_cash_row_in_another_currency_does_not_cover_the_buy(self):
        txs = [tx("cash", "2026-10-01", quantity=500.0, isin=None, currency="CHF"),
               tx("buy", D2, quantity=10.0, price=10.0)]
        r = run([(D1, 1000.0), (D2, 1100.0)], txs)
        self.assertEqual(values(r), [100.0, 100.0])

    def test_a_bond_price_is_a_percent_of_the_nominal_and_the_fee_is_added(self):
        r = run([(D1, 1000.0), (D2, 1000.0 + 1012.0)],
                [tx("buy", D2, quantity=1000.0, price=101.0, fee=2.0, asset="bond", isin="DE0000000002")])
        self.assertEqual(values(r), [100.0, 100.0])

    def test_a_usd_flow_uses_the_stored_rate_of_its_date_else_the_nearest_earlier_one(self):
        rate = {"USD": [("2026-11-01", 1.25), ("2026-11-04", 2.0)]}
        # 200 USD on D2 at 2.0 per EUR = 100 EUR; 125 USD on D3 (no rate that day) at the D2 rate 2.0 = 62.5 EUR
        txs = [tx("cash", D2, quantity=200.0, isin=None, currency="USD"),
               tx("cash", D3, quantity=125.0, isin=None, currency="USD")]
        r = run([(D1, 1000.0), (D2, 1100.0), (D3, 1162.5)], txs, rate=rate)
        self.assertEqual(values(r), [100.0, 100.0, 100.0])

    def test_a_function_works_as_the_rate_source(self):
        r = run([(D1, 1000.0), (D2, 1100.0)], [tx("cash", D2, quantity=200.0, isin=None, currency="USD")],
                rate=lambda cur, day: 2.0)
        self.assertEqual(values(r), [100.0, 100.0])

    def test_pence_are_divided_by_100(self):
        r = run([(D1, 1000.0), (D2, 1100.0)], [tx("cash", D2, quantity=10000.0, isin=None, currency="GBp")],
                rate={"GBP": [("2026-11-01", 1.0)]})
        self.assertEqual(values(r), [100.0, 100.0])

    def test_a_missing_rate_ends_the_line_before_that_interval_with_a_note(self):
        txs = [tx("cash", D3, quantity=200.0, isin=None, currency="USD")]
        r = run([(D1, 1000.0), (D2, 1100.0), (D3, 1300.0), (D4, 1400.0)], txs, rate={"USD": [("2026-11-08", 2.0)]})
        self.assertEqual([p["date"] for p in r["points"]], [D1, D2])
        self.assertEqual(r["note"], {"kind": "missing_rate", "currency": "USD", "date": D3})
        self.assertEqual(r["portfolio_return_pct"], 10.0)


class GapTests(unittest.TestCase):
    def test_an_unknown_total_is_skipped_and_the_next_interval_has_all_flows_since(self):
        txs = [tx("cash", D2, quantity=100.0, isin=None), tx("cash", D3, quantity=50.0, isin=None)]
        r = run([(D1, 1000.0), (D2, None), (D3, 1250.0)], txs)
        self.assertEqual([p["date"] for p in r["points"]], [D1, D3])
        self.assertEqual(values(r), [100.0, 110.0])  # (1250 - 150) / 1000

    def test_the_first_known_snapshot_is_the_start(self):
        r = run([(D1, None), (D2, 1000.0), (D3, 1100.0)])
        self.assertEqual((r["start_date"], values(r)), (D2, [100.0, 110.0]))

    def test_fewer_than_two_known_snapshots_give_no_result(self):
        self.assertIsNone(run([]))
        self.assertIsNone(run([(D1, 1000.0)]))
        self.assertIsNone(run([(D1, 1000.0), (D2, None)]))


class BenchmarkTests(unittest.TestCase):
    def test_both_lines_start_at_100_and_the_benchmark_is_indexed_to_its_start_close(self):
        bench = [(D1, 4000.0), (D2, 4100.0), (D3, 4200.0)]
        r = run([(D1, 1000.0), (D2, 1050.0), (D3, 1200.0)], bench=bench)
        self.assertEqual(values(r, "benchmark"), [100.0, 102.5, 105.0])
        self.assertEqual((r["portfolio_return_pct"], r["benchmark_return_pct"], r["difference_pp"]), (20.0, 5.0, 15.0))

    def test_a_weekend_date_takes_the_latest_close_within_four_days(self):
        bench = [(D1, 100.0), ("2026-11-06", 110.0)]
        r = run([(D1, 1000.0), ("2026-11-08", 1100.0)], bench=bench)   # a Sunday: Friday's close, 2 days old
        self.assertEqual(values(r, "benchmark"), [100.0, 110.0])

    def test_a_close_older_than_four_days_is_no_value_and_the_line_breaks(self):
        bench = [(D1, 100.0), (D2, 101.0), ("2026-11-20", 104.0)]
        r = run([(D1, 1000.0), (D2, 1010.0), (D3, 1020.0), ("2026-11-20", 1030.0)], bench=bench)
        # D3 = 2026-11-06 is 2 days after the D2 close: still a value; 2026-11-20 has its own close
        self.assertEqual(values(r, "benchmark"), [100.0, 101.0, 101.0, 104.0])
        r = run([(D1, 1000.0), (D2, 1010.0), ("2026-11-10", 1020.0), ("2026-11-20", 1030.0)], bench=bench)
        self.assertEqual(values(r, "benchmark"), [100.0, 101.0, None, 104.0])
        self.assertEqual(r["benchmark_return_pct"], 4.0)

    def test_no_benchmark_value_at_the_start_means_no_benchmark_line(self):
        r = run([(D1, 1000.0), (D2, 1100.0)], bench=[(D2, 4100.0), ("2026-10-01", 3900.0)])
        self.assertEqual(values(r, "benchmark"), [None, None])
        self.assertEqual((r["benchmark_return_pct"], r["difference_pp"]), (None, None))
        self.assertEqual(r["portfolio_return_pct"], 10.0)

    def test_returns_and_the_difference_are_rounded_as_the_page_shows(self):
        bench = [(D1, 1000.0), (D2, 1031.4)]          # +3.14 % -> 3.1
        r = run([(D1, 1000.0), (D2, 1042.4)], bench=bench)   # +4.24 % -> 4.2
        self.assertEqual((r["portfolio_return_pct"], r["benchmark_return_pct"], r["difference_pp"]), (4.2, 3.1, 1.1))
        self.assertEqual(values(r), [100.0, 104.24])
