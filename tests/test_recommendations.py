"""Recommendations (#285): the agent and screen lists of the latest issue, read-only. Generated data only."""
import hashlib
import json
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path
from unittest import mock

from boersen_agent import config, marketdata
from boersen_agent.store import Store
from boersen_agent.web.recommendations import recommendations_payload
from boersen_agent.web.store_ro import ReadOnlyStore
from tests.test_stocks import DISPO_LIST, LIST_700, LIST_EU, dispo, rs, save_issue

NEW_KEY, NEW_DATE = "2026-30", "2026-12-03"
OLD_KEY, OLD_DATE = "2026-10", "2026-02-01"
RUN, OLD_RUN, DAILY = "2026-12-05", "2026-11-20", "2026-12-06"
TODAY = date(2026, 12, 13)

DISPO_ROWS = [
    dispo("DE0000000001", "Alpha AG", rec="K", stop_9m=38.0),                  # K, has a stored ADD, joined to RS
    dispo("DE0000000002", "Beta AG", rec="K", stop_9m=None, sector=""),        # K, stored BUY, no RS row
    dispo("DE0000000003", "Gamma AG", rec="H"),                                # stored SELL
    dispo("DE0000000004", "Delta AG", rec="V"),                                # stored HOLD
    dispo("DE0000000005", "Kappa AG", rec="K", stop_9m=0.0),                   # K, no stored call
]
RS_ROWS = [
    rs(LIST_700, 1, "Crit AG", rs=300.0, ht="H", kuv=1.0),                     # rank 1, criteria
    rs(LIST_700, 2, "Edge Kuv AG", rs=290.0, ht="H", kuv=2.0),                 # rank 2, KUV equal to the limit
    rs(LIST_700, 3, "High Kuv AG", rs=280.0, ht="H", kuv=2.01),                # KUV above
    rs(LIST_700, 4, "No Ht AG", rs=270.0, ht="T", kuv=1.0),                    # ht not H
    rs(LIST_700, 5, "Kbv Fin AG", rs=260.0, ht="H", kuv=None, kbv=4.0),        # no KUV, KBV equal to the limit
    rs(LIST_700, 6, "Kbv High AG", rs=250.0, ht="H", kuv=None, kbv=4.01),      # no KUV, KBV above
    rs(LIST_EU, 1, "Alpha AG", rs=240.0, ht="H", kuv=1.0),                     # joined to the Dispo K stock, rank 7
    rs(LIST_EU, 2, "Rank8 AG", rs=230.0, ht="H", kuv=1.0),                     # rank 8
    rs(LIST_EU, 3, "No Value AG", rs=None, ht="H", kuv=1.0),                   # no RS value: never ranked
    rs(LIST_EU, 4, "Kappa AG", rs=100.0, ht="", kuv=9.0),                      # joined to Dispo K, fails the criteria
] + [rs(LIST_700, 10 + i, f"Filler {i:02d} AG", rs=200.0 - i, ht="", kuv=9.0) for i in range(12)]


def call(key, name, action, conf, **detail):
    d = {"key": key, "name": name, "action": action, "confidence": conf, "isin": None}
    d.update(detail)
    return d


CALLS = [
    call("DE0000000001", "Alpha AG", "ADD", 80, isin="DE0000000001", in_portfolio=True, newsletter_rec="K",
         verification="confirmed", live={"price": 45.0, "stop": 41.5, "dist_to_stop_pct": 8.4},
         reasons=[{"text": "newsletter Dispo-Liste: Kaufen (K)", "marker": "V", "pts": 40}]),
    call("DE0000000002", "Beta AG", "BUY", 70, isin="DE0000000002", newsletter_rec="K"),
    call("name:crit ag", "Crit AG", "BUY", 70, verification="unverified"),
    call("name:zeta ag", "Zeta AG", "BUY", 90),                                  # not in the issue's stock view
    call("DE0000000003", "Gamma AG", "SELL", 95, isin="DE0000000003"),
    call("DE0000000004", "Delta AG", "HOLD", 95, isin="DE0000000004"),
    call("name:w", "W AG", "WATCH", 95), call("name:r", "R AG", "REDUCE", 95), call("name:v", "V AG", "REVIEW", 95),
]


