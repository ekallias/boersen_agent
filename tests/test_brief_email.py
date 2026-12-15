"""The e-mail brief: table layout, responsive stacking, no PDF-only layout primitives."""
import copy
import re
import unittest

from boersen_agent import brief, brief_email, i18n

DATA = {
    "lang": "en",
    "headline": "Two stops are close.",
    "meta": {"eyebrow": "Börsen-Agent · Daily brief", "date": "Friday, 4 December 2026", "time": "07:00",
             "issue": ["Börsensignale issue 2026-24", "dated 23.11.2026"]},
    "labels": brief._labels(),
    "market": {"title": "Markets today", "note": "previous close",
               "items": [{"label": "DAX", "value": "25,813", "chg": "+0.04%", "dir": "up"},
                         {"label": "S&P 500", "value": "6,812", "chg": "−0.31%", "dir": "down"}]},
    "kpis": [{"label": "Depot", "value": "908,106 €", "sub": "all positions priced", "tone": "ink"},
             {"label": "Cash", "value": "31%", "sub": "of portfolio", "tone": "green"}],
    "summary": {"title": "Summary", "text": "Two positions near their stops.",
                "chips": [{"sign": "+", "text": "Trend intact"}, {"sign": "−", "text": "Stop broken"}]},
    "actions_header": "2 positions reviewed",
    "actions": [
        {"action": "SELL", "above_stop_pct": -2.5, "confidence": 72, "name": "BATT.L", "sub": "ISIN · Stop 24.68",
         "override": "AI overrides rule: hold", "text": "Decision needed.", "caption": "Distance above stop",
         "closes": None, "stops": None},
        {"action": "HOLD", "above_stop_pct": 12.0, "confidence": 61, "name": "Testwerk AG", "sub": "ISIN · Stop 60.6",
         "override": "", "text": "Trend intact.", "caption": "Distance above stop", "closes": None, "stops": None}],
    "watch": [{"title": "US CPI", "text": "Inflation print.", "next": "Tuesday 08:30"}],
    "allocation": {"rows": [{"label": "Stocks", "actual": 44.0, "target": 50}, {"label": "Cash", "actual": 31.0, "target": None}],
                   "legend": "Strategy target", "note": "Fund split from config"},
    "footer": "Not investment advice.",
}


class BriefEmailTests(unittest.TestCase):
    def setUp(self):
        self.html = brief_email.render_email(DATA)

    def test_contains_every_section_and_the_figures(self):
        for text in ("Friday, 4 December 2026", "Markets today", "DAX", "25,813", "908,106 €", "Summary",
                     "Two positions near their stops.", "Trend intact", "Action items", "BATT.L", "SELL",
                     "AI overrides rule: hold", "Testwerk AG", "What to watch today", "US CPI",
                     "Allocation", "44.0% · target 50%", "Not investment advice."):
            with self.subTest(text=text):
                self.assertIn(text, self.html)

    def test_minus_sign_and_stop_distance(self):
        self.assertIn("−2.5%", self.html)
        self.assertIn("+12%", self.html)

    def test_uses_mail_safe_layout_only(self):
        # Gmail and Outlook drop flex/grid, absolute positioning and inline SVG
        for banned in ("display: flex", "display:flex", "display: grid", "position: absolute", "<svg", "<polyline"):
            with self.subTest(banned=banned):
                self.assertNotIn(banned, self.html)
        self.assertNotIn("fonts.googleapis.com", self.html)

    def test_responsive_for_phones(self):
        self.assertIn('name="viewport" content="width=device-width', self.html)
        self.assertIn("@media only screen and (max-width: 480px)", self.html)
        self.assertIn('max-width: 100%', self.html)
        self.assertIn('width="600"', self.html)
        self.assertIn('class="col"', self.html)

    def test_escapes_values(self):
        data = copy.deepcopy(DATA)
        data["summary"]["text"] = "<script>alert(1)</script> & more"
        html = brief_email.render_email(data)
        self.assertNotIn("<script>alert(1)</script>", html)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt; &amp; more", html)

    def test_market_band_is_optional(self):
        data = copy.deepcopy(DATA)
        del data["market"]
        html = brief_email.render_email(data)
        self.assertNotIn("Markets today", html)
        self.assertIn("Action items", html)

    def test_sell_and_hold_badges_use_brief_colours(self):
        self.assertRegex(self.html, r"background: #B3261E; color: #FFFFFF[^>]*>SELL<")
        self.assertRegex(self.html, r"background: #FFFFFF; color: #4A4F57; border: 1.5px solid #CFCABB[^>]*>HOLD<")

    def test_document_is_well_formed_enough(self):
        self.assertTrue(self.html.startswith("<!doctype html>"))
        self.assertEqual(len(re.findall(r"<table\b", self.html)), len(re.findall(r"</table>", self.html)))
        self.assertEqual(len(re.findall(r"<tr>", self.html)), len(re.findall(r"</tr>", self.html)))


