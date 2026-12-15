"""Web view styling (#29, #72): the daily brief's colours, fonts and layout; fonts and stylesheet served by the web view.

#72 moved the CSS out of base.html into static/app.css. Tests read the served file, not an inline block."""
import hashlib
import re
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from boersen_agent import badges, brief
from tests import web_support as ws
from tests.test_api import ApiTestCase

WEB = Path(__file__).resolve().parents[1] / "boersen_agent" / "web"
APP_CSS = WEB / "static" / "app.css"
OLD_COLOURS = ["#f6f6f3", "#1d1d1b", "#e2e2de", "#666", "#a11d1d", "#8a5a00", "#17703a"]
AMBER_INK = "#5E3C00"  # amber text (the web view's amber ink, WCAG AA on paper)
ALLOWED_COLOURS = {c.lower() for c in [brief.PAPER, brief.INK, brief.MUTED, brief.RULE, brief.TRACK,
                                       brief.BODY, brief.NAVY, brief.RED, brief.AMBER, brief.GREEN,
                                       brief.STOP_GREY, AMBER_INK, "#FFFFFF",
                                       *(c for b in badges.PALETTE.values() for c in (b.bg, b.fg, b.edge) if c)]}
BADGED_ACTIONS = ["REDUCE", "REVIEW", "WATCH", "BUY", "ADD"]


def rules_for(css: str, selector: str) -> str:
    """The declarations of every rule that lists `selector` exactly (among comma-separated selectors).
    Comments are removed first, so a comment above a rule is not read as part of its selector."""
    bodies = []
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    for selectors, body in re.findall(r"([^{}]+)\{([^}]*)\}", css):
        if selector in [s.strip() for s in selectors.split(",")]:
            bodies.append(body)
    return " ".join(bodies)


def variable(css: str, name: str) -> str:
    """The value of a custom property in :root, for example variable(css, "red") -> "#B3261E"."""
    found = re.search(rf"--{name}:\s*([^;]+);", css)
    return found.group(1).strip() if found else ""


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
        return self.client.get("/static/app.css").text


class StylesheetServeTests(StyleTestCase):
    def test_app_css_is_served_as_css_without_a_session(self):
        fresh = TestClient(ws.make_app(self.root))
        r = fresh.get("/static/app.css")
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.headers["content-type"].startswith("text/css"), r.headers["content-type"])
        self.assertIn(":root", r.text)

    def test_every_page_links_the_stylesheet_and_has_no_inline_style_block(self):
        fresh = TestClient(ws.make_app(self.root))
        checks = [(path, self.client) for path in self.pages.values()]
        checks += [("/login", fresh), ("/daily/1999-01-01", self.client)]
        for path, client in checks:
            with self.subTest(path=path):
                r = client.get(path)
                self.assertRegex(r.text, r'<link rel="stylesheet" href="/static/app\.css\?v=[0-9a-f]{12}">')
                self.assertNotIn("<style", r.text)
        self.assertEqual(self.client.get("/daily/1999-01-01").status_code, 404)

    def test_the_link_version_is_a_hash_of_the_file(self):
        digest = hashlib.sha256(APP_CSS.read_bytes()).hexdigest()[:12]
        self.assertIn(f"/static/app.css?v={digest}", self.html("/login"))

    def test_fonts_are_declared_in_the_stylesheet(self):
        css = self.css()
        self.assertIn("/static/fonts/fraunces-500-600.woff2", css)
        self.assertIn("/static/fonts/inter-400-600.woff2", css)


