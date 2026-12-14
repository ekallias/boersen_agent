"""A rules-only day (#177): the latest daily run has no AI analysis. The seeded AI day is Thursday 5 Nov 2026; the
rules-only run is Monday 9 Nov 2026 with a different rules call (REVIEW, not SELL). Generated data only; the
market strip gets an empty stub, so nothing touches the network."""
import json
import re
import unittest
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from fastapi.testclient import TestClient

from boersen_agent import i18n, marketdata
from boersen_agent import agent as agent_mod
from boersen_agent.agent import Agent
from boersen_agent.store import Store
from boersen_agent.web import api
from boersen_agent.web.store_ro import ReadOnlyStore
from tests import rules_only_support as rs
from tests import test_agent as ta  # the module, not the class: unittest would collect AgentFixture's tests twice
from tests import web_support as ws

BANNER = "Rules only today."
RULES_RUN = [("run", "2026-11-09T08:00:00", "2026-11-09T08:04:00", 1)]
AI_DAY_LABEL = "5 Nov 2026"
RULES_DAY_LABEL = "9 Nov 2026"


class RulesOnlyDayTests(unittest.TestCase):
    def setUp(self):
        self.root = ws.make_root()
        self.addCleanup(ws.cleanup, self.root)
        ws.seed(self.root)
        rs.add_rules_day(self.root, runs=RULES_RUN)
        self.client = TestClient(ws.make_app(self.root))
        rs.login(self.client)

    def api(self, path):
        with rs.rendering():
            r = self.client.get(path)
        self.assertEqual(r.status_code, 200, path)
        return r.json()

    def page(self, path):
        with rs.rendering():
            r = self.client.get(path)
        self.assertEqual(r.status_code, 200, path)
        return r.text

    def test_latest_run_is_the_rules_day_with_its_recorded_start(self):
        self.assertEqual(self.api("/api/overview")["latest_run"],
                         {"run_date": "2026-11-09", "run_at": "2026-11-09T08:00:00", "rules_only": True})

    def test_attention_shows_the_rules_call_not_the_older_ai_call(self):
        attention = self.api("/api/overview")["attention"]
        self.assertEqual(len(attention), 1)
        self.assertEqual(attention[0]["action"], "REVIEW")
        self.assertEqual(attention[0]["source"], "rules")
        self.assertEqual(attention[0]["confidence"], 40)

    def test_daily_brief_and_questions_stay_on_the_ai_day(self):
        body = self.api("/api/overview")
        self.assertEqual(body["daily"]["run_date"], "2026-11-05")
        self.assertEqual(body["daily"]["headline"], "Testlauf Tagesbericht")
        self.assertEqual(body["questions_for_user"], ["Testfrage?"])

    def test_positions_show_the_rules_run_with_the_rules_call(self):
        body = self.api("/api/positions")
        self.assertTrue(body["rules_only"])
        self.assertEqual(body["calls_run_date"], "2026-11-09")
        row = body["rows"][0]
        self.assertEqual((row["action"], row["source"]), ("REVIEW", "rules"))

    def test_overview_page_shows_the_banner_and_the_ai_day_for_the_brief(self):
        html = self.page("/")
        self.assertIn(BANNER, html)
        self.assertIn('class="notice rules-only"', html)
        self.assertIn(RULES_DAY_LABEL, html)
        self.assertIn(f"AI analysis of {AI_DAY_LABEL}", html)
        self.assertIn("Testlauf Tagesbericht", html)

    def test_positions_page_shows_the_banner(self):
        html = self.page("/positions")
        self.assertIn('class="notice rules-only"', html)
        self.assertIn("has no AI analysis", html)

    def test_same_day_ai_analysis_clears_the_banner(self):
        store = Store(self.root / "data" / "agent.db")
        store.save_analysis("2026-11-09", "daily", SimpleNamespace(
            model="test-model", data={"headline": "KI am Montag", "summary": "", "market_view": {},
                                      "questions_for_user": [], "position_calls": [{
                                          "key": rs.KEY, "name": "Beispiel AG", "action": "HOLD",
                                          "confidence": 60, "rationale": "Test", "rule_action": "REVIEW",
                                          "rule_agreement": "differs", "override_reason": "Test"}]},
            usage={}), "2026-11-09T09:00:00+01:00")
        store.close()
        latest = self.api("/api/overview")["latest_run"]
        self.assertEqual(latest, {"run_date": "2026-11-09", "run_at": "2026-11-09T09:00:00+01:00",
                                  "rules_only": False})
        self.assertNotIn(BANNER, self.page("/"))


