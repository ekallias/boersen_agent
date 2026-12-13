"""Issue #87 and #179: newsletter issues analysed on the same date each keep their own analysis (#179). An issue shows
its own text, and an issue on a shared date with no own analysis shows the rules values only (#87). An interrupted
second run never leaks into the first. Synthetic data only: generated portfolio and prices, a fake AI client, no live
run and no real database."""
import json
import tempfile
import unittest
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

from boersen_agent import config, marketdata
from boersen_agent.agent import Agent
from boersen_agent.marketdata import CSVProvider, Market
from boersen_agent.portfolio import import_csv
from boersen_agent.store import Store
from boersen_agent.web.api import issue_payload
from boersen_agent.web.store_ro import ReadOnlyStore
from tests import web_support as ws
from tests.helpers import write_csv
from tests.test_agent import END, FakeAI, back_series, issue, rates

FIRST, SECOND = "2026-22", "2026-23"
SHARED_RUN = "2026-11-05"
AI_HEADLINE = "Test headline"          # what FakeAI writes into every analysis
SECOND_HEADLINE = "Zweiter Lauf Text"  # the headline of the second issue's analysis, when it is written
NOTICE = "AI analysis not shown: another newsletter issue was analysed on the same day"
TABLES = ("position_calls", "newsletter_picks", "new_ideas")


class LabelledAI(FakeAI):
    """FakeAI with its own headline, so a test can tell which run's analysis is stored."""

    def __init__(self, headline: str):
        super().__init__()
        self.headline = headline

    @contextmanager
    def _stream(self, **kw):
        with FakeAI._stream(self, **kw) as resp:
            msg = resp.get_final_message()
            data = json.loads(msg.content[0].text)
            data["headline"] = self.headline
            msg.content[0].text = json.dumps(data)
            yield resp


def _write_market(csvdir: Path) -> None:
    up = lambda i: 100 + i * 0.05
    for sym in ("^GSPC", "^GDAXI", "^IXIC", "^DJU", "TW.SW"):
        write_csv(csvdir, sym, back_series(800, up))
    write_csv(csvdir, "BZ=F", back_series(800, lambda i: 80 - i * 0.01))
    write_csv(csvdir, "EURUSD=X", back_series(800, lambda i: 1.10 + i * 0.0001))
    write_csv(csvdir, "EURCHF=X", back_series(800, lambda i: 0.93))
    write_csv(csvdir, "BSP", back_series(800, lambda i: 100 + i * 0.05 if i < 790 else 60))


class SharedIssueDateBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.cfg = config.load(None)
        self.cfg.data_dir, self.cfg.reports_dir, self.cfg.provider = self.root / "data", self.root / "reports", "csv"
        self.cfg.upload_reports, self.cfg.report_tags = False, []
        csvdir = self.root / "data" / "csv"
        _write_market(csvdir)
        self.store = Store(self.cfg.db_path)
        self.addCleanup(self.store.close)
        p = self.root / "p.csv"
        p.write_text("isin,symbol,name,quantity,avg_price,currency,buy_date\n"
                     "CH0000000017,TW.SW,Testwerk,10,50,CHF,2025-12-05\n"
                     "US0000000009,BSP,Beispiel Corp,5,100,USD,2026-01-16\n"
                     ",CASH,Cash,1000,1,EUR,\n")
        import_csv(self.store, p, END)
        self.market = Market(self.store, CSVProvider(csvdir), 3, today=END)
        self.store.save_issue(issue(22), None, "2026-10-26T08:00:00+01:00")
        self.store.save_issue(issue(23, "2026-10-27"), None, "2026-10-27T08:00:00+01:00")

    def agent(self, ai=None) -> Agent:
        return Agent(self.cfg, self.store, self.market, None, datetime(2026, 11, 5, 18, 0), ai_client=ai)

    def run_biweekly(self, key: str, ai=None) -> None:
        with mock.patch.dict(marketdata.RATE_SOURCES, rates()):
            self.agent(ai or FakeAI()).biweekly(key)

    def read_store(self) -> ReadOnlyStore:
        ro = ReadOnlyStore.open(self.cfg.db_path)
        self.addCleanup(ro.close)
        return ro

    def client(self) -> TestClient:
        client = TestClient(ws.make_app(self.root))
        r = client.post("/api/login", json={"password": ws.PASSWORD})
        self.assertEqual(r.status_code, 200, r.text)
        return client

    def stored_suggestions(self, key: str) -> dict:
        return {row["key"]: row for row in self.read_store().suggestions(SHARED_RUN, f"issue:{key}")}

    def as_old_row(self, key: str) -> None:
        """Turn this issue's stored analysis into the single per-date row an older version wrote (scope 'issue')."""
        with self.store.db:
            self.store.db.execute("UPDATE analyses SET scope='issue' WHERE run_date=? AND scope=?",
                                  (SHARED_RUN, f"issue:{key}"))

    def drop_analysis(self, key: str) -> None:
        with self.store.db:
            self.store.db.execute("DELETE FROM analyses WHERE run_date=? AND scope=?", (SHARED_RUN, f"issue:{key}"))

    def clear_runs(self) -> None:
        """Drop the suggestions and analyses of the shared date (generated rows only), for the next subtest."""
        with self.store.db:
            self.store.db.execute("DELETE FROM suggestions WHERE run_date = ?", (SHARED_RUN,))
            self.store.db.execute("DELETE FROM analyses WHERE run_date = ?", (SHARED_RUN,))
            self.store.db.execute("DELETE FROM chart_inputs WHERE run_date = ?", (SHARED_RUN,))

    def write_analysis(self, out: Path, headline: str) -> None:
        """What a Claude session would write for the issue in this hand-off folder, from its own facts file."""
        manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
        task = next(t for t in manifest["tasks"] if t["scope"] == "issue")
        facts = json.loads(Path(task["facts"]).read_text(encoding="utf-8"))
        calls = [{"key": p["key"], "action": p["rule_engine"]["action"], "confidence": 64, "rationale": "ok",
                  "rule_agreement": "agrees", "override_reason": ""} for p in facts["portfolio"]["positions"]]
        Path(task["output"]).write_text(json.dumps({
            "headline": headline, "summary": "Zweiter Lauf.", "position_calls": calls,
            "market_view": {"stance": "neutral", "confidence": 50, "reasoning": "r"}}), encoding="utf-8")


