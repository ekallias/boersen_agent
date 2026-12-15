"""The Recommendations page's view (#284): segments, sort, sector, New, reasons, 4-week change, stop distance, lead
entries and paging. A pure read of generated data: nothing is written and no provider is called."""
import tempfile
import unittest
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from boersen_agent import config
from boersen_agent.store import Store
from boersen_agent.web import recommendations as rec
from boersen_agent.web.recommendations import (MODERATE_MIN, PAGE_SIZE, STRONG_MIN, meter_steps,
                                               recommendations_payload, recommendations_view, strength)
from boersen_agent.web.store_ro import ReadOnlyStore
from tests.test_recommendations import (CALLS, NEW_DATE, NEW_KEY, OLD_DATE, OLD_KEY, RUN, TODAY, call, seed)
from tests.test_stocks import LIST_700, dispo, rs, save_issue

NEW_RUN_AT = f"{RUN}T07:40:00+01:00"


def analysis(data):
    return SimpleNamespace(model="test-model", data=data, usage={})


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.cfg = config.load(None)

    def view(self, **kw):
        store = ReadOnlyStore.open(self.root / "agent.db")
        self.addCleanup(store.close)
        kw.setdefault("today", TODAY)
        return recommendations_view(store, self.cfg, **kw)

    def names(self, v, key="rows"):
        return [r["name"] for r in v[key]]

    def closes(self, series, points):
        store = Store(self.root / "agent.db")
        store.replace_prices(series, points, "2026-12-12")
        store.close()

    def many(self, n, **over):
        """n stored BUY calls with no stock in the issue (key null), confidence 95 downwards, names Stock 01 ..."""
        calls = [call(f"name:s{i:02d}", f"Stock {i:02d} AG", "BUY", 95 - i) for i in range(1, n + 1)]
        seed(self.root, calls=calls)


class ConstantsTests(unittest.TestCase):
    def test_strength_thresholds(self):
        self.assertEqual((STRONG_MIN, MODERATE_MIN), (70, 50))
        for conf, word in [(5, "Low"), (49, "Low"), (50, "Moderate"), (69, "Moderate"), (70, "Strong"), (95, "Strong")]:
            self.assertEqual(strength(conf), word, conf)
        self.assertIsNone(strength(None))

    def test_meter_steps_round_half_up(self):
        self.assertEqual([meter_steps(c) for c in (5, 14, 15, 49, 50, 72, 86, 95)], [1, 1, 2, 5, 5, 7, 9, 10])


class SegmentsAndFiguresTests(Base):
    def setUp(self):
        super().setUp()
        seed(self.root)

    def test_counts_cover_the_whole_list(self):
        v = self.view()
        self.assertEqual({s["value"]: s["count"] for s in v["segments"]},
                         {"all": 8, "not-held": 5, "new": 4, "strong": 4})
        self.assertEqual([s["label"] for s in v["segments"]], ["All", "Not held", "New", "Strong"])
        self.assertEqual([s["selected"] for s in v["segments"]], [True, False, False, False])

    def test_counts_are_not_narrowed_by_sector_or_show(self):
        for kw in ({"sector": "Chemie"}, {"show": "strong"}):
            counts = {s["value"]: s["count"] for s in self.view(**kw)["segments"]}
            self.assertEqual(counts, {"all": 8, "not-held": 5, "new": 4, "strong": 4}, kw)

    def test_figures(self):
        f = self.view()["figures"]
        self.assertEqual((f["ideas"], f["strong"], f["new"], f["held"], f["since"]), (8, 4, 4, 3, OLD_DATE))
        self.assertEqual(self.view()["stocks_total"], 25)

    def test_each_show_value(self):
        self.assertEqual(self.view(show="strong")["total_rows"], 8)
        self.assertEqual(self.names(self.view(show="strong")), ["Zeta AG", "Alpha AG", "Beta AG", "Crit AG"])
        self.assertTrue(all(not r["held"] for r in self.view(show="not-held")["rows"]))
        self.assertEqual(len(self.view(show="not-held")["rows"]), 5)
        self.assertTrue(all(r["new"] for r in self.view(show="new")["rows"]))
        self.assertEqual(len(self.view(show="new")["rows"]), 4)

    def test_unknown_show_is_all(self):
        v = self.view(show="bogus")
        self.assertEqual((v["show"], len(v["rows"])), ("all", 8))

    def test_segment_links_keep_sort_and_sector_and_drop_the_page(self):
        v = self.view(show="strong", sort="rs", sector="Chemie", page="2")
        self.assertEqual([s["href"] for s in v["segments"]],
                         ["/recommendations?sort=rs&sector=Chemie", "/recommendations?show=not-held&sort=rs&sector=Chemie",
                          "/recommendations?show=new&sort=rs&sector=Chemie",
                          "/recommendations?show=strong&sort=rs&sector=Chemie"])

    def test_strength_at_the_thresholds(self):
        seed(self.root, calls=[call(f"name:c{c}", f"C{c} AG", "BUY", c) for c in (49, 50, 69, 70)])
        v = self.view()
        by = {r["name"]: r for r in v["rows"]}
        self.assertEqual([by[f"C{c} AG"]["confidence"]["word"] for c in (49, 50, 69, 70)],
                         ["Low", "Moderate", "Moderate", "Strong"])
        self.assertEqual(v["figures"]["strong"], 1)
        self.assertEqual(by["C49 AG"]["confidence"]["steps"], 5)

    def test_held_row_is_add_and_tagged(self):
        v = self.view()
        alpha = next(r for r in v["rows"] if r["name"] == "Alpha AG")
        self.assertEqual((alpha["action"], alpha["held"]), ("ADD", True))
        self.assertIn("In portfolio", [t["text"] for t in alpha["tags"]])
        self.assertEqual(next(r for r in v["rows"] if r["name"] == "Beta AG")["action"], "BUY")