def seed(root: Path, calls=CALLS, daily=True) -> None:
    (root / "agent.db").unlink(missing_ok=True)
    store = Store(root / "agent.db")
    save_issue(store, OLD_KEY, OLD_DATE, [dispo("DE0000000009", "Altalt AG")], [])
    save_issue(store, NEW_KEY, NEW_DATE, DISPO_ROWS, RS_ROWS)
    store.save_suggestions(OLD_RUN, f"issue:{NEW_KEY}", [call("name:old ag", "Old AG", "BUY", 99)])
    store.save_suggestions(RUN, f"issue:{OLD_KEY}", [call("name:other ag", "Other AG", "BUY", 99)])
    store.save_suggestions(RUN, f"issue:{NEW_KEY}", calls)
    if daily:
        store.save_suggestions(DAILY, "daily", [
            call("name:holder", "EDGE KUV  AG", "HOLD", 50, in_portfolio=True),     # held, matched by name
            call("DE0000000005", "Kappa AG", "HOLD", 50, in_portfolio=True),        # held, matched by key
            call("DE0000000001", "Alpha AG", "HOLD", 50, in_portfolio=False)])
    store.close()


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.cfg = config.load(None)

    def payload(self, cfg=None, **kw):
        store = ReadOnlyStore.open(self.root / "agent.db")
        self.addCleanup(store.close)
        kw.setdefault("today", TODAY)
        return recommendations_payload(store, cfg or self.cfg, **kw)

    def with_rules(self, **rules):
        return config.with_settings(self.cfg, {f"rules.{k}": v for k, v in rules.items()})


class EmptyTests(Base):
    def test_no_issue_gives_null_issue_and_empty_lists(self):
        Store(self.root / "agent.db").close()
        p = self.payload()
        self.assertIsNone(p["issue"])
        self.assertIsNone(p["run_date"])
        self.assertEqual((p["agent"], p["screen"], p["counts"]), ([], [], {"agent": 0, "screen": 0}))

    def test_no_database_file_is_the_same(self):
        p = self.payload()
        self.assertIsNone(p["issue"])
        self.assertEqual((p["agent"], p["screen"]), ([], []))

    def test_issue_without_stored_run_or_rows(self):
        store = Store(self.root / "agent.db")
        save_issue(store, NEW_KEY, NEW_DATE, [], [])
        store.close()
        p = self.payload()
        self.assertEqual(p["issue"], {"key": NEW_KEY, "date": NEW_DATE, "age_days": 10})
        self.assertIsNone(p["run_date"])
        self.assertEqual((p["agent"], p["screen"]), ([], []))

    def test_issue_header_and_run_date(self):
        seed(self.root)
        p = self.payload()
        self.assertEqual(p["issue"], {"key": NEW_KEY, "date": NEW_DATE, "age_days": 10})
        self.assertEqual(p["run_date"], RUN)
        self.assertEqual(p["basis"], "newsletter_only")
        self.assertEqual((p["q"], p["list"], p["source"]), ("", None, "all"))