class StopDistanceTests(unittest.TestCase):
    """Both renderers: an unknown distance is a dash, not "+0%"; known values keep their look."""

    # (renderer, filled bar with its width and colour, value cell with its colour and text)
    RENDERERS = (
        ("brief", brief.action_row, r"width: ([\d.]+)%; top: 0; height: 8px; background: (#\w+)",
         r'Above stop</span><span style="font-weight: 600; color: (#\w+)">([^<]*)<'),
        ("e-mail", brief_email._action,
         r'<td width="([\d.]+)%" valign="middle" style="[^"]*"><div style="height:8px; [^"]*background:(?!#E4E0D5)(#\w+)"',
         r'<td align="right" style="[^"]*color: (#\w+)">([^<]*)</td>'),
    )

    def card(self, action, pct):
        return dict(DATA["actions"][1], action=action, above_stop_pct=pct, closes=[10.0, 11.0], stops=[9.0, 9.0])

    def test_unknown_distance_is_a_muted_dash_with_an_empty_bar(self):
        for name, render, bar, value in self.RENDERERS:
            for action in ("SELL", "HOLD"):
                with self.subTest(renderer=name, action=action):
                    html = render(self.card(action, None), DATA["labels"])
                    self.assertEqual(re.findall(value, html), [(brief.MUTED, "–")])
                    self.assertEqual(re.findall(bar, html), [])
                    self.assertNotIn("+0%", html)
                    self.assertIn(brief.TRACK, html)  # the empty bar itself stays
                    for amber in (brief.AMBER, "#8A5700"):
                        self.assertNotIn(amber, html)
                    if action == "SELL":
                        self.assertIn(f"background: {brief.RED}; color: #FFFFFF", html)
                    self.assertIn(f"{brief.INK}", html)  # the zero mark is there, at 60%

    def test_known_distances_keep_their_text_colour_and_bar(self):
        amber, navy, red = (brief.AMBER, "#8A5700"), (brief.NAVY, brief.INK), (brief.RED, brief.RED)
        # the fill is abs(distance) x 2% of the track, to the right of the zero mark for a distance above the level,
        # to the left for one below; no fill at exactly 0; at most 40% on the right and 60% on the left (#196)
        cases = (("HOLD", 0.0, "+0%", None, amber), ("HOLD", -2.5, "−2.5%", "5", amber),
                 ("HOLD", 12.0, "+12%", "24", amber), ("HOLD", 20.0, "+20%", "40", navy),
                 ("SELL", 0.0, "+0%", None, red), ("SELL", -2.5, "−2.5%", "5", red))
        for name, render, bar, value in self.RENDERERS:
            for action, pct, text, width, (fill, tone) in cases:
                with self.subTest(renderer=name, action=action, pct=pct):
                    html = render(self.card(action, pct), DATA["labels"])
                    self.assertEqual(re.findall(value, html), [(tone, text)])
                    found = re.findall(bar, html)
                    if width is None:
                        self.assertEqual(found, [])
                    else:
                        [(got_width, got_fill)] = found
                        self.assertEqual((float(got_width), got_fill), (float(width), fill))