class NewTests(Base):
    def test_new_means_a_call_now_and_none_in_the_previous_issue_run(self):
        seed(self.root)
        store = Store(self.root / "agent.db")  # the previous issue's run also called Alpha (by key) and Beta (by name)
        store.save_suggestions(RUN, f"issue:{OLD_KEY}", [
            call("DE0000000001", "Alpha AG", "BUY", 60),
            call("name:other-key", "BETA AG", "ADD", 60),
            call("DE0000000003", "Sold AG", "SELL", 90)])
        store.close()
        v = self.view()
        self.assertEqual({r["name"]: r["new"] for r in v["rows"] if r["kind"] == "agent"},
                         {"Zeta AG": True, "Alpha AG": False, "Beta AG": False, "Crit AG": True})
        self.assertEqual(v["figures"]["new"], 2)
        self.assertEqual(v["figures"]["since"], OLD_DATE)
        self.assertTrue(all(not r["new"] for r in v["rows"] if r["kind"] == "criteria"))

    def test_previous_issue_without_stored_run_gives_nobody_new(self):
        seed(self.root)
        db = Store(self.root / "agent.db").db
        db.execute("DELETE FROM suggestions WHERE scope=?", (f"issue:{OLD_KEY}",))
        db.commit()
        v = self.view()
        self.assertIsNone(v["figures"]["new"])
        self.assertIsNone(v["figures"]["since"])
        self.assertFalse(any(r["new"] for r in v["rows"]))
        self.assertEqual(v["segments"][2]["count"], 0)

    def test_no_previous_issue_gives_nobody_new(self):
        store = Store(self.root / "agent.db")
        save_issue(store, NEW_KEY, NEW_DATE, [], [])
        store.save_suggestions(RUN, f"issue:{NEW_KEY}", CALLS)
        store.close()
        v = self.view()
        self.assertIsNone(v["figures"]["new"])
        self.assertFalse(any(r["new"] for r in v["rows"]))

    def test_new_tag_comes_first_and_only_on_agent_rows(self):
        seed(self.root)
        v = self.view()
        for r in v["rows"]:
            if r["new"]:
                self.assertEqual(r["tags"][0], {"text": "New", "new": True})
            if r["kind"] == "criteria":
                self.assertNotIn("New", [t["text"] for t in r["tags"]])