class AgentListTests(Base):
    def setUp(self):
        super().setUp()
        seed(self.root)

    def test_only_buy_and_add_of_the_latest_issue_run(self):
        names = [i["name"] for i in self.payload()["agent"]]
        self.assertEqual(sorted(names), ["Alpha AG", "Beta AG", "Crit AG", "Zeta AG"])
        for gone in ("Gamma AG", "Delta AG", "W AG", "R AG", "V AG", "Old AG", "Other AG"):
            self.assertNotIn(gone, names)

    def test_order_is_confidence_then_name_then_key(self):
        agent = self.payload()["agent"]
        self.assertEqual([(i["name"], i["confidence"]) for i in agent],
                         [("Zeta AG", 90), ("Alpha AG", 80), ("Beta AG", 70), ("Crit AG", 70)])

    def test_name_ties_are_ordered_by_key_and_case_is_folded(self):
        seed(self.root, calls=[call("name:b", "beta AG", "BUY", 50), call("name:a2", "Alpha AG", "BUY", 50),
                               call("name:a1", "Alpha AG", "BUY", 50)])
        agent = self.payload()["agent"]
        self.assertEqual([i["call_key"] for i in agent], ["name:a1", "name:a2", "name:b"])

    def test_every_field_of_a_matched_call(self):
        alpha = self.payload()["agent"][1]
        self.assertEqual(alpha, {
            "key": "DE0000000001", "call_key": "DE0000000001", "name": "Alpha AG", "isin": "DE0000000001",
            "sector": "Chemie", "lists": [DISPO_LIST, LIST_EU], "action": "ADD", "confidence": 80, "held": True,
            "newsletter_rec": "K", "rs": 240.0, "global_rank": 7, "ht": "H", "kuv": 1.0, "kbv": 1.5, "stop": 41.5,
            "price": 45.0, "dist_to_stop_pct": 8.4, "verification": "confirmed",
            "reasons": [{"text": "newsletter Dispo-Liste: Kaufen (K)", "marker": "V", "pts": 40}]})

    def test_stop_is_the_live_stop_else_the_dispo_stop_else_null(self):
        by = {i["name"]: i for i in self.payload()["agent"]}
        self.assertEqual(by["Alpha AG"]["stop"], 41.5)
        self.assertIsNone(by["Beta AG"]["stop"])
        seed(self.root, calls=[call("DE0000000001", "Alpha AG", "ADD", 80, isin="DE0000000001")])
        self.assertEqual(self.payload()["agent"][0]["stop"], 38.0)

    def test_candidate_call_has_the_rs_key_of_its_stock_and_a_call_without_a_stock_has_none(self):
        by = {i["name"]: i for i in self.payload()["agent"]}
        self.assertEqual(by["Crit AG"]["call_key"], "name:crit ag")
        self.assertTrue(by["Crit AG"]["key"].startswith("rs-"))
        self.assertEqual((by["Crit AG"]["rs"], by["Crit AG"]["global_rank"], by["Crit AG"]["lists"]),
                         (300.0, 1, [LIST_700]))
        self.assertIsNone(by["Crit AG"]["newsletter_rec"])
        self.assertEqual(by["Crit AG"]["verification"], "unverified")
        zeta = by["Zeta AG"]
        self.assertIsNone(zeta["key"])
        self.assertEqual((zeta["lists"], zeta["rs"], zeta["global_rank"], zeta["held"], zeta["reasons"]),
                         ([], None, None, False, []))

    def test_a_dispo_stock_without_rs_row_has_empty_numbers(self):
        beta = next(i for i in self.payload()["agent"] if i["name"] == "Beta AG")
        self.assertEqual((beta["price"], beta["dist_to_stop_pct"]), (None, None))
        self.assertEqual((beta["key"], beta["rs"], beta["global_rank"], beta["ht"], beta["kuv"], beta["kbv"],
                          beta["sector"]), ("DE0000000002", None, None, None, None, None, None))

    def test_a_call_stored_without_detail_fields_still_lists(self):
        store = Store(self.root / "agent.db")
        store.save_suggestions(RUN, f"issue:{NEW_KEY}", [{"key": "name:bare", "name": "Bare AG",
                                                          "action": "BUY", "confidence": 10}])
        store.close()
        item = self.payload()["agent"][0]
        self.assertEqual((item["held"], item["newsletter_rec"], item["verification"], item["reasons"]),
                         (False, None, None, []))

    def test_an_issue_without_calls_of_its_run_has_an_empty_agent_list(self):
        seed(self.root, calls=[call("DE0000000003", "Gamma AG", "SELL", 95)])
        self.assertEqual(self.payload()["agent"], [])


