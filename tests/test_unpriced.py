"""Unpriced positions (#58): foreign cash without an exchange rate, or a security without a quote, leave the day
without a total and are named in every output. Generated data only: the end-to-end run of tests/test_agent.py,
with the cash and quotes changed per class."""
import json
import subprocess
import unittest
from pathlib import Path
from unittest import mock

from boersen_agent import agent as agent_mod
from boersen_agent import brief, i18n
from boersen_agent.portfolio import import_csv
from tests import test_agent as ta

# GBP, SEK and NOK cash have no rate file in the test's CSV folder, so they are unpriced.
# In the order the holdings list them (the CSV order).
UNPRICED_CASH = ["Cash GBP", "Cash SEK", "Cash NOK"]
PORTFOLIO = ("isin,symbol,name,quantity,avg_price,currency,buy_date\n"
             "CH0000000017,TW.SW,Testwerk,10,50,CHF,2025-12-05\n"
             "US0000000009,BSP,Beispiel Corp,5,100,USD,2026-01-16\n"
             ",CASH,Cash,1000,1,EUR,\n"
             ",CASH,Cash GBP,300,1,GBP,\n"
             ",CASH,Cash SEK,200,1,SEK,\n"
             ",CASH,Cash NOK,100,1,NOK,\n")


def pdf_text(path):
    out = subprocess.run(["pdftotext", str(path), "-"], capture_output=True, text=True, check=True).stdout
    return " ".join(out.split())  # line breaks in the PDF become single spaces


def daily_facts(ai):
    """The fact packs of the daily requests (the issue request carries a document, not these facts)."""
    out = []
    for req in ai.requests:
        content = req["messages"][0]["content"]
        if content[0]["type"] == "text":
            text = content[-1]["text"]
            out.append(json.loads(text.split("```json\n", 1)[1].rsplit("\n```", 1)[0]))
    return out


class _Run:
    """One generated data folder, one store and one agent run over PORTFOLIO. close() removes the folder."""

    def __init__(self):
        ta.AgentEndToEnd.setUp(self)
        try:
            p = Path(self.tmp.name) / "unpriced.csv"
            p.write_text(PORTFOLIO)
            import_csv(self.store, p, ta.END, replace=True)
        except BaseException:
            self.close()
            raise
        self.ai = ta.FakeAI()
        self.paths = None

    def run(self, email=False, language="en"):
        if email:
            self.cfg.email_enabled, self.cfg.email_daily_format = True, "html"
        self.cfg.report_language = language
        try:
            with mock.patch.multiple(agent_mod.mailer, send_report=mock.DEFAULT, send_html=mock.DEFAULT):
                self.paths = self.run_agent(self.ai)
        finally:
            i18n.set_lang("en")
        return self

    def close(self):
        self.fetch_patch.stop()
        self.store.close()
        self.tmp.cleanup()
        ta.assert_no_remote_fetch()

    run_agent = ta.AgentEndToEnd.run_agent


class UnpricedCashRun(unittest.TestCase):
    """Foreign cash without a rate: the day has no stored total and every output says so.

    One run (cls.shared) serves the tests that only read its outputs. The e-mail and the German tests change
    the outputs, so each runs its own."""

    @classmethod
    def setUpClass(cls):
        run = _Run()
        try:
            cls.shared = run.run()
        except BaseException:  # tearDownClass does not run when setUpClass fails: close the folder here
            run.close()
            raise

    @classmethod
    def tearDownClass(cls):
        cls.shared.close()

    def fresh_run(self, **options):
        run = _Run()
        self.addCleanup(run.close)
        return run.run(**options)

    def test_the_day_is_stored_without_a_total_and_the_cash_row_has_no_value(self):
        run = self.shared
        self.assertIsNone(dict(run.store.snapshots())["2026-11-05"])
        cash = {r["currency"]: r for r in run.store.snapshot_rows("2026-11-05") if r.get("cash")}
        self.assertEqual(cash["EUR"]["value_eur"], 1000.0)
        for currency in ("GBP", "SEK", "NOK"):
            self.assertIsNone(cash[currency]["value_eur"], currency)

    def test_brief_html_pdf_and_email_name_the_unpriced_cash(self):
        run = self.fresh_run(email=True)
        stem = run.cfg.reports_dir / "2026-11-05_daily-brief"
        for html in (Path(f"{stem}.html"), Path(f"{stem}-email.html")):
            text = html.read_text(encoding="utf-8")
            self.assertIn("No price for: " + ", ".join(UNPRICED_CASH), text, html.name)
            self.assertIn("incomplete", text, html.name)
            self.assertNotIn("all positions priced", text, html.name)

    def test_daily_and_newsletter_markdown_say_incomplete_and_name_the_items(self):
        reports = self.shared.cfg.reports_dir
        daily = (reports / "2026-11-05_daily-brief.md").read_text()
        self.assertIn("(incomplete)", daily)
        self.assertIn("No price for: " + ", ".join(UNPRICED_CASH), daily)
        issue = (reports / "2026-22_newsletter-report.md").read_text()
        self.assertIn("(incomplete)", issue)
        self.assertIn("No price for: " + ", ".join(UNPRICED_CASH), issue)

    def test_weekly_report_names_the_unpriced_cash_under_the_table(self):
        html = (self.shared.cfg.reports_dir / "2026-22_newsletter-report.html").read_text(encoding="utf-8")
        self.assertIn("No price for: " + ", ".join(UNPRICED_CASH), html)

    def test_ai_input_is_incomplete_and_lists_the_unpriced_names(self):
        portfolio = daily_facts(self.shared.ai)[0]["portfolio"]
        self.assertFalse(portfolio["total_complete"])
        self.assertEqual(sorted(portfolio["unpriced_names"]), sorted(UNPRICED_CASH))

    def test_daily_brief_with_several_unpriced_items_is_one_page(self):
        # The daily run writes no PDF (#264); the print layout of its HTML page must still fit one page.
        html = self.shared.paths[-1]
        pdf = html.with_name("print-check.pdf")
        brief.write_pdf(html, pdf)
        info = subprocess.run(["pdfinfo", str(pdf)], capture_output=True, text=True, check=True).stdout
        self.assertIn("Pages:           1", info)

    def test_german_run_says_unvollstaendig_and_names_the_items(self):
        run = self.fresh_run(language="de")
        reports = run.cfg.reports_dir
        md = (reports / "2026-11-05_daily-brief.md").read_text()
        self.assertIn("(unvollständig)", md)
        self.assertIn("Kein Kurs für: " + ", ".join(UNPRICED_CASH), md)
        self.assertNotIn("No price for", md)
        html = (reports / "2026-11-05_daily-brief.html").read_text(encoding="utf-8")
        self.assertIn("Kein Kurs für: " + ", ".join(UNPRICED_CASH), html)
        self.assertIn("unvollständig", html)