class SameDateRerunTests(unittest.TestCase):
    """A rerun without AI on the AI day keeps the analysis, so the day is not rules-only."""

    def setUp(self):
        self.root = ws.make_root()
        self.addCleanup(ws.cleanup, self.root)
        ws.seed(self.root)
        rs.add_rules_day(self.root, run_date=ws.DAILY_DATE, action="REVIEW", confidence=40)
        self.client = TestClient(ws.make_app(self.root))
        rs.login(self.client)

    def test_rerun_on_the_ai_day_shows_no_banner_and_keeps_the_ai_call(self):
        with rs.rendering():
            body = self.client.get("/api/overview").json()
            html = self.client.get("/").text
        self.assertFalse(body["latest_run"]["rules_only"])
        self.assertEqual(body["attention"][0]["source"], "ai")
        self.assertEqual(body["attention"][0]["action"], "SELL")
        self.assertNotIn(BANNER, html)


class NoAiAtAllTests(unittest.TestCase):
    """The database has only rules-only runs: no analysis anywhere."""

    def setUp(self):
        self.root = ws.make_root()
        self.addCleanup(ws.cleanup, self.root)
        rs.add_rules_day(self.root, runs=RULES_RUN)
        self.client = TestClient(ws.make_app(self.root))
        rs.login(self.client)

    def test_overview_has_no_brief_and_no_questions(self):
        with rs.rendering():
            body = self.client.get("/api/overview").json()
            html = self.client.get("/").text
        self.assertIsNone(body["daily"])
        self.assertEqual(body["questions_for_user"], [])
        self.assertTrue(body["latest_run"]["rules_only"])
        self.assertEqual(body["attention"][0]["source"], "rules")
        self.assertIn(BANNER, html)
        self.assertIn("No AI analysis yet.", html)
        self.assertNotIn("No run yet", html)

    def test_run_time_comes_from_the_runs_table(self):
        with rs.rendering():
            latest = self.client.get("/api/overview").json()["latest_run"]
        self.assertEqual(latest["run_at"], "2026-11-09T08:00:00")


class RunTimeWithoutRecordTests(unittest.TestCase):
    """No runs row for the rules-only day: the run time is the date alone, never a guessed time."""

    def setUp(self):
        self.root = ws.make_root()
        self.addCleanup(ws.cleanup, self.root)
        rs.add_rules_day(self.root)
        self.client = TestClient(ws.make_app(self.root))
        rs.login(self.client)

    def test_run_at_is_none_and_the_page_shows_the_date_only(self):
        with rs.rendering():
            latest = self.client.get("/api/overview").json()["latest_run"]
            html = self.client.get("/").text
        self.assertEqual(latest, {"run_date": "2026-11-09", "run_at": None, "rules_only": True})
        self.assertIn(RULES_DAY_LABEL, html)
        self.assertNotIn("08:00", html)


OLD_RUN_TIME = "5 Nov 2026, 08:00"
FULL_BANNER = ("Rules only today. The run of 9 Nov 2026, 08:00 has no AI analysis. The calls below are the rules "
               "values of that run; market view, questions and daily brief come from the AI analysis of "
               "5 Nov 2026.")
POSITIONS_BANNER = ("Rules only today. The run of 9 Nov 2026, 08:00 has no AI analysis. The calls below are the "
                    "rules values of that run.")
BANNER_DE = "Heute nur Regelwerte."
FULL_BANNER_DE = ("Heute nur Regelwerte. Der Lauf vom 09.11.2026, 08:00 hat keine KI-Analyse. Die Empfehlungen "
                  "unten sind die Regelwerte dieses Laufs; Marktsicht, Fragen und Tagesbrief stammen aus der "
                  "KI-Analyse vom 05.11.2026.")
POSITIONS_BANNER_DE = ("Heute nur Regelwerte. Der Lauf vom 09.11.2026, 08:00 hat keine KI-Analyse. Die "
                       "Empfehlungen unten sind die Regelwerte dieses Laufs.")


def text_of(html: str) -> str:
    """The page text without tags, spaces collapsed: for sentences that the template splits over tags."""
    return " ".join(re.sub(r"<[^>]+>", " ", html).split())