class ScreenListTests(Base):
    def setUp(self):
        super().setUp()
        seed(self.root)

    def names(self, p):
        return [(i["name"], i["basis"]) for i in p["screen"]]

    def test_default_screen_and_order(self):
        p = self.payload()
        self.assertEqual(self.names(p), [("Kappa AG", "newsletter_k"), ("Edge Kuv AG", "criteria"),
                                         ("Kbv Fin AG", "criteria"), ("Rank8 AG", "criteria")])

    def test_every_field_of_a_screen_item(self):
        kappa, edge = self.payload()["screen"][:2]
        self.assertEqual(kappa, {"key": "DE0000000005", "name": "Kappa AG", "isin": "DE0000000005",
                                 "sector": "Chemie", "lists": [DISPO_LIST, LIST_EU], "basis": "newsletter_k",
                                 "held": True, "rs": 100.0, "global_rank": 21, "ht": None, "kuv": 9.0, "kbv": 1.5,
                                 "stop": 0.0})
        self.assertEqual(set(edge), set(kappa))
        self.assertEqual((edge["lists"], edge["rs"], edge["global_rank"], edge["ht"], edge["stop"], edge["sector"]),
                         ([LIST_700], 290.0, 2, "H", None, None))
        for item in (kappa, edge):
            self.assertNotIn("confidence", item)
            self.assertNotIn("action", item)

    def test_a_stock_with_a_stored_call_is_only_in_the_agent_list(self):
        p = self.payload()
        agent_keys = {i["key"] for i in p["agent"] if i["key"]}
        self.assertTrue(agent_keys)
        self.assertFalse(agent_keys & {i["key"] for i in p["screen"]})
        self.assertNotIn("Crit AG", [i["name"] for i in p["screen"]])
        self.assertNotIn("Alpha AG", [i["name"] for i in p["screen"]])

    # a K stock without an RS row has no rank and follows the ranked K stocks
    def test_without_stored_calls_the_k_and_criteria_stocks_are_all_in_the_screen(self):
        seed(self.root, calls=[])
        p = self.payload()
        self.assertEqual(self.names(p), [("Alpha AG", "newsletter_k"), ("Kappa AG", "newsletter_k"),
                                         ("Beta AG", "newsletter_k"), ("Crit AG", "criteria"),
                                         ("Edge Kuv AG", "criteria"), ("Kbv Fin AG", "criteria"),
                                         ("Rank8 AG", "criteria")])
        alpha = p["screen"][0]
        self.assertEqual((alpha["rs"], alpha["global_rank"], alpha["stop"]), (240.0, 7, 38.0))  # K wins over criteria

    def test_rank_at_and_one_above_candidate_top_n(self):
        self.assertIn("Rank8 AG", [n for n, _ in self.names(self.payload(self.with_rules(candidate_top_n=8)))])
        self.assertNotIn("Rank8 AG", [n for n, _ in self.names(self.payload(self.with_rules(candidate_top_n=7)))])

    def test_a_changed_candidate_top_n_changes_the_list(self):
        p = self.payload(self.with_rules(candidate_top_n=2))
        self.assertEqual([n for n, _ in self.names(p)], ["Kappa AG", "Edge Kuv AG"])

    def test_kuv_limit_changes_the_list(self):
        tight = [n for n, _ in self.names(self.payload(self.with_rules(kuv_normal_max=1.5)))]
        self.assertNotIn("Edge Kuv AG", tight)
        loose = [n for n, _ in self.names(self.payload(self.with_rules(kuv_normal_max=2.5)))]
        self.assertIn("High Kuv AG", loose)

    def test_kbv_limit_changes_the_list(self):
        self.assertNotIn("Kbv Fin AG", [n for n, _ in self.names(self.payload(self.with_rules(kbv_fair_max=3.9)))])
        self.assertIn("Kbv High AG", [n for n, _ in self.names(self.payload(self.with_rules(kbv_fair_max=4.5)))])

    def test_an_rs_row_without_a_value_and_ht_not_h_are_left_out(self):
        names = [n for n, _ in self.names(self.payload(self.with_rules(candidate_top_n=200)))]
        self.assertNotIn("No Value AG", names)
        self.assertNotIn("No Ht AG", names)
        self.assertNotIn("Delta AG", names)

    def test_no_cap_on_the_number_of_picks(self):
        rows = [rs(LIST_700, i, f"Many {i:03d} AG", rs=500.0 - i, ht="H", kuv=1.0) for i in range(1, 41)]
        store = Store(self.root / "agent.db")
        save_issue(store, NEW_KEY, NEW_DATE, [], rows)
        store.close()
        p = self.payload(self.with_rules(candidate_top_n=40, max_new_candidates=1))
        self.assertEqual(len(p["screen"]), 40)

    def test_held_from_the_latest_daily_run_by_key_then_name(self):
        by = {i["name"]: i for i in self.payload()["screen"]}
        self.assertTrue(by["Kappa AG"]["held"])
        self.assertTrue(by["Edge Kuv AG"]["held"])
        self.assertFalse(by["Kbv Fin AG"]["held"])

    def test_held_is_false_without_a_daily_run(self):
        seed(self.root, daily=False)
        self.assertFalse(any(i["held"] for i in self.payload()["screen"]))