class SharedDateView(SharedIssueDateBase):
    """Two issue scopes on one date, both with stored suggestions."""

    def test_each_issue_shows_its_own_analysis_on_a_shared_date(self):
        self.run_biweekly(FIRST)
        self.run_biweekly(SECOND, ai=LabelledAI(SECOND_HEADLINE))
        self.assertEqual(sorted(self.read_store().issue_scopes_on(SHARED_RUN)), [f"issue:{FIRST}", f"issue:{SECOND}"])
        client = self.client()
        for key, own, other in ((FIRST, AI_HEADLINE, SECOND_HEADLINE), (SECOND, SECOND_HEADLINE, AI_HEADLINE)):
            body = client.get(f"/api/issues/{key}").json()
            stored = self.read_store().issue_analysis(SHARED_RUN, key)
            self.assertFalse(body["rules_only"])
            self.assertEqual(body["analysis"]["headline"], own)
            self.assertEqual(body["model"], stored["model"])
            self.assertEqual(body["created_at"], stored["created_at"])
            self.assertEqual(body["run_date"], SHARED_RUN)
            self.assertNotIn(other, json.dumps(body, ensure_ascii=False))
            self.assertTrue(body["position_calls"])
            self.assertTrue(all(r["source"] == "ai" for t in TABLES for r in body[t]))
            page = client.get(f"/issues/{key}").text
            self.assertIn(own, page)
            self.assertNotIn(other, page)
            self.assertNotIn(NOTICE, page)

    def test_old_row_of_a_shared_date_is_not_shown(self):
        self.run_biweekly(FIRST)
        self.run_biweekly(SECOND, ai=LabelledAI(SECOND_HEADLINE))
        self.as_old_row(FIRST)  # the one per-date row an older version wrote (FIRST's text) ...
        self.drop_analysis(SECOND)  # ... and SECOND has no analysis of its own
        self.assertEqual(sorted(self.read_store().issue_scopes_on(SHARED_RUN)), [f"issue:{FIRST}", f"issue:{SECOND}"])
        client = self.client()
        for key in (FIRST, SECOND):
            body = client.get(f"/api/issues/{key}").json()
            text = json.dumps(body, ensure_ascii=False)
            self.assertTrue(body["rules_only"])
            self.assertIsNone(body["analysis"])
            self.assertIsNone(body["model"])
            self.assertIsNone(body["created_at"])
            self.assertEqual(body["run_date"], SHARED_RUN)
            for leaked in (AI_HEADLINE, SECOND_HEADLINE, "Test summary", "test rationale", "test override"):
                self.assertNotIn(leaked, text)
            stored = self.stored_suggestions(key)
            shown = [r for t in TABLES for r in body[t]]
            self.assertEqual(sorted(r["key"] for r in shown), sorted(stored))
            for row in shown:
                self.assertEqual(row["source"], "rules")
                self.assertEqual((row["action"], row["confidence"]),
                                 (stored[row["key"]]["action"], stored[row["key"]]["confidence"]))
                self.assertEqual(row["rationale"], "")
            page = client.get(f"/issues/{key}").text
            self.assertIn(NOTICE, page)
            self.assertIn("rules only", page)
            self.assertNotIn(AI_HEADLINE, page)
            self.assertNotIn(SECOND_HEADLINE, page)
            self.assertNotIn("Ingested, but no analysis has been run", page)

    def test_without_a_stored_analysis_the_view_is_the_same(self):
        for key in (FIRST, SECOND):
            items = [{"key": f"name:{key}-x", "name": "Testwert", "action": "WATCH", "confidence": 55,
                      "isin": None, "symbol": None, "in_portfolio": False, "newsletter_rec": None}]
            self.store.save_issue_run(SHARED_RUN, f"issue:{key}", None, "2026-11-05T18:00:00+01:00", items)
        client = self.client()
        for key in (FIRST, SECOND):
            body = client.get(f"/api/issues/{key}").json()
            self.assertTrue(body["rules_only"])
            self.assertIsNone(body["analysis"])
            self.assertEqual([r["key"] for r in body["new_ideas"]], [f"name:{key}-x"])
            self.assertEqual(body["new_ideas"][0]["source"], "rules")
            self.assertIn(NOTICE, client.get(f"/issues/{key}").text)

    def test_a_second_issue_without_ai_leaves_the_first_issue_its_analysis(self):
        self.run_biweekly(FIRST)
        items = [{"key": "name:second-x", "name": "Testwert", "action": "WATCH", "confidence": 55,
                  "isin": None, "symbol": None, "in_portfolio": False, "newsletter_rec": None}]
        self.store.save_issue_run(SHARED_RUN, f"issue:{SECOND}", None, "2026-11-05T18:00:00+01:00", items)
        client = self.client()
        first = client.get(f"/api/issues/{FIRST}").json()
        self.assertFalse(first["rules_only"])
        self.assertEqual(first["analysis"]["headline"], AI_HEADLINE)
        self.assertNotIn(NOTICE, client.get(f"/issues/{FIRST}").text)
        second = client.get(f"/api/issues/{SECOND}").json()
        self.assertTrue(second["rules_only"])
        self.assertIsNone(second["analysis"])
        self.assertIn(NOTICE, client.get(f"/issues/{SECOND}").text)

    def test_a_same_issue_run_twice_replaces_only_its_own_analysis(self):
        self.run_biweekly(SECOND, ai=LabelledAI(SECOND_HEADLINE))
        self.run_biweekly(FIRST, ai=LabelledAI("Erster Lauf Text"))
        self.run_biweekly(FIRST, ai=LabelledAI("Erster Lauf, wiederholt"))
        ro = self.read_store()
        self.assertEqual(ro.issue_analysis(SHARED_RUN, FIRST)["data"]["headline"], "Erster Lauf, wiederholt")
        self.assertEqual(ro.issue_analysis(SHARED_RUN, SECOND)["data"]["headline"], SECOND_HEADLINE)
        scopes = [r[0] for r in self.store.db.execute(
            "SELECT scope FROM analyses WHERE run_date=? ORDER BY scope", (SHARED_RUN,))]
        self.assertEqual(scopes, [f"issue:{FIRST}", f"issue:{SECOND}"])

    def test_the_three_tables_follow_the_issue_suggestions(self):
        self.run_biweekly(FIRST)
        self.run_biweekly(SECOND)
        payload = issue_payload(self.read_store(), self.cfg.reports_dir, FIRST)
        stored = self.stored_suggestions(FIRST)
        held = {k for k, s in stored.items() if s["detail"].get("in_portfolio")}
        self.assertTrue(held)
        self.assertEqual({r["key"] for r in payload["position_calls"]}, held)
        for r in payload["newsletter_picks"]:
            self.assertFalse(stored[r["key"]]["detail"].get("in_portfolio"))
            self.assertIsNotNone(stored[r["key"]]["detail"].get("newsletter_rec"))
        for r in payload["new_ideas"]:
            self.assertFalse(stored[r["key"]]["detail"].get("in_portfolio"))
            self.assertIsNone(stored[r["key"]]["detail"].get("newsletter_rec"))

    def test_price_charts_and_report_files_of_the_issue_stay(self):
        self.run_biweekly(FIRST)
        self.run_biweekly(SECOND)
        ws.write_reports(self.root)
        body = self.client().get(f"/api/issues/{FIRST}").json()
        self.assertTrue(any(r["series"] for r in body["position_calls"]))
        self.assertIn(f"{FIRST}_newsletter-report.pdf", json.dumps(body["files"]))


