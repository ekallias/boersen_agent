"""The Recommendations page (#284): HTML of the list, its controls, states and German text. Generated data only."""
import dataclasses
import hashlib
import re
import unittest
from datetime import date
from types import SimpleNamespace
from unittest import mock

from fastapi.testclient import TestClient

from boersen_agent import i18n
from boersen_agent.store import Store
from boersen_agent.web import pages
from tests import web_support as ws
from tests.test_recommendations import NEW_DATE, NEW_KEY, RUN, TODAY, call, seed
from tests.test_stocks import dispo, save_issue

PATH = "/recommendations"
ENGLISH_WORDS = re.compile(r"\b(Recommendations|Buy ideas|Strong|Already held|Sort by|All sectors|Clear filters|"
                           r"Criteria only|Rules only|In portfolio|Newsletter buy|Confidence|To stop|Previous|Next)\b")


class PageBase(unittest.TestCase):
    calls = None

    def setUp(self):
        self.root = ws.make_root()
        self.addCleanup(ws.cleanup, self.root)
        ws.seed(self.root)
        self.seed()
        patcher = mock.patch.object(pages, "_today", return_value=TODAY)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.client = TestClient(ws.make_app(self.root))
        self.client.post("/login", data={"password": ws.PASSWORD})

    def seed(self):
        seed(self.root / "data")

    def get(self, query=""):
        r = self.client.get(PATH + query)
        self.assertEqual(r.status_code, 200, query)
        return r.text

    def main(self, query=""):
        html = self.get(query)
        return html[html.index("<main"):]

    def strip(self, html):
        return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html))


class AccessTests(PageBase):
    def test_signed_out_redirects_to_login(self):
        r = TestClient(ws.make_app(self.root)).get(PATH, follow_redirects=False)
        self.assertEqual((r.status_code, r.headers["location"]), (303, "/login"))

    def test_title_and_heading(self):
        html = self.get()
        self.assertIn("<title>Recommendations", html)
        self.assertIn("<h1>Recommendations</h1>", html)

    def test_nav_link_sits_between_positions_and_stocks_and_is_current_only_here(self):
        for path in ["/", PATH, "/stocks", "/positions", "/archive", "/settings"]:
            nav = re.search(r"<nav[^>]*>(.*?)</nav>", self.client.get(path).text, re.S).group(1)
            links = re.findall(r'<a href="([^"]+)"([^>]*)>([^<]+)</a>', nav)
            labels = [name.strip() for _, _, name in links]
            self.assertEqual(labels[labels.index("Positions") + 1:labels.index("Positions") + 3],
                             ["Recommendations", "Stocks"], path)
            current = [name.strip() for _, attrs, name in links if "aria-current" in attrs]
            self.assertEqual(current == ["Recommendations"], path == PATH, path)


class HeadAndFiguresTests(PageBase):
    def test_eyebrow_and_muted_line(self):
        html = self.main()
        self.assertIn("Issue 2026-30", html)
        text = self.strip(html)
        self.assertIn("from all 25 stocks in the latest issue", text)
        self.assertRegex(text, r"Run of .*2026")

    def test_figures(self):
        text = self.strip(self.main())
        for want in ["Buy ideas 8 from 25 stocks", "Strong 4 confidence 70 or more", "New 4 since", "Already held 3 shown as Add"]:
            self.assertIn(want, text)

    def test_new_figure_is_a_dash_without_a_previous_run(self):
        store = Store(self.root / "data" / "agent.db")
        store.db.execute("DELETE FROM suggestions WHERE scope=?", ("issue:2026-10",))
        store.db.commit()
        store.close()
        text = self.strip(self.main())
        self.assertIn("New – –", text)

    def test_segments(self):
        html = self.main("?show=strong&sector=Chemie")
        nav = re.search(r'<nav class="segment" aria-label="Show">(.*?)</nav>', html, re.S).group(1)
        links = re.findall(r'<a href="([^"]+)"([^>]*)>\s*([A-Za-z ]+?)\s*<span class="count[^"]*">(\d+)</span>', nav)
        self.assertEqual([(l[2], l[3]) for l in links], [("All", "8"), ("Not held", "5"), ("New", "4"), ("Strong", "4")])
        self.assertEqual([("aria-current" in l[1]) for l in links], [False, False, False, True])
        self.assertTrue(all("sector=Chemie" in l[0] for l in links))

    def test_zero_count_segment_is_muted_but_still_a_link(self):
        store = Store(self.root / "data" / "agent.db")
        store.db.execute("DELETE FROM suggestions WHERE scope=?", ("issue:2026-10",))
        store.db.commit()
        store.close()
        html = self.main()
        self.assertRegex(html, r'<a href="/recommendations\?show=new" class="zero">\s*New <span class="count zero">0</span>')