class ColourTests(StyleTestCase):
    def test_served_styles_use_the_daily_brief_colours(self):
        css = self.css().lower()
        for name in ["PAPER", "INK", "MUTED", "RULE", "BODY", "NAVY", "RED", "AMBER", "GREEN"]:
            self.assertIn(getattr(brief, name).lower(), css, name)

    def test_palette_variables_are_the_brief_colours(self):
        css = self.css()
        expected = {"paper": brief.PAPER, "ink": brief.INK, "muted": brief.MUTED, "rule": brief.RULE,
                    "body": brief.BODY, "link": brief.NAVY, "red": brief.RED, "green": brief.GREEN,
                    "amber": brief.AMBER, "amber-ink": AMBER_INK}
        for name, colour in expected.items():
            with self.subTest(variable=name):
                self.assertEqual(variable(css, name).lower(), colour.lower())
        self.assertEqual(variable(css, "hover"), "rgba(20, 23, 28, .04)")  # ink at 4 %

    def test_no_colour_outside_the_palette(self):
        for colour in re.findall(r"#(?:[0-9A-Fa-f]{6}|[0-9A-Fa-f]{3})\b", self.css()):
            with self.subTest(colour=colour):
                if len(colour) == 4:  # #abc means #aabbcc
                    colour = "#" + "".join(c * 2 for c in colour[1:])
                self.assertIn(colour.lower(), ALLOWED_COLOURS)

    def test_breach_text_block_uses_only_variables(self):
        css = self.css()
        start = css.index("/* Breach text (issue 197)")
        block = css[start:css.index("}", css.index(".attn-dist.breach-above", start)) + 1]
        self.assertIn("var(--red)", block)
        self.assertIn("var(--green)", block)
        self.assertIn("font-weight: 600", block)
        self.assertNotRegex(block, r"#[0-9A-Fa-f]{3,6}\b|rgba?\(")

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
    def badge_rule(self, action):
        css = self.css()
        return rules_for(css, f".badge.{action}")

    @staticmethod
    def declared(rule, prop):
        found = re.findall(rf"(?<![\w-]){prop}:\s*([^;]+)", rule)
        return found[-1].strip() if found else None

    def test_every_badge_in_the_css_has_the_shared_palette(self):
        # #196: the four places that show an action badge cannot drift: this is the web view's one.
        for action, badge in badges.PALETTE.items():
            with self.subTest(action=action):
                rule = self.badge_rule(action)
                self.assertEqual(self.declared(rule, "background").lower(), badge.bg.lower())
                self.assertEqual(self.declared(rule, "color").lower(), badge.fg.lower())
                edge = badge.edge or badge.bg  # no edge: the border takes the background colour
                if action == "ADD":
                    edge = badge.fg  # ADD keeps its dashed border (issue 138), in the BUY text colour
                self.assertEqual(self.declared(rule, "border-color").lower(), edge.lower())

    def test_sell_is_the_only_solid_red_badge_with_white_text(self):
        self.assertEqual(self.declared(self.badge_rule("SELL"), "color"), "#FFFFFF")
        for action, badge in badges.PALETTE.items():
            if action != "SELL":
                self.assertNotEqual(badge.bg.lower(), badges.PALETTE["SELL"].bg.lower())

    def test_watch_is_amber_like_review_add_green_like_buy_and_hold_a_grey_outline(self):
        self.assertEqual(badges.PALETTE["WATCH"], badges.PALETTE["REVIEW"])
        self.assertEqual(badges.PALETTE["ADD"], badges.PALETTE["BUY"])
        self.assertEqual(badges.PALETTE["HOLD"].bg, "#FFFFFF")
        self.assertEqual(badges.PALETTE["HOLD"].edge, "#CFCABB")

    def test_add_has_a_dashed_outline_and_buy_a_solid_one(self):
        css = self.css()
        self.assertIn("border-style: dashed", rules_for(css, ".badge.ADD"))
        self.assertNotIn("dashed", rules_for(css, ".badge.BUY"))
        self.assertNotIn("dashed", rules_for(css, ".badge"))
        self.assertNotIn("solid", rules_for(css, ".badge.ADD"))

    def test_every_web_badge_has_a_contrast_of_at_least_4_5(self):
        for action in badges.PALETTE:
            with self.subTest(action=action):
                rule = self.badge_rule(action)
                self.assertGreaterEqual(badges.contrast(self.declared(rule, "color"), self.declared(rule, "background")), 4.5)

    def test_badges_are_centred_at_least_72_px_wide_11_px_uppercase_semibold(self):
        rule = rules_for(self.css(), ".badge")
        for declaration in ["min-width: 72px", "text-align: center", "font-size: 11px", "font-weight: 600",
                            "letter-spacing: .1em", "text-transform: uppercase"]:
            self.assertIn(declaration, rule)

    def test_hold_is_a_badge_and_empty_action_is_plain_text(self):
        from boersen_agent.web import pages
        env = pages.templates.env  # the page environment: the badge calls action_name, a page global
        out = env.from_string('{% from "_badges.html" import badge %}'
                              '[{{ badge("HOLD") }}][{{ badge("") }}][{{ badge("sell") }}]').render()
        self.assertEqual(out, '[<span class="badge HOLD">HOLD</span>][][<span class="badge SELL">sell</span>]')

    def test_pages_render_the_call_as_a_badge(self):
        self.assertIn('<span class="badge SELL">SELL</span>', self.html(f"/daily/{ws.DAILY_DATE}"))


