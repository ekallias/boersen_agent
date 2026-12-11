"""The overview page and its API fields (#75). Generated data only: every name, price and total here is made up.

The helpers below write a daily run, snapshots and regime rows into a throwaway data folder, the same way a real
run stores them, so the fields are checked against the stored shape and not against hand-made JSON."""
import unittest
from types import SimpleNamespace

from fastapi.testclient import TestClient

from boersen_agent.store import Store
from tests import web_support as ws

DAY1, DAY2, DAY3 = "2026-11-01", "2026-11-05", "2026-11-09"
UNPRICED_DETAIL = {"rows": [{"key": "CASH:CHF", "name": "Testkonto", "value_eur": None}], "equity_share": 0.0}
MARKET_VIEW = {"stance": "risk_off", "confidence": 35, "reasoning": "Synthetische Begründung."}


def live(price=None, stop=None, dist=None):
    """The live numbers a daily suggestion keeps (suggest.Live); only the ones the overview reads."""
    return {"price": price, "stop": stop, "dist_to_stop_pct": dist}


def regime_row(key, now, newsletter=0, diverges=False):
    return {"key": key, "label": f"Testkomponente {key}", "now": now, "newsletter": newsletter, "source": "test",
            "marker": None, "detail": "", "diverges": diverges}


class OverviewDataCase(unittest.TestCase):
    """A throwaway folder with no runs. Helpers write what a run stores; the client is made after the writes."""

    def setUp(self):
        self.root = ws.make_root()
        self.addCleanup(ws.cleanup, self.root)

    def store(self):
        return Store(self.root / "data" / "agent.db")

    def save_snapshots(self, rows):
        """rows: (date, total_eur, unpriced)."""
        store = self.store()
        for date, total, unpriced in rows:
            store.save_snapshot(date, total, UNPRICED_DETAIL if unpriced else {})
        store.close()

    def save_daily(self, calls, regime=None, questions=(), run_date=ws.DAILY_DATE):
        """calls: (key, name, action, confidence, live dict or None). regime: list of regime_row dicts."""
        store = self.store()
        data = {"headline": "Synthetische Schlagzeile", "summary": "Synthetische Zusammenfassung.",
                "market_view": MARKET_VIEW, "risks": [], "questions_for_user": list(questions),
                "position_calls": [{"key": k, "name": n, "action": a, "confidence": c, "rationale": "Test",
                                    "rule_action": a, "rule_agreement": "agrees", "override_reason": ""}
                                   for k, n, a, c, _ in calls]}
        store.save_analysis(run_date, "daily", SimpleNamespace(model="test-model", data=data, usage={}),
                            f"{run_date}T08:00:00+01:00")
        store.save_suggestions(run_date, "daily", [
            {"key": k, "name": n, "action": a, "confidence": c, "isin": None, "symbol": None, "live": lv}
            for k, n, a, c, lv in calls])
        if regime is not None:
            store.save_chart_inputs(run_date, "daily", [{"kind": "regime", "key": "all", "data": regime}])
        store.close()

    def api(self, path="/api/overview"):
        app = ws.make_app(self.root)
        client = TestClient(app)
        self.assertEqual(client.post("/api/login", json={"password": ws.PASSWORD}).status_code, 200)
        return client.get(path).json()


class OverviewSnapshotFieldTests(OverviewDataCase):
    def test_change_is_the_value_move_since_the_previous_snapshot(self):
        self.save_snapshots([(DAY1, 1000.0, False), (DAY2, 1150.0, False)])
        body = self.api()
        self.assertEqual(body["total_eur"], 1150.0)
        self.assertEqual(body["previous_total"], {"date": DAY1, "total_eur": 1000.0})
        self.assertEqual(body["change"], {"since": DAY1, "amount_eur": 150.0, "pct": 15.0})
        self.assertFalse(body["incomplete"])

    def test_one_snapshot_has_no_change(self):
        self.save_snapshots([(DAY1, 1000.0, False)])
        body = self.api()
        self.assertEqual(body["total_eur"], 1000.0)
        self.assertIsNone(body["previous_total"])
        self.assertIsNone(body["change"])
        self.assertIsNone(body["value_history_summary"]["change"])

    def test_latest_snapshot_with_an_unpriced_holding_is_incomplete(self):
        self.save_snapshots([(DAY1, 1000.0, False), (DAY2, 1150.0, True)])
        body = self.api()
        self.assertIsNone(body["total_eur"])
        self.assertTrue(body["incomplete"])
        self.assertIsNone(body["change"])  # no change figure for an incomplete latest total
        self.assertEqual(body["previous_total"], {"date": DAY1, "total_eur": 1000.0})

    def test_missing_previous_total_hides_the_change_but_keeps_the_latest(self):
        self.save_snapshots([(DAY1, 1000.0, True), (DAY2, 1150.0, False)])
        body = self.api()
        self.assertEqual(body["total_eur"], 1150.0)
        self.assertFalse(body["incomplete"])
        self.assertIsNone(body["previous_total"]["total_eur"])
        self.assertIsNone(body["change"])

    def test_history_summary_gives_low_point_and_change_over_known_values(self):
        self.save_snapshots([(DAY1, 900.0, False), (DAY2, 1200.0, False), (DAY3, 1100.0, True)])
        summary = self.api()["value_history_summary"]
        self.assertEqual((summary["first_date"], summary["last_date"], summary["known"]), (DAY1, DAY3, 2))
        self.assertEqual(summary["low"], {"date": DAY1, "total_eur": 900.0})
        self.assertEqual(summary["change"], {"from": DAY1, "to": DAY2, "amount_eur": 300.0,
                                             "pct": 33.33})

    def test_no_runs_gives_empty_fields(self):
        body = self.api()
        self.assertFalse(body["incomplete"])
        self.assertIsNone(body["change"])
        self.assertIsNone(body["value_history_summary"])
        self.assertEqual(body["needs_action"], {"count": 0, "by_action": {"SELL": 0, "REDUCE": 0, "REVIEW": 0,
                                                                          "BUY": 0}})
        self.assertEqual(body["regime_summary"], {"positive": 0, "total": 0, "differing": 0})