class RowTests(PageBase):
    def test_agent_row_fields(self):
        store = Store(self.root / "data" / "agent.db")
        store.save_analysis(RUN, f"issue:{NEW_KEY}", SimpleNamespace(model="m", usage={}, data={
            "new_ideas": [{"key": "DE0000000001", "rationale": "Trend intact and the newsletter agrees."}],
            "newsletter_picks": []}), f"{RUN}T07:40:00+01:00")
        store.replace_prices("nosymbol:DE0000000001", [("2026-11-10", 40.0), ("2026-12-10", 44.0)], "2026-12-12")
        store.close()
        html = self.main("?sort=name")
        li = re.search(r"<li>(?:(?!</li>).)*?Alpha AG.*?</li>", html, re.S).group(0)
        text = self.strip(li)
        self.assertIn('href="/stocks/DE0000000001"', li)
        self.assertIn("DE0000000001", text)
        self.assertIn("Chemie", text)
        self.assertIn("ADD", text)
        self.assertIn("In portfolio", text)
        self.assertIn("Trend intact and the newsletter agrees.", text)
        self.assertIn("80", text)
        self.assertIn("Strong", text)
        self.assertEqual(li.count('<i class="on"></i>'), 8)
        self.assertRegex(text, r"\+10[.,]0\s?%")
        self.assertRegex(text, r"8[.,]4\s?%")
        self.assertNotIn("Rules only", text)

    def test_rows_without_a_stock_have_no_link_and_missing_values_are_dashes(self):
        html = self.main()
        zeta = re.search(r"<li>(?:(?!</li>).)*?Zeta AG.*?</li>", html, re.S)
        self.assertIsNone(zeta)  # Zeta is in the lead, not in the list
        lead = re.search(r"<article>(?:(?!</article>).)*?Zeta AG.*?</article>", html, re.S).group(0)
        self.assertNotIn("<a ", lead)
        self.assertIn("ISIN not in data", lead)
        self.assertIn("Rules only today: no written reason.", lead)
        self.assertIn('<span class="muted"', lead)

    def test_criteria_row(self):
        html = self.main()
        li = re.search(r"<li>(?:(?!</li>).)*?Kbv Fin AG.*?</li>", html, re.S).group(0)
        text = self.strip(li)
        self.assertIn("Criteria only", text)
        self.assertIn("Meets the candidate rules: RS rank 5", text)
        self.assertIn("No confidence", text)
        self.assertIn("BUY", text)
        kappa = self.strip(re.search(r"<li>(?:(?!</li>).)*?Kappa AG.*?</li>", html, re.S).group(0))
        self.assertIn("Newsletter buy", kappa)
        self.assertIn("In portfolio", kappa)
        self.assertIn("ADD", kappa)

    def test_rows_are_an_ordered_list_with_one_link_per_row(self):
        html = self.main()
        ol = re.search(r'<ol class="rec" start="(\d+)">(.*?)</ol>', html, re.S)
        self.assertEqual(ol.group(1), "4")
        for li in re.findall(r"<li>(.*?)</li>", ol.group(2), re.S):
            self.assertLessEqual(li.count("<a "), 2)  # the name link, plus at most a price flag link

    def test_sr_only_labels_and_hidden_decoration(self):
        html = self.main()
        self.assertIn("Confidence 80 of 100, strong", html)
        self.assertIn("No confidence: not a call of the agent", html)
        self.assertIn("4-week change: no value", html)
        self.assertRegex(html, r'<div class="meter" aria-hidden="true">')
        self.assertIn('<span class="chev" aria-hidden="true">', html)
        self.assertIn('<div class="rec cols" aria-hidden="true">', html)