class FilterTests(Base):
    def setUp(self):
        super().setUp()
        seed(self.root)

    def test_q_matches_name_part_and_isin_case_folded(self):
        p = self.payload(q="ALPHA")
        self.assertEqual(([i["name"] for i in p["agent"]], p["screen"]), (["Alpha AG"], []))
        p = self.payload(q="de0000000005")
        self.assertEqual(([i["name"] for i in p["screen"]], p["agent"]), (["Kappa AG"], []))
        self.assertEqual(p["q"], "de0000000005")

    def test_list_filter(self):
        p = self.payload(list_name=LIST_EU)
        self.assertEqual([i["name"] for i in p["agent"]], ["Alpha AG"])
        self.assertEqual([i["name"] for i in p["screen"]], ["Kappa AG", "Rank8 AG"])
        self.assertEqual(p["list"], LIST_EU)
        self.assertEqual(self.payload(list_name="Nope")["counts"], {"agent": 0, "screen": 0})
        self.assertEqual({o["value"] for o in p["list_options"]}, {DISPO_LIST, LIST_700, LIST_EU})

    def test_source(self):
        a, s = self.payload(source="agent"), self.payload(source="screen")
        self.assertEqual((a["screen"], a["counts"]), ([], {"agent": 4, "screen": 0}))
        self.assertEqual((s["agent"], s["counts"]), ([], {"agent": 0, "screen": 4}))
        self.assertEqual(self.payload()["counts"], {"agent": 4, "screen": 4})
        self.assertEqual(a["source"], "agent")
        with self.assertRaises(ValueError):
            self.payload(source="other")

    def test_the_two_lists_never_overlap_whatever_the_key_form(self):
        # a call by RS key, one by name key, one by ISIN, each for a stock that would also pass the screen
        from boersen_agent.web.stocks import rs_key
        seed(self.root, calls=[call(rs_key(LIST_700, "Kbv Fin AG"), "Kbv Fin AG", "BUY", 50),
                               call("name:edge kuv ag", "edge kuv ag", "BUY", 50),
                               call("DE0000000005", "Kappa AG", "BUY", 50)])
        p = self.payload()
        agent = {i["key"] for i in p["agent"]}
        self.assertEqual(len(agent), 3)
        self.assertFalse(agent & {i["key"] for i in p["screen"]})
        self.assertNotIn("Kbv Fin AG", [i["name"] for i in p["screen"]])
        self.assertNotIn("Edge Kuv AG", [i["name"] for i in p["screen"]])
        self.assertNotIn("Kappa AG", [i["name"] for i in p["screen"]])


class ReadOnlyTests(Base):
    def test_the_database_file_is_unchanged_and_no_provider_is_called(self):
        seed(self.root)
        path = self.root / "agent.db"

        def state():
            return hashlib.sha256(path.read_bytes()).hexdigest(), path.stat().st_mtime_ns
        before = state()
        boom = AssertionError("a recommendations call must not reach a provider")
        with mock.patch.object(marketdata.Market, "quote", side_effect=boom), \
                mock.patch.object(marketdata.Market, "daily_with_quote", side_effect=boom), \
                mock.patch.object(marketdata.request, "urlopen", side_effect=boom), \
                mock.patch.object(marketdata.CSVProvider, "quote", side_effect=boom, create=True):
            for kw in ({}, {"q": "alpha"}, {"list_name": LIST_EU}, {"source": "screen"}):
                self.payload(**kw)
        self.assertEqual(state(), before)
        self.assertFalse((self.root / "agent.db-wal").exists())
        self.assertFalse(list(self.root.glob("*.db-journal")))


class ParityTests(unittest.TestCase):
    """Criterion 10: what Agent.context marks as a candidate or a Dispo K stock is in the page's lists."""

    def test_pipeline_candidates_and_k_stocks_are_in_the_two_lists(self):
        from datetime import datetime as dt
        from tests import test_agent as ta

        class Run(ta.AgentFixture):
            def runTest(self):
                pass
        fx = Run()
        fx.setUp()
        try:
            fx.run_agent(ta.FakeAI())
            with mock.patch.dict(marketdata.RATE_SOURCES, ta.rates()), \
                    mock.patch.object(marketdata.request, "urlopen", side_effect=AssertionError("no network")):
                a = ta.Agent(fx.cfg, fx.store, fx.market, fx.pl, dt(2026, 11, 5, 18, 0))
                ctx = a.context()
            wanted = {s.name for s in ctx.suggestions if not s.in_portfolio and
                      (s.key.startswith("name:") or s.newsletter_rec == "K")}
            self.assertIn("Kandidat AG", wanted)
            held_k = {s.name for s in ctx.suggestions if s.in_portfolio and s.newsletter_rec == "K"}
            self.assertEqual(held_k, {"Testwerk"})
            store = ReadOnlyStore.open(fx.cfg.db_path)
            try:
                for _ in range(2):
                    p = recommendations_payload(store, fx.cfg, today=date(2026, 11, 5))
                    shown = {i["name"] for i in p["agent"] + p["screen"]}
                    self.assertLessEqual(wanted | held_k, shown, p)
                    keys = [i["key"] for i in p["agent"] + p["screen"] if i["key"]]
                    self.assertEqual(len(keys), len(set(keys)))
                    # second pass: no stored call at all, every one of them is in the screen list
                    fx.store.db.execute("DELETE FROM suggestions")
                    fx.store.db.commit()
            finally:
                store.close()
            self.assertTrue(p["screen"])
            self.assertEqual(p["agent"], [])
        finally:
            fx.tearDown()