class SingleScopeUnchanged(SharedIssueDateBase):
    def test_one_issue_scope_on_the_date_keeps_its_analysis_and_ai_calls(self):
        self.run_biweekly(FIRST)
        client = self.client()
        body = client.get(f"/api/issues/{FIRST}").json()
        self.assertFalse(body["rules_only"])
        self.assertEqual(body["run_date"], SHARED_RUN)
        self.assertEqual(body["analysis"]["headline"], AI_HEADLINE)
        self.assertTrue(body["position_calls"])
        self.assertTrue(all(r["source"] == "ai" for r in body["position_calls"]))
        page = client.get(f"/issues/{FIRST}").text
        self.assertNotIn(NOTICE, page)
        self.assertIn(AI_HEADLINE, page)

    def test_old_row_of_a_one_issue_date_is_shown_as_before(self):
        self.run_biweekly(FIRST)  # the only issue with suggestions on this date
        self.as_old_row(FIRST)
        client = self.client()
        body = client.get(f"/api/issues/{FIRST}").json()
        self.assertFalse(body["rules_only"])
        self.assertEqual(body["analysis"]["headline"], AI_HEADLINE)
        page = client.get(f"/issues/{FIRST}").text
        self.assertIn(AI_HEADLINE, page)
        self.assertNotIn(NOTICE, page)


class SecurityHistoryParity(SharedIssueDateBase):
    def test_issue_table_and_security_history_give_the_same_call_per_issue_run(self):
        self.run_biweekly(FIRST)
        self.run_biweekly(SECOND)
        client = self.client()
        checked = 0
        for key in (FIRST, SECOND):
            body = client.get(f"/api/issues/{key}").json()
            for row in (r for t in TABLES for r in body[t]):
                history = client.get(f"/api/securities/{row['key']}").json()["history"]
                match = [h for h in history if h["run_date"] == SHARED_RUN and h["scope"] == f"issue:{key}"]
                self.assertEqual(len(match), 1, row["key"])
                self.assertEqual((match[0]["action"], match[0]["confidence"]), (row["action"], row["confidence"]))
                checked += 1
        self.assertGreater(checked, 0)