class LeadTests(PageBase):
    def test_lead_entries_only_with_the_default_view(self):
        html = self.main()
        self.assertEqual(html.count("<article>"), 3)
        for q in ["?sort=rs", "?sort=name", "?show=not-held", "?show=strong", "?sector=Chemie"]:
            self.assertNotIn("<article>", self.main(q), q)
        self.assertEqual(self.main("?sort=rs").count("<li>"), 8)

    def test_lead_names_are_not_repeated_in_the_list(self):
        html = self.main()
        ol = html[html.index('<ol class="rec"'):]
        for name in ("Zeta AG", "Alpha AG", "Beta AG"):
            self.assertNotIn(name, ol)
            self.assertIn(name, html)
        self.assertEqual(html.count("<li>"), 5)

    def test_lead_entry_is_one_link(self):
        html = self.main()
        alpha = re.search(r"<article>(?:(?!</article>).)*?Alpha AG.*?</article>", html, re.S).group(0)
        self.assertEqual(alpha.count("<a "), 1)


class ControlTests(PageBase):
    def test_sort_and_sector_form(self):
        html = self.main("?sort=rs&show=new&sector=Chemie")
        form = re.search(r'<form method="get" action="/recommendations".*?</form>', html, re.S).group(0)
        self.assertIn('name="show" value="new"', form)
        self.assertIn('<option value="rs" selected>', form)
        self.assertIn('<option value="">All sectors</option>', form)
        self.assertIn('<option value="Chemie" selected>', form)
        self.assertNotIn("Konsumgüter", form)
        self.assertIn("Sorted by RS rank, best first.", html)
        self.assertIn("Sorted by confidence, highest first.", self.main())
        self.assertIn("Sorted by name, A to Z.", self.main("?sort=name"))

    def test_unknown_values_fall_back(self):
        self.assertEqual(self.main("?show=zzz&sort=zzz").count("<li>"), 5)
        self.assertIn("Sorted by confidence", self.main("?sort=zzz"))

    def test_pager_keeps_the_filters(self):
        store = Store(self.root / "data" / "agent.db")
        store.save_suggestions(RUN, f"issue:{NEW_KEY}",
                               [call(f"name:s{i:02d}", f"Stock {i:02d} AG", "BUY", 95 - i) for i in range(1, 31)])
        store.close()
        html = self.main("?show=not-held&sort=rs")
        self.assertIn('href="/recommendations?show=not-held&amp;sort=rs&amp;page=2"', html)
        self.assertIn('aria-label="Pages of recommendations"', html)
        page2 = self.main("?show=not-held&sort=rs&page=2")
        self.assertIn('<ol class="rec" start="26">', page2)
        self.assertEqual(self.main("?page=x").count("<li>"), self.main().count("<li>"))