class LayoutTests(StyleTestCase):
    def test_no_navy_header_band_and_no_white_cards(self):
        css = self.css()
        self.assertNotIn(f"background: {brief.NAVY}", rules_for(css, "header"))
        self.assertNotIn("background", rules_for(css, ".card"))
        lowered = re.sub(r"\.badge[^{]*\{[^}]*\}", "", css.lower())  # the white REDUCE and HOLD badges are no cards
        self.assertNotIn("background: #fff", lowered)
        self.assertNotIn("background: white", lowered)

    def test_page_head_and_section_titles_have_ink_rules(self):
        css = self.css()
        self.assertIn("border-bottom: 2px solid var(--ink)", rules_for(css, "h1"))
        self.assertIn("border-bottom: 2px solid var(--ink)", rules_for(css, "h2"))
        eyebrow = rules_for(css, ".eyebrow")
        for declaration in ["font-size: 11px", "font-weight: 600", "letter-spacing: .14em",
                            "text-transform: uppercase"]:
            self.assertIn(declaration, eyebrow)
        self.assertIn('<p class="eyebrow">Portfolio</p>', self.html("/positions"))

    def test_headings_are_34_px_and_28_px_on_phone(self):
        css = self.css()
        self.assertIn("font-size: 34px", rules_for(css, "h1"))
        self.assertIn("h1 { font-size: 28px; }", css)

    def test_content_is_1100_px_with_24_px_sides_and_16_px_on_phone(self):
        css = self.css()
        self.assertIn("max-width: 1100px", rules_for(css, "main"))
        self.assertIn("padding: 24px 24px 48px", rules_for(css, "main"))
        self.assertIn("@media (max-width: 640px)", css)
        self.assertIn("main { padding: 24px 16px 48px; }", css)

    def test_tables_follow_the_brief_label_style(self):
        css = self.css()
        head = rules_for(css, "th")
        for declaration in ["text-transform: uppercase", "letter-spacing: .1em", "font-weight: 600",
                            "border-bottom: 1px solid var(--ink)"]:
            self.assertIn(declaration, head)
        self.assertIn("border-bottom: 1px solid var(--rule)", rules_for(css, "td"))
        self.assertIn("font-variant-numeric: tabular-nums", rules_for(css, "table"))
        self.assertNotIn("nth-child", css)  # no row striping

    def test_key_figures_have_label_serif_value_and_dividers(self):
        css = self.css()
        self.assertIn("border-left: 1px solid var(--rule)", rules_for(css, ".fig"))
        self.assertIn(brief.SERIF, rules_for(css, ".fig .value"))
        self.assertIn('<div class="label">Portfolio value</div>', self.html("/"))

    def test_navigation_items_are_muted_and_the_current_one_has_an_ink_underline(self):
        css = self.css()
        self.assertIn("color: var(--muted)", rules_for(css, "header nav a"))
        self.assertIn("color: var(--ink)", rules_for(css, "header nav a:hover"))
        current = rules_for(css, 'header nav a[aria-current="page"]')
        self.assertIn("color: var(--ink)", current)
        self.assertIn("border-bottom-color: var(--ink)", current)
        self.assertIn("border-bottom: 2px solid transparent", rules_for(css, "header nav a"))

    def test_sign_out_is_a_quiet_text_button(self):
        rule = rules_for(self.css(), "header .signout")
        for declaration in ["border: 0", "background: transparent", "color: var(--muted)"]:
            self.assertIn(declaration, rule)

    def test_phone_header_has_the_brand_and_sign_out_in_row_one_and_the_navigation_in_row_two(self):
        css = self.css()
        self.assertIn("grid-template-columns: minmax(0, 1fr) auto", css)
        self.assertIn("grid-column: 1 / -1; grid-row: 2", css)
        self.assertIn("header .signout, header .signout:hover, header .signout:focus-visible, header .signout:active {",
                      css)  # 44 px in every state, not only the plain one
        self.assertIn("overflow-x: auto; padding: 6px; margin: -6px;", css)  # room for the focus ring

    def test_incomplete_note_is_amber_ink_text_with_an_amber_border(self):
        css = self.css()
        note = rules_for(css, ".incomplete")
        self.assertIn("color: var(--amber-ink)", note)
        self.assertIn("border-left: 3px solid var(--amber)", note)
        self.assertNotIn("color: var(--amber)", note)  # amber itself is too light for text