class UnknownAllocationShareTests(unittest.TestCase):
    """#185: an allocation row without a share (nothing priced) shows a dash, keeps its target text and draws
    no filled bar. Both renderers."""

    def test_row_without_a_share_shows_a_dash_with_its_target_and_no_fill(self):
        row = {"label": "Stocks", "actual": None, "target": 50}
        for name, html in (("brief", brief.alloc_row(row)), ("e-mail", brief_email._alloc(row))):
            with self.subTest(renderer=name):
                self.assertIn("– · target 50%", html)
                self.assertNotIn("0.0%", html)
                self.assertNotIn(f"background: {brief.NAVY}", html)
                self.assertNotIn(f'bgcolor="{brief.NAVY}"', html)
                self.assertNotIn("border-radius: 5px 0 0 5px", html)  # the filled part of the brief's bar
                self.assertNotIn('<td width="', html)                  # the filled part of the e-mail's bar

    def test_row_without_a_share_or_target_shows_a_dash_only(self):
        row = {"label": "Unclassified", "actual": None, "target": None}
        for name, html in (("brief", brief.alloc_row(row)), ("e-mail", brief_email._alloc(row))):
            with self.subTest(renderer=name):
                self.assertIn(">–<", html)
                self.assertNotIn("0.0%", html)
                self.assertNotIn('<td width="', html)

    def test_a_real_zero_share_still_shows_zero_percent(self):
        row = {"label": "Diversified (funds)", "actual": 0.0, "target": None}
        self.assertIn(">0.0%<", brief_email._alloc(row))
        self.assertIn(">0.0%<", brief.alloc_row(row))


class GermanNumberFormatTests(unittest.TestCase):
    """#186: a German brief writes decimals with a comma, a space before "%" and the German words; the English
    output is unchanged apart from the chart label's two decimals. Both renderers."""

    def tearDown(self):
        i18n.set_lang("en")

    @staticmethod
    def geometry(html):
        """Bar widths and tick positions, the only numbers that stay with a dot in the German style."""
        return re.findall(r'(?:width|left)(?:: |=")[\d.]+%', html)

    def test_stop_distance_in_german(self):
        i18n.set_lang("de")
        for value, text in {7.4: "+7,4 %", -53.8: "−53,8 %", 12: "+12 %", 0: "+0 %", None: "–"}.items():
            with self.subTest(value=value):
                self.assertEqual(brief.stop_distance(value)[1], text)

    def test_stop_distance_in_english_is_unchanged(self):
        i18n.set_lang("en")
        for value, text in {7.4: "+7.4%", -53.8: "−53.8%", 12: "+12%", 0: "+0%", None: "–"}.items():
            with self.subTest(value=value):
                self.assertEqual(brief.stop_distance(value)[1], text)

    def test_allocation_rows_in_german_on_the_page_and_in_the_email(self):
        i18n.set_lang("de")
        for (actual, target), text in {(63.8, 40): "63,8 % · Ziel 40 %", (0.0, None): "0,0 %",
                                       (20.0, 12.5): "20,0 % · Ziel 12,5 %"}.items():
            row = {"label": "Stocks", "actual": actual, "target": target}
            with self.subTest(actual=actual, target=target):
                self.assertIn(text, brief.alloc_row(row))
                self.assertIn(text, brief_email._alloc(row))

    def test_bar_widths_and_ticks_are_the_same_in_german_and_english(self):
        rows = ({"label": "Stocks", "actual": 63.8, "target": 40}, {"label": "Safe", "actual": 20.0, "target": 12.5},
                {"label": "Cash", "actual": 0.0, "target": None}, {"label": "Unclassified", "actual": None, "target": None})
        for row in rows:
            for render in (brief.alloc_row, brief_email._alloc):
                with self.subTest(row=row["label"], renderer=render.__name__):
                    i18n.set_lang("de")
                    de = self.geometry(render(row))
                    i18n.set_lang("en")
                    en = self.geometry(render(row))
                    self.assertEqual(de, en)

    def test_chart_label_in_german_and_english_with_two_decimals(self):
        cases = (("de", [138.0, 139.75], [129.5, 130.25], "Wochenschlusskurse für Testwerk, 139,75, Stopp 130,25"),
                 ("en", [138.0, 139.75], [129.5, 130.25], "Weekly closes for Testwerk, 139.75, stop 130.25"),
                 ("de", [1100.0, 1234.5], [999.0, 1000.0], "Wochenschlusskurse für Testwerk, 1.234,50, Stopp 1.000,00"),
                 ("en", [1100.0, 1234.5], [999.0, 1000.0], "Weekly closes for Testwerk, 1 234.50, stop 1 000.00"))
        for language, closes, stops, label in cases:
            with self.subTest(language=language, label=label):
                i18n.set_lang(language)
                card = dict(DATA["actions"][1], name="Testwerk", closes=closes, stops=stops)
                self.assertIn(f'aria-label="{label}"', brief.action_row(card, brief._labels()))