class RulesOnlyCriteriaTests(unittest.TestCase):
    """The criteria of #177 that the tests above leave open (#225). AI day Thu 5 Nov 2026 (SELL, rationale
    "Testbegründung"), rules-only run Mon 9 Nov 2026 (REVIEW, price 9.5, stop 9.0, 5.5 % to the stop). The clock is
    fixed to 9 Nov 2026 in every call."""

    def setUp(self):
        self.site = rs.Site(self, runs=RULES_RUN)

    def test_c1_attention_shows_the_prices_of_the_rules_run_and_no_ai_text(self):
        """#177 criterion 1: price, stop and distance of the 9 Nov run; no AI text shown as a call."""
        row = self.site.api("/api/overview")["attention"][0]
        self.assertEqual((row["price"], row["stop"], row["dist_to_stop_pct"]), (9.5, 9.0, 5.5))
        self.assertEqual(row["caption"], "")
        html = self.site.page("/")
        self.assertIn("Price 9.50 · Stop 9.00", html)
        self.assertIn("5.5 % to stop", text_of(html))  # the page puts a thin space before the %
        self.assertNotIn("Testbegründung", html)
        self.assertNotIn('class="badge SELL"', html)
        self.assertNotIn("rationale", json.dumps(self.site.api("/api/overview")["attention"]))

    def test_c2_positions_take_price_stop_and_distance_from_the_rules_run(self):
        """#177 criterion 2: positions, stops and distances come from the 9 Nov run; the note says 9 Nov."""
        body = self.site.api("/api/positions")
        row = body["rows"][0]
        self.assertEqual((row["stop"], row["dist_to_stop_pct"], row["price"]), (9.0, 5.5, 9.5))
        self.assertNotIn("rationale", row)
        html = self.site.page("/positions")
        self.assertIn("Calls from the daily brief of 9 Nov 2026.", html)
        self.assertNotIn("5 Nov 2026.", text_of(html).split("Calls from the daily brief of")[1][:40])
        self.assertNotIn("Testbegründung", html)
        self.assertIn("Caution · 5.5 %", text_of(html))

    def test_c3_overview_banner_is_the_whole_sentence_with_the_run_time_and_the_older_analysis(self):
        """#177 criterion 3: the whole banner sentence on the Overview."""
        html = self.site.page("/")
        self.assertIn(FULL_BANNER, text_of(html))
        self.assertIn('class="notice rules-only"', html)
        self.assertNotIn('class="notice error"', html)  # an information notice, not an error

    def test_c4_positions_banner_has_no_market_view_questions_or_brief_part(self):
        """#177 criterion 4: the same banner on Positions without the part about the older analysis."""
        html = self.site.page("/positions")
        self.assertIn(POSITIONS_BANNER, text_of(html))
        for part in ("market view", "questions", "daily brief come", "AI analysis of"):
            with self.subTest(part=part):
                banner = re.search(r'<p class="notice rules-only">.*?</p>', html, re.S).group(0)
                self.assertNotIn(part, banner)

    def test_c5_brief_links_open_a_page_and_the_column_shows_the_older_date(self):
        """#177 criterion 5: "Read the full brief" opens /daily/2026-11-05; no daily link on either page is a 404."""
        html = self.site.page("/")
        self.assertIn('<a href="/daily/2026-11-05">Read the full brief</a>', html)
        self.assertIn("AI analysis of 5 Nov 2026", html)
        self.assertIn("Testlauf Tagesbericht", html)
        for path in ("/", "/positions"):
            links = set(re.findall(r'href="(/daily/[^"#?]+)', self.site.page(path)))
            for link in links:
                with self.subTest(page=path, link=link):
                    self.site.get(link)  # 200 or the test fails
        self.assertNotIn("/daily/2026-11-09", self.site.page("/") + self.site.page("/positions"))

    def test_c6_with_no_ai_the_page_has_a_dash_no_older_sentence_and_no_questions(self):
        """#177 criterion 6: no analysis at all."""
        site = rs.Site(self, ai=False)
        html = site.page("/")
        self.assertIn('<div class="value"><span class="muted">–</span></div>', html)
        self.assertIn(POSITIONS_BANNER, text_of(html))
        self.assertNotIn("AI analysis of", html)
        self.assertNotIn("market view, questions", html)
        self.assertNotIn('class="questions"', html)
        self.assertEqual(site.api("/api/overview")["questions_for_user"], [])
        self.assertIsNone(site.api("/api/overview")["daily"])
        positions = site.page("/positions")
        self.assertIn(POSITIONS_BANNER, text_of(positions))
        self.assertIn("Calls from the daily brief of 9 Nov 2026.", positions)
        self.assertEqual(site.api("/api/positions")["rows"][0]["source"], "rules")

    def test_c7_the_date_line_and_the_update_time_come_from_the_rules_run(self):
        """#177 criterion 7: 9 Nov in the date line; never the older analysis time; the market strip is shown."""
        html = self.site.page("/")
        self.assertIn('<p class="eyebrow">Monday, 9 November 2026</p>', html)
        self.assertIn("Updated 9 Nov 2026, 08:00", html)
        self.assertNotIn("Updated 5 Nov", html)
        self.assertNotIn(OLD_RUN_TIME, html)
        self.assertIn('class="market-strip"', html)
        body = self.site.api("/api/overview")
        self.assertEqual(body["as_of"], "2026-11-09T08:00:00")
        self.assertNotIn("2026-11-05", body["as_of"])

    def test_c7_without_a_run_record_the_update_time_is_still_not_the_older_analysis(self):
        """#177 criterion 7, no runs row: the date alone, never the time of the 5 Nov analysis."""
        site = rs.Site(self, runs=[])
        html = site.page("/")
        self.assertNotIn(OLD_RUN_TIME, html)
        self.assertNotIn("Updated 5 Nov", html)
        self.assertNotIn("2026-11-05T08", str(site.api("/api/overview")["as_of"]))
        self.assertIn('class="market-strip"', html)

    def test_stale_notice_on_the_rules_day_9_10_and_11_nov(self):
        """#225 criterion 2 (one rules-only case; the full set of days is in test_stale_notice.py)."""
        for day in ("2026-11-09", "2026-11-10"):
            for path in ("/", "/positions"):
                with self.subTest(day=day, path=path):
                    self.assertNotIn("notice stale", self.site.page(path, day))
        for path in ("/", "/positions"):
            with self.subTest(day="2026-11-11", path=path):
                html = self.site.page(path, "2026-11-11")
                self.assertIn("Data is 2 days old. The latest run is from 9 Nov 2026, 08:00.", html)


