"""End-to-end: fake Paperless + CSV prices + synthetic rates -> both reports."""
import html as html_mod
import io
import dataclasses
import json
import re
import subprocess
import tempfile
import unittest
from contextlib import contextmanager, redirect_stderr, redirect_stdout
from types import SimpleNamespace
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest import mock

import weasyprint.urls as weasy_urls
from fastapi.testclient import TestClient

from boersen_agent import agent as agent_mod
from boersen_agent import brief, chart_data, cli, config, i18n, marketdata, weekly
from boersen_agent.agent import Agent
from boersen_agent.analyst import Analysis
from boersen_agent.marketdata import CSVProvider, Market, Match
from boersen_agent.names import nice_name
from boersen_agent.newsletter import Issue
from boersen_agent.portfolio import import_csv
from boersen_agent.rebuild import CachedMarket, rebuild_issue_charts
from boersen_agent.stop_view import shown_stop
from boersen_agent.store import Store
from boersen_agent.web.api import daily_payload, issue_payload, positions_payload
from boersen_agent.web.store_ro import ReadOnlyStore
from tests import web_support as ws
from tests.helpers import write_csv

END = date(2026, 11, 5)
DAY = END.isoformat()


def back_series(days, f):
    """Business days ending on END, value f(i) with i=0 oldest."""
    ds, d = [], END
    while len(ds) < days:
        if d.weekday() < 5:
            ds.append(d)
        d -= timedelta(days=1)
    ds.reverse()
    return [(x.isoformat(), float(f(i))) for i, x in enumerate(ds)]


def dashboard():
    return {"gesamt": {"positive": True, "score": [2, 1]}, "zinsstruktur": 1, "index_trend": 1,
            "anleihezinsen": -1, "oel": -1, "crb": -1, "dollar": 1, "saison": -1, "other5_score": [2, 3],
            "short_term": -1, "sicherheit": -1, "m9": [97, 57], "w32": [0, 4], "q25": [0, 8],
            "zinsstruktur_value": 0.44, "fazit": "Test"}


def issue(number=22, when="2026-10-26"):
    return Issue(number, 2026, when, dashboard(),
                 dispo=[{"isin": "CH0000000017", "name": "Testwerk", "list": "CH", "sector": "Pharma",
                         "rec_date": "2025-12-05", "rec_price": 58.0, "price_today": 79.6, "kgv": 47.0,
                         "stop_9m": 60.6, "rec": "K", "new": False},
                        {"isin": "US0000000009", "name": "Beispiel Corp", "list": "USA", "sector": "Elektronik",
                         "rec_date": "2026-01-16", "rec_price": 100.0, "price_today": 60.0, "kgv": 20.0,
                         "stop_9m": 90.0, "rec": "H", "new": False}],
                 depot={"cash_pct": 53, "stocks_pct": 44, "index_level": 559.68},
                 universe=[{"list": "CH", "list_rank": i + 1, "name": n, "rs": rs, "ht": ht, "kuv": kuv, "kbv": 2.0}
                           for i, (n, rs, ht, kuv) in enumerate([("Testwerk", 127.0, "H", 1.5), ("Kandidat AG", 160.0, "H", 0.9),
                                                                  ("Teuer AG", 150.0, "H", 9.0), ("Beispiel Corp", 70.0, "T", 1.0)])],
                 sectors=[{"name": "Pharma, Kosmetik", "rs": 114.0, "kuv": 3.6, "kbv": 3.4}],
                 calls={"buy": ["Testwerk"], "sell": []})


class FakePaperless:
    def __init__(self):
        self.uploaded = []

    def list_correspondents(self):
        return [{"id": 9, "name": "Börsen Signale"}]

    def iter_documents(self, **kw):
        return iter([{"id": 1, "created": "2026-10-26"}, {"id": 2, "created": "2026-10-26"}])  # duplicate upload

    def download_document(self, doc_id, dest, original=False):
        Path(dest).write_bytes(b"%PDF-fake")
        return Path(dest)

    def upload_document(self, path, **kw):
        self.uploaded.append((Path(path).name, kw))
        return "task"


def rates():
    return {
        "FRED:DGS10": lambda s: back_series(900, lambda i: 4.5),
        "FRED:DGS1": lambda s: back_series(900, lambda i: 4.0),
        "BBK:UMLAUFRENDITE": lambda s: back_series(900, lambda i: 3.0),
        "ECB:EURIBOR12M": lambda s: [(f"{y}-{m:02d}-01", 2.5) for y in (2024, 2025, 2026) for m in range(1, 13)],
    }


class FakeAI:
    """Stands in for anthropic.Anthropic(): returns a schema-shaped analysis for the fact pack it gets."""

    def __init__(self):
        self.requests = []
        self.beta = SimpleNamespace(messages=SimpleNamespace(stream=self._stream))

    @contextmanager
    def _stream(self, **kw):
        self.requests.append(kw)
        text = kw["messages"][0]["content"][-1]["text"]
        facts = json.loads(text.split("```json\n", 1)[1].rsplit("\n```", 1)[0])

        def call(p, override=False):
            act = "HOLD" if override else p["rule_engine"]["action"]
            return {"key": p["key"], "action": act, "confidence": 140 if override else 61,
                    "rationale": f"test rationale for {p['name']}",
                    "rule_agreement": "overrides" if override else "agrees",
                    "override_reason": "test override" if override else ""}

        pos = facts["portfolio"]["positions"]
        data = {"headline": "Test headline", "summary": "Test summary.",
                "market_view": {"stance": "cautious", "confidence": 55, "reasoning": "test"},
                "position_calls": [call(p, override=p["rule_engine"]["action"] == "SELL") for p in pos]
                + [{"key": "INVENTED", "action": "BUY", "confidence": 90, "rationale": "x",
                    "rule_agreement": "agrees", "override_reason": ""}],
                "newsletter_picks": [dict(call(p), verdict="confirmed") for p in facts.get("newsletter_picks", [])],
                "new_ideas": [call(p) for p in facts.get("candidates", [])],
                "risks": ["test risk"], "questions_for_user": ["test question"], "notes_for_next_run": "watch BSP"}
        msg = SimpleNamespace(stop_reason="end_turn", model="claude-opus-5-5",
                              content=[SimpleNamespace(type="text", text=json.dumps(data))],
                              usage=SimpleNamespace(input_tokens=1000, output_tokens=200,
                                                    cache_read_input_tokens=0, cache_creation_input_tokens=0))
        yield SimpleNamespace(get_final_message=lambda: msg)


_REAL_WEASYPRINT_FETCH = weasy_urls.URLFetcher.fetch


REMOTE_FETCHES: list[str] = []  # every remote address WeasyPrint asked for in the current test (#178)


def _refuse_remote_fetch(self, url, headers=None):
    """A test must not reach the network. The brief's HTML has no remote links since #178, so any remote address
    is a regression: it is recorded here, the fetch fails, and the fixture fails the test when it ends (WeasyPrint
    itself would carry on without the resource and hide the problem)."""
    if url.startswith(("http://", "https://")):
        REMOTE_FETCHES.append(url)
        raise ValueError(f"a test must not fetch {url}")
    return _REAL_WEASYPRINT_FETCH(self, url, headers)


def assert_no_remote_fetch() -> None:
    """Fails when the test just ended asked for a remote address. Called at the end of each fixture (a plain helper
    object such as test_unpriced's _Run has no addCleanup, so the check is not a cleanup callback)."""
    asked, REMOTE_FETCHES[:] = list(REMOTE_FETCHES), []
    if asked:
        raise AssertionError(f"a test fetched a remote address: {asked}")


class AgentFixture(unittest.TestCase):
    """Shared setup of the agent tests: generated data in a temp folder, one store per test. No test methods here,
    so the subclasses below run only their own tests and do not repeat AgentEndToEnd's."""

    def setUp(self):
        REMOTE_FETCHES.clear()
        self.fetch_patch = mock.patch.object(weasy_urls.URLFetcher, "fetch", _refuse_remote_fetch)
        self.fetch_patch.start()
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.cfg = config.load(None)
        self.cfg.data_dir, self.cfg.reports_dir, self.cfg.provider = root / "data", root / "reports", "csv"
        self.cfg.upload_reports, self.cfg.report_tags = True, [5]
        csvdir = root / "data" / "csv"
        up = lambda i: 100 + i * 0.05
        for sym in ("^GSPC", "^GDAXI", "^IXIC", "^DJU"):
            write_csv(csvdir, sym, back_series(800, up))
        write_csv(csvdir, "BZ=F", back_series(800, lambda i: 80 - i * 0.01))
        write_csv(csvdir, "EURUSD=X", back_series(800, lambda i: 1.10 + i * 0.0001))
        write_csv(csvdir, "EURCHF=X", back_series(800, lambda i: 0.93))
        write_csv(csvdir, "TW.SW", back_series(800, up))
        write_csv(csvdir, "BSP", back_series(800, lambda i: 100 + i * 0.05 if i < 790 else 60))  # crash
        (csvdir / "_search.csv").write_text("query,symbol,name\nUS0000000009,BSP,Beispiel Corp\n")
        self.store = Store(self.cfg.db_path)
        p = root / "p.csv"
        p.write_text("isin,symbol,name,quantity,avg_price,currency,buy_date\n"
                     "CH0000000017,TW.SW,Testwerk,10,50,CHF,2025-12-05\n"
                     "US0000000009,BSP,Beispiel Corp,5,100,USD,2026-01-16\n"
                     ",CASH,Cash,1000,1,EUR,\n")
        import_csv(self.store, p, END)
        self.market = Market(self.store, CSVProvider(csvdir), 3, today=END)
        self.pl = FakePaperless()

    def tearDown(self):
        self.fetch_patch.stop()
        self.store.close()
        self.tmp.cleanup()
        assert_no_remote_fetch()

    def run_agent(self, ai=None, hour=18, day=5):
        with mock.patch.dict(marketdata.RATE_SOURCES, rates()), \
             mock.patch.object(agent_mod, "parse_pdf", return_value=issue()):
            a = Agent(self.cfg, self.store, self.market, self.pl, datetime(2026, 11, day, hour, 0), ai_client=ai)
            return a.run()