class TargetTickAndCaptionTests(unittest.TestCase):
    """#187: the chart caption stays on the page but not in the e-mail; each allocation row with a target gets
    one dark tick; the legend starts with the same mark as the page."""

    def tearDown(self):
        i18n.set_lang("en")

    def tick_html(self, row):
        return f"width:2px; height:16px; background:{brief.INK}"

    def test_caption_stays_on_the_page_but_not_in_the_email(self):
        html = brief_email.render_email(DATA)
        self.assertNotIn("2 positions reviewed", html)
        self.assertIn("Action items", html)
        self.assertIn("2 positions reviewed", brief.render(DATA))

    def test_german_caption_is_not_in_the_email(self):
        i18n.set_lang("de")
        header = "Wochenschlusskurse, letzte 12 Monate · gestrichelt = laufender 9-Monats-Stopp"
        data = copy.deepcopy(DATA)
        data["labels"] = brief._labels()
        data["actions_header"] = header
        html = brief_email.render_email(data)
        self.assertNotIn(header, html)
        self.assertIn(data["labels"]["action_items"], html)
        self.assertIn(header, brief.render(data))

    def test_one_tick_in_each_row_with_a_target_and_none_without(self):
        cases = (("Stocks", 44.0, 50), ("High risk", 50.0, 50), ("Safe", 70.0, 50),
                 ("Diversified (funds)", 20.0, None), ("Unclassified", None, None))
        for label, share, target in cases:
            with self.subTest(label=label):
                html = brief_email._alloc({"label": label, "actual": share, "target": target})
                self.assertEqual(html.count(self.tick_html(None)), 0 if target is None else 1)

    def test_fill_ends_at_the_share_whether_it_is_below_equal_or_above_the_target(self):
        for share in (44.0, 50.0, 70.0):
            with self.subTest(share=share):
                html = brief_email._alloc({"label": "Stocks", "actual": share, "target": 50})
                filled = [float(w) for w in re.findall(r'<td width="([\d.]+)%"', html)]
                self.assertAlmostEqual(sum(filled), share, places=1)
                self.assertEqual(html.count(self.tick_html(None)), 1)

    def test_row_without_a_share_keeps_its_tick_and_draws_no_fill(self):
        html = brief_email._alloc({"label": "Stocks", "actual": None, "target": 50})
        self.assertEqual(html.count(self.tick_html(None)), 1)
        self.assertNotIn('<td width="', html)

    def test_legend_starts_with_the_tick_mark(self):
        html = brief_email.render_email(DATA)
        self.assertRegex(html, r'<span style="display: inline-block; width: 2px; height: 10px; background: '
                               + re.escape(brief.INK) + r'[^"]*"></span>Strategy target')