class SortSectorTests(Base):
    def setUp(self):
        super().setUp()
        seed(self.root)
        self.payload = recommendations_payload(
            ReadOnlyStore.open(self.root / "agent.db"), self.cfg, today=TODAY)

    def test_confidence_sort_agent_rows_then_criteria_in_payload_order(self):
        v = self.view()
        agent = [r["name"] for r in v["rows"] if r["kind"] == "agent"]
        self.assertEqual(agent, ["Zeta AG", "Alpha AG", "Beta AG", "Crit AG"])  # ties by name
        self.assertEqual([r["kind"] for r in v["rows"]], ["agent"] * 4 + ["criteria"] * 4)
        self.assertEqual([r["name"] for r in v["rows"][4:]], [i["name"] for i in self.payload["screen"]])
        self.assertEqual([r["rank"] for r in v["rows"]], list(range(1, 9)))

    def test_rs_sort_uses_the_global_rank_unranked_last_then_name(self):
        v = self.view(sort="rs")
        ranks = [r["global_rank"] for r in v["rows"]]
        ranked = [x for x in ranks if x is not None]
        self.assertEqual(ranked, sorted(ranked))
        self.assertEqual(ranks[len(ranked):], [None] * (len(ranks) - len(ranked)))
        self.assertEqual(v["rows"][0]["name"], "Crit AG")  # rank 1
        self.assertEqual(v["rows"][-1]["name"], "Zeta AG")  # no rank, no stock: last, by name among the unranked
        unranked = [r["name"] for r in v["rows"] if r["global_rank"] is None]
        self.assertEqual(unranked, sorted(unranked, key=str.casefold))

    def test_name_sort_is_case_folded(self):
        seed(self.root, calls=[call("name:a", "birne AG", "BUY", 60), call("name:b", "Apfel AG", "BUY", 90),
                               call("name:c", "Zulu AG", "BUY", 80), call("name:d", "Citrus AG", "BUY", 70)])
        names = self.names(self.view(sort="name"))
        self.assertEqual(names, sorted(names, key=str.casefold))
        self.assertLess(names.index("Apfel AG"), names.index("birne AG"))
        self.assertLess(names.index("birne AG"), names.index("Citrus AG"))

    def test_unknown_sort_is_confidence(self):
        v = self.view(sort="bogus")
        self.assertEqual(v["sort"], "confidence")
        self.assertEqual(self.names(v), self.names(self.view()))

    def test_sector_options_only_sectors_in_todays_list(self):
        v = self.view()
        self.assertEqual(v["sector_options"], ["Chemie"])
        self.assertNotIn("Konsumgüter", v["sector_options"])

    def test_sector_filter_keeps_that_sector_only(self):
        v = self.view(sector="Chemie")
        self.assertTrue(v["rows"])
        self.assertTrue(all(r["sector"] == "Chemie" for r in v["rows"]))
        self.assertNotIn("Zeta AG", self.names(v))  # a row without a sector is only in All sectors

    def test_unknown_sector_is_a_filter_empty_state(self):
        v = self.view(sector="Nope")
        self.assertEqual((v["rows"], v["filtered_empty"], v["empty"]), ([], True, False))

    def test_show_and_sector_combine(self):
        v = self.view(show="strong", sector="Chemie")
        self.assertEqual(self.names(v), ["Alpha AG"])