class OverviewRunFieldTests(OverviewDataCase):
    def test_needs_action_counts_each_call_and_leaves_out_holds(self):
        self.save_daily([("A", "Alpha", "SELL", 70, None), ("B", "Beta", "REVIEW", 55, None),
                         ("C", "Gamma", "REVIEW", 60, None), ("D", "Delta", "BUY", 65, None),
                         ("E", "Epsilon", "HOLD", 50, None)])
        body = self.api()
        self.assertEqual(body["needs_action"], {"count": 4, "by_action": {"SELL": 1, "REDUCE": 0, "REVIEW": 2,
                                                                          "BUY": 1}})
        self.assertEqual(len(body["attention"]), 4)

    def test_attention_rows_carry_the_live_price_stop_and_distance(self):
        self.save_daily([("A", "Alpha", "SELL", 70, live(10.5, 9.0, 3.0)),
                         ("B", "Beta", "REVIEW", 55, live(20.0, 18.0, 7.5)),
                         ("C", "Gamma", "BUY", 60, live(30.0, 25.0, 12.0)),
                         ("D", "Delta", "REDUCE", 50, live(None, None, None)),
                         ("E", "Epsilon", "SELL", 40, None)])
        rows = {r["key"]: r for r in self.api()["attention"]}
        self.assertEqual((rows["A"]["price"], rows["A"]["stop"], rows["A"]["dist_to_stop_pct"]), (10.5, 9.0, 3.0))
        self.assertEqual(rows["B"]["dist_to_stop_pct"], 7.5)
        self.assertEqual(rows["C"]["dist_to_stop_pct"], 12.0)
        self.assertEqual((rows["D"]["price"], rows["D"]["stop"], rows["D"]["dist_to_stop_pct"]), (None, None, None))
        self.assertEqual((rows["E"]["price"], rows["E"]["stop"], rows["E"]["dist_to_stop_pct"]), (None, None, None))

    def test_regime_summary_counts_positive_and_differing_rows(self):
        self.save_daily([("A", "Alpha", "HOLD", 50, None)],
                        regime=[regime_row("r1", 1), regime_row("r2", -1, newsletter=1, diverges=True),
                                regime_row("r3", 0), regime_row("r4", 1)])
        body = self.api()
        self.assertEqual(body["regime_summary"], {"positive": 2, "total": 4, "differing": 1})
        self.assertEqual(len(body["regime"]), 4)

    def test_questions_are_listed_from_the_latest_run(self):
        self.save_daily([("A", "Alpha", "HOLD", 50, None)], questions=["Testfrage eins?"])
        self.assertEqual(self.api()["questions_for_user"], ["Testfrage eins?"])

    def test_existing_keys_keep_their_values(self):
        self.save_snapshots([(DAY1, 1000.0, False)])
        self.save_daily([("A", "Alpha", "SELL", 70, live(10.5, 9.0, 3.0))])
        body = self.api()
        self.assertEqual(body["daily"]["run_date"], ws.DAILY_DATE)
        self.assertEqual(body["attention"][0]["action"], "SELL")
        self.assertEqual(body["attention"][0]["confidence"], 70)
        self.assertEqual(body["attention"][0]["source"], "ai")
        self.assertEqual(body["total_eur"], 1000.0)
        self.assertEqual(body["value_history"], [{"date": DAY1, "total_eur": 1000.0}])


if __name__ == "__main__":
    unittest.main()