class EmptyNewsLineTests(unittest.TestCase):
    """A market-news item drops its explanation and watch-for line when they are empty or spaces only (#192).
    Each case runs through the daily brief (brief.watch_item) and the e-mail (brief_email._watch)."""

    CASES = [  # (explanation, watch-for, explanation shown?, watch-for shown?)
        ("", "", False, False),
        ("", "Tuesday 08:30", False, True),
        ("Inflation print.", "", True, False),
        ("   ", "  ", False, False),
        ("\t", "Tuesday 08:30", False, True),
        ("Inflation print.", "Tuesday 08:30", True, True),
    ]

    def renders(self, text, nxt, title="US CPI", last=False):
        item = {"title": title, "text": text, "next": nxt}
        return {"pdf": brief.watch_item(item, last), "email": brief_email._watch(item, last)}

    def test_each_case_shows_only_the_lines_that_have_text(self):
        for text, nxt, shown_text, shown_next in self.CASES:
            for kind, html in self.renders(text, nxt).items():
                with self.subTest(kind=kind, text=text, next=nxt):
                    self.assertIn("US CPI", html)
                    self.assertEqual("Inflation print." in html, shown_text and text.strip() == "Inflation print.")
                    self.assertEqual("Tuesday 08:30" in html, shown_next and nxt.strip() == "Tuesday 08:30")
                    self.assertEqual("→" in html, shown_next)

    def test_no_empty_element_is_left_behind(self):
        # a dropped line leaves no empty <div> (so no gap): nothing like <div ...></div> or "→ </div>" survives
        for text, nxt, _t, _n in self.CASES:
            for kind, html in self.renders(text, nxt).items():
                with self.subTest(kind=kind, text=text, next=nxt):
                    self.assertNotRegex(html, r"<div[^>]*>\s*</div>")
                    self.assertNotIn("→ </div>", html)

    def test_title_only_when_both_lines_are_empty(self):
        for kind, html in self.renders("", "").items():
            with self.subTest(kind=kind):
                self.assertEqual(html.count("<div"), 2)  # the wrapper and the title, nothing else

    def test_german_title_stays_when_the_news_is_empty(self):
        title = i18n.DE["No market news in this run"]
        self.assertEqual(title, "Keine Marktnachrichten in diesem Lauf")
        for kind, html in self.renders("", "", title=title).items():
            with self.subTest(kind=kind):
                self.assertIn(title, html)
                self.assertNotIn("→", html)

    def test_both_filled_keeps_the_same_lines_as_before(self):
        pdf = brief.watch_item({"title": "US CPI", "text": "Inflation print.", "next": "Tuesday 08:30"}, True)
        self.assertIn('<div style="color: ' + brief.BODY + '; font-size: 13px">Inflation print.</div>', pdf)
        self.assertIn('>→ Tuesday 08:30</div>', pdf)
        mail = brief_email._watch({"title": "US CPI", "text": "Inflation print.", "next": "Tuesday 08:30"}, True)
        self.assertIn('>Inflation print.</div>', mail)
        self.assertIn('>→ Tuesday 08:30</div>', mail)

    def test_the_border_still_follows_the_last_item(self):
        for kind, html in self.renders("", "", last=True).items():
            with self.subTest(kind=kind):
                self.assertNotIn("border-bottom", html)
        for kind, html in self.renders("", "", last=False).items():
            with self.subTest(kind=kind):
                self.assertIn("border-bottom", html)


if __name__ == "__main__":
    unittest.main()


def with_actions(*codes, headline=None):
    """DATA with one action row per code (a copy), in the given order."""
    data = copy.deepcopy(DATA)
    base = data["actions"][0]
    data["actions"] = [dict(base, action=code, name=f"Wert {i}") for i, code in enumerate(codes)]
    if headline is not None:
        data["headline"] = headline
    return data


