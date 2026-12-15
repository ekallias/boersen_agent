"""The daily brief's page layout with long text (#216). A brief that fits is one page; a longer one continues on a
second page and nothing is cut. Generated data only: one agent run on the AgentFixture folder gives a real brief
data set, and the test changes its rows. The PDF comes from WeasyPrint (the backend the Dockerfile sets up), and the
layout is read from WeasyPrint's boxes, so a page count alone never says "fits": text printed over other text is
found by the boxes' positions."""
import copy
import subprocess
from unittest import mock

from weasyprint import HTML
from weasyprint.formatting_structure import boxes

from boersen_agent import brief, changes_text, i18n
from tests.test_agent import AgentFixture, FakeAI

EPS = 1.0  # px of rounding in the layout

PILL = {"en": "↺ Back at or above 24.68 (provisional) · signal ends on a weekly close at or above 24.68",
        "de": "↺ Wieder ab 24,68 (vorläufig) · Signal endet bei Wochenschluss ab 24,68"}
OVERRIDE = {"en": "Rule says SELL, the AI advises HOLD because the market is calm today",
            "de": "Regel sagt VERKAUFEN, die KI rät zum Halten, weil der Markt heute ruhig ist"}
TWO = {"en": ("Rule still says SELL: the 9-month low broke at 24.68 and the price is back at 25.03 this week. "
              "Only a weekly close at or above 24.68 ends the signal, so keep the sell order."),
       "de": ("Die Regel sagt weiter VERKAUFEN: Das 9-Monats-Tief bei 24,68 brach, der Kurs liegt wieder bei 25,03. "
              "Erst ein Wochenschluss ab 24,68 beendet das Signal, daher die Verkaufsorder behalten.")}
ONE = {"en": "Rule still says SELL until a weekly close at or above 24.68 ends the signal.",
       "de": "Die Regel sagt weiter VERKAUFEN, bis ein Wochenschluss ab 24,68 das Signal beendet."}
MARKET_PICTURE = {"en": "The market is calm and the trend is positive, so nothing new is needed today. " * 3,
                  "de": "Der Markt ist ruhig und der Trend ist positiv, daher ist heute nichts Neues nötig. " * 3}
LAST_SENTENCE = "Erst ein Wochenschluss ab 24,68 beendet das Signal endgültig."


def concentration_line(name="Beispiel AG", weight=35.4, limit=25.0, more=0):
    """The largest holding above the limit and how many more there are (#209), as brief.daily_data gives it."""
    return {"name": name, "weight_pct": weight, "limit_pct": limit, "more": more}


def long_rationale(i: int) -> str:
    """About 1,000 characters, German; the last sentence is the same for every row and is checked in the PDF."""
    filler = (f"Position {i}: Die Regel sagt weiter VERKAUFEN, weil das 9-Monats-Tief bei 24,68 gebrochen wurde und "
              "der Kurs nur vorläufig darüber liegt. ")
    return (filler * 7 + LAST_SENTENCE)[:1000].rsplit(" ", 1)[0] + " " + LAST_SENTENCE


def news(n=4):
    return [{"title": f"Marktnachricht {i + 1}", "text": f"Erklärung {i + 1}: was passiert ist und warum es heute zählt.",
             "next": f"Worauf {i + 1} im Verlauf der Woche zu achten ist"} for i in range(n)]