class RulesOnlyGermanTests(unittest.TestCase):
    """#177 criterion 12 (#225): the German pages show the German banner and no English leftovers of the new texts."""

    ENGLISH = ("Rules only today", "has no AI analysis", "The calls below", "AI analysis of", "No AI analysis yet",
               "market view, questions", "Calls from the daily brief", "No run yet")

    def test_c12_german_overview_and_positions_with_the_older_analysis(self):
        site = rs.Site(self, runs=RULES_RUN, lang="de")
        overview, positions = site.page("/"), site.page("/positions")
        self.assertIn(FULL_BANNER_DE, text_of(overview))
        self.assertIn(POSITIONS_BANNER_DE, text_of(positions))
        self.assertIn("KI-Analyse vom 05.11.2026", overview)
        self.assertIn('<a href="/daily/2026-11-05">Vollständigen Bericht lesen</a>', overview)
        self.assertIn("Empfehlungen aus dem Tagesbrief vom 09.11.2026.", positions)
        for html in (overview, positions):
            for text in self.ENGLISH:
                with self.subTest(text=text):
                    self.assertNotIn(text, html)

    def test_c12_german_overview_and_positions_with_no_ai_at_all(self):
        site = rs.Site(self, ai=False, lang="de")
        overview, positions = site.page("/"), site.page("/positions")
        self.assertIn(POSITIONS_BANNER_DE, text_of(overview))
        self.assertIn("Noch keine KI-Analyse.", overview)
        self.assertNotIn("KI-Analyse vom", overview)
        self.assertIn(POSITIONS_BANNER_DE, text_of(positions))
        for html in (overview, positions):
            for text in self.ENGLISH:
                with self.subTest(text=text):
                    self.assertNotIn(text, html)


class EmptyStateTests(unittest.TestCase):
    """The empty-state wording of #177 criterion 6 (#225), on the Overview and on Positions, in both languages, for
    three databases. The Positions page has no text of its own for "no AI analysis yet": it shows the rules-only
    banner, so the banner is what is asserted there."""

    NEVER = {"en": ("No run yet", "No run yet."), "de": ("Noch kein Lauf", "Noch kein Lauf.")}
    NO_AI = {"en": "No AI analysis yet.", "de": "Noch keine KI-Analyse."}
    NOTHING = {"en": "Nothing needs action today", "de": "Heute ist nichts zu tun"}
    BANNER = {"en": POSITIONS_BANNER, "de": POSITIONS_BANNER_DE}

    def check(self, site, lang, *, nothing: bool):
        overview, positions = site.page("/"), site.page("/positions")
        self.assertIn(self.NO_AI[lang], overview)
        self.assertIn(self.BANNER[lang], text_of(overview))
        self.assertIn(self.BANNER[lang], text_of(positions))
        if nothing:
            self.assertIn(self.NOTHING[lang], overview)
        else:
            self.assertNotIn(self.NOTHING[lang], overview)
        for html in (overview, positions):
            for never in self.NEVER[lang]:
                self.assertNotIn(never, html)

    def test_no_ai_at_all(self):
        for lang in ("en", "de"):
            with self.subTest(lang=lang):
                self.check(rs.Site(self, ai=False, lang=lang), lang, nothing=False)

    def test_a_rules_day_with_no_actionable_call(self):
        for lang in ("en", "de"):
            with self.subTest(lang=lang):
                self.check(rs.Site(self, ai=False, action="HOLD", lang=lang), lang, nothing=True)

    def test_the_normal_rules_only_day_keeps_the_older_brief_and_not_the_empty_text(self):
        for lang in ("en", "de"):
            with self.subTest(lang=lang):
                site = rs.Site(self, lang=lang)
                overview, positions = site.page("/"), site.page("/positions")
                self.assertNotIn(self.NO_AI[lang], overview)
                self.assertNotIn(self.NOTHING[lang], overview)
                self.assertIn("Testlauf Tagesbericht", overview)
                for html in (overview, positions):
                    for never in self.NEVER[lang]:
                        self.assertNotIn(never, html)

    def test_a_rules_day_with_no_actionable_call_after_an_ai_day_shows_nothing_to_do_not_no_run(self):
        for lang in ("en", "de"):
            with self.subTest(lang=lang):
                site = rs.Site(self, action="HOLD", lang=lang)
                overview = site.page("/")
                self.assertIn(self.NOTHING[lang], overview)
                self.assertNotIn(self.NO_AI[lang], overview)  # the older brief is shown, so the column has text
                self.assertNotIn(self.NEVER[lang][0], overview)