class SubjectTests(unittest.TestCase):
    """#198: the subject counts the actions the e-mail shows: SELL, REDUCE, REVIEW, BUY, ADD (not HOLD or WATCH)."""

    def tearDown(self):
        i18n.set_lang("en")

    def test_english_and_german_subject(self):
        data = with_actions("SELL", "REVIEW", "REVIEW")
        self.assertEqual(brief_email.subject(data, "2026-12-11"), "Daily brief 2026-12-11: 1 sell, 2 review")
        i18n.set_lang("de")
        self.assertEqual(brief_email.subject(data, "2026-12-11"), "Tagesbrief 11.12.: 1 verkaufen, 2 prüfen")

    def test_the_order_follows_the_report_order_not_the_row_order(self):
        data = with_actions("ADD", "BUY", "REVIEW", "REDUCE", "SELL")
        self.assertEqual(brief_email.subject(data, "2026-12-11"),
                         "Daily brief 2026-12-11: 1 sell, 1 reduce, 1 review, 1 buy, 1 add")
        i18n.set_lang("de")
        self.assertEqual(brief_email.subject(data, "2026-12-11"),
                         "Tagesbrief 11.12.: 1 verkaufen, 1 reduzieren, 1 prüfen, 1 kaufen, 1 aufstocken")

    def test_hold_and_watch_are_not_counted(self):
        self.assertEqual(brief_email.subject(with_actions("HOLD", "WATCH", "SELL"), "2026-12-11"),
                         "Daily brief 2026-12-11: 1 sell")

    def test_nothing_to_do_sentence(self):
        for codes in ((), ("HOLD",), ("HOLD", "WATCH")):
            data = with_actions(*codes)
            self.assertEqual(brief_email.subject(data, "2026-12-11"), "Daily brief 2026-12-11: Nothing needs action today")
            i18n.set_lang("de")
            self.assertEqual(brief_email.subject(data, "2026-12-11"), "Tagesbrief 11.12.: Heute ist nichts zu tun")
            i18n.set_lang("en")

    def test_the_count_equals_the_number_of_shown_actions_of_that_code(self):
        data = with_actions("SELL", "SELL", "SELL", "REVIEW", "HOLD")
        self.assertEqual(brief_email._todo_counts(data), "3 sell, 1 review")
        self.assertEqual(sum(1 for a in data["actions"] if a["action"] == "SELL"), 3)


class PreheaderTests(unittest.TestCase):
    def body(self, data):
        html = brief_email.render_email(data)
        return html[html.index("<body"):]

    def test_the_first_body_element_is_hidden_and_holds_the_headline(self):
        body = self.body(with_actions("SELL"))
        first = body[body.index(">") + 1:].lstrip()
        self.assertTrue(first.startswith("<div"), first[:40])
        tag = first[:first.index(">")]
        for part in ("display: none", "max-height: 0", "overflow: hidden", "mso-hide: all"):
            self.assertIn(part, tag)
        self.assertNotIn(brief.INK, tag)  # no visible text colour
        self.assertIn(">Two stops are close.</div>", first[:first.index("</div>") + 6])

    def test_the_text_is_escaped(self):
        body = self.body(with_actions("SELL", headline='<b>"A" & B</b>'))
        self.assertIn("&lt;b&gt;&quot;A&quot; &amp; B&lt;/b&gt;</div>", body)
        self.assertNotIn("<b>\"A\"", body)

    def test_an_empty_headline_uses_the_todo_line(self):
        for headline in ("", None, "   "):
            data = with_actions("SELL", "REVIEW")
            data["headline"] = headline
            body = self.body(data)
            first = body[body.index(">") + 1:].lstrip()
            self.assertIn(">To do today: 1 sell, 1 review</div>", first[:first.index("</div>") + 6])

    def test_the_headline_is_in_the_summary_text_once(self):
        data = copy.deepcopy(DATA)
        data["summary"]["text"] = f'{data["headline"]} Two positions near their stops.'
        html = brief_email.render_email(data)
        summary = html[html.index("Summary"):]
        self.assertEqual(summary.count(data["headline"]), 1)
        self.assertEqual(html.count(data["headline"]), 2)  # preheader and summary