class UnpricedSecurityRun(unittest.TestCase):
    """A security without a quote is unpriced the same way: the weekly PDF and the brief name it."""

    def setUp(self):
        ta.AgentEndToEnd.setUp(self)
        (Path(self.tmp.name) / "data" / "csv" / "TW.SW.csv").unlink()

    tearDown = ta.AgentEndToEnd.tearDown
    run_agent = ta.AgentEndToEnd.run_agent

    def test_security_without_a_price_is_named_everywhere_and_the_day_has_no_total(self):
        reports = self.cfg.reports_dir
        self.cfg.email_enabled, self.cfg.email_daily_format = True, "html"
        with mock.patch.multiple(agent_mod.mailer, send_report=mock.DEFAULT, send_html=mock.DEFAULT):
            paths = self.run_agent(ta.FakeAI())
        self.assertIsNone(dict(self.store.snapshots())["2026-11-05"])
        stem = reports / "2026-11-05_daily-brief"
        for html in (Path(f"{stem}.html"), Path(f"{stem}-email.html")):
            text = html.read_text(encoding="utf-8")
            self.assertIn("No price for: Testwerk", text, html.name)
            self.assertIn("incomplete", text, html.name)
        self.assertIn("No price for: Testwerk", (reports / "2026-11-05_daily-brief.md").read_text())
        weekly = (reports / "2026-22_newsletter-report.html").read_text(encoding="utf-8")
        self.assertIn("No price for: Testwerk", weekly)
        self.assertIn("No price for: Testwerk", pdf_text(paths[0]))


class AllPricedRun(unittest.TestCase):
    """Control: every position priced (EUR cash, both quotes present). No warning appears anywhere."""

    def setUp(self):
        ta.AgentEndToEnd.setUp(self)

    tearDown = ta.AgentEndToEnd.tearDown
    run_agent = ta.AgentEndToEnd.run_agent

    def test_everything_priced_has_a_total_and_no_warning(self):
        reports = self.cfg.reports_dir
        self.cfg.email_enabled, self.cfg.email_daily_format = True, "html"
        ai = ta.FakeAI()
        with mock.patch.multiple(agent_mod.mailer, send_report=mock.DEFAULT, send_html=mock.DEFAULT):
            paths = self.run_agent(ai)
        self.assertIsNotNone(dict(self.store.snapshots())["2026-11-05"])
        daily = (reports / "2026-11-05_daily-brief.md").read_text()
        issue = (reports / "2026-22_newsletter-report.md").read_text()
        weekly = (reports / "2026-22_newsletter-report.html").read_text(encoding="utf-8")
        stem = reports / "2026-11-05_daily-brief"
        brief = [Path(f"{stem}.html").read_text(encoding="utf-8"),
                 Path(f"{stem}-email.html").read_text(encoding="utf-8")]
        for text in (daily, issue, weekly, *brief, pdf_text(paths[0])):
            self.assertNotIn("No price for", text)
        self.assertNotIn("(incomplete)", daily)
        self.assertNotIn("(incomplete)", issue)
        self.assertTrue(daily_facts(ai)[0]["portfolio"]["total_complete"])
        self.assertEqual(daily_facts(ai)[0]["portfolio"]["unpriced_names"], [])


if __name__ == "__main__":
    unittest.main()
