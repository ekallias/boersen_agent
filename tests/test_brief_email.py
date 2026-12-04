"""The e-mail brief: table layout, responsive stacking, no PDF-only layout primitives."""
import copy
import re
import unittest

from boersen_agent import brief, brief_email

DATA = {
    "lang": "en",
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
        self.assertIn(">HOLD<", self.html)

    def test_document_is_well_formed_enough(self):
        self.assertTrue(self.html.startswith("<!doctype html>"))
        self.assertEqual(len(re.findall(r"<table\b", self.html)), len(re.findall(r"</table>", self.html)))
        self.assertEqual(len(re.findall(r"<tr>", self.html)), len(re.findall(r"</tr>", self.html)))


if __name__ == "__main__":
    unittest.main()