class TodayBoxTests(unittest.TestCase):
    def tearDown(self):
        i18n.set_lang("en")

    def test_the_box_is_above_the_market_band_and_matches_the_subject(self):
        data = with_actions("SELL", "REVIEW", "REVIEW")
        html = brief_email.render_email(data)
        box = "To do today: 1 sell, 2 review"
        self.assertIn(f">{box}</div>", html)
        self.assertLess(html.index(box), html.index("Markets today"))
        self.assertGreater(html.index(box), html.index("Friday, 4 December 2026"))  # under the title block
        self.assertTrue(brief_email.subject(data, "2026-12-11").endswith(box.split(": ", 1)[1]))

    def test_german_box(self):
        i18n.set_lang("de")
        html = brief_email.render_email(with_actions("SELL", "REVIEW", "REVIEW"))
        self.assertIn(">Heute zu tun: 1 verkaufen, 2 prüfen</div>", html)

    def test_no_actions_shows_the_nothing_sentence(self):
        self.assertIn(">Nothing needs action today</div>", brief_email.render_email(with_actions("HOLD")))
        i18n.set_lang("de")
        self.assertIn(">Heute ist nichts zu tun</div>", brief_email.render_email(with_actions()))


class WebButtonTests(unittest.TestCase):
    def test_href_is_the_address_plus_daily_and_the_run_date(self):
        for url in ("https://b.example.com", "https://b.example.com/", "https://b.example.com/app"):
            html = brief_email.render_email(DATA, web_url=url, run_date="2026-12-11")
            self.assertIn(f'<a href="{url.rstrip("/")}/daily/2026-12-11"', html, url)
            self.assertIn("Open in browser", html)

    def test_german_label(self):
        i18n.set_lang("de")
        self.addCleanup(i18n.set_lang, "en")
        self.assertIn("Im Web öffnen", brief_email.render_email(DATA, web_url="https://b.example.com", run_date="2026-12-11"))

    def test_no_button_and_no_other_difference_without_an_address(self):
        plain = brief_email.render_email(DATA, run_date="2026-12-11")
        for url in (None, "", "  "):
            html = brief_email.render_email(DATA, web_url=url, run_date="2026-12-11")
            self.assertEqual(html, plain)
            self.assertNotIn("<a href", html)
            self.assertNotIn("Open in browser", html)
            self.assertNotIn("web-button", html)

    def test_the_button_only_adds_its_own_table(self):
        plain = brief_email.render_email(DATA, run_date="2026-12-11")
        html = brief_email.render_email(DATA, web_url="https://b.example.com", run_date="2026-12-11")
        start = html.index('<table role="presentation" class="web-button"')
        end = html.index("</table>", start) + len("</table>")
        self.assertEqual(html[:start] + html[end:], plain)

    def test_quotes_and_angle_brackets_cannot_leave_the_attribute(self):
        html = brief_email.render_email(DATA, web_url='https://x.example/"><script>alert(1)</script>', run_date="2026-12-11")
        self.assertNotIn("<script", html)
        self.assertIn("https://x.example/&quot;&gt;&lt;script&gt;alert(1)&lt;/script&gt;/daily/2026-12-11", html)
        html = brief_email.render_email(DATA, web_url='https://x.example/a"b<c', run_date="2026-12-11")
        self.assertIn('href="https://x.example/a&quot;b&lt;c/daily/2026-12-11"', html)

    def test_the_button_is_a_bulletproof_table_cell_at_least_44_px_high(self):
        html = brief_email.render_email(DATA, web_url="https://b.example.com", run_date="2026-12-11")
        table = html[html.index('<table role="presentation" class="web-button"'):]
        table = table[:table.index("</table>") + 8]
        self.assertRegex(table, r'<td align="center" bgcolor="#[0-9A-Fa-f]{6}" style="background: #[0-9A-Fa-f]{6}')
        self.assertIn("color: #FFFFFF", table)
        self.assertIn("font-weight: 700", table)
        pad = int(re.search(r"padding: (\d+)px \d+px", table).group(1))
        line = int(re.search(r"line-height: (\d+)px", table).group(1))
        self.assertGreaterEqual(2 * pad + line, 44)
        for banned in ("flex", "grid", "<svg", "<script"):
            self.assertNotIn(banned, table)

    def test_the_run_date_defaults_to_the_data(self):
        data = dict(DATA, run_date="2026-12-09")
        self.assertIn('href="https://b.example.com/daily/2026-12-09"', brief_email.render_email(data, web_url="https://b.example.com"))
        self.assertNotIn("<a href", brief_email.render_email(DATA, web_url="https://b.example.com"))  # no date: no button