class AgentEndToEnd(AgentFixture):
    """The agent run end to end, each test once."""

    def test_run_ingests_once_and_writes_pdf_reports_with_ai(self):
        ai = FakeAI()
        paths = self.run_agent(ai)
        self.assertEqual([p.name for p in paths], ["2026-22_newsletter-report.pdf", "2026-11-05_daily-brief.html"])
        self.assertEqual(paths[0].read_bytes()[:5], b"%PDF-")
        self.assertGreater(paths[0].stat().st_size, 20_000)                         # issue charts are embedded
        self.assertIn("<html", paths[1].read_text(encoding="utf-8"))
        self.assertFalse((self.cfg.reports_dir / "2026-11-05_daily-brief.pdf").exists())  # no daily PDF (#264)
        self.assertEqual(self.store.issue_keys(), ["2026-22"])                       # duplicate upload skipped
        daily = (self.cfg.reports_dir / "2026-11-05_daily-brief.md").read_text()
        self.assertIn("Test headline", daily)
        self.assertIn("rules: SELL", daily)                                         # AI override cannot hide a rule call
        self.assertIn("test override", daily)
        self.assertNotIn("Distance to the 9-month stop", daily)                     # no repeated issue detail
        self.assertNotIn("INVENTED", daily)                                         # unknown key dropped
        bi = (self.cfg.reports_dir / "2026-22_newsletter-report.md").read_text()
        self.assertIn("Kandidat AG", bi)
        # issue request carried the newsletter PDF; daily did not; fallbacks + structured output requested
        issue_req, daily_req = ai.requests
        self.assertEqual(issue_req["messages"][0]["content"][0]["type"], "document")
        self.assertEqual(daily_req["messages"][0]["content"][0]["type"], "text")
        self.assertEqual(issue_req["fallbacks"], "default")
        self.assertEqual(issue_req["output_config"]["format"]["type"], "json_schema")
        self.assertEqual(issue_req["output_config"]["effort"], "high")
        self.assertEqual(daily_req["output_config"]["effort"], "medium")
        # memory: the daily run saw the issue run's notes
        self.assertIn('"previous_ai_notes": "watch BSP"', daily_req["messages"][0]["content"][-1]["text"])
        stored = self.store.last_analysis()
        self.assertEqual(stored["position_calls"][0]["confidence"] <= 100, True)     # clamped
        self.assertEqual(len(self.pl.uploaded), 1)  # the newsletter report only; the daily brief is not uploaded
        self.assertTrue(all(name.endswith("_newsletter-report.pdf") for name, _ in self.pl.uploaded))

    def test_daily_and_weekly_runs_send_their_own_chosen_model(self):
        # #99: the daily brief and the weekly report each send their own model; the [ai] model is the fallback.
        self.cfg.ai_model = "fallback-model"
        self.cfg.ai_model_daily = "chosen-daily-model"
        self.cfg.ai_model_issue = "chosen-issue-model"
        ai = FakeAI()
        self.run_agent(ai)
        issue_req, daily_req = ai.requests
        self.assertEqual(issue_req["model"], "chosen-issue-model")
        self.assertEqual(daily_req["model"], "chosen-daily-model")

    def test_a_run_without_its_own_choice_uses_the_fallback_model(self):
        self.cfg.ai_model = "fallback-model"
        self.cfg.ai_model_daily = "chosen-daily-model"
        self.cfg.ai_model_issue = None
        ai = FakeAI()
        self.run_agent(ai)
        issue_req, daily_req = ai.requests
        self.assertEqual(issue_req["model"], "fallback-model")
        self.assertEqual(daily_req["model"], "chosen-daily-model")

    def test_without_credentials_reports_fall_back_to_rules(self):
        with mock.patch.dict("os.environ", {}, clear=True):
            paths = self.run_agent(ai=None)
        daily = (self.cfg.reports_dir / "2026-11-05_daily-brief.md").read_text()
        self.assertIn("no Anthropic credentials", daily)
        self.assertEqual(paths[0].read_bytes()[:5], b"%PDF-")  # the newsletter report; the daily brief is HTML

    def test_daily_brief_pdf_is_one_page_without_repeated_charts(self):
        with mock.patch.dict(marketdata.RATE_SOURCES, rates()), \
             mock.patch.object(Agent, "_charts", return_value={}):
            agent = Agent(self.cfg, self.store, self.market, self.pl, datetime(2026, 11, 5, 18, 0),
                          ai_client=FakeAI())
            path = agent.daily()
        pdf = path.with_name("print-check.pdf")  # the daily run writes no PDF (#264); the page must still print on one
        brief.write_pdf(path, pdf)
        info = subprocess.run(["pdfinfo", str(pdf)], capture_output=True, text=True, check=True).stdout
        self.assertIn("Pages:           1", info)
        markdown = (self.cfg.reports_dir / "2026-11-05_daily-brief.md").read_text()
        self.assertNotIn("Distance to the 9-month stop", markdown)
        self.assertIn("## Market context", markdown)

    def test_the_second_day_brief_has_the_since_the_last_brief_line_and_the_first_has_none(self):  # #204, 7 and 13
        with mock.patch.dict("os.environ", {}, clear=True):
            self.run_agent(ai=None, day=4)               # rules only: the AI is off
        first = (self.cfg.reports_dir / "2026-11-04_daily-brief.html").read_text(encoding="utf-8")
        self.assertNotIn("Since the last brief", first)
        self.run_agent(FakeAI(), day=5)                  # the AI call differs from the rules value of the same security
        second = (self.cfg.reports_dir / "2026-11-05_daily-brief.html").read_text(encoding="utf-8")
        self.assertIn("Since the last brief: Beispiel Corp: SELL → HOLD", second)
        self.assertEqual(second.count("Since the last brief"), 1)
        # the Overview computes the same items from the stored runs
        from boersen_agent.web import api
        from boersen_agent.web.store_ro import ReadOnlyStore
        ro = ReadOnlyStore.open(self.cfg.db_path)
        self.addCleanup(ro.close)
        since, items = api.changes_since_last_brief(ro, "2026-11-05")
        self.assertEqual(since, "2026-11-04")
        self.assertIn({"kind": "sell_cleared", "key": items[0]["key"], "name": "Beispiel Corp", "from": "SELL",
                       "to": "HOLD"}, items)
        self.assertEqual(items[0]["kind"], "sell_cleared")

    def test_the_brief_cuts_the_changes_at_the_overview_size_before_counting_more(self):  # #204, review N1
        many = [{"kind": "sell_new", "key": f"K{i}", "name": f"Wert {i:02d}", "from": "HOLD", "to": "SELL"}
                for i in range(12)]
        with mock.patch.dict("os.environ", {}, clear=True):
            self.run_agent(ai=None, day=4)
        with mock.patch("boersen_agent.brief.changes.compute", return_value=many):
            self.run_agent(FakeAI(), day=5)
        second = (self.cfg.reports_dir / "2026-11-05_daily-brief.html").read_text(encoding="utf-8")
        self.assertIn("; + 5 more", second)          # eight at most, three shown, five more (not nine)

    def test_the_since_the_last_brief_line_changes_no_table(self):  # #204, criterion 13
        import re
        from boersen_agent import store as store_mod
        with mock.patch.dict("os.environ", {}, clear=True):
            self.run_agent(ai=None, day=4)
        self.run_agent(FakeAI(), day=5)
        declared = set(re.findall(r"CREATE TABLE IF NOT EXISTS (\w+)", store_mod.SCHEMA))
        found = {r[0] for r in self.store.db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        self.assertEqual(found - {"sqlite_sequence"}, declared)

    def test_second_run_same_day_does_not_reingest(self):
        self.run_agent(FakeAI())
        paths = self.run_agent(FakeAI(), hour=19)
        self.assertEqual([p.name for p in paths], ["2026-11-05_daily-brief.html"])

    def test_runs_leave_chart_inputs_in_the_store(self):
        self.run_agent(FakeAI())
        daily = self.store.chart_inputs("2026-11-05", "daily")
        kinds = {it["kind"] for it in daily}
        self.assertIn("regime", kinds)
        self.assertIn("brief_action", kinds)
        self.assertTrue(all(it["data"].get("closes") for it in daily if it["kind"] == "brief_action"))
        issue = self.store.chart_inputs("2026-11-05", "issue:2026-22")
        self.assertIn("regime", {it["kind"] for it in issue})
        self.assertIn("scatter", {it["kind"] for it in issue})
        loaded = chart_data.load(self.store, "2026-11-05", "issue:2026-22")
        self.assertTrue(loaded["regime"])

    def test_rebuild_restores_the_chart_inputs_of_an_issue_run(self):
        self.run_agent(FakeAI(), day=7)  # a Saturday: the run's own week is final and charted
        scope, run, last_close = "issue:2026-22", "2026-11-07", END.isoformat()
        original = self.store.chart_inputs(run, scope)
        self.assertIn(("stock_series", "US0000000009"), {(it["kind"], it["key"]) for it in original})
        self.store.save_chart_inputs(run, scope, [])  # the state a run without chart storage left behind
        # data that arrived after the run must not show up in the rebuilt charts
        later = ["2026-11-13", "2026-11-20"]
        for series in ("csv:^GSPC", "csv:^GDAXI", "csv:^IXIC", "csv:^DJU", "csv:BZ=F", "csv:EURUSD=X",
                       "FRED:DGS10", "FRED:DGS1", "BBK:UMLAUFRENDITE", "ECB:EURIBOR12M"):
            self.assertTrue(self.store.prices(series), series)
            self.store.save_prices(series, [(day, 0.5) for day in later], later[-1])
        # nor a revised or late close dated before the run: the charts end on the price the run saw
        self.assertEqual(self.store.prices("csv:BSP")[-1][0], last_close)
        self.store.save_prices("csv:BSP", [(last_close, 999.0), ("2026-11-06", 998.0), (later[0], 997.0)], later[-1])
        self.store.save_issue(issue(24, "2026-11-23"), None, "2026-11-23T08:00:00")
        before = list(self.store.db.iterdump())

        offline = mock.Mock(side_effect=AssertionError("the rebuild must not download"))
        provider = SimpleNamespace(name="csv", history=offline, quote=offline, search=offline)
        with mock.patch.dict(marketdata.RATE_SOURCES, {k: offline for k in rates()}):
            result = rebuild_issue_charts(self.cfg, self.store, provider, "2026-22")

        offline.assert_not_called()
        rebuilt = self.store.chart_inputs(run, scope)
        self.assertEqual(rebuilt, original)
        self.assertEqual((result["run_date"], result["items"]), (run, len(original)))
        self.assertGreater(result["stock_charts"], 0)
        added = set(self.store.db.iterdump()) - set(before)
        self.assertTrue(all(line.startswith('INSERT INTO "chart_inputs"') for line in added), added)
        ro = ReadOnlyStore.open(self.cfg.db_path)
        self.addCleanup(ro.close)
        page = issue_payload(ro, self.cfg.reports_dir, "2026-22")
        self.assertTrue(page["regime"])
        self.assertTrue(any(c["series"] for c in page["position_calls"]))

    def test_rebuild_does_not_replace_stored_inputs_without_force(self):
        self.run_agent(FakeAI())
        provider = self.market.provider
        with self.assertRaisesRegex(ValueError, "already stored"):
            rebuild_issue_charts(self.cfg, self.store, provider, "2026-22")
        toml = self.cfg.data_dir.parent / "config.toml"
        toml.write_text('[paths]\ndata_dir = "data"\n[market]\nprovider = "csv"\n')
        out = io.StringIO()
        with redirect_stdout(out), mock.patch.dict(marketdata.RATE_SOURCES, rates()):
            self.assertEqual(cli.main(["--config", str(toml), "rebuild-charts", "2026-22", "--force"]), 0)
        self.assertGreater(json.loads(out.getvalue())["items"], 0)
        with self.assertRaisesRegex(ValueError, "unknown issue"):
            rebuild_issue_charts(self.cfg, self.store, provider, "1999-01")

    def test_rebuild_force_needs_the_issue_key_and_never_drops_a_chart(self):
        self.run_agent(FakeAI())
        scope, run, provider = "issue:2026-22", "2026-11-05", self.market.provider
        original = self.store.chart_inputs(run, scope)
        with self.assertRaisesRegex(ValueError, "back up"):
            rebuild_issue_charts(self.cfg, self.store, provider, force=True)
        self.store.db.execute("DELETE FROM prices WHERE series='csv:BSP'")  # a thinner price cache
        with self.assertRaisesRegex(ValueError, "would lose"):
            rebuild_issue_charts(self.cfg, self.store, provider, "2026-22", force=True)
        self.assertEqual(self.store.chart_inputs(run, scope), original)

    def test_rebuild_skips_a_friday_run_whose_time_is_unknown(self):
        self.run_agent(FakeAI())
        scope, friday = "issue:2026-22", "2026-11-06"
        self.store.db.execute("UPDATE suggestions SET run_date=? WHERE scope=?", (friday, scope))
        self.store.db.execute("DELETE FROM analyses")
        with self.assertRaisesRegex(ValueError, "week may not have closed"):
            rebuild_issue_charts(self.cfg, self.store, self.market.provider, "2026-22")
        self.assertEqual(self.store.chart_inputs(friday, scope), [])
        # on any other day the time does not decide anything, so a run without analysis is rebuilt
        self.store.db.execute("UPDATE suggestions SET run_date='2026-11-07' WHERE scope=?", (scope,))
        result = rebuild_issue_charts(self.cfg, self.store, self.market.provider, "2026-22")
        self.assertGreater(result["items"], 0)

    def add_other_issue_on(self, run_date):
        """Another issue (2026-24) with suggestions on the same date: the date's one stored analysis may be its own (#103)."""
        self.store.save_issue(issue(24, "2026-11-23"), None, "2026-11-23T08:00:00")
        self.store.save_suggestions(run_date, "issue:2026-24", [
            {"key": "name:anderer", "name": "Anderer AG", "action": "WATCH", "confidence": 50,
             "isin": None, "symbol": None}])

    def as_old_row(self, run_date, scope):
        """Turn the stored analysis into the single per-date row an older version wrote (scope 'issue')."""
        self.store.db.execute("UPDATE analyses SET scope='issue' WHERE run_date=? AND scope=?", (run_date, scope))

    def test_rebuild_on_a_shared_date_ignores_the_stored_analysis(self):
        self.run_agent(FakeAI())  # run 2026-11-05: its analysis and charts are stored
        scope, run, provider = "issue:2026-22", "2026-11-05", self.market.provider
        self.assertIn("idea_series", {it["kind"] for it in self.store.chart_inputs(run, scope)})
        self.add_other_issue_on(run)
        self.as_old_row(run, scope)  # the analysis is only the older per-date row, which a shared date does not use
        self.store.save_chart_inputs(run, scope, [])
        result = rebuild_issue_charts(self.cfg, self.store, provider, "2026-22")
        self.assertEqual(result["idea_charts"], 0)
        self.assertNotIn("idea_series", {it["kind"] for it in self.store.chart_inputs(run, scope)})
        self.assertTrue(any("another issue was analysed on 2026-11-05" in note for note in result["notes"]), result["notes"])
        self.assertFalse(any("no saved analysis" in note for note in result["notes"]), result["notes"])
        shared_stock = {it["key"] for it in self.store.chart_inputs(run, scope) if it["kind"] == "stock_series"}
        # the same charts as a run with no saved analysis at all: the stock labels come from the rules only
        self.store.db.execute("DELETE FROM suggestions WHERE scope='issue:2026-24'")
        self.store.db.execute("DELETE FROM analyses WHERE run_date=? AND scope='issue'", (run,))
        self.store.save_chart_inputs(run, scope, [])
        rule_only = rebuild_issue_charts(self.cfg, self.store, provider, "2026-22")
        self.assertIn("no saved analysis", " ".join(rule_only["notes"]))
        rule_only_stock = {it["key"] for it in self.store.chart_inputs(run, scope) if it["kind"] == "stock_series"}
        self.assertEqual(shared_stock, rule_only_stock)

    def test_rebuild_on_a_shared_date_uses_its_own_stored_analysis(self):
        self.run_agent(FakeAI())  # run 2026-11-05: its own analysis row (issue:2026-22) and charts are stored
        scope, run = "issue:2026-22", "2026-11-05"
        charts = {(it["kind"], it["key"]) for it in self.store.chart_inputs(run, scope)}
        self.add_other_issue_on(run)
        self.store.save_chart_inputs(run, scope, [])
        result = rebuild_issue_charts(self.cfg, self.store, self.market.provider, "2026-22")
        self.assertFalse(any("another issue" in note for note in result["notes"]), result["notes"])
        self.assertFalse(any("no saved analysis" in note for note in result["notes"]), result["notes"])
        self.assertEqual({(it["kind"], it["key"]) for it in self.store.chart_inputs(run, scope)}, charts)

    def test_rebuild_on_a_shared_friday_is_refused_and_stores_nothing(self):
        self.run_agent(FakeAI())
        scope, friday = "issue:2026-22", "2026-11-06"
        self.store.db.execute("UPDATE suggestions SET run_date=? WHERE scope=?", (friday, scope))
        self.store.db.execute("UPDATE analyses SET run_date=? WHERE scope=?", (friday, scope))
        self.as_old_row(friday, scope)
        self.add_other_issue_on(friday)
        with self.assertRaisesRegex(ValueError, "week may not have closed"):
            rebuild_issue_charts(self.cfg, self.store, self.market.provider, "2026-22")
        self.assertEqual(self.store.chart_inputs(friday, scope), [])
        # without the other issue the stored analysis (and its time) is used, so the same run is rebuilt
        self.store.db.execute("DELETE FROM suggestions WHERE scope='issue:2026-24'")
        result = rebuild_issue_charts(self.cfg, self.store, self.market.provider, "2026-22")
        self.assertGreater(result["items"], 0)

    def test_rebuild_force_on_a_shared_date_never_reduces_the_stored_charts(self):
        self.run_agent(FakeAI())
        scope, run, provider = "issue:2026-22", "2026-11-05", self.market.provider
        # a drawn idea chart, as the run with its own analysis stored it (the fake candidate has no symbol, so none)
        idea = {"key": "name:kandidat", "name": "Kandidat AG", "closes": [10.0, 10.5], "stops": [9.0, 9.0],
                "dates": ["2026-10-02", "2026-10-09"], "today": 10.6}
        self.store.save_chart_inputs(run, scope, self.store.chart_inputs(run, scope)
                                     + [{"kind": "idea_series", "key": "name:kandidat", "data": idea}])
        original = self.store.chart_inputs(run, scope)
        self.add_other_issue_on(run)
        self.as_old_row(run, scope)
        with self.assertRaisesRegex(ValueError, "would lose"):
            rebuild_issue_charts(self.cfg, self.store, provider, "2026-22", force=True)
        self.assertEqual(self.store.chart_inputs(run, scope), original)

    def test_cached_market_cannot_reach_the_provider(self):
        market = CachedMarket(self.store, "csv", 3, END, {})
        self.assertIsNone(market.quote("TW.SW"))
        self.assertIsNone(market.asset_allocation("TW.SW"))
        self.assertEqual(market.history("TW.SW"), [])  # nothing cached, and nothing fetched
        self.assertEqual(market.errors, [])
        self.assertIsNone(self.store.fetched_on("csv:TW.SW"))

    def test_positions_stocks_share_matches_the_brief_when_a_fund_has_stock_exposure(self):
        csvdir = self.cfg.data_dir / "csv"
        write_csv(csvdir, "FUNDX.US", back_series(800, lambda i: 50.0))
        p = Path(self.tmp.name) / "funds.csv"
        p.write_text("isin,symbol,name,quantity,avg_price,currency,buy_date,asset\n"
                     "CH0000000017,TW.SW,Testwerk,10,50,CHF,2025-12-05,stock\n"
                     "US0000000009,BSP,Beispiel Corp,5,100,USD,2026-01-16,stock\n"
                     "LU0000000002,FUNDX.US,Testfonds,4,50,EUR,2025-12-05,fund\n"
                     ",CASH,Cash,1000,1,EUR,,cash\n")
        import_csv(self.store, p, END, replace=True)
        self.cfg.fund_allocations = {"LU0000000002": {"stock": 0.5, "bond": 0.3, "cash": 0.0, "other": 0.2}}
        self.run_agent()

        web = positions_payload(ReadOnlyStore.open(self.cfg.db_path), self.cfg)["strategy"]["actual_pct"]
        # The daily brief's Stocks row is built from the same run portfolio (brief.daily_data: ctx.portfolio).
        with mock.patch.dict(marketdata.RATE_SOURCES, rates()):
            port = Agent(self.cfg, self.store, self.market, None, datetime(2026, 11, 5, 18, 0)).context(
                with_candidates=False, newsletter_scope=False).portfolio
        exposure, total = port["asset_exposure_eur"], port["known_total_eur"]
        self.assertGreater(exposure["diversified"], 0)
        self.assertAlmostEqual(web["stocks"], port["strategy"]["actual_pct"]["stocks"], places=6)
        self.assertAlmostEqual(web["stocks"],
                               (exposure["stocks"] + 0.5 * exposure["diversified"]) / total * 100, places=6)
        self.assertAlmostEqual(web["diversified"], exposure["diversified"] / total * 100, places=6)

    def test_chart_storage_failure_does_not_stop_the_report(self):
        with mock.patch.object(chart_data, "save", side_effect=RuntimeError("disk full")):
            paths = self.run_agent(FakeAI())
        self.assertTrue(all(p.read_bytes()[:5] == (b"%PDF-" if p.suffix == ".pdf" else b"<!doc") for p in paths))
        self.assertEqual(self.store.chart_inputs("2026-11-05", "daily"), [])


class WebDistanceToStop(unittest.TestCase):
    """The web view shows the brief's distance to the stop (issue #32). Its own class, so that it runs once
    and in English: it reads the "Above stop" label out of the brief."""
    setUp = AgentEndToEnd.setUp
    tearDown = AgentEndToEnd.tearDown
    run_agent = AgentEndToEnd.run_agent

    def test_web_shows_the_same_distance_to_stop_as_the_brief(self):
        self.run_agent(FakeAI())
        day = "2026-11-05"
        html = (self.cfg.reports_dir / f"{day}_daily-brief.html").read_text()
        # one distance per action card, in card order; the minus is U+2212. A broken low (#173) is labelled
        # "From broken low" and shows the distance from the broken low, the others "Above stop".
        shown = [float(v.replace("\u2212", "-"))
                 for v in re.findall(r">(?:Above stop|From broken low)</span><span[^>]*>([^<]+)%</span>", html)]
        live = {s["key"]: s["live"] or {} for s in self.store.suggestion_details(day, "daily")}
        expected = {k: shown_stop(lv) for k, lv in live.items()}  # what the pages and reports show (#173)
        store = ReadOnlyStore.open(self.cfg.db_path)
        try:
            calls = daily_payload(store, self.cfg.reports_dir, day)["calls"]
            rows = positions_payload(store, self.cfg)["rows"]
        finally:
            store.close()
        self.assertTrue(shown)
        self.assertEqual([round(c["dist_to_stop_pct"], 1) for c in calls], shown)
        for c in calls:
            self.assertEqual(c["dist_to_stop_pct"], expected[c["key"]]["dist_to_stop_pct"])
            self.assertEqual(c["stop_broken"], expected[c["key"]]["stop_broken"])
        for r in rows:
            self.assertEqual(r["dist_to_stop_pct"], expected.get(r["key"], {}).get("dist_to_stop_pct"), r["name"])
            self.assertEqual(r["stop"], expected.get(r["key"], {}).get("stop"), r["name"])
            self.assertEqual(r["stop_broken"], expected.get(r["key"], {}).get("stop_broken", False), r["name"])


DE_ORD, DE_PREF = "DE0006048408", "DE0006048432"


def share_class_issue(dispo, universe):
    """Generated issue: Henkel (ordinary) and Henkel Vz (preference) with their own Dispo rows."""
    iss = issue()
    iss.dispo = dispo
    iss.universe = universe
    return iss


def dispo_row(isin, name, rec):
    return {"isin": isin, "name": name, "list": "DE", "sector": "Konsum", "rec_date": "2026-01-16",
            "rec_price": 80.0, "price_today": 85.0, "kgv": 15.0, "stop_9m": 70.0, "rec": rec, "new": False}


def universe_row(name, rs):
    return {"list": "DE", "list_rank": 1, "name": name, "rs": rs, "ht": "H", "kuv": 0.9, "kbv": 2.0}


class ShareClassTests(unittest.TestCase):
    """Ordinary and preference shares of one company never share a key, a row or a cached symbol (issue #39)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.cfg = config.load(None)
        self.cfg.data_dir, self.cfg.reports_dir, self.cfg.provider = root / "data", root / "reports", "csv"
        self.store = Store(self.cfg.db_path)
        p = root / "p.csv"
        p.write_text("isin,symbol,name,quantity,avg_price,currency,buy_date\n"
                     "DE000HOLD001,,Henkel,10,50,EUR,2025-12-05\n"
                     "DE000HOLD002,,Henkel Vz,5,60,EUR,2025-12-05\n"
                     ",CASH,Cash,1000,1,EUR,\n")
        import_csv(self.store, p, END)
        self.market = Market(self.store, CSVProvider(root / "data" / "csv"), 3, today=END)
        # No real network: the rate sources are the fakes of run_agent, and any other request fails the test.
        rate_sources = mock.patch.dict(marketdata.RATE_SOURCES, rates())
        rate_sources.start()
        self.addCleanup(rate_sources.stop)
        no_network = mock.patch.object(marketdata.request, "urlopen",
                                       side_effect=AssertionError("a test must not reach the network"))
        no_network.start()
        self.addCleanup(no_network.stop)

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def agent(self):
        return Agent(self.cfg, self.store, self.market, None, datetime(2026, 11, 5, 18, 0))

    def test_holdings_without_an_isin_match_only_their_own_class(self):
        self.store.save_issue(share_class_issue(
            [dispo_row(DE_ORD, "Henkel", "H"), dispo_row(DE_PREF, "Henkel Vz", "K")],
            [universe_row("Henkel", 110.0), universe_row("Henkel Vz", 120.0)]), None, "2026-11-05T18:00")
        by_key = {s.key: s for s in self.agent().context(newsletter_scope=False).suggestions}
        self.assertEqual(by_key["DE000HOLD001"].newsletter_rec, "H")
        self.assertEqual(by_key["DE000HOLD002"].newsletter_rec, "K")

    def test_one_class_on_the_dispo_list_does_not_hide_the_other_as_a_candidate(self):
        self.store.save_issue(share_class_issue(
            [dispo_row(DE_PREF, "Henkel Vz", "K")],
            [universe_row("Henkel", 110.0), universe_row("Henkel Vz", 120.0)]), None, "2026-11-05T18:00")
        by_key = {s.key: s for s in self.agent().context().suggestions}
        self.assertIn("name:henkel", by_key)  # ordinary share: a candidate, not in the portfolio
        self.assertFalse(by_key["name:henkel"].in_portfolio)
        self.assertNotIn("name:henkel vz", by_key)  # already on the Dispo list

    def test_cached_symbol_of_one_class_is_not_used_for_the_other(self):
        self.store.set_name_symbol("henkel", "Henkel", "HEN3.DE", "lookup", True)
        a = self.agent()
        self.assertEqual(a.symbol_for(None, "Henkel"), ("HEN3.DE", True))
        self.assertEqual(a.symbol_for(None, "Henkel Vz"), (None, False))
        # ISIN lookup fails first, then the name cache must still not answer for the other class
        self.assertEqual(a.symbol_for(DE_PREF, "Henkel Vz"), (None, False))
        self.assertEqual(self.store.symbol_for_name("henkel")["name"], "Henkel")

    def test_lookup_for_one_class_is_cached_apart_and_never_overwrites_the_other(self):
        self.store.set_name_symbol("henkel", "Henkel", "HEN3.DE", "lookup", True)
        a = self.agent()
        hit = Match("HEN3P.DE", "Henkel Vz", "XETRA")
        with mock.patch.object(a.market.provider, "search", return_value=[hit]):
            self.assertEqual(a.symbol_for(None, "Henkel Vz"), ("HEN3P.DE", False))
        self.assertEqual(self.store.symbol_for_name("henkel vz")["symbol"], "HEN3P.DE")
        self.assertEqual(self.store.symbol_for_name("henkel")["symbol"], "HEN3.DE")
        # an old row with the plain key that was cached for the preference share is not read for the ordinary share
        self.store.set_name_symbol("henkel", "Henkel Vz", "HEN3P.DE", "lookup", False)
        with mock.patch.object(a.market.provider, "search", return_value=[Match("HEN3.DE", "Henkel", "XETRA")]):
            self.assertEqual(a.symbol_for(None, "Henkel"), ("HEN3.DE", False))
        self.assertEqual(self.store.symbol_for_name("henkel")["name"], "Henkel Vz")  # not rewritten


if __name__ == "__main__":
    unittest.main()


class HandoffMode(AgentFixture):
    """prepare -> (a Claude session writes analysis.json) -> finish, without any API call."""

    def test_prepare_then_finish(self):
        self.cfg.ai_mode = "handoff"
        out = self.cfg.data_dir / "handoff"
        with mock.patch.dict(marketdata.RATE_SOURCES, rates()), \
             mock.patch.object(agent_mod, "parse_pdf", return_value=issue()):
            a = Agent(self.cfg, self.store, self.market, self.pl, datetime(2026, 11, 5, 18, 0))
            man = a.prepare(out)
            self.assertEqual([t["scope"] for t in man["tasks"]], ["issue", "daily"])
            self.assertTrue((out / "prompt.md").read_text().startswith("You are the analyst"))
            self.assertIn("position_calls", json.loads((out / "schema.json").read_text())["properties"])
            # the "session" answers the daily task only, with one invented key
            facts = json.loads(Path(man["tasks"][1]["facts"]).read_text())
            calls = [{"key": p["key"], "action": p["rule_engine"]["action"], "confidence": 64, "rationale": "ok",
                      "rule_agreement": "agrees", "override_reason": ""} for p in facts["portfolio"]["positions"]]
            calls.append({"key": "INVENTED", "action": "BUY", "confidence": 99, "rationale": "x",
                          "rule_agreement": "agrees", "override_reason": ""})
            Path(man["tasks"][1]["output"]).write_text(json.dumps({
                "headline": "Session headline", "summary": "s", "position_calls": calls,
                "market_view": {"stance": "neutral", "confidence": 50, "reasoning": "r"}}))
            res = Agent(self.cfg, self.store, self.market, self.pl, datetime(2026, 11, 5, 18, 5)).finish(out)
        self.assertEqual(len(res["reports"]), 2)
        self.assertTrue(all(Path(p).read_bytes()[:5] == (b"%PDF-" if str(p).endswith(".pdf") else b"<!doc")
                            for p in res["reports"]))
        self.assertEqual(res["problems"], ["issue: no analysis file was written"])
        self.assertEqual(res["headline"], "Session headline")
        daily = (self.cfg.reports_dir / "2026-11-05_daily-brief.md").read_text()
        self.assertIn("Session headline", daily)
        self.assertNotIn("INVENTED", daily)
        bi = (self.cfg.reports_dir / "2026-22_newsletter-report.md").read_text()
        self.assertIn("Unavailable: no analysis file was written", bi)

    def test_handoff_mode_never_calls_the_api(self):
        self.cfg.ai_mode = "handoff"
        ai = FakeAI()
        self.run_agent(ai)
        self.assertEqual(ai.requests, [])


def good_daily(**extra):
    """A complete daily analysis with the four top-level keys; the test fills in the calls it needs."""
    data = {"headline": "Session headline", "summary": "s", "position_calls": [],
            "market_view": {"stance": "neutral", "confidence": 50, "reasoning": "r"}}
    data.update(extra)
    return data


class HandoffChecks(AgentFixture):
    """The checks of the hand-off finish (#172): what a session writes is checked before a report uses it. A
    rejected analysis gives the rules-only report with the reason in `problems`."""

    def prepare_handoff(self, day=5):
        self.cfg.ai_mode = "handoff"
        out = self.cfg.data_dir / "handoff"
        with mock.patch.dict(marketdata.RATE_SOURCES, rates()), \
             mock.patch.object(agent_mod, "parse_pdf", return_value=issue()):
            man = Agent(self.cfg, self.store, self.market, self.pl, datetime(2026, 11, day, 18, 0)).prepare(out)
        self.tasks = {t["scope"]: t for t in man["tasks"]}
        return out

    def facts(self, scope):
        return json.loads(Path(self.tasks[scope]["facts"]).read_text(encoding="utf-8"))

    def write(self, scope, data):
        """What the Claude session writes for a task: a dict as JSON, or a text as it is."""
        Path(self.tasks[scope]["output"]).write_text(data if isinstance(data, str) else json.dumps(data),
                                                     encoding="utf-8")

    def calls(self, scope):
        """One complete call per position of the task's facts, on the rule's own action."""
        return [{"key": p["key"], "action": p["rule_engine"]["action"], "confidence": 64, "rationale": "ok",
                 "rule_agreement": "agrees", "override_reason": ""} for p in self.facts(scope)["portfolio"]["positions"]]

    @staticmethod
    def rule_fired(p) -> bool:
        rule = p["rule_engine"]
        main = rule["reasons"][0] if rule["reasons"] else ""
        return rule["action"] != "HOLD" and "[V]" in main  # the same test as validate()

    def fired_position(self, scope):
        """Index of a position where a stated newsletter rule fired, or None."""
        for i, p in enumerate(self.facts(scope)["portfolio"]["positions"]):
            if self.rule_fired(p):
                return i
        return None

    def quiet_position(self, scope):
        """Index of a position where no stated newsletter rule fired."""
        for i, p in enumerate(self.facts(scope)["portfolio"]["positions"]):
            if not self.rule_fired(p):
                return i
        return 0

    def finish(self, out, minute=5):
        return Agent(self.cfg, self.store, self.market, self.pl, datetime(2026, 11, 5, 18, minute)).finish(out)

    def analysis_scopes(self) -> list[str]:
        return sorted(r[0] for r in self.store.db.execute("SELECT scope FROM analyses WHERE run_date=?", (DAY,)))

    def stored(self, scope):
        r = self.store.db.execute("SELECT data FROM analyses WHERE run_date=? AND scope=?", (DAY, scope)).fetchone()
        return json.loads(r[0]) if r else None

    def daily_md(self) -> str:
        return (self.cfg.reports_dir / "2026-11-05_daily-brief.md").read_text(encoding="utf-8")

    def write_config(self) -> Path:
        """A temp config.toml that points at the test's folders, for the cli commands."""
        p = Path(self.tmp.name) / "config.toml"
        p.write_text(f'[paths]\ndata_dir = "{self.cfg.data_dir}"\nreports_dir = "{self.cfg.reports_dir}"\n'
                     '[market]\nprovider = "csv"\nhistory_years = 3\n[ai]\nmode = "handoff"\n', encoding="utf-8")
        return p

    def test_finish_call_without_rationale_renders_rules_only(self):
        out = self.prepare_handoff()
        calls = self.calls("daily")
        del calls[0]["rationale"]
        self.write("daily", good_daily(position_calls=calls))
        res = self.finish(out)
        self.assertEqual(res["problems"], [
            "issue: no analysis file was written",
            "daily: analysis not used, the report is rules-only: position_calls[0].rationale is missing"])
        self.assertEqual(len(res["reports"]), 2)
        self.assertNotIn("Session headline", self.daily_md())
        self.assertIsNone(self.stored("daily"))
        self.assertIsNone(res["headline"])

    def test_finish_market_view_without_stance_renders_rules_only(self):
        out = self.prepare_handoff()
        no_stance = {"confidence": 50, "reasoning": "r"}
        self.write("issue", good_daily(market_view=no_stance, position_calls=self.calls("issue")))
        self.write("daily", good_daily(market_view=no_stance, position_calls=self.calls("daily")))
        res = self.finish(out)
        self.assertEqual(res["problems"], [
            "issue: analysis not used, the report is rules-only: market_view.stance is missing",
            "daily: analysis not used, the report is rules-only: market_view.stance is missing"])
        self.assertEqual(len(res["reports"]), 2)
        self.assertIsNone(res["headline"])
        self.assertEqual(self.analysis_scopes(), [])

    def test_finish_news_without_watch_for_renders_rules_only(self):
        out = self.prepare_handoff()
        news = [{"headline": "Zoll-Streit", "why_it_matters": "Kosten steigen"}]
        self.write("daily", good_daily(market_news=news, position_calls=self.calls("daily")))
        res = self.finish(out)
        self.assertIn("daily: analysis not used, the report is rules-only: market_news[0].watch_for is missing",
                      res["problems"])
        self.assertNotIn("Session headline", self.daily_md())
        self.assertIsNone(self.stored("daily"))

    # The daily brief's PDF takes about 15 s to lay out (weasyprint). These checks are about the analysis, so
    # their PDF step is stubbed; the PDF itself is covered by the run and brief tests.
    @mock.patch.object(agent_mod.brief, "render_pdf", return_value="skipped")
    def test_finish_rejects_bad_values_and_shapes(self, _pdf):
        out = self.prepare_handoff()
        i = self.quiet_position("daily")  # no stated rule fired here, so this call's missing action is the case

        def calls_with(index=0, **change):
            calls = self.calls("daily")
            calls[index].update(change)
            return calls

        def call_without(field):
            calls = self.calls("daily")
            del calls[i][field]
            return calls

        cases = [
            ("call without action", good_daily(position_calls=call_without("action")),
             f"position_calls[{i}].action is missing"),
            ("call without confidence", good_daily(position_calls=call_without("confidence")),
             f"position_calls[{i}].confidence is missing"),
            ("unknown action", good_daily(position_calls=calls_with(action="MAYBE")),
             "position_calls[0].action has a wrong type or value"),
            ("non-numeric confidence", good_daily(position_calls=calls_with(confidence="high")),
             "position_calls[0].confidence has a wrong type or value"),
            ("unknown market stance", good_daily(market_view={"stance": "bullish", "confidence": 50, "reasoning": "r"}),
             "market_view.stance has a wrong type or value"),
            ("position_calls not a list", good_daily(position_calls="x"), "position_calls is not a list"),
            ("a call that is not an object", good_daily(position_calls=["text"]), "position_calls[0] is not an object"),
            ("file not a JSON object", "[1, 2]", "the analysis file is not a JSON object"),
            ("file not JSON", "{", "analysis file invalid"),
        ]
        for name, data, fragment in cases:
            with self.subTest(name):
                self.write("daily", data)
                res = self.finish(out)
                daily = [p for p in res["problems"] if p.startswith("daily:")]
                self.assertEqual(len(daily), 1, res["problems"])
                self.assertIn(fragment, daily[0])
                self.assertIsNone(self.stored("daily"))
                self.assertNotIn("Session headline", self.daily_md())
                self.assertIsNone(res["headline"])

    def test_finish_bad_issue_analysis_keeps_daily(self):
        out = self.prepare_handoff()
        self.write("issue", good_daily(market_view={"confidence": 50, "reasoning": "r"},
                                       position_calls=self.calls("issue")))
        self.write("daily", good_daily(position_calls=self.calls("daily")))
        res = self.finish(out)
        self.assertEqual(res["problems"],
                         ["issue: analysis not used, the report is rules-only: market_view.stance is missing"])
        self.assertEqual(res["failed"], [])
        self.assertEqual(len(res["reports"]), 2)
        self.assertEqual(res["headline"], "Session headline")
        self.assertIn("Session headline", self.daily_md())
        self.assertEqual(self.stored("daily")["headline"], "Session headline")

    def test_finish_accepts_partial_but_valid_analysis(self):
        out = self.prepare_handoff()
        calls = self.calls("daily")
        j = self.fired_position("daily")  # a stated rule fired here: overriding it without a reason is flagged
        self.assertIsNotNone(j, "this fixture needs one position where a stated rule fired")
        a = next(i for i in range(len(calls)) if i != j)  # the alert goes to another position
        calls[a].update(action="WATCH", confidence="64", note="an extra field is ignored")
        calls[j].update(action="HOLD", override_reason="")
        calls.append({"key": "INVENTED", "action": "BUY", "confidence": 90, "rationale": "x",
                      "rule_agreement": "agrees", "override_reason": ""})
        # only the four top-level keys
        self.write("daily", {"headline": "Session headline", "summary": "s", "position_calls": calls,
                             "market_view": {"stance": "neutral", "confidence": "55", "reasoning": "r"}})
        res = self.finish(out)
        self.assertEqual(res["problems"], ["issue: no analysis file was written"])
        self.assertEqual(res["headline"], "Session headline")
        self.assertIn(f"{calls[a]['key']}: WATCH (64)", res["alerts"])
        stored = self.stored("daily")
        self.assertEqual(stored["headline"], "Session headline")
        by_key = {c["key"]: c for c in stored["position_calls"]}
        self.assertNotIn("INVENTED", by_key)
        self.assertEqual(by_key[calls[a]["key"]]["confidence"], 64)
        self.assertEqual(by_key[calls[j]["key"]]["override_reason"], "(no reason given)")
        self.assertIn("Session headline", self.daily_md())

    @mock.patch.object(agent_mod.brief, "render_pdf", return_value="skipped")
    def test_finish_rejected_analysis_keeps_the_stored_one(self, _pdf):
        out = self.prepare_handoff()
        self.write("daily", good_daily(position_calls=self.calls("daily")))
        self.finish(out)
        self.assertEqual(self.stored("daily")["headline"], "Session headline")
        out = self.prepare_handoff()  # the same date again, with an analysis that fails the checks
        self.write("daily", good_daily(headline="Rejected headline", position_calls=[{"key": "X"}]))
        res = self.finish(out, minute=10)
        self.assertIn("daily: analysis not used, the report is rules-only", " ".join(res["problems"]))
        self.assertEqual(self.stored("daily")["headline"], "Session headline")

    def test_finish_stores_no_analysis_when_render_fails(self):
        out = self.prepare_handoff()
        self.write("issue", good_daily(position_calls=self.calls("issue")))
        self.write("daily", good_daily(position_calls=self.calls("daily")))
        with mock.patch.object(agent_mod.brief, "render", side_effect=RuntimeError("render broke")), \
             mock.patch.object(agent_mod.weekly, "render_issue", side_effect=RuntimeError("render broke")):
            res = self.finish(out)
        self.assertEqual(res["failed"], ["issue", "daily"])
        self.assertEqual(res["reports"], [])
        self.assertEqual(res["problems"], ["issue: report not written: RuntimeError: render broke",
                                           "daily: report not written: RuntimeError: render broke"])
        self.assertIsNone(res["headline"])
        self.assertEqual(res["alerts"], [])
        self.assertEqual(self.analysis_scopes(), [])

    def test_finish_runs_next_task_after_a_task_fails(self):
        out = self.prepare_handoff()
        self.write("issue", good_daily(position_calls=self.calls("issue")))
        self.write("daily", good_daily(position_calls=self.calls("daily")))
        with mock.patch.object(agent_mod.weekly, "render_issue", side_effect=RuntimeError("render broke")):
            res = self.finish(out)
        self.assertEqual(res["failed"], ["issue"])
        self.assertEqual([Path(p).name for p in res["reports"]], ["2026-11-05_daily-brief.html"])
        self.assertEqual(res["problems"], ["issue: report not written: RuntimeError: render broke"])
        self.assertEqual(res["headline"], "Session headline")
        self.assertEqual(self.analysis_scopes(), ["daily"])

    @mock.patch.object(agent_mod.brief, "render_pdf", return_value="skipped")
    def test_finish_command_exits_non_zero_when_a_report_fails(self, _pdf):
        out = self.prepare_handoff()
        self.write("issue", good_daily(position_calls=self.calls("issue")))
        self.write("daily", good_daily(position_calls=self.calls("daily")))
        out_buf, err = io.StringIO(), io.StringIO()
        with mock.patch.object(agent_mod.weekly, "render_issue", side_effect=RuntimeError("render broke")), \
             mock.patch.object(cli, "datetime") as fake_dt, redirect_stdout(out_buf), redirect_stderr(err):
            fake_dt.now.return_value = datetime(2026, 11, 5, 18, 5)
            code = cli.main(["--config", str(self.write_config()), "finish", "--out", str(out)])
        self.assertEqual(code, 1)
        self.assertIn("report not written for: issue", err.getvalue())
        self.assertEqual(self.analysis_scopes(), ["daily"])

    def test_finish_null_sections_are_absent_not_a_crash(self):
        out = self.prepare_handoff()
        self.write("issue", good_daily(position_calls=self.calls("issue"), market_news=None, risks=None,
                                       questions_for_user=None, newsletter_picks=None, new_ideas=None,
                                       newsletter_summary=None, company_profiles=None))
        self.write("daily", good_daily(position_calls=self.calls("daily"), market_news=None,
                                       newsletter_picks=None, new_ideas=None))
        res = self.finish(out)
        self.assertEqual(res["problems"], [])
        self.assertEqual(len(res["reports"]), 2)
        self.assertEqual(res["headline"], "Session headline")
        self.assertIn("Session headline", self.daily_md())
        self.assertEqual(self.analysis_scopes(), ["daily", "issue:2026-22"])

    def test_finish_store_failure_in_issue_still_writes_the_daily_report(self):
        out = self.prepare_handoff()
        self.write("issue", good_daily(position_calls=self.calls("issue")))
        self.write("daily", good_daily(position_calls=self.calls("daily")))
        real_write = Store._write_suggestions

        def fail_only_the_issue(run_date, scope, items):  # the daily task writes suggestions too, and must not fail
            if scope.startswith("issue:"):
                raise RuntimeError("stopped")
            return real_write(self.store, run_date, scope, items)

        with mock.patch.object(Store, "_write_suggestions", side_effect=fail_only_the_issue), \
             self.assertRaises(RuntimeError):
            self.finish(out)
        self.assertTrue((self.cfg.reports_dir / "2026-11-05_daily-brief.html").exists())
        self.assertEqual(self.analysis_scopes(), ["daily"])  # the issue's write was rolled back
        self.assertEqual(self.stored("daily")["headline"], "Session headline")

    def test_finish_numeric_string_confidence_keeps_its_value(self):
        out = self.prepare_handoff()
        calls = self.calls("daily")
        for c in calls:
            c["confidence"] = "64.5"
        self.write("daily", good_daily(position_calls=calls))
        self.finish(out)
        self.assertEqual({c["confidence"] for c in self.stored("daily")["position_calls"]}, {64})

    def test_finish_upload_failure_keeps_the_stored_analyses(self):
        out = self.prepare_handoff()
        self.write("issue", good_daily(position_calls=self.calls("issue")))
        self.write("daily", good_daily(position_calls=self.calls("daily")))
        with mock.patch.object(self.pl, "upload_document", side_effect=RuntimeError("upload down")):
            res = self.finish(out)
        self.assertEqual(res["failed"], [])
        self.assertEqual(self.analysis_scopes(), ["daily", "issue:2026-22"])
        self.assertEqual(self.stored("daily")["headline"], "Session headline")

    def test_prepare_skips_incomplete_stored_call(self):
        out = self.prepare_handoff()
        keys = [p["key"] for p in self.facts("daily")["portfolio"]["positions"]]
        # stored before the checks existed: the first call has no action
        old = Analysis(good_daily(position_calls=[{"key": keys[0], "confidence": 60, "rationale": "r"},
                                                  {"key": keys[1], "action": "WATCH", "confidence": 55,
                                                   "rationale": "r"}]), "old-model", {}, [])
        self.store.save_analysis("2026-11-04", "daily", old, "2026-11-04T18:00:00")
        self.prepare_handoff()  # must not fail on the incomplete call
        previous = self.facts("daily").get("previous_calls", {})
        self.assertNotIn(keys[0], previous)
        self.assertEqual(previous.get(keys[1]), "WATCH 55")
        out_buf, err = io.StringIO(), io.StringIO()
        with mock.patch.dict(marketdata.RATE_SOURCES, rates()), \
             mock.patch.object(agent_mod, "parse_pdf", return_value=issue()), \
             mock.patch.object(cli, "datetime") as fake_dt, redirect_stdout(out_buf), redirect_stderr(err):
            fake_dt.now.return_value = datetime(2026, 11, 5, 18, 0)
            code = cli.main(["--config", str(self.write_config()), "run", "--json"])
        self.assertEqual(code, 0, err.getvalue())
        alerts = json.loads(out_buf.getvalue())["alerts"]
        self.assertIn(f"{keys[1]}: WATCH (55)", alerts)
        self.assertFalse(any(a.startswith(f"{keys[0]}:") for a in alerts))

    def _weekly_ai_line(self) -> str:
        page = (self.cfg.reports_dir / "2026-22_newsletter-report.html").read_text(encoding="utf-8")
        m = re.search(r"<p class='note'>(AI: [^<]*)</p>", page)
        self.assertIsNotNone(m, "AI note line missing from weekly HTML")
        return html_mod.unescape(m.group(1))

    def test_finish_ai_line_with_guardrail_notes_has_no_tokens(self):
        out = self.prepare_handoff()
        calls = self.calls("issue") + [{"key": "INVENTED-KEY", "action": "BUY", "confidence": 80,
                                        "rationale": "x", "rule_agreement": "agrees", "override_reason": ""}]
        self.write("issue", good_daily(position_calls=calls))
        self.write("daily", good_daily(position_calls=self.calls("daily")))
        self.finish(out)
        line = self._weekly_ai_line()
        self.assertTrue(line.startswith("AI: claude-code-session · guardrail notes: "), line)
        self.assertIn("INVENTED-KEY", line)
        # the token-count parts ("tokens in N", " / out N") and the old "None" and "cached" words are not in the line;
        # a bare "out" would also match a guardrail note with a word like "without", so it is not checked alone
        for bad in ("tokens in", " / out ", "None", "cached"):
            self.assertNotIn(bad, line)

    def test_finish_ai_line_without_guardrail_notes_is_just_model(self):
        out = self.prepare_handoff()
        self.write("issue", good_daily(position_calls=self.calls("issue")))
        self.write("daily", good_daily(position_calls=self.calls("daily")))
        self.finish(out)
        self.assertEqual(self._weekly_ai_line(), "AI: claude-code-session")


class WeeklyAiLineTests(unittest.TestCase):
    """#195: API-mode usage variants on the weekly appendix AI line."""

    def _line(self, usage, warnings=()):
        note = weekly._ai_note(Analysis({"headline": "h"}, "claude-test", usage, list(warnings)))
        m = re.fullmatch(r"<p class='note'>(.*)</p>", note)
        self.assertIsNotNone(m, note)
        return html_mod.unescape(m.group(1))

    def test_all_counts_with_zero_cache_prints_cache_zero(self):
        line = self._line({"input_tokens": 1000, "cache_read_input_tokens": 0, "output_tokens": 200})
        self.assertEqual(line, "AI: claude-test · tokens in 1000 (cached 0) / out 200")

    def test_missing_cache_count_omits_cached_part(self):
        line = self._line({"input_tokens": 1000, "output_tokens": 200}, warnings=["note one"])
        self.assertEqual(line, "AI: claude-test · tokens in 1000 / out 200 · guardrail notes: note one")

    def test_missing_output_count_omits_tokens_part(self):
        line = self._line({"input_tokens": 1000, "cache_read_input_tokens": 50}, warnings=["note one"])
        self.assertEqual(line, "AI: claude-test · guardrail notes: note one")


class HandoffFolderChecks(AgentFixture):
    """`prepare` removes only the hand-off's own file names from `--out` (#188). Folders, other files and links
    to files elsewhere are left alone. Generated data only, as in HandoffChecks."""

    def out_dir(self) -> Path:
        out = self.cfg.data_dir / "handoff"
        out.mkdir(parents=True, exist_ok=True)
        return out

    def prepare_in(self, out: Path, day: int = 5) -> dict:
        self.cfg.ai_mode = "handoff"
        with mock.patch.dict(marketdata.RATE_SOURCES, rates()), \
             mock.patch.object(agent_mod, "parse_pdf", return_value=issue()):
            return Agent(self.cfg, self.store, self.market, self.pl, datetime(2026, 11, day, 18, 0)).prepare(out)

    def finish_in(self, out: Path) -> dict:
        return Agent(self.cfg, self.store, self.market, self.pl, datetime(2026, 11, 5, 18, 5)).finish(out)

    def test_subfolders_are_left_alone_and_prepare_completes(self):
        out = self.out_dir()
        (out / "filled" / "inner").mkdir(parents=True)
        (out / "filled" / "inner" / "prompt.md").write_text("keep", encoding="utf-8")
        (out / "empty").mkdir()
        (out / "issue-2026-01_facts.json").mkdir()
        (out / "issue-2026-01_facts.json" / "x.txt").write_text("keep", encoding="utf-8")
        (out / "daily_analysis.json").mkdir()  # a folder with a listed name is never removed either
        (out / "daily_analysis.json" / "daily_analysis.json").write_text("keep", encoding="utf-8")
        man = self.prepare_in(out)
        self.assertEqual([t["scope"] for t in man["tasks"]], ["issue", "daily"])
        self.assertTrue((out / "prompt.md").is_file())
        self.assertEqual((out / "filled" / "inner" / "prompt.md").read_text(encoding="utf-8"), "keep")
        self.assertTrue((out / "empty").is_dir())
        self.assertEqual((out / "issue-2026-01_facts.json" / "x.txt").read_text(encoding="utf-8"), "keep")
        self.assertEqual((out / "daily_analysis.json" / "daily_analysis.json").read_text(encoding="utf-8"), "keep")

    def test_files_with_other_names_are_unchanged(self):
        out = self.out_dir()
        others = {"notes.txt": "n", ".hidden": "h", "my_analysis.json": "m", "data_facts.json": "d",
                  "daily_analysis.json.bak": "b", "agent.db": "not a database"}
        for name, text in others.items():
            (out / name).write_text(text, encoding="utf-8")
        self.prepare_in(out)
        for name, text in others.items():
            with self.subTest(name=name):
                self.assertEqual((out / name).read_text(encoding="utf-8"), text)

    def test_listed_files_of_an_earlier_run_are_replaced_or_removed(self):
        out = self.out_dir()
        marker = "OLD-RUN-MARKER"
        listed = ["manifest.json", "prompt.md", "schema.json", "daily_facts.json", "daily_analysis.json",
                  "issue-2026-01_facts.json", "issue-2026-01_analysis.json", "issue-2026-01_newsletter.txt"]
        for name in listed:
            (out / name).write_text(marker, encoding="utf-8")
        self.prepare_in(out)
        for p in out.iterdir():
            if p.is_file():
                with self.subTest(name=p.name):
                    self.assertNotIn(marker, p.read_text(encoding="utf-8"))
        for gone in ["issue-2026-01_facts.json", "issue-2026-01_analysis.json", "issue-2026-01_newsletter.txt",
                     "daily_analysis.json"]:
            with self.subTest(gone=gone):
                self.assertFalse((out / gone).exists())

    def test_old_analysis_is_removed_so_finish_does_not_publish_it(self):
        out = self.out_dir()
        (out / "daily_analysis.json").write_text(json.dumps(good_daily(headline="OLD-HEADLINE-XYZ")),
                                                 encoding="utf-8")
        self.prepare_in(out)
        res = self.finish_in(out)
        self.assertIn("daily: no analysis file was written", res["problems"])
        self.assertNotIn("OLD-HEADLINE-XYZ", (self.cfg.reports_dir / "2026-11-05_daily-brief.md").read_text(
            encoding="utf-8"))

    def test_link_with_a_listed_name_is_removed_and_its_target_is_untouched(self):
        out = self.out_dir()
        target = self.cfg.data_dir / "target.txt"
        target.write_text("TARGET", encoding="utf-8")
        try:
            (out / "prompt.md").symlink_to(target)
        except (OSError, NotImplementedError):
            self.skipTest("symbolic links are not available here")
        self.prepare_in(out)
        self.assertEqual(target.read_text(encoding="utf-8"), "TARGET")
        self.assertFalse((out / "prompt.md").is_symlink())
        self.assertIn("You are the analyst", (out / "prompt.md").read_text(encoding="utf-8"))


class GermanReports(AgentFixture):
    def test_german_pdfs_markdown_and_prompt(self):
        import subprocess
        from boersen_agent import i18n
        self.cfg.report_language = "de"
        ai = FakeAI()
        try:
            paths = self.run_agent(ai)
        finally:
            i18n.set_lang("en")
        def normalized(path):
            # the brief's eyebrow is set in uppercase with letter-spacing, so compare case- and space-insensitively
            if path.suffix == ".html":  # the daily brief is an HTML page now; print it to see its text
                pdf = path.with_suffix(".printed.pdf")
                brief.write_pdf(path, pdf)
                path = pdf
            text = subprocess.run(["pdftotext", str(path), "-"], capture_output=True, text=True).stdout
            return "".join(text.split()).upper()
        text = normalized(paths[1])
        for word in ("TAGESBRIEF", "POSITIONEN", "VERKAUFEN", "AKTIENQUOTE", "MARKTLAGE"):
            self.assertIn(word, text)
        self.assertNotIn("YOURPOSITIONS", text)
        issue_text = normalized(paths[0])
        self.assertIn("EMPFEHLUNGENDERAUSGABE,GEPRÜFT", issue_text)
        md = (self.cfg.reports_dir / "2026-11-05_daily-brief.md").read_text()
        self.assertIn("## KI-Analyse", md)
        self.assertIn("**Test headline**", md)
        self.assertIn("test rationale for Testwerk", md)
        self.assertIn("German (Deutsch)", ai.requests[0]["system"][0]["text"])


def _section(html: str, heading: str) -> str:
    """The part of a report that starts at its heading and ends at the next <h2> (or the end)."""
    start = html.index(heading)
    end = html.find("<h2", start + len(heading))
    return html[start:] if end < 0 else html[start:end]


class NewsFieldsAI(FakeAI):
    """FakeAI whose market news has an empty item, spaces-only fields and a filled item (#192)."""
    NEWS = [{"headline": "Empty news", "why_it_matters": "", "watch_for": ""},
            {"headline": "Spaces news", "why_it_matters": "   ", "watch_for": "Monday open"},
            {"headline": "Blank watch", "why_it_matters": "Explains blank watch.", "watch_for": "  "},
            {"headline": "Filled news", "why_it_matters": "Explains it.", "watch_for": "Friday close"}]

    @contextmanager
    def _stream(self, **kw):
        with super()._stream(**kw) as stream:
            msg = stream.get_final_message()
            data = json.loads(msg.content[0].text)
            data["market_news"] = self.NEWS
            msg.content[0].text = json.dumps(data)
            yield stream


class EmptyNewsLineReportTests(AgentFixture):
    """Market news with empty or spaces-only lines in the daily brief and the weekly report (#192)."""

    def test_run_without_analysis_shows_only_the_title_and_no_arrow(self):
        with mock.patch.dict("os.environ", {}, clear=True):
            self.run_agent(ai=None)
        html = (self.cfg.reports_dir / "2026-11-05_daily-brief.html").read_text()
        section = _section(html, "What to watch today")
        self.assertIn("No market news in this run", section)
        self.assertNotIn("→", section)
        self.assertNotRegex(section, r"<div[^>]*>\s*</div>")

    def test_german_run_without_analysis_shows_only_the_german_title(self):
        self.cfg.report_language = "de"
        try:
            with mock.patch.dict("os.environ", {}, clear=True):
                self.run_agent(ai=None)
        finally:
            i18n.set_lang("en")
        html = (self.cfg.reports_dir / "2026-11-05_daily-brief.html").read_text()
        section = _section(html, "Was heute zu beobachten ist")
        self.assertIn("Keine Marktnachrichten in diesem Lauf", section)
        self.assertNotIn("→", section)
        self.assertNotRegex(section, r"<div[^>]*>\s*</div>")

    def test_daily_brief_and_weekly_report_print_only_the_lines_that_have_text(self):
        self.run_agent(NewsFieldsAI())
        daily = (self.cfg.reports_dir / "2026-11-05_daily-brief.html").read_text()
        section = _section(daily, "What to watch today")
        for title in ("Empty news", "Spaces news", "Blank watch", "Filled news"):
            self.assertIn(title, section)
        self.assertIn("Explains it.", section)
        self.assertIn("Explains blank watch.", section)
        self.assertIn("→ Friday close", section)
        self.assertIn("→ Monday open", section)
        self.assertEqual(section.count("→"), 2)  # Empty news has no arrow; Blank watch has a blank watch-for
        self.assertNotRegex(section, r"<div[^>]*>\s*</div>")

        weekly_html = (self.cfg.reports_dir / "2026-22_newsletter-report.html").read_text()
        news = _section(weekly_html, "Market news: what to watch")
        for title in ("Empty news", "Spaces news", "Blank watch", "Filled news"):
            self.assertIn(title, news)
        self.assertIn("Explains it.", news)
        self.assertIn("Explains blank watch.", news)
        self.assertIn("→ Friday close", news)
        self.assertIn("→ Monday open", news)
        self.assertEqual(news.count("→"), 2)
        self.assertEqual(news.count("class='nb'"), 2)  # Spaces news has no explanation line
        self.assertNotRegex(news, r"<div[^>]*>\s*</div>")


TESTWERK_ISIN, BEISPIEL_ISIN ="CH0000000017", "US0000000009"  # the two holdings of the AgentFixture portfolio


def _issue_marking(marks: dict) -> Issue:
    """issue() with the Dispo mark of some rows changed: marks maps an ISIN to "K", "H" or "V"; None takes the row off
    the list (#183)."""
    base = issue()
    base.dispo = [dict(row, rec=marks[row["isin"]]) if marks.get(row["isin"]) else row
                  for row in base.dispo if marks.get(row["isin"], row["rec"]) is not None]
    return base


def _newsletter_cell(word: str, code: str, detail: str | None = None) -> str:
    """The "Newsletter" cell as the report writes it: the word in the colour of REC_TAG for the mark; with `detail`
    a second, muted line under it (#199)."""
    cell = f"<span style='color:{weekly.REC_TAG[code][1]};font-weight:600'>{word}</span>"
    if detail:
        cell += f"<br><span style='color:{weekly.MUTED};font-size:9.5px'>{detail}</span>"
    return cell


def _portfolio_newsletter_cells(page: str) -> dict:
    """Security name -> "Newsletter" cell (HTML) of "Your portfolio against this issue" in an issue report (#183)."""
    heading = f"<h2[^>]*>(?:{re.escape(i18n.DE['Your portfolio against this issue'])}|" \
              f"{re.escape('Your portfolio against this issue')})</h2>"
    m = re.search(heading + r"(.*?)(?=<h2|\Z)", page, re.S)
    if not m:
        raise AssertionError("the issue report has no portfolio table")
    cells = {}
    for row in re.findall(r"<tr>(.*?)</tr>", m.group(1), re.S):
        tds = re.findall(r"<td>(.*?)</td>", row, re.S)
        if len(tds) == 5:  # Security, AI call, Rules, Newsletter, Rationale
            cells[re.sub(r"<[^>]+>", "", tds[0])] = tds[3]
    return cells


class NewsletterColumnTests(AgentFixture):
    """#183: the "Newsletter" column of "Your portfolio against this issue" shows the holding's K / H / V mark from the
    issue's Dispo list, in the word and colour of "Newsletter recommendations, checked". A holding that is not on the
    list keeps a dash. Generated data only."""

    def report(self, issue_obj, ai=None, language="en") -> str:
        """Runs the agent on issue_obj and returns the HTML of the issue report."""
        self.cfg.report_language = language
        try:
            with mock.patch.dict(marketdata.RATE_SOURCES, rates()), \
                 mock.patch.object(agent_mod, "parse_pdf", return_value=issue_obj):
                paths = Agent(self.cfg, self.store, self.market, self.pl, datetime(2026, 11, 5, 18, 0),
                              ai_client=ai).run()
        finally:
            i18n.set_lang("en")
        return paths[0].with_suffix(".html").read_text()

    def test_rules_only_run_shows_buy_for_k_and_hold_for_h(self):
        cells = _portfolio_newsletter_cells(self.report(_issue_marking({})))
        self.assertEqual(cells, {nice_name("Testwerk"): _newsletter_cell("BUY", "K", "K · RS rank 3"),
                                 nice_name("Beispiel Corp"): _newsletter_cell("HOLD", "H", "H · RS rank 4")})

    def test_v_mark_shows_sell_next_to_the_ai_call_of_the_same_row(self):
        page = self.report(_issue_marking({BEISPIEL_ISIN: "V"}), ai=FakeAI())
        cells = _portfolio_newsletter_cells(page)
        self.assertEqual(cells, {nice_name("Testwerk"): _newsletter_cell("BUY", "K", "K · RS rank 3"),
                                 nice_name("Beispiel Corp"): _newsletter_cell("SELL", "V", "V · RS rank 4")})

    def test_holding_not_on_the_list_keeps_a_dash_with_ai(self):
        cells = _portfolio_newsletter_cells(self.report(_issue_marking({BEISPIEL_ISIN: None}), ai=FakeAI()))
        self.assertEqual(cells, {nice_name("Testwerk"): _newsletter_cell("BUY", "K", "K · RS rank 3"),
                                 nice_name("Beispiel Corp"): "–"})

    def test_german_rules_only_run_shows_kaufen_and_verkaufen(self):
        page = self.report(_issue_marking({BEISPIEL_ISIN: "V"}), language="de")
        cells = _portfolio_newsletter_cells(page)
        self.assertEqual(cells, {nice_name("Testwerk"): _newsletter_cell("KAUFEN", "K", "K · RS-Rang 3"),
                                 nice_name("Beispiel Corp"): _newsletter_cell("VERKAUFEN", "V", "V · RS-Rang 4")})


class WeeklyNewsletterCellTests(NewsletterColumnTests):
    """#199: under the BUY / HOLD / SELL word the "Newsletter" cell of the portfolio table shows a second, muted line
    `<letter> · RS rank <n>` (German `RS-Rang`), n = the holding's rank in the whole stock list. A marked holding
    without a match in that list shows the letter alone; an unmarked one shows only a dash. The "Newsletter" column of
    "Newsletter recommendations, checked" is unchanged. Generated data only."""

    def check_cell(self, language, mark, word, rank_word, n):
        cells = _portfolio_newsletter_cells(self.report(_issue_marking({TESTWERK_ISIN: mark}), language=language))
        self.assertEqual(cells[nice_name("Testwerk")], _newsletter_cell(word, mark, f"{mark} · {rank_word} {n}"))

    def test_k_first_line_and_rank_line(self):
        self.check_cell("en", "K", "BUY", "RS rank", 3)

    def test_h_first_line_and_rank_line(self):
        self.check_cell("en", "H", "HOLD", "RS rank", 3)

    def test_v_first_line_and_rank_line(self):
        self.check_cell("en", "V", "SELL", "RS rank", 3)

    def test_german_k_line_has_rs_rang(self):
        self.check_cell("de", "K", "KAUFEN", "RS-Rang", 3)

    def test_german_h_line_has_rs_rang(self):
        self.check_cell("de", "H", "HALTEN", "RS-Rang", 3)

    def test_german_v_line_has_rs_rang(self):
        self.check_cell("de", "V", "VERKAUFEN", "RS-Rang", 3)

    def test_marked_holding_without_a_match_in_the_stock_list_shows_the_letter_alone(self):
        iss = _issue_marking({})
        iss.universe = [r for r in iss.universe if r["name"] != "Beispiel Corp"]
        cells = _portfolio_newsletter_cells(self.report(iss))
        self.assertEqual(cells[nice_name("Beispiel Corp")], _newsletter_cell("HOLD", "H", "H"))

    def test_unmarked_holding_shows_only_a_dash(self):
        cells = _portfolio_newsletter_cells(self.report(_issue_marking({BEISPIEL_ISIN: None})))
        self.assertEqual(cells[nice_name("Beispiel Corp")], "–")

    def test_the_second_line_is_muted_and_smaller_than_the_first(self):
        cell = _portfolio_newsletter_cells(self.report(_issue_marking({})))[nice_name("Testwerk")]
        self.assertIn(f"color:{weekly.MUTED};font-size:9.5px", cell)
        self.assertTrue(cell.startswith(f"<span style='color:{weekly.REC_TAG['K'][1]};font-weight:600'>BUY</span>"))

    def test_the_picks_table_newsletter_column_is_unchanged(self):
        iss = _issue_marking({})
        iss.dispo.append({"isin": "DE0000000001", "name": "Fremd AG", "list": "DE", "sector": "Pharma",
                          "rec_date": "2026-01-16", "rec_price": 100.0, "price_today": 60.0, "kgv": 20.0,
                          "stop_9m": 90.0, "rec": "V", "new": False})
        iss.universe.append({"list": "DE", "list_rank": 9, "name": "Fremd AG", "rs": 90.0, "ht": "T", "kuv": 1.0,
                             "kbv": 2.0})
        page = self.report(iss)
        h = re.search(r"<h2[^>]*>Newsletter recommendations, checked</h2>(.*?)(?=<h2|\Z)", page, re.S)
        self.assertTrue(h, "the report has the picks table")
        cells = [re.findall(r"<td>(.*?)</td>", r, re.S) for r in re.findall(r"<tr>(.*?)</tr>", h.group(1), re.S)]
        cells = [c[3] for c in cells if len(c) == 5]
        self.assertEqual(len(cells), 1)
        self.assertTrue(cells[0].startswith(f"<span style='color:{weekly.REC_TAG['V'][1]};font-weight:600'>SELL</span>"
                                            "<br><span style='color:"), cells[0])
        self.assertNotIn("RS rank", cells[0])
        self.assertNotIn("9.5px", cells[0])


def _issue_gesamt(gesamt: dict | None) -> Issue:
    """issue() with the Gesamtsystem entry of its dashboard replaced (#184). None removes the entry, as
    newsletter.parse_dashboard does when no score can be read from the issue."""
    base = issue()
    dash = dict(base.dashboard)
    if gesamt is None:
        dash.pop("gesamt", None)
    else:
        dash["gesamt"] = gesamt
    base.dashboard = dash
    return base


def _gesamt_tile(page: str) -> tuple[str, str, str]:
    """(value, line below, colour) of the "Gesamtsystem" tile of an issue report (#184)."""
    m = re.search(r"<div class='kpi'><div class='kl'>Gesamtsystem</div>"
                  r"<div class='kv' style='color:([^']+)'>(.*?)</div><div class='ks'>(.*?)</div></div>", page)
    if not m:
        raise AssertionError("the issue report has no Gesamtsystem tile")
    return m.group(2), m.group(3), m.group(1)


class GesamtsystemTileTests(AgentFixture):
    """#184: with no Gesamtsystem score read from the issue the tile shows a dash, "unknown" (German "unbekannt") and
    the neutral colour, never "negative". With a score the tile is unchanged. Generated data only."""

    def build(self, issue_obj, language="en"):
        """Runs the agent on issue_obj (rules only) and returns the report paths: the PDF first, then the HTML."""
        self.cfg.report_language = language
        try:
            with mock.patch.dict(marketdata.RATE_SOURCES, rates()), \
                 mock.patch.object(agent_mod, "parse_pdf", return_value=issue_obj):
                return Agent(self.cfg, self.store, self.market, self.pl, datetime(2026, 11, 5, 18, 0)).run()
        finally:
            i18n.set_lang("en")

    def html(self, paths) -> str:
        return paths[0].with_suffix(".html").read_text(encoding="utf-8")

    def build_live(self, issue_obj, live, language="en"):
        """Like build(), with the live Gesamtsystem score of the generated market state replaced by `live` (#199)."""
        real = agent_mod.compute_market

        def patched(*args, **kwargs):
            return dataclasses.replace(real(*args, **kwargs), gesamt_score=live)

        with mock.patch.object(agent_mod, "compute_market", side_effect=patched):
            return self.build(issue_obj, language)

    def test_missing_score_shows_a_dash_unknown_and_the_neutral_colour(self):
        paths = self.build_live(_issue_gesamt(None), None)
        self.assertEqual(_gesamt_tile(self.html(paths)), ("–", "unknown · live ?", weekly.INK))
        self.assertGreater(paths[0].stat().st_size, 0, "the PDF is written")

    def test_german_missing_score_shows_unbekannt(self):
        paths = self.build_live(_issue_gesamt(None), None, language="de")
        self.assertEqual(_gesamt_tile(self.html(paths)), ("–", "unbekannt · aktuell ?", weekly.INK))
        self.assertGreater(paths[0].stat().st_size, 0, "the PDF is written")

    def test_missing_printed_score_with_a_live_score_keeps_unknown(self):  # #199
        paths = self.build_live(_issue_gesamt(None), (2, 3))
        self.assertEqual(_gesamt_tile(self.html(paths)), ("–", "unknown · live 2:3", weekly.INK))

    def test_german_missing_printed_score_with_a_live_score_keeps_unbekannt(self):  # #199
        paths = self.build_live(_issue_gesamt(None), (2, 3), language="de")
        self.assertEqual(_gesamt_tile(self.html(paths)), ("–", "unbekannt · aktuell 2:3", weekly.INK))

    def test_score_with_the_first_number_larger_is_positive_and_green(self):
        paths = self.build_live(_issue_gesamt({"positive": True, "score": [2, 1]}), (2, 3))
        self.assertEqual(_gesamt_tile(self.html(paths)), ("2:1", "positive · live 2:3", weekly.GREEN))

    def test_score_with_the_first_number_smaller_is_negative_and_red(self):
        paths = self.build_live(_issue_gesamt({"positive": False, "score": [1, 2]}), None)
        self.assertEqual(_gesamt_tile(self.html(paths)), ("1:2", "negative · live ?", weekly.RED))

    def test_the_live_score_differs_from_the_printed_one_and_the_value_and_colour_stay_the_printed_ones(self):  # #199
        paths = self.build_live(_issue_gesamt({"positive": True, "score": [3, 1]}), (1, 4))
        self.assertEqual(_gesamt_tile(self.html(paths)), ("3:1", "positive · live 1:4", weekly.GREEN))

    def test_german_live_score_differs_from_the_printed_one(self):  # #199
        paths = self.build_live(_issue_gesamt({"positive": False, "score": [1, 3]}), (4, 1), language="de")
        self.assertEqual(_gesamt_tile(self.html(paths)), ("1:3", "negativ · aktuell 4:1", weekly.RED))

    def test_no_german_word_in_the_english_tile(self):  # #199
        line = _gesamt_tile(self.html(self.build_live(_issue_gesamt({"positive": True, "score": [2, 1]}), (2, 1))))[1]
        self.assertNotIn("aktuell", line)


class NewsletterReportPathTests(AgentFixture):
    """#233 on generated data: a new newsletter report has no file: picture and no img tag. A failed chart names its
    file in the report, and the web view serves that text without the server's folder."""

    def test_new_newsletter_report_has_no_file_address_and_no_img_tag(self):
        self.run_agent(FakeAI())
        page = (self.cfg.reports_dir / "2026-22_newsletter-report.html").read_text(encoding="utf-8")
        self.assertIsNone(re.search(r"(?<![A-Za-z])file:", page))
        self.assertNotIn("<img", page)

    def test_chart_error_names_the_file_but_the_web_view_hides_the_folder(self):
        missing = self.cfg.reports_dir / ".charts" / "allocation_missing.png"
        with mock.patch.object(agent_mod.charts, "allocation", side_effect=FileNotFoundError(str(missing))):
            self.run_agent(FakeAI())
        disk = (self.cfg.reports_dir / "2026-22_newsletter-report.html").read_text(encoding="utf-8")
        self.assertIn(str(missing), disk)  # the file on disk is not rewritten
        client = TestClient(ws.make_app(Path(self.tmp.name)))
        self.assertEqual(client.post("/api/login", json={"password": ws.PASSWORD}).status_code, 200)
        r = client.get("/api/reports/2026-22_newsletter-report.html")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertIn("allocation_missing.png", r.text)
        self.assertNotIn(str(self.cfg.reports_dir), r.text)
        self.assertNotIn(str(self.cfg.data_dir), r.text)


class WebSettingsOverride(unittest.TestCase):
    """#68 end to end on generated data: the web settings file changes the next run, and only the next run."""

    setUp, tearDown, run_agent = AgentEndToEnd.setUp, AgentEndToEnd.tearDown, AgentEndToEnd.run_agent

    def test_german_and_a_changed_market_item_apply_on_the_next_run(self):
        import subprocess
        from boersen_agent import i18n, settings_override
        self.run_agent(FakeAI(), day=5)  # before the change: English
        old_daily = (self.cfg.reports_dir / "2026-11-05_daily-brief.md").read_bytes()
        settings_override.save(settings_override.path_for(self.cfg.data_dir), {
            "report.language": "de",
            "brief.market_items": [{"label": "EUR/CHF", "symbol": "EURCHF=X", "kind": "fx"}],
        })
        self.cfg = config.apply_web_settings(self.cfg)
        self.assertEqual(self.cfg.report_language, "de")
        try:
            paths = self.run_agent(FakeAI(), day=6)  # the next run
        finally:
            i18n.set_lang("en")
        self.assertEqual(paths[-1].name, "2026-11-06_daily-brief.html")
        html = paths[-1].read_text(encoding="utf-8")
        self.assertIn("EUR/CHF", html)
        self.assertNotIn("S&P 500", html)
        self.assertIn("TAGESBRIEF", html.upper())
        # the report written before the change is untouched
        self.assertEqual((self.cfg.reports_dir / "2026-11-05_daily-brief.md").read_bytes(), old_daily)


class UnknownStopDistance(unittest.TestCase):
    """A holding with too little price history has no distance to the stop: stored as null, printed as a dash."""

    setUp, tearDown, run_agent = AgentEndToEnd.setUp, AgentEndToEnd.tearDown, AgentEndToEnd.run_agent

    def test_unknown_distance_is_stored_as_null_and_printed_as_a_dash(self):
        write_csv(self.cfg.data_dir / "csv", "BSP", back_series(20, lambda i: 60))
        self.cfg.email_enabled, self.cfg.email_daily_format = True, "html"
        with mock.patch.multiple(agent_mod.mailer, send_report=mock.DEFAULT, send_html=mock.DEFAULT):
            paths = self.run_agent(FakeAI())

        cards = {it["key"]: it["data"] for it in self.store.chart_inputs("2026-11-05", "daily")
                 if it["kind"] == "brief_action"}
        card = cards["US0000000009"]
        self.assertEqual(card["caption"], "No live price")
        self.assertIsNone(card["above_stop_pct"])

        stem = self.cfg.reports_dir / "2026-11-05_daily-brief"
        for html, shown in ((Path(f"{stem}.html"), r"Above stop</span><span [^>]*>–</span>"),
                            (Path(f"{stem}-email.html"), r"Above stop</td><td [^>]*>–</td>")):
            text = html.read_text(encoding="utf-8")
            self.assertRegex(text, shown, html.name)
            self.assertNotIn("+0%", text, html.name)
        self.assertEqual(paths[-1].name, "2026-11-05_daily-brief.html")

        client = TestClient(ws.make_app(Path(self.tmp.name)))
        client.post("/login", data={"password": ws.PASSWORD})
        page = client.get("/daily/2026-11-05")
        self.assertEqual(page.status_code, 200)
        self.assertIn("Price charts", page.text)


class DailyBriefHtmlOnlyTests(AgentFixture):
    """#264: the daily brief is an HTML page and an HTML e-mail body. No PDF, no upload, no attachment."""

    def reports(self):
        return self.cfg.reports_dir

    def test_daily_writes_no_pdf(self):
        with mock.patch.object(brief, "write_pdf", side_effect=AssertionError("daily must not print a PDF")):
            agent = Agent(self.cfg, self.store, self.market, self.pl, datetime(2026, 11, 5, 18, 0), ai_client=FakeAI())
            with mock.patch.dict(marketdata.RATE_SOURCES, rates()), mock.patch.object(Agent, "_charts", return_value={}):
                path = agent.daily()
        self.assertEqual(path, self.reports() / "2026-11-05_daily-brief.html")
        self.assertTrue(path.exists())
        self.assertTrue((self.reports() / "2026-11-05_daily-brief.md").exists())
        self.assertFalse((self.reports() / "2026-11-05_daily-brief.pdf").exists())
        self.assertEqual(self.pl.uploaded, [])  # nothing uploaded for the daily brief

    def test_run_json_names_the_html_as_the_daily_brief(self):
        cfg_path = Path(self.tmp.name) / "config.toml"
        cfg_path.write_text(f'[paths]\ndata_dir = "{self.cfg.data_dir}"\nreports_dir = "{self.cfg.reports_dir}"\n'
                            '[market]\nprovider = "csv"\n[ai]\nenabled = false\n', encoding="utf-8")
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.dict(marketdata.RATE_SOURCES, rates()), \
             mock.patch.object(agent_mod, "parse_pdf", return_value=issue()), \
             mock.patch.object(cli, "datetime") as fake_dt, redirect_stdout(out), redirect_stderr(err):
            fake_dt.now.return_value = datetime(2026, 11, 5, 18, 0)
            code = cli.main(["--config", str(cfg_path), "run", "--json"])
        self.assertEqual(code, 0, err.getvalue())
        data = json.loads(out.getvalue())
        self.assertTrue(data["daily_brief"].endswith("2026-11-05_daily-brief.html"), data["daily_brief"])

    def test_the_email_has_the_web_button_when_public_url_is_set(self):  # #198
        self.cfg.email_enabled, self.cfg.web_public_url = True, "https://b.example.com"
        sent = []
        with mock.patch.object(agent_mod.mailer, "send_html", side_effect=lambda cfg, html, title: sent.append((html, title))), \
             mock.patch.object(agent_mod.mailer, "send_report"):
            self.run_agent(FakeAI())
        self.assertEqual(len(sent), 1)
        self.assertIn('<a href="https://b.example.com/daily/2026-11-05"', sent[0][0])

    def test_the_email_has_no_web_button_without_public_url(self):  # #198
        self.cfg.email_enabled = True
        sent = []
        with mock.patch.object(agent_mod.mailer, "send_html", side_effect=lambda cfg, html, title: sent.append((html, title))), \
             mock.patch.object(agent_mod.mailer, "send_report"):
            self.run_agent(FakeAI())
        self.assertNotIn("<a href", sent[0][0])

    def _check_email_body_only(self, fmt):
        # One fixture per format: a second run in the same store has no new issue, so no newsletter e-mail.
        self.cfg.email_enabled, self.cfg.email_daily_format = True, fmt
        sent = []
        with mock.patch.object(agent_mod.mailer, "send_html", side_effect=lambda cfg, html, title: sent.append((html, title))), \
             mock.patch.object(agent_mod.mailer, "send_report") as send_report:
            self.run_agent(FakeAI())
        email = self.reports() / "2026-11-05_daily-brief-email.html"
        self.assertEqual(sent, [(email.read_text(encoding="utf-8"), "Daily brief 2026-11-05: 1 add")])
        self.assertEqual(send_report.call_count, 1)  # the newsletter e-mail still goes out, once
        self.assertTrue(send_report.call_args.args[1].name.endswith("_newsletter-report.pdf"))  # weekly only
        self.assertFalse((self.reports() / "2026-11-05_daily-brief.pdf").exists())

    def test_email_is_an_html_body_without_attachment_when_format_is_pdf(self):
        self._check_email_body_only("pdf")

    def test_email_is_an_html_body_without_attachment_when_format_is_html(self):
        self._check_email_body_only("html")

    def test_email_off_writes_no_email_file(self):
        self.cfg.email_enabled = False
        with mock.patch.multiple(agent_mod.mailer, send_report=mock.DEFAULT, send_html=mock.DEFAULT) as sent:
            self.run_agent(FakeAI())
        self.assertFalse((self.reports() / "2026-11-05_daily-brief-email.html").exists())
        sent["send_html"].assert_not_called()
        sent["send_report"].assert_not_called()

    def test_a_failed_daily_email_is_a_note_not_a_stop(self):
        self.cfg.email_enabled = True
        with mock.patch.object(agent_mod.mailer, "send_html", side_effect=OSError("smtp down")), \
             mock.patch.object(agent_mod.mailer, "send_report"):
            paths = self.run_agent(FakeAI())
        self.assertEqual(paths[-1].name, "2026-11-05_daily-brief.html")
        self.assertTrue((self.reports() / "2026-11-05_daily-brief-email.html").exists())


class UnpricedEquityShareTests(AgentFixture):
    """#185: with nothing priced, or no holdings, the brief shows a dash for the equity share and the allocation
    rows (no bar fill); a priced portfolio of cash only keeps its real zeros. Brief page and HTML e-mail."""

    TILE = {"en": "Equity share", "de": "Aktienquote"}
    BRIEF_ROW = r'<span style="color: [^"]*">([^<]*)</span></div><div style="position: relative'
    EMAIL_ROW = r'<td align="right" style="font-size: 13px; color: [^"]*">([^<]*)</td></tr></table><div style="margin-top: 4px">'

    def use_holdings(self, text):
        p = self.cfg.data_dir / "holdings-185.csv"
        p.write_text(text, encoding="utf-8")
        import_csv(self.store, p, END, replace=True)

    def build(self, language):
        self.cfg.report_language = language
        self.cfg.email_enabled, self.cfg.email_daily_format = True, "html"
        try:
            with mock.patch.multiple(agent_mod.mailer, send_report=mock.DEFAULT, send_html=mock.DEFAULT):
                paths = self.run_agent(FakeAI())
        finally:
            i18n.set_lang("en")
        stem = self.cfg.reports_dir / "2026-11-05_daily-brief"
        return paths, stem.with_name(stem.name + ".html").read_text(encoding="utf-8"), \
            stem.with_name(stem.name + "-email.html").read_text(encoding="utf-8")

    def assert_shares(self, language, tile, rows):
        paths, page, email = self.build(language)
        self.assertEqual(paths[-1].name, "2026-11-05_daily-brief.html")
        label = re.escape(self.TILE[language])
        for name, html, row in (("brief", page, self.BRIEF_ROW), ("e-mail", email, self.EMAIL_ROW)):
            with self.subTest(renderer=name, language=language):
                self.assertEqual(re.findall(label + r'</div><div style="[^"]*">([^<]*)</div>', html), [tile])
                self.assertEqual(re.findall(row, html), rows)

    UNPRICED_ROWS = {"en": ["– · target 10%", "– · target 40%", "–", "– · target 50%", "–"],
                     "de": ["– · Ziel 10 %", "– · Ziel 40 %", "–", "– · Ziel 50 %", "–"]}
    CASH_ROWS = {"en": ["0.0% · target 10%", "0.0% · target 40%", "0.0%", "100.0% · target 50%", "0.0%"],
                 "de": ["0,0 % · Ziel 10 %", "0,0 % · Ziel 40 %", "0,0 %", "100,0 % · Ziel 50 %", "0,0 %"]}

    def test_unpriced_holding_and_no_cash_shows_a_dash_in_the_tile_and_the_rows(self):
        self.use_holdings("isin,symbol,name,quantity,avg_price,currency,buy_date\n"
                          "DE0000000001,NOPRICE,Unpriced AG,3,10,EUR,2026-01-16\n")
        for language in ("en", "de"):
            with self.subTest(language=language):
                self.assert_shares(language, "–", self.UNPRICED_ROWS[language])

    def test_no_holdings_shows_a_dash_in_the_tile_and_the_rows(self):
        self.use_holdings("isin,symbol,name,quantity,avg_price,currency,buy_date\n")
        for language in ("en", "de"):
            with self.subTest(language=language):
                self.assert_shares(language, "–", self.UNPRICED_ROWS[language])

    def test_cash_only_keeps_the_real_zeros(self):
        self.use_holdings("isin,symbol,name,quantity,avg_price,currency,buy_date\n"
                          ",CASH,Cash,1000,1,EUR,\n")
        for language in ("en", "de"):
            with self.subTest(language=language):
                self.assert_shares(language, {"en": "0%", "de": "0 %"}[language], self.CASH_ROWS[language])


class GermanBriefNumbers(AgentFixture):
    """#186: a German daily brief and e-mail built from the test fixture use German numbers and words only."""

    @staticmethod
    def visible(html):
        """The text a reader sees and the aria-labels, without styles, tags or other attribute values."""
        html = re.sub(r"<style.*?</style>", " ", html, flags=re.S)
        return re.sub(r"<[^>]+>", " ", html) + " " + " ".join(re.findall(r'aria-label="([^"]*)"', html))

    def test_german_brief_and_email_show_german_numbers_and_words(self):
        self.cfg.report_language = "de"
        self.cfg.email_enabled, self.cfg.email_daily_format = True, "html"
        try:
            with mock.patch.multiple(agent_mod.mailer, send_report=mock.DEFAULT, send_html=mock.DEFAULT):
                self.run_agent(FakeAI())
        finally:
            i18n.set_lang("en")
        stem = self.cfg.reports_dir / "2026-11-05_daily-brief"
        for name, path in (("brief", stem.with_name(stem.name + ".html")),
                           ("e-mail", stem.with_name(stem.name + "-email.html"))):
            html = path.read_text(encoding="utf-8")
            text = self.visible(html)
            with self.subTest(renderer=name):
                self.assertNotIn("target", text)
                self.assertNotIn(", stop ", text)
                self.assertIsNone(re.search(r"\d%", text))
                self.assertIsNone(re.search(r"\d\.\d+ ?%", text))
                self.assertIn("Ziel", text)
                tile = re.findall(re.escape("Aktienquote") + r'</div><div style="[^"]*">([^<]*)</div>', html)
                self.assertEqual(len(tile), 1)
                self.assertRegex(tile[0], r"^(\d+ %|–)$")


class MarketBackfillTests(AgentFixture):
    """The full-history backfill (#154) starts at Market.start even when prices are stored; the daily refresh
    stays forward-only (unchanged)."""

    def test_backfill_starts_at_market_start_even_with_stored_prices(self):
        write_csv(self.cfg.data_dir / "csv", "LONG", back_series(1000, lambda i: 50 + i * 0.01))
        self.store.save_prices("csv:LONG", back_series(30, lambda i: 60.0), END.isoformat())
        with mock.patch.object(self.market.provider, "history", wraps=self.market.provider.history) as h:
            self.assertEqual(self.market.backfill("LONG"), "fetched")
            self.assertEqual(self.market.backfill("LONG"), "complete")  # second time: no call
        h.assert_called_once()
        self.assertEqual(h.call_args[0], ("LONG", self.market.start))
        first = self.store.prices("csv:LONG")[0][0]
        self.assertLessEqual(first, (self.market.start + timedelta(days=10)).isoformat())

    def test_daily_refresh_stays_forward_only(self):
        # fetched yesterday (not today, which the same-day skip would hide)
        self.store.save_prices("csv:BSP", back_series(30, lambda i: 60.0), (END - timedelta(days=1)).isoformat())
        with mock.patch.object(self.market.provider, "history", wraps=self.market.provider.history) as h:
            self.market.history("BSP")
        h.assert_called_once()
        start = h.call_args[0][1]
        self.assertEqual(start, END - timedelta(days=10))  # from the last stored day, not from Market.start
        self.assertNotEqual(start, self.market.start)


class StoredSplitAndRulesInRunsTests(AgentFixture):
    """#170: a split and rules stored through the web view are what the run uses: the brief's strategy rows and the
    stop line."""

    def stored(self, values):
        from boersen_agent import settings_override as so
        so.save(self.cfg.data_dir / so.FILE_NAME, values)
        self.cfg = config.apply_web_settings(self.cfg)

    def brief_html(self):
        with mock.patch.object(agent_mod.mailer, "send_report"):
            self.run_agent(FakeAI())
        return (self.cfg.reports_dir / "2026-11-05_daily-brief.html").read_text(encoding="utf-8")

    def test_the_brief_strategy_rows_use_the_stored_split(self):
        self.stored({"strategy.targets": {"high_risk": 20.0, "stocks": 30.0, "safe": 50.0}})
        self.assertEqual(self.cfg.strategy_targets, {"high_risk": 20.0, "stocks": 30.0, "safe": 50.0})
        html = self.brief_html()
        self.assertIn("target 20%", html)
        self.assertIn("target 30%", html)
        self.assertNotIn("target 10%", html)
        self.assertNotIn("target 40%", html)

    def test_the_default_split_still_gives_the_config_toml_rows(self):
        html = self.brief_html()
        self.assertIn("target 10%", html)
        self.assertIn("target 40%", html)

    def test_the_run_uses_the_stored_stop_weeks(self):
        self.stored({"rules.nine_month_weeks": 26})
        seen = {}
        real = agent_mod.brief.daily_data

        def spy(*args, **kw):
            seen["stop_weeks"] = args[7] if len(args) > 7 else kw.get("stop_weeks")
            return real(*args, **kw)

        with mock.patch.object(agent_mod.brief, "daily_data", side_effect=spy):
            self.brief_html()
        self.assertEqual(seen["stop_weeks"], 26)