class HandOffRounds(SharedIssueDateBase):
    """Two hand-off rounds (prepare --issue, then finish) on one date keep both analyses."""

    def test_two_prepare_and_finish_rounds_keep_both_analyses(self):
        for key, headline in ((FIRST, AI_HEADLINE), (SECOND, SECOND_HEADLINE)):
            out = self.root / "handoff" / key
            with mock.patch.dict(marketdata.RATE_SOURCES, rates()):
                self.agent(None).prepare(out, issue_key=key)
            self.write_analysis(out, headline)
            with mock.patch.dict(marketdata.RATE_SOURCES, rates()):
                self.agent(None).finish(out)
        client = self.client()
        ro = self.read_store()
        self.assertEqual(ro.issue_analysis(SHARED_RUN, FIRST)["data"]["headline"], AI_HEADLINE)
        self.assertEqual(ro.issue_analysis(SHARED_RUN, SECOND)["data"]["headline"], SECOND_HEADLINE)
        for key, own in ((FIRST, AI_HEADLINE), (SECOND, SECOND_HEADLINE)):
            body = client.get(f"/api/issues/{key}").json()
            self.assertFalse(body["rules_only"])
            self.assertEqual(body["analysis"]["headline"], own)


class InterruptedSecondRun(SharedIssueDateBase):
    """The first issue's run is complete. The second issue's run is stopped by an injected failure between its two
    writes (suggestions, then analysis). Neither the issue page nor security History may show the second run."""

    def assert_first_issue_unchanged(self):
        client = self.client()
        body = client.get(f"/api/issues/{FIRST}").json()
        self.assertFalse(body["rules_only"])  # the first issue keeps its own stored analysis
        self.assertEqual(body["analysis"]["headline"], AI_HEADLINE)
        self.assertNotIn(SECOND_HEADLINE, json.dumps(body, ensure_ascii=False) + client.get(f"/issues/{FIRST}").text)
        self.assertEqual(sorted(self.read_store().issue_scopes_on(SHARED_RUN)), [f"issue:{FIRST}"])
        self.assertTrue(body["position_calls"])
        for row in body["position_calls"]:
            history = client.get(f"/api/securities/{row['key']}").json()["history"]
            match = [h for h in history if h["run_date"] == SHARED_RUN and h["scope"] == f"issue:{FIRST}"]
            self.assertEqual((match[0]["action"], match[0]["confidence"], match[0]["source"]),
                             (row["action"], row["confidence"], "ai"))
            self.assertFalse([h for h in history if h["scope"] == f"issue:{SECOND}"])

    def test_biweekly_stopped_between_the_writes(self):
        for stage in ("_write_suggestions", "_write_analysis"):
            with self.subTest(stage=stage):
                self.run_biweekly(FIRST)
                with mock.patch.object(Store, stage, side_effect=RuntimeError("stopped")), \
                     mock.patch.dict(marketdata.RATE_SOURCES, rates()), \
                     self.assertRaises(RuntimeError):
                    self.agent(LabelledAI(SECOND_HEADLINE)).biweekly(SECOND)
                self.assert_first_issue_unchanged()
                self.clear_runs()

    def test_finish_stopped_between_the_writes(self):
        for stage in ("_write_suggestions", "_write_analysis"):
            with self.subTest(stage=stage):
                self.run_biweekly(FIRST)
                out = self.root / "handoff" / stage
                with mock.patch.dict(marketdata.RATE_SOURCES, rates()):
                    self.agent(None).prepare(out, issue_key=SECOND)
                self.write_analysis(out, SECOND_HEADLINE)
                with mock.patch.object(Store, stage, side_effect=RuntimeError("stopped")), \
                     mock.patch.dict(marketdata.RATE_SOURCES, rates()), \
                     self.assertRaises(RuntimeError):
                    self.agent(None).finish(out)
                self.assert_first_issue_unchanged()
                self.clear_runs()


if __name__ == "__main__":
    unittest.main()