class StateTests(PageBase):
    def test_no_issue(self):
        (self.root / "data" / "agent.db").unlink()
        Store(self.root / "data" / "agent.db").close()
        html = self.main()
        self.assertIn("No run yet", html)
        self.assertNotIn('class="figures"', html)
        self.assertNotIn("<form", html.split("</header>")[-1] if "</header>" in html else "<x")

    def test_no_rows(self):
        store = Store(self.root / "data" / "agent.db")
        save_issue(store, "2026-40", "2026-12-10", [dispo("DE0000000001", "Plain AG", rec="H")], [])
        store.close()
        html = self.main()
        text = self.strip(html)
        self.assertIn("No buy recommendations today", text)
        self.assertIn("None of the 1 stocks", text)
        self.assertIn('<a href="/stocks">', html)
        self.assertIn("Buy ideas 0 from 1 stocks", text)
        self.assertNotIn('class="segment"', html)

    def test_filter_empty(self):
        html = self.main("?sector=Nope")
        self.assertIn("Nothing matches these filters", html)
        self.assertIn('<a href="/recommendations">Clear filters</a>', html)
        self.assertIn('class="segment"', html)
        self.assertNotIn("<li>", html)

    def test_issue_without_stored_run(self):
        store = Store(self.root / "data" / "agent.db")
        save_issue(store, "2026-40", "2026-12-10", [dispo("DE0000000001", "Kay AG", rec="K")], [])
        store.close()
        text = self.strip(self.main())
        self.assertIn("This issue has no stored run, so only criteria rows are shown", text)
        self.assertIn("Issue of", text)
        self.assertIn("Kay AG", text)

    def test_latest_run_without_analysis_has_the_rules_only_notice(self):
        self.assertIn('class="notice rules-only"', self.main())
        store = Store(self.root / "data" / "agent.db")
        store.save_analysis(RUN, f"issue:{NEW_KEY}", SimpleNamespace(model="m", usage={}, data={
            "new_ideas": [], "newsletter_picks": []}), f"{RUN}T07:40:00+01:00")
        store.close()
        self.assertNotIn("rules-only", self.main())

    def test_stale_and_failed_notices(self):
        with mock.patch.object(pages, "_stale_notice", return_value={"days": 9, "run_at": f"{RUN}T07:40:00+01:00"}):
            self.assertIn('class="notice stale"', self.main())
        with mock.patch.object(pages, "_failed_run_notice", return_value={"run_on": RUN, "shown_on": None}):
            self.assertIn("Latest run failed.", self.main())

    def test_unreadable_data_is_a_200_page_without_a_traceback(self):
        import sqlite3
        with mock.patch("boersen_agent.web.recommendations.recommendations_view",
                        side_effect=sqlite3.OperationalError("boom")):
            html = self.get()
        self.assertIn('class="notice error"', html)
        self.assertIn('<a href="/">Back to the overview</a>', html)
        self.assertNotIn("Traceback", html)
        self.assertNotIn("boom", html)
        self.assertNotIn('class="figures"', html)


class FootnoteAndStaticTests(PageBase):
    def test_footnote(self):
        text = self.strip(self.main())
        self.assertIn("from 5 to 95", text)
        self.assertIn("Strong is 70 or more, Moderate 50 to 69, Low under 50", text)
        self.assertIn("not a call of the agent", text)
        self.assertIn("a signal to look closer, not an order", text)

    def test_no_script_in_the_page_content(self):
        self.assertNotIn("<script", self.main())

    def test_no_other_host(self):
        html = self.get()
        self.assertEqual(re.findall(r'(?:src|href|action)="(https?://[^"]+)"', html), [])

    def test_requests_write_nothing(self):
        path = self.root / "data" / "agent.db"
        before = hashlib.sha256(path.read_bytes()).hexdigest()
        for q in ["", "?sort=rs", "?show=new", "?sector=Chemie", "?page=2"]:
            self.get(q)
        self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), before)


class GermanTests(PageBase):
    def setUp(self):
        super().setUp()
        self.addCleanup(i18n.set_lang, "en")
        self.client.app.state.cfg = dataclasses.replace(self.client.app.state.cfg, report_language="de")

    def test_german_page(self):
        html = self.get()
        self.assertIn('<html lang="de"', html)
        main = html[html.index("<main"):]
        text = self.strip(main)
        self.assertIn("<h1>Empfehlungen</h1>", main)
        self.assertIn("<title>Empfehlungen", html)
        for want in ["Kaufideen", "Bereits im Depot", "Konfidenz", "Im Depot", "Nur Regeln", "Nur Kriterien",
                     "Sortieren nach", "Alle Sektoren", "Stark"]:
            self.assertIn(want, text)
        self.assertNotRegex(text, ENGLISH_WORDS)
        self.assertRegex(text, r"\d,\d")  # decimal commas
        self.assertNotRegex(text, r"\b\d\.\d\d?\b")

    def test_german_states(self):
        text = self.strip(self.main("?sector=Nope"))
        self.assertIn("Filter", text)
        self.assertNotRegex(text, ENGLISH_WORDS)