class ComponentTests(StyleTestCase):
    def test_buttons_and_inputs_are_40_px_high_and_44_px_on_phone(self):
        css = self.css()
        self.assertIn("height: 40px", rules_for(css, "button"))
        self.assertIn("height: 40px", rules_for(css, ".input"))
        self.assertIn("button, .btn-primary, .btn-secondary, input, select, .input { height: 44px; }", css)

    def test_primary_and_secondary_buttons_with_hover_and_disabled(self):
        css = self.css()
        self.assertIn("background: var(--ink)", rules_for(css, ".btn-primary"))
        self.assertIn("border: 1px solid var(--ink)", rules_for(css, "button"))
        self.assertIn("background: var(--hover)", rules_for(css, ".btn-secondary:hover"))
        self.assertIn("opacity: .4", rules_for(css, "button:disabled"))
        self.assertIn("opacity: .4", rules_for(css, ".btn-primary:disabled"))

    def test_inputs_have_hover_focus_error_suffix_and_select(self):
        css = self.css()
        self.assertIn("background: var(--hover)", rules_for(css, ".input:hover"))
        self.assertIn("border-color: var(--link)", rules_for(css, ".input:focus"))
        self.assertIn("border-color: var(--red)", rules_for(css, ".input.error"))
        self.assertIn(".input-suffix", css)
        self.assertIn("input, select, .input {", css)  # the select shares the input rule

    def test_notices_stale_error_and_ok(self):
        css = self.css()
        self.assertIn("border-left: 3px solid var(--rule)", rules_for(css, ".notice"))
        self.assertIn("border-left-color: var(--amber)", rules_for(css, ".notice.stale"))
        self.assertIn("color: var(--amber-ink)", rules_for(css, ".notice.stale"))
        self.assertIn("border-left-color: var(--red)", rules_for(css, ".notice.error"))
        self.assertIn("border-left-color: var(--green)", rules_for(css, ".notice.ok"))

    def test_empty_state_is_a_dashed_box_with_a_title(self):
        css = self.css()
        self.assertIn("border: 1px dashed var(--rule)", rules_for(css, ".empty"))
        self.assertIn(brief.SERIF, rules_for(css, ".empty .title"))

    def test_not_found_page_uses_the_empty_state(self):
        html = self.client.get("/daily/1999-01-01").text
        self.assertIn('<div class="empty">', html)
        self.assertIn('<p class="title">Not found</p>', html)

    def test_focus_outline_on_every_link_button_and_input(self):
        css = self.css()
        for selector in ["a:focus-visible", "button:focus-visible", "input:focus-visible", "select:focus-visible"]:
            with self.subTest(selector=selector):
                rule = rules_for(css, selector)
                self.assertIn("outline: 2px solid var(--link)", rule)
                self.assertIn("outline-offset: 2px", rule)


class RecommendationsStyleTests(StyleTestCase):
    """The Recommendations block (#284): its marker, the focus ring around a row and the phone tap height."""

    def test_block_marker_and_row_focus_ring(self):
        css = self.css()
        self.assertIn("/* Recommendations (issue 284)", css)
        self.assertIn("outline: 2px solid var(--link)", rules_for(css, ".rec > li:has(a:focus-visible)"))
        self.assertIn("outline: none", rules_for(css, ".rec a.name:focus-visible"))  # the ring is the row's, once

    def test_phone_and_touch_name_links_are_44_px(self):
        css = self.css()
        self.assertIn("@media (max-width: 900px), (pointer: coarse) {", css)
        self.assertRegex(css, r"\.rec a\.name, \.lead h3 a \{[^}]*min-height: 44px")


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
        self.assertIn('name: t("Close"), line: { color: NAVY, width: 2 }', self.js)

    def test_stop_line_is_grey_and_dashed(self):
        self.assertIn('line: { color: STOP_GREY, width: 1.5, dash: "dash" }', self.js)

    def test_today_is_a_ring_on_the_paper_background(self):
        self.assertIn('marker: { color: PAPER, size: 10, line: { color: NAVY, width: 2 } }', self.js)

    def test_grid_and_background_follow_the_brief(self):
        self.assertIn("gridcolor: RULE", self.js)
        self.assertIn("paper_bgcolor: PAPER, plot_bgcolor: PAPER", self.js)


if __name__ == "__main__":
    unittest.main()