class ReasonTests(Base):
    def setUp(self):
        super().setUp()
        seed(self.root)

    def save(self, data):
        store = Store(self.root / "agent.db")
        store.save_analysis(RUN, f"issue:{NEW_KEY}", analysis(data), NEW_RUN_AT)
        store.close()

    def row(self, name):
        return next(r for r in self.view()["rows"] if r["name"] == name)

    def test_rationale_of_the_analysis_is_the_reason_and_there_is_no_rules_only_tag(self):
        self.save({"new_ideas": [{"key": "DE0000000001", "rationale": "Trend intact."}],
                   "newsletter_picks": [{"key": "name:crit ag", "rationale": "  Picked by the newsletter. "}]})
        alpha, crit = self.row("Alpha AG"), self.row("Crit AG")
        self.assertEqual(alpha["reason"], {"text": "Trend intact.", "muted": False, "note": None, "stored": None})
        self.assertEqual(crit["reason"]["text"], "Picked by the newsletter.")
        self.assertNotIn("Rules only", [t["text"] for t in alpha["tags"]])

    def test_no_rationale_for_that_key_is_rules_only_with_the_first_stored_reason(self):
        self.save({"new_ideas": [{"key": "DE0000000001", "rationale": "Trend intact."}], "newsletter_picks": []})
        beta = self.row("Beta AG")
        self.assertEqual(beta["reason"], {"text": None, "muted": True, "note": rec.REASON_RULES_ONLY, "stored": None})
        self.assertIn("Rules only", [t["text"] for t in beta["tags"]])

    def test_no_analysis_at_all_is_rules_only_and_says_so(self):
        v = self.view()
        self.assertFalse(v["analysis"])
        alpha = next(r for r in v["rows"] if r["name"] == "Alpha AG")
        self.assertEqual(alpha["reason"]["stored"], "newsletter Dispo-Liste: Kaufen (K)")
        self.assertTrue(alpha["reason"]["muted"])
        self.save({"new_ideas": [], "newsletter_picks": []})
        self.assertTrue(self.view()["analysis"])

    def test_an_empty_rationale_counts_as_none(self):
        self.save({"new_ideas": [{"key": "DE0000000001", "rationale": "  "}], "newsletter_picks": []})
        self.assertTrue(self.row("Alpha AG")["reason"]["muted"])

    def test_criteria_sentences(self):
        v = self.view()
        by = {r["name"]: r["reason"]["text"] for r in v["rows"] if r["kind"] == "criteria"}
        self.assertEqual(by["Kappa AG"], "The newsletter rates it Kaufen. RS rank 21.")
        self.assertEqual(by["Edge Kuv AG"], "Meets the candidate rules: RS rank 2, trend H, KUV 2.00, under the limit of 2.00.")
        self.assertEqual(by["Kbv Fin AG"], "Meets the candidate rules: RS rank 5, trend H, KBV 4.00, under the limit of 4.00.")

    def test_criteria_row_tags(self):
        v = self.view()
        tags = {r["name"]: [t["text"] for t in r["tags"]] for r in v["rows"] if r["kind"] == "criteria"}
        self.assertEqual(tags["Kappa AG"], ["In portfolio", "Newsletter buy"])
        self.assertEqual(tags["Crit" if "Crit" in tags else "Kbv Fin AG"], ["Criteria only"])
        self.assertIsNone(next(r for r in v["rows"] if r["name"] == "Kappa AG")["confidence"])


