"""The overview page and its API fields (#75). Generated data only: every name, price and total here is made up.

The helpers below write a daily run, snapshots and regime rows into a throwaway data folder, the same way a real
run stores them, so the fields are checked against the stored shape and not against hand-made JSON."""
import unittest
from types import SimpleNamespace

from fastapi.testclient import TestClient

from boersen_agent.store import Store
from boersen_agent.web import formats as f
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


THIN = " "


def row_of(html: str, name: str) -> str:
    """The HTML of one attention row (its <li>) by security name."""
    return next(part for part in html.split("<li>") if f">{name}</span>" in part)


class OverviewPageTests(OverviewDataCase):
    """The rendered overview: order of the sections, figures, attention rows, history chart, regime list."""

    CALLS = [("A", "Alpha", "SELL", 70, live(10.5, 9.0, 3.0)),       # near the stop (under 5 %)
             ("B", "Beta", "BUY", 60, live(20.0, 18.0, 12.0)),        # above 10 %: plain
             ("C", "Gamma", "REVIEW", 55, live(30.0, 27.0, 7.5)),     # 5 to 10 %: caution
             ("D", "Delta", "REDUCE", 80, None),                       # no live numbers at all
             ("E", "Epsilon", "REVIEW", 65, live(None, None, None))]   # no live price

    def page(self):
        app = ws.make_app(self.root)
        client = TestClient(app)
        client.post("/api/login", json={"password": ws.PASSWORD})
        r = client.get("/")
        self.assertEqual(r.status_code, 200)
        return r.text

    def seed_full(self, questions=("Testfrage eins?",)):
        self.save_snapshots([(DAY1, 1000.0, False), (DAY2, 1150.0, False), (DAY3, 1150.0, False)])
        self.save_daily(self.CALLS, questions=questions, regime=[
            regime_row("r1", 1, newsletter=1), regime_row("r2", -1, newsletter=1, diverges=True),
            regime_row("r3", 0), regime_row("r4", 1)])

    def test_sections_come_in_the_agreed_order(self):
        self.seed_full()
        html = self.page()
        order = [html.index(s) for s in ("Updated 5 Nov 2026, 08:00", "Portfolio value", "Needs action",
                                         "Questions for you", "<h2>Needs attention</h2>", "<h2>Daily brief</h2>",
                                         "<h2>Value history</h2>", "<h2>Market regime</h2>")]
        self.assertEqual(order, sorted(order))

    def test_head_gives_the_long_run_date_and_the_update_time(self):
        self.seed_full()
        html = self.page()
        self.assertIn("Thursday, 5 November 2026", html)  # the latest daily run, long form
        self.assertIn("Updated 5 Nov 2026, 08:00", html)


    def test_attention_is_sorted_by_action_then_confidence(self):
        self.seed_full()
        html = self.page()
        names = [name for name in ("Alpha", "Delta", "Epsilon", "Gamma", "Beta")]
        positions = [html.index(f">{n}</span>") for n in names]
        self.assertEqual(positions, sorted(positions))

    def test_each_attention_row_is_one_link_to_its_security(self):
        self.seed_full()
        html = self.page()
        self.assertEqual(html.count('class="attn" href="/securities/'), len(self.CALLS))
        self.assertIn('href="/securities/A"', row_of(html, "Alpha"))

    def test_row_shows_price_and_stop_or_no_live_price(self):
        self.seed_full()
        html = self.page()
        self.assertIn("Price 10.50 · Stop 9.00", row_of(html, "Alpha"))
        self.assertIn("No live price", row_of(html, "Delta"))
        self.assertIn("No live price", row_of(html, "Epsilon"))

    def test_distance_tones_follow_the_shared_bands(self):
        self.seed_full()
        html = self.page()
        self.assertIn('class="attn-dist stop-near"', row_of(html, "Alpha"))
        self.assertIn("Near · " + f.pct(3.0), row_of(html, "Alpha"))
        self.assertIn('class="attn-dist stop-caution"', row_of(html, "Gamma"))
        self.assertNotIn("stop-", row_of(html, "Beta"))  # above 10 %: no tone, no word
        self.assertNotIn("Near", row_of(html, "Beta"))
        self.assertNotIn("stop-", row_of(html, "Delta"))  # no distance: muted dash
        self.assertIn('<span class="muted">–</span>', row_of(html, "Delta"))

    def test_each_row_has_a_confidence_number_and_bar(self):
        self.seed_full()
        row = row_of(self.page(), "Alpha")
        self.assertIn('<span class="conf-num">70</span>', row)
        self.assertIn('<progress class="conf-bar" max="100" value="70"', row)

    def test_needs_action_counts_each_call(self):
        self.seed_full()
        self.assertIn("1 sell · 1 reduce · 2 review · 1 buy", self.page())

    def test_questions_block_shows_with_questions_and_is_hidden_without(self):
        self.seed_full()
        html = self.page()
        self.assertIn('<section class="questions"', html)
        self.assertIn("Testfrage eins?", html)
        self.save_daily(self.CALLS, questions=())
        self.assertNotIn("Questions for you", self.page())

    def test_regime_figure_and_list_say_how_many_are_positive_and_differ(self):
        self.seed_full()
        html = self.page()
        self.assertIn("2 of 4 positive", html)
        self.assertIn("1 differs from the newsletter", html)
        self.assertIn('<span class="sign" aria-hidden="true">+</span>', html)
        self.assertIn('<span class="sign" aria-hidden="true">−</span>', html)
        self.assertIn('<span class="sign" aria-hidden="true">?</span>', html)
        self.assertIn("Negative", html)

    def test_regime_says_none_differ_when_none_do(self):
        self.save_daily(self.CALLS, regime=[regime_row("r1", 1, newsletter=1)])
        self.assertIn("None differ from the newsletter", self.page())

    def test_nothing_needs_action_when_the_brief_has_no_open_call(self):
        self.save_daily([("A", "Alpha", "HOLD", 50, None)])
        html = self.page()
        self.assertIn("Nothing needs action today", html)
        self.assertNotIn('class="attention"', html)

    def test_no_run_yet_when_there_is_no_run(self):
        html = self.page()
        self.assertIn("No run yet", html)
        self.assertIn("No snapshots yet", html)
        self.assertNotIn("Nothing needs action today", html)

    def test_two_known_values_draw_a_line_with_its_label(self):
        self.seed_full()
        html = self.page()
        self.assertIn('<svg class="history"', html)
        self.assertIn("All stored snapshots, 1 Nov 2026 to 9 Nov 2026.", html)
        self.assertIn("Low point 1,000 EUR on 1 Nov 2026.", html)
        self.assertIn("Show all 3 values", html)

    def test_an_unknown_total_breaks_the_line_and_is_not_zero(self):
        self.save_snapshots([(DAY1, 900.0, False), (DAY2, 1000.0, True), (DAY3, 1100.0, False)])
        html = self.page()
        self.assertEqual(html.count('<path class="line"'), 2)  # two pieces: the gap is not drawn
        self.assertNotIn(">0 EUR<", html)  # a gap, never a zero total
        self.assertIn('<td class="num"><span class="muted">–</span></td>', html)

    def test_fewer_than_two_known_values_show_text_and_no_chart(self):
        self.save_snapshots([(DAY1, 1000.0, False), (DAY2, 1100.0, True)])
        html = self.page()
        self.assertNotIn("<svg", html)
        self.assertIn("Fewer than two known values, so there is no chart yet.", html)

    def test_incomplete_latest_total_shows_the_word_and_no_change(self):
        self.save_snapshots([(DAY1, 1000.0, False), (DAY2, 1150.0, True)])
        html = self.page()
        self.assertIn('<div class="value incomplete-value">incomplete</div>', html)
        self.assertNotIn(" since ", html.split('<div class="fig fig-value">')[1].split("</div>\n  </div>")[0])

    def test_a_single_snapshot_has_a_value_and_no_change(self):
        self.save_snapshots([(DAY1, 1000.0, False)])
        html = self.page()
        self.assertIn("1,000 EUR", html)
        self.assertNotIn(" since ", html)

    def test_a_change_line_gives_the_amount_percentage_and_previous_date(self):
        self.save_snapshots([(DAY1, 1000.0, False), (DAY2, 1150.0, False)])
        html = self.page()
        self.assertIn("+150 EUR (+15.0" + THIN + "%) since 1 Nov 2026", html)