class FinishAfterRulesOnlyTests(ta.AgentFixture):
    """#177: in the hand-off setup the banner shows between run and finish and goes away after finish on the same
    day. The real Agent.finish runs twice on Mon 9 Nov 2026 with generated data (#225 criterion 3)."""

    DAY9 = "2026-11-09"

    def setUp(self):
        super().setUp()
        self.addCleanup(i18n.set_lang, "en")
        self.cfg.ai_mode = "handoff"
        self.out = self.cfg.data_dir / "handoff"
        self.now = datetime(2026, 11, 9, 18, 0)
        with mock.patch.dict(marketdata.RATE_SOURCES, ta.rates()), \
             mock.patch.object(agent_mod, "parse_pdf", return_value=ta.issue()):
            man = Agent(self.cfg, self.store, self.market, self.pl, self.now).prepare(self.out)
        self.tasks = {t["scope"]: t for t in man["tasks"]}
        self.client = TestClient(ws.make_app(Path(self.tmp.name)))
        rs.login(self.client)

    def write_daily(self, data):
        Path(self.tasks["daily"]["output"]).write_text(json.dumps(data), encoding="utf-8")

    def good_calls(self):
        facts = json.loads(Path(self.tasks["daily"]["facts"]).read_text(encoding="utf-8"))
        return [{"key": p["key"], "action": p["rule_engine"]["action"], "confidence": 64, "rationale": "ok",
                 "rule_agreement": "agrees", "override_reason": ""} for p in facts["portfolio"]["positions"]]

    def finish(self):
        return Agent(self.cfg, self.store, self.market, self.pl, self.now).finish(self.out)

    def latest(self):
        store = ReadOnlyStore.open(self.cfg.db_path)
        try:
            return api.latest_run(store)
        finally:
            store.close()

    def overview(self):
        with rs.rendering():
            r = self.client.get("/")
        self.assertEqual(r.status_code, 200)
        return r.text

    def stored_daily(self):
        return self.store.db.execute("SELECT count(*) FROM analyses WHERE run_date=? AND scope='daily'",
                                     (self.DAY9,)).fetchone()[0]

    def test_a_rejected_analysis_gives_the_banner_and_a_valid_one_the_same_day_clears_it(self):
        self.write_daily(ta.good_daily(position_calls=[{"key": "X"}]))  # fails the checks of #172
        res = self.finish()
        self.assertIn("daily: analysis not used, the report is rules-only", " ".join(res["problems"]))
        self.assertEqual(self.stored_daily(), 0)
        latest = self.latest()
        self.assertEqual((latest["run_date"], latest["rules_only"]), (self.DAY9, True))
        self.assertIn(BANNER, self.overview())

        self.write_daily(ta.good_daily(headline="Valid headline", position_calls=self.good_calls()))
        res = self.finish()
        self.assertFalse([p for p in res["problems"] if p.startswith("daily:")], res["problems"])
        self.assertEqual(self.stored_daily(), 1)
        latest = self.latest()
        self.assertEqual((latest["run_date"], latest["rules_only"]), (self.DAY9, False))
        html = self.overview()
        self.assertNotIn(BANNER, html)
        self.assertIn("Valid headline", html)


if __name__ == "__main__":
    unittest.main()