class BriefPages(AgentFixture):
    """Real brief data from one agent run, per language, then rows changed to the case under test."""
    _runs: dict = {}  # language -> brief data of its one agent run (criterion 4: built once, reused with a copy)

    def setUp(self):
        super().setUp()
        self.addCleanup(i18n.set_lang, "en")

    def data(self, lang):
        # the agent run used to leave the global language set to the run's language; a cached run must do the same
        i18n.set_lang(lang)
        if lang not in BriefPages._runs:
            self.cfg.report_language = lang
            got = {}
            real = brief.daily_data

            def capture(*a, **k):
                got["d"] = real(*a, **k)
                return got["d"]
            with mock.patch.object(brief, "daily_data", side_effect=capture):
                self.run_agent(FakeAI())
            BriefPages._runs[lang] = copy.deepcopy(got["d"])
        return copy.deepcopy(BriefPages._runs[lang])

    def busy(self, lang, texts, *, override=True, pill=True):
        """Four action rows with a one-line name, the pill and an override line (up to 80 characters), the market
        strip, seven chips, a market picture of up to 240 characters and four market-news items."""
        d = self.data(lang)
        self.assertEqual(len(d["summary"]["chips"]), 7)
        self.assertTrue(d["market"]["items"])
        row = dict(d["actions"][0], name="Testwerk")
        row["override"] = OVERRIDE[lang] if override else None
        row["recovery_text"] = PILL[lang] if pill else None
        d["actions"] = [dict(row, text=t) for t in texts]
        d["summary"]["text"] = MARKET_PICTURE[lang][:240]
        d["watch"] = news()
        self.assertLessEqual(len(OVERRIDE[lang]), 80)
        return d

    # --- measuring ---------------------------------------------------------------------------------------------
    @staticmethod
    def render(d):
        return HTML(string=brief.render(d)).render()

    @staticmethod
    def bottom(box):
        return box.position_y + box.margin_height()

    # The box path `page._page_box.children[0].children[0].children[0]` below is WeasyPrint's internal layout. It was
    # checked against WeasyPrint 70.0 (requirements.txt pins weasyprint>=68). Check it again after a WeasyPrint upgrade.
    def assert_no_overlap(self, doc):
        """On every page: each section and each action row starts at or below the end of the one before, its content
        ends within it, and no text goes past the page bottom."""
        for n, page in enumerate(doc.pages):
            page_h = page._page_box.height
            container = page._page_box.children[0].children[0].children[0]
            sections = list(container.children)
            self.assertTrue(sections, f"page {n + 1} has no content")
            for before, after in zip(sections, sections[1:]):
                self.assertGreaterEqual(after.position_y + EPS, self.bottom(before), f"page {n + 1}: sections overlap")
            for section in sections:
                for before, after in zip(section.children, section.children[1:]):
                    if abs(before.position_x - after.position_x) > EPS:
                        continue  # side by side (a header's two parts), not one under the other
                    self.assertGreaterEqual(after.position_y + EPS, self.bottom(before), f"page {n + 1}: rows overlap")
                for child in section.descendants():
                    if isinstance(child, boxes.TextBox) and child.text.strip():
                        text_bottom = child.position_y + child.height
                        self.assertLessEqual(text_bottom, self.bottom(section) + EPS,
                                             f"page {n + 1}: text {child.text[:30]!r} ends below its section")
                        self.assertLessEqual(text_bottom, page_h + EPS,
                                             f"page {n + 1}: text {child.text[:30]!r} is below the page")

    def pdf_text(self, doc, name):
        path = self.cfg.reports_dir
        path.mkdir(parents=True, exist_ok=True)
        pdf = path / name
        doc.write_pdf(str(pdf))
        pages = subprocess.run(["pdfinfo", str(pdf)], capture_output=True, text=True, check=True).stdout
        text = subprocess.run(["pdftotext", str(pdf), "-"], capture_output=True, text=True, check=True).stdout
        return pages, " ".join(text.split())

    def fits_one_page(self, d, name):
        doc = self.render(d)
        self.assertEqual(len(doc.pages), 1)
        self.assert_no_overlap(doc)
        pages, text = self.pdf_text(doc, name)
        self.assertIn("Pages:           1", pages)
        self.assertEqual(text.count(PILL[d["lang"]].split(" · ")[0]), sum(1 for a in d["actions"] if a["recovery_text"]))
        self.assertIn(d["footer"][:40], text)
        return doc

    # --- criteria 1 to 3 ------------------------------------------------------------------------------------------
    def test_busy_brief_with_two_sentence_rationales_is_one_page_in_english(self):
        d = self.busy("en", [TWO["en"]] * 4)
        self.assertLessEqual(len(TWO["en"]), 220)
        self.fits_one_page(d, "busy-en.pdf")

    def test_busy_brief_with_two_sentence_rationales_is_one_page_in_german(self):
        d = self.busy("de", [TWO["de"]] * 4)
        self.assertLessEqual(len(TWO["de"]), 220)
        self.fits_one_page(d, "busy-de.pdf")

    def test_four_mixed_action_rows_with_pills_and_long_rationales_are_one_page(self):
        """Issue 196: a breach pill, a recovery pill, a plain HOLD and a SELL that is not broken, each with a
        two-sentence rationale, still make one page without overlap, in both languages."""
        for lang in ("en", "de"):
            with self.subTest(lang=lang):
                d = self.busy(lang, [TWO[lang]] * 4, pill=False)
                run = d["actions"][0].get("run_date") or "2026-07-22T10:00:00"
                broken = dict(d["actions"][0], action="REDUCE", stop_broken=True, above_stop_pct=-6.0, recovery_text=None,
                              breach_level=24.68, breach_weeks_ago=1, run_date=run)
                recovered = dict(d["actions"][1], action="REVIEW", stop_broken=True, above_stop_pct=1.4,
                                 recovery_text=PILL[lang], breach_level=24.68, breach_weeks_ago=0, run_date=run)
                plain = dict(d["actions"][2], action="HOLD", stop_broken=False, above_stop_pct=22.0, recovery_text=None)
                sell = dict(d["actions"][3], action="SELL", stop_broken=False, above_stop_pct=4.0, recovery_text=None)
                d["actions"] = [broken, recovered, plain, sell]
                doc = self.render(d)
                self.assertEqual(len(doc.pages), 1)
                self.assert_no_overlap(doc)
                pages, text = self.pdf_text(doc, f"mixed-{lang}.pdf")
                self.assertIn("Pages:           1", pages)
                first = "✕ 9-month low" if lang == "en" else "✕ 9-Monats-Tief"
                self.assertEqual(text.count(first), 1)
                self.assertEqual(text.count(PILL[lang].split(" · ")[0]), 1)

    def test_one_sentence_rationales_are_one_page_without_overlap(self):
        for lang in ("en", "de"):
            with self.subTest(lang=lang):
                doc = self.render(self.busy(lang, [ONE[lang]] * 4))
                self.assertEqual(len(doc.pages), 1)
                self.assert_no_overlap(doc)

    def test_without_an_override_line_or_without_the_pill_it_is_one_page(self):
        for kw in ({"override": False}, {"pill": False}, {"override": False, "pill": False}):
            with self.subTest(**kw):
                doc = self.render(self.busy("en", [TWO["en"]] * 4, **kw))
                self.assertEqual(len(doc.pages), 1)
                self.assert_no_overlap(doc)

    def test_a_full_changes_line_keeps_the_busy_brief_on_one_page(self):  # #204, criterion 12
        items = [{"kind": "sell_new", "key": "A", "name": "Testwerk Langname Aktiengesellschaft", "from": "HOLD",
                  "to": "SELL"},
                 {"kind": "action", "key": "B", "name": "Beispiel Holding International", "from": "REVIEW",
                  "to": "REDUCE"},
                 {"kind": "confidence", "key": "C", "name": "Dritter Wert", "confidence_from": 50, "confidence_to": 61}]
        items += [dict(items[0], key=f"X{i}", name=f"Weiterer Wert {i}") for i in range(5)]
        short = [{"kind": "sell_new", "key": "A", "name": "Alpha", "from": "HOLD", "to": "SELL"}]
        for lang in ("en", "de"):
            for count, chosen in (("one", short), ("three", items[:3]), ("eight", items)):
                with self.subTest(lang=lang, items=count):
                    d = self.busy(lang, [TWO[lang]] * 4)  # the worst case: MAX_DAILY_ACTIONS rows
                    d["changes"] = chosen
                    self.assertIn(changes_text.brief_line(chosen), brief.render(d))
                    self.fits_one_page(d, f"changes-{lang}-{count}.pdf")

    # --- criteria 4 and 6 -----------------------------------------------------------------------------------------
    def test_very_long_rationales_continue_on_a_second_page_and_nothing_is_cut(self):
        d = self.busy("de", [long_rationale(i) for i in range(4)])
        for a in d["actions"]:
            self.assertGreaterEqual(len(a["text"]), 900)
        doc = self.render(d)
        self.assertEqual(len(doc.pages), 2)
        self.assert_no_overlap(doc)
        pages, text = self.pdf_text(doc, "long-de.pdf")
        self.assertIn("Pages:           2", pages)
        self.assertEqual(text.count(LAST_SENTENCE), 4)
        self.assertEqual(text.count(PILL["de"].split(" · ")[0]), 4)
        self.assertEqual(text.count(OVERRIDE["de"]), 4)
        for item in d["watch"]:
            self.assertIn(item["title"], text)
            self.assertIn(item["next"], text)
        for row in d["allocation"]["rows"]:
            self.assertIn(row["label"], text)
        self.assertIn(d["footer"][:40], text)

    def test_a_row_is_not_split_over_the_page_break(self):
        doc = self.render(self.busy("de", [long_rationale(i) for i in range(4)]))
        first = doc.pages[0]._page_box.children[0].children[0].children[0]
        rows = [r for s in first.children for r in s.children if isinstance(r, boxes.GridBox)]
        self.assertEqual(len(rows), 3)  # three rows fit under the heading; the fourth starts page 2
        for row in rows:
            self.assertLessEqual(self.bottom(row), doc.pages[0]._page_box.height + EPS)

    # --- criterion 5 ----------------------------------------------------------------------------------------------
    def test_a_brief_that_fits_keeps_its_page_size_columns_and_footer_at_the_bottom(self):
        d = self.busy("en", [ONE["en"]] * 4)
        doc = self.render(d)
        page = doc.pages[0]._page_box
        self.assertEqual((page.width, page.height), (brief.PAGE_W, brief.PAGE_H))
        container = page.children[0].children[0].children[0]
        footer = container.children[-1].children[0]
        self.assertAlmostEqual(self.bottom(footer), brief.PAGE_H - 40, delta=EPS)  # the container's bottom padding
        html = brief.render(d)
        for cols in ("120px 490px 230px", "487.15px 360.85px", "515.45px 332.55px"):
            self.assertIn(cols, html)

    # --- concentration line (#209) -----------------------------------------------------------------------
    def test_one_holding_above_gives_one_line_with_name_weight_and_limit(self):
        d = self.busy("en", [TWO["en"]] * 4)
        d["concentration"] = concentration_line()
        html = brief.render(d)
        self.assertIn("Concentration: Beispiel AG is 35.4 % of the portfolio (limit 25 %)", html)
        self.assertNotIn("more</div>", html)

    def test_three_holdings_above_add_the_more_count(self):
        d = self.busy("en", [TWO["en"]] * 4)
        d["concentration"] = concentration_line(more=2)
        self.assertIn("(limit 25 %) · + 2 more", brief.render(d))

    def test_german_uses_the_german_number_format(self):
        d = self.busy("de", [TWO["de"]] * 4)
        d["concentration"] = concentration_line(weight=35.4, more=1)
        html = brief.render(d)
        self.assertIn("Konzentration: Beispiel AG hat 35,4 % des Depots (Grenze 25 %) · + 1 weitere", html)

    def test_without_a_holding_above_there_is_no_line(self):
        d = self.busy("en", [TWO["en"]] * 4)
        d["concentration"] = None
        html = brief.render(d)
        self.assertNotIn("Concentration", html)
        self.assertNotIn("header-lines", html)

    def test_the_holding_name_is_escaped(self):
        d = self.busy("en", [TWO["en"]] * 4)
        d["concentration"] = concentration_line(name="<i>Schräg</i> AG")
        html = brief.render(d)
        self.assertIn("&lt;i&gt;Schräg&lt;/i&gt; AG", html)
        self.assertNotIn("<i>Schräg</i>", html)

    def test_with_the_line_the_brief_is_still_one_page_without_overlap(self):
        for lang in ("en", "de"):
            with self.subTest(lang=lang):
                d = self.busy(lang, [TWO[lang]] * 4)
                d["changes"] = [{"kind": "action", "name": "Alpha", "from": "HOLD", "to": "SELL"}]
                d["concentration"] = concentration_line(more=2)
                doc = self.render(d)
                self.assertEqual(len(doc.pages), 1)
                self.assert_no_overlap(doc)
