"""Web view styling (#29): the daily brief's colours, fonts, badges and layout; fonts served by the web view itself."""
import re
import unittest
from pathlib import Path

from fastapi.testclient import TestClient
from jinja2 import Environment, FileSystemLoader

from boersen_agent import brief
from tests import web_support as ws
from tests.test_api import ApiTestCase

WEB = Path(__file__).resolve().parents[1] / "boersen_agent" / "web"
OLD_COLOURS = ["#f6f6f3", "#1d1d1b", "#e2e2de", "#666", "#a11d1d", "#8a5a00", "#17703a"]
SAND, SAND_TEXT = "#F1DFB8", "#5E3C00"  # the brief's badge colours for calls other than SELL (brief.action_row)
BADGED_ACTIONS = ["REDUCE", "REVIEW", "WATCH", "BUY", "ADD"]


def style_of(html: str) -> str:
    return re.search(r"<style>(.*?)</style>", html, re.S).group(1)


def rules_for(css: str, selector: str) -> str:
    """The declarations of every rule that lists `selector` exactly (among comma-separated selectors)."""
    bodies = []
    for selectors, body in re.findall(r"([^{}]+)\{([^}]*)\}", css):
        if selector in [s.strip() for s in selectors.split(",")]:
            bodies.append(body)
    return " ".join(bodies)


class StyleTestCase(ApiTestCase):
    def setUp(self):
        super().setUp()
        ws.seed(self.root)
        self.login()
        self.pages = {
            "overview": "/", "daily": f"/daily/{ws.DAILY_DATE}", "issue": f"/issues/{ws.ISSUE_KEY}",
            "security": "/securities/DE0000000001", "positions": "/positions", "archive": "/archive",
        }

    def html(self, path: str) -> str:
        return self.client.get(path).text

    def css(self) -> str:
        return style_of(self.html("/positions"))


class ColourTests(StyleTestCase):
    def test_served_styles_use_the_daily_brief_colours(self):
        css = self.css().lower()
        for name in ["PAPER", "INK", "MUTED", "RULE", "BODY", "NAVY", "RED", "AMBER", "GREEN"]:
            self.assertIn(getattr(brief, name).lower(), css, name)

    def test_old_web_colours_are_gone_from_templates_script_and_pages(self):
        sources = [p.read_text(encoding="utf-8") for p in (WEB / "templates").glob("*.html")]
        sources.append((WEB / "static" / "charts.js").read_text(encoding="utf-8"))
        sources.append(self.css())
        for text in sources:
            for colour in OLD_COLOURS:
                self.assertNotIn(colour, text.lower())

    def test_brief_font_stacks_are_used(self):
        css = self.css()
        self.assertIn(brief.SERIF, css)
        self.assertIn(brief.SANS, css)
        self.assertIn(brief.SERIF, rules_for(css, "h1"))
        self.assertIn("font-weight: 500", rules_for(css, "h1"))
        self.assertIn(brief.SERIF, rules_for(css, "h2"))
        self.assertIn(brief.SERIF, rules_for(css, ".fig .value"))
        self.assertIn(brief.SANS, rules_for(css, "body"))

    def test_font_weights_are_400_500_600_only(self):
        values = re.findall(r"font-weight:\s*([^;]+);", self.css())
        weights = {w for value in values for w in value.split()}
        self.assertTrue(weights <= {"400", "500", "600"}, weights)
        self.assertTrue({"400", "500", "600"} <= weights, weights)


class BadgeTests(StyleTestCase):
    def test_sell_badge_is_red_with_white_text(self):
        rule = rules_for(self.css(), ".badge.SELL")
        self.assertIn(f"background: {brief.RED}", rule)
        self.assertIn("color: #FFFFFF", rule)

    def test_other_badged_calls_are_sand(self):
        css = self.css()
        for action in BADGED_ACTIONS:
            with self.subTest(action=action):
                rule = rules_for(css, f".badge.{action}")
                self.assertIn(f"background: {SAND}", rule)
                self.assertIn(f"color: {SAND_TEXT}", rule)

    def test_badges_are_uppercase_12px_semibold_and_spaced(self):
        rule = rules_for(self.css(), ".badge")
        for declaration in ["font-size: 12px", "font-weight: 600", "letter-spacing: .1em",
                            "text-transform: uppercase"]:
            self.assertIn(declaration, rule)

    def test_hold_and_empty_action_are_plain_text(self):
        env = Environment(loader=FileSystemLoader(str(WEB / "templates")), autoescape=True)
        out = env.from_string('{% from "_badges.html" import badge %}'
                              '[{{ badge("HOLD") }}][{{ badge("") }}][{{ badge("sell") }}]').render()
        self.assertEqual(out, '[HOLD][][<span class="badge SELL">sell</span>]')
        self.assertNotIn(".badge.HOLD", self.css())

    def test_pages_render_the_call_as_a_badge(self):
        self.assertIn('<span class="badge SELL">SELL</span>', self.html(f"/daily/{ws.DAILY_DATE}"))