class ChangesLineTests(unittest.TestCase):
    """The "Since the last brief" line of the brief page and the e-mail (#204): the same items and words in both."""

    ITEMS = [{"kind": "sell_new", "key": "A", "name": "Alpha", "from": "HOLD", "to": "SELL"},
             {"kind": "sell_cleared", "key": "B", "name": "Beta", "from": "SELL", "to": "HOLD"},
             {"kind": "action", "key": "C", "name": "Gamma", "from": "REVIEW", "to": "REDUCE"},
             {"kind": "confidence", "key": "D", "name": "Delta", "confidence_from": 50, "confidence_to": 61},
             {"kind": "safety", "key": "r1", "name": "Gesamtsystem", "from": 1, "to": -1},
             {"kind": "value", "key": "E", "name": "Epsilon", "delta_eur": 120.0}]

    def setUp(self):
        self.addCleanup(i18n.set_lang, "en")
        i18n.set_lang("en")

    def data(self, items):
        return dict(copy.deepcopy(DATA), changes=items)

    def lines(self, html):
        return re.findall(r'<div class="changes"[^>]*>([^<]*)</div>', html)

    def test_three_items_and_a_more_marker_in_the_page_and_the_email(self):  # criterion 8
        d = self.data(self.ITEMS)
        want = ("Since the last brief: Alpha: HOLD → SELL; Beta: SELL → HOLD; Gamma: REVIEW → REDUCE; + 3 more")
        self.assertEqual(self.lines(brief.render(d)), [want])
        self.assertEqual(self.lines(brief_email.render_email(d)), [want])

    def test_up_to_three_items_have_no_more_marker(self):
        d = self.data(self.ITEMS[:3])
        for html in (brief.render(d), brief_email.render_email(d)):
            self.assertEqual(self.lines(html), ["Since the last brief: Alpha: HOLD → SELL; Beta: SELL → HOLD; "
                                                "Gamma: REVIEW → REDUCE"])

    def test_the_line_comes_before_the_markets_in_both(self):
        d = self.data(self.ITEMS[:1])
        for html in (brief.render(d), brief_email.render_email(d)):
            self.assertLess(html.index("Since the last brief"), html.index("Markets today"))

    def test_no_items_no_line(self):  # criterion 7
        for d in (self.data([]), copy.deepcopy(DATA)):
            self.assertNotIn("Since the last brief", brief.render(d))
            self.assertNotIn("Since the last brief", brief_email.render_email(d))

    def test_the_line_is_german_in_a_german_brief(self):  # criterion 9
        i18n.set_lang("de")
        d = self.data(self.ITEMS[3:])
        want = "Seit dem letzten Brief: Delta: Konfidenz 50 → 61; Gesamtsystem: Positiv → Negativ; Epsilon: +120 €"
        self.assertEqual(self.lines(brief.render(d)), [want])
        self.assertEqual(self.lines(brief_email.render_email(d)), [want])

    def test_names_are_escaped(self):
        d = self.data([dict(self.ITEMS[0], name="A<b>&Co")])
        self.assertIn("A&lt;b&gt;&amp;Co: HOLD → SELL", brief.render(d))
        self.assertIn("A&lt;b&gt;&amp;Co: HOLD → SELL", brief_email.render_email(d))
