"""Issue 196: the weekly report's action tags use the one badge palette; the action colours of the price cards stay."""
import re
import unittest

from boersen_agent import badges, i18n, weekly
from tests.test_broken_stop import LabelledAI
from tests.test_agent import AgentFixture


class WeeklyBadgeTests(AgentFixture):
    def tearDown(self):
        i18n.set_lang("en")
        super().tearDown()

    def test_every_tag_in_the_generated_weekly_report_has_the_palette_colours(self):
        for lang in ("en", "de"):
            with self.subTest(lang=lang):
                self.cfg.report_language = lang
                self.run_agent(LabelledAI())
                html = (self.cfg.reports_dir / "2026-22_newsletter-report.html").read_text(encoding="utf-8")
                tags = re.findall(r"<span class='tag' style='background:(#\w+);color:(#\w+)([^']*)'>([^<]+)</span>", html)
                self.assertTrue(tags)
                by_text = {}
                for other in ("en", "de"):
                    i18n.set_lang(other)
                    by_text.update({i18n.action(c).upper(): badges.badge_for(c) for c in badges.PALETTE})
                i18n.set_lang("en")
                for bg, fg, rest, text in tags:
                    b = by_text[text]
                    self.assertEqual((bg, fg), (b.bg, b.fg), text)
                    if b.edge:
                        self.assertIn(f"border:1.5px solid {b.edge}", rest, text)
                    else:
                        self.assertNotIn("border", rest, text)

    def test_every_action_tag_uses_the_shared_palette(self):
        for code, b in badges.PALETTE.items():
            self.assertEqual(weekly.TAG[code], (b.bg, b.fg))
            self.assertIn(f"background:{b.bg};color:{b.fg}", weekly._tag(code))

    def test_the_price_card_action_colours_are_unchanged(self):
        self.assertEqual(weekly.ACTION_COLOUR, {"SELL": weekly.RED, "REDUCE": weekly.RED, "REVIEW": weekly.AMBER,
                                                "WATCH": weekly.NAVY, "BUY": weekly.GREEN, "ADD": weekly.GREEN,
                                                "HOLD": weekly.MUTED})


if __name__ == "__main__":
    unittest.main()