class ChangeAndStopTests(Base):
    """Stored closes of generated data. TODAY is 2026-12-13; the newest close may be 10 days old at most."""
    ALPHA = "nosymbol:DE0000000001"

    def setUp(self):
        super().setUp()
        seed(self.root)

    def alpha(self, **kw):
        return next(r for r in self.view(**kw)["rows"] if r["name"] == "Alpha AG")

    def test_four_week_change_from_the_last_close_on_or_before_28_days_earlier(self):
        # newest 2026-12-11; 28 days earlier is 2026-11-13: the close of that day is the reference
        self.closes(self.ALPHA, [("2026-11-12", 50.0), ("2026-11-13", 100.0), ("2026-11-14", 400.0),
                                 ("2026-12-10", 120.0), ("2026-12-11", 110.0)])
        a = self.alpha()
        self.assertAlmostEqual(a["chg"], 10.0)
        self.assertEqual(a["chg_dir"], "up")
        self.closes(self.ALPHA, [("2026-11-10", 100.0), ("2026-12-11", 90.0)])  # no close on 13 Nov: the 10 Nov one
        self.assertAlmostEqual(self.alpha()["chg"], -10.0 + (90 / 100 - 0.9) * 100)
        self.assertEqual(self.alpha()["chg_dir"], "down")

    def test_no_series_too_little_history_old_close_and_zero_reference_give_none(self):
        self.assertIsNone(self.alpha()["chg"])  # no series
        self.closes(self.ALPHA, [("2026-11-20", 100.0), ("2026-12-11", 110.0)])  # nothing on or before 13 Nov
        self.assertIsNone(self.alpha()["chg"])
        self.closes(self.ALPHA, [("2026-11-01", 100.0), ("2026-11-12", 100.0), ("2026-12-02", 110.0)])  # 11 days old
        self.assertIsNone(self.alpha()["chg"])
        self.closes(self.ALPHA, [("2026-11-01", 0.0), ("2026-12-11", 110.0)])
        self.assertIsNone(self.alpha()["chg"])
        self.assertIsNone(self.alpha()["chg_dir"])

    def test_a_close_exactly_ten_days_old_still_counts(self):
        self.closes(self.ALPHA, [("2026-11-01", 100.0), ("2026-12-03", 105.0)])
        self.assertAlmostEqual(self.alpha()["chg"], 5.0)

    def test_agent_rows_use_the_stored_distance_to_stop_criteria_rows_the_last_close(self):
        self.assertEqual(self.alpha()["dist"], 8.4)
        store = Store(self.root / "agent.db")
        save_issue(store, "2026-31", "2026-12-10", [dispo("DE0000000011", "Kay AG", rec="K", stop_9m=100.0),
                                                   dispo("DE0000000012", "Zero AG", rec="K", stop_9m=0.0),
                                                   dispo("DE0000000013", "Old AG", rec="K", stop_9m=50.0),
                                                   dispo("DE0000000014", "Bare AG", rec="K", stop_9m=None)], [])
        store.close()
        for isin, points in (("DE0000000011", [("2026-12-11", 110.0)]), ("DE0000000012", [("2026-12-11", 110.0)]),
                             ("DE0000000013", [("2026-11-30", 80.0)]), ("DE0000000014", [("2026-12-11", 110.0)])):
            self.closes(f"nosymbol:{isin}", points)
        by = {r["name"]: r for r in self.view()["rows"]}
        self.assertAlmostEqual(by["Kay AG"]["dist"], 10.0)
        for name in ("Zero AG", "Old AG", "Bare AG"):
            self.assertIsNone(by[name]["dist"], name)

    def test_a_criteria_row_below_its_stop_has_a_negative_distance(self):
        store = Store(self.root / "agent.db")
        save_issue(store, "2026-31", "2026-12-10", [dispo("DE0000000011", "Kay AG", rec="K", stop_9m=100.0)], [])
        store.close()
        self.closes("nosymbol:DE0000000011", [("2026-12-11", 90.0)])
        self.assertAlmostEqual(next(r for r in self.view()["rows"] if r["name"] == "Kay AG")["dist"], -10.0)

    def test_only_the_rows_of_the_current_page_read_a_series(self):
        self.many(PAGE_SIZE + 5)
        extra = self.view()["total_rows"] - PAGE_SIZE
        seen = []
        original = ReadOnlyStore.price_closes

        def spy(store, series):
            seen.append(series)
            return original(store, series)

        with mock.patch.object(ReadOnlyStore, "price_closes", spy):
            v1 = self.view()
            self.assertEqual(len(seen), PAGE_SIZE)
            seen.clear()
            v2 = self.view(page="2")
        self.assertEqual(len(seen), extra)
        self.assertEqual(len(v1["rows"]), PAGE_SIZE)