class LayoutTests(StyleTestCase):
    def test_no_navy_header_band_and_no_white_cards(self):
        css = self.css()
        self.assertNotIn(f"background: {brief.NAVY}", rules_for(css, "header"))
        self.assertNotIn("background", rules_for(css, ".card"))
        lowered = css.lower()
        self.assertNotIn("background: #fff", lowered)
        self.assertNotIn("background: white", lowered)

    def test_page_head_and_section_titles_have_ink_rules(self):
        css = self.css()
        self.assertIn(f"border-bottom: 2px solid {brief.INK}", rules_for(css, "h1"))
        self.assertIn(f"border-bottom: 2px solid {brief.INK}", rules_for(css, "h2"))
        eyebrow = rules_for(css, ".eyebrow")
        for declaration in ["font-size: 11px", "font-weight: 600", "letter-spacing: .14em",
                            "text-transform: uppercase"]:
            self.assertIn(declaration, eyebrow)
        self.assertIn('<p class="eyebrow">Portfolio</p>', self.html("/positions"))

    def test_tables_follow_the_brief_label_style(self):
        css = self.css()
        head = rules_for(css, "th")
        for declaration in ["text-transform: uppercase", "letter-spacing: .1em", "font-weight: 600",
                            f"border-bottom: 1px solid {brief.INK}"]:
            self.assertIn(declaration, head)
        self.assertIn(f"border-bottom: 1px solid {brief.RULE}", rules_for(css, "td"))
        self.assertIn("font-variant-numeric: tabular-nums", rules_for(css, "table"))
        self.assertNotIn("nth-child", css)  # no row striping

    def test_key_figures_have_label_serif_value_and_dividers(self):
        css = self.css()
        self.assertIn(f"border-left: 1px solid {brief.RULE}", rules_for(css, ".fig"))
        self.assertIn(brief.SERIF, rules_for(css, ".fig .value"))
        self.assertIn('<div class="label">Portfolio value</div>', self.html("/"))

    def test_incomplete_note_is_amber(self):
        self.assertIn(f"color: {brief.AMBER.lower()}", rules_for(self.css().lower(), ".incomplete"))

    def test_every_page_has_the_stylesheet_and_the_fonts(self):
        fresh = TestClient(ws.make_app(self.root))
        checks = [(path, self.client) for path in self.pages.values()]
        checks += [("/login", fresh), ("/daily/1999-01-01", self.client)]
        for path, client in checks:
            with self.subTest(path=path):
                r = client.get(path)
                self.assertIn("<style>", r.text)
                self.assertIn("/static/fonts/fraunces-500-600.woff2", r.text)
                self.assertIn("/static/fonts/inter-400-600.woff2", r.text)
        self.assertEqual(self.client.get("/daily/1999-01-01").status_code, 404)


class FontFileTests(StyleTestCase):
    def test_font_files_are_served_as_woff2(self):
        for name in ["fraunces-500-600.woff2", "inter-400-600.woff2"]:
            with self.subTest(font=name):
                r = self.client.get(f"/static/fonts/{name}")
                self.assertEqual(r.status_code, 200)
                self.assertEqual(r.headers["content-type"], "font/woff2")
                self.assertEqual(r.content[:4], b"wOF2")

    def test_fonts_are_served_without_a_session(self):
        fresh = TestClient(ws.make_app(self.root))
        r = fresh.get("/static/fonts/inter-400-600.woff2")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.headers["content-type"], "font/woff2")

    def test_unknown_static_names_are_404(self):
        for path in ["/static/fonts/nope.woff2", "/static/nope.css", "/static/fonts/fraunces-500-600.ttf"]:
            with self.subTest(path=path):
                self.assertEqual(self.client.get(path).status_code, 404)

    def test_licence_texts_are_committed_with_the_fonts(self):
        fonts = WEB / "static" / "fonts"
        for family, licence in [("Fraunces", "OFL-Fraunces.txt"), ("Inter", "OFL-Inter.txt")]:
            with self.subTest(family=family):
                text = (fonts / licence).read_text(encoding="utf-8")
                self.assertIn("SIL OPEN FONT LICENSE", text.upper())
                self.assertIn(family, text)
        self.assertTrue((fonts / "fraunces-500-600.woff2").is_file())
        self.assertTrue((fonts / "inter-400-600.woff2").is_file())


class NoExternalLoadTests(StyleTestCase):
    def test_pages_and_assets_load_nothing_from_another_server(self):
        fresh = TestClient(ws.make_app(self.root))
        texts = [fresh.get("/login").text, self.css(), (WEB / "static" / "charts.js").read_text(encoding="utf-8")]
        texts += [self.html(path) for path in self.pages.values()]
        for text in texts:
            self.assertNotRegex(text, r"https?://")
            self.assertNotIn("@import", text)


class ChartTests(StyleTestCase):
    def setUp(self):
        super().setUp()
        self.js = (WEB / "static" / "charts.js").read_text(encoding="utf-8")

    def test_chart_colours_are_the_brief_colours(self):
        self.assertIn(f'NAVY = "{brief.NAVY}"', self.js)
        self.assertIn(f'STOP_GREY = "{brief.STOP_GREY}"', self.js)
        self.assertIn(f'PAPER = "{brief.PAPER}"', self.js)
        self.assertIn(f'RULE = "{brief.RULE}"', self.js)
        self.assertIn(f'MUTED = "{brief.MUTED}"', self.js)

    def test_price_line_is_solid_navy(self):
        self.assertIn('name: "Close", line: { color: NAVY, width: 2 }', self.js)

    def test_stop_line_is_grey_and_dashed(self):
        self.assertIn('line: { color: STOP_GREY, width: 1.5, dash: "dash" }', self.js)

    def test_today_is_a_ring_on_the_paper_background(self):
        self.assertIn('marker: { color: PAPER, size: 10, line: { color: NAVY, width: 2 } }', self.js)

    def test_grid_and_background_follow_the_brief(self):
        self.assertIn("gridcolor: RULE", self.js)
        self.assertIn("paper_bgcolor: PAPER, plot_bgcolor: PAPER", self.js)


if __name__ == "__main__":
    unittest.main()