class LeadAndPagingTests(Base):
    def test_lead_is_the_first_three_agent_rows_on_page_one_with_the_default_view(self):
        seed(self.root)
        v = self.view()
        self.assertEqual(self.names(v, "lead"), ["Zeta AG", "Alpha AG", "Beta AG"])
        self.assertEqual(self.names(v, "list_rows")[0], "Crit AG")
        self.assertEqual(v["list_rows"][0]["rank"], 4)
        self.assertEqual(len(v["lead"]) + len(v["list_rows"]), len(v["rows"]))

    def test_fewer_than_three_agent_rows_and_none(self):
        seed(self.root, calls=[call("name:a", "A AG", "BUY", 60), call("name:b", "B AG", "BUY", 50)])
        v = self.view()
        self.assertEqual(self.names(v, "lead"), ["A AG", "B AG"])
        self.assertEqual(self.names(v, "list_rows")[0], v["rows"][2]["name"])
        seed(self.root, calls=[call("DE0000000003", "Gamma AG", "SELL", 95)])
        v = self.view()
        self.assertEqual([r["kind"] for r in v["rows"]], ["criteria"] * len(v["rows"]))
        self.assertEqual(v["lead"], [])
        self.assertEqual(v["list_rows"][0]["rank"], 1)

    def test_no_lead_with_another_sort_show_sector_or_page(self):
        self.many(PAGE_SIZE + 5)
        self.assertEqual(len(self.view()["lead"]), 3)
        for kw in ({"sort": "rs"}, {"sort": "name"}, {"show": "not-held"}, {"show": "strong"}, {"sector": "Chemie"},
                   {"page": "2"}):
            v = self.view(**kw)
            self.assertEqual(v["lead"], [], kw)
            self.assertEqual(len(v["list_rows"]), len(v["rows"]), kw)

    def test_paging_25_rows_per_page_and_numbering(self):
        self.many(PAGE_SIZE + 5)
        v1, v2 = self.view(), self.view(page="2")
        total = v1["total_rows"]
        self.assertGreater(total, PAGE_SIZE)
        self.assertEqual((len(v1["rows"]), len(v2["rows"])), (25, total - 25))
        self.assertEqual([r["rank"] for r in v2["rows"]], list(range(26, total + 1)))
        self.assertEqual(v2["list_rows"][0]["rank"], 26)
        self.assertEqual((v2["paging"]["start"], v2["paging"]["end"], v2["paging"]["total"], v2["paging"]["last"]),
                         (25, total, total, 2))
        self.assertEqual(len(v1["lead"]) + len(v1["list_rows"]), 25)

    def test_out_of_range_and_not_a_number_pages(self):
        self.many(PAGE_SIZE + 5)
        for raw, page in [("9", 2), ("x", 1), ("0", 1), ("-3", 1), ("", 1), (None, 1), ("2", 2)]:
            self.assertEqual(self.view(page=raw)["paging"]["page"], page, raw)

    def test_paging_links_keep_show_sort_and_sector(self):
        self.many(PAGE_SIZE + 5)
        p = self.view(show="not-held", sort="rs")["paging"]
        self.assertEqual(p["next"], "/recommendations?show=not-held&sort=rs&page=2")
        self.assertIsNone(p["prev"])
        p2 = self.view(show="not-held", sort="rs", page="2")["paging"]
        self.assertEqual(p2["prev"], "/recommendations?show=not-held&sort=rs")
        self.assertEqual([w["href"] for w in p2["window"]],
                         ["/recommendations?show=not-held&sort=rs", "/recommendations?show=not-held&sort=rs&page=2"])
        self.assertEqual(self.view(page="2")["paging"]["prev"], "/recommendations")


class StateTests(Base):
    def test_no_issue(self):
        Store(self.root / "agent.db").close()
        v = self.view()
        self.assertEqual((v["state"], v["issue"]), ("no_issue", None))

    def test_issue_without_rows_has_zero_figures_and_the_stock_count(self):
        store = Store(self.root / "agent.db")
        save_issue(store, NEW_KEY, NEW_DATE, [dispo("DE0000000001", "Plain AG", rec="H")], [])
        store.close()
        v = self.view()
        self.assertEqual((v["state"], v["empty"], v["has_run"], v["stocks_total"]), ("ok", True, False, 1))
        self.assertEqual((v["figures"]["ideas"], v["figures"]["strong"], v["figures"]["held"]), (0, 0, 0))

    def test_issue_with_rows_but_no_stored_run_lists_criteria_rows_only(self):
        store = Store(self.root / "agent.db")
        save_issue(store, NEW_KEY, NEW_DATE, [dispo("DE0000000001", "Kay AG", rec="K")], [])
        store.close()
        v = self.view()
        self.assertFalse(v["has_run"])
        self.assertEqual([r["kind"] for r in v["rows"]], ["criteria"])
        self.assertIsNone(v["run_at"])

    def test_run_time_is_the_analysis_time_else_the_run_date(self):
        seed(self.root)
        self.assertEqual(self.view()["run_at"], RUN)
        store = Store(self.root / "agent.db")
        store.save_analysis(RUN, f"issue:{NEW_KEY}", analysis({"new_ideas": [], "newsletter_picks": []}), NEW_RUN_AT)
        store.close()
        self.assertEqual(self.view()["run_at"], NEW_RUN_AT)

    def test_nothing_is_written(self):
        seed(self.root)
        path = self.root / "agent.db"
        before = path.read_bytes()
        self.view(show="new", sort="rs", sector="Chemie", page="3")
        self.assertEqual(path.read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
