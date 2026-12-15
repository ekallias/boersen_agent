"""#196: one badge palette, the bar with a zero mark and the red breach pill of the daily brief's action rows (PDF
`brief.action_row` and e-mail `brief_email._action`), English and German. Generated rows only."""
import re
import unittest
from pathlib import Path
from datetime import date, datetime

from boersen_agent import badges, brief, brief_email, i18n, stop_view, weekly

ACTIONS = ("SELL", "REDUCE", "REVIEW", "WATCH", "BUY", "ADD", "HOLD")
TABLE = {  # the values of the ticket's table: background, text, edge
    "SELL": ("#B3261E", "#FFFFFF", None), "REDUCE": ("#FFFFFF", "#8C3A00", "#C2662D"),
    "REVIEW": ("#F1DFB8", "#5E3C00", None), "WATCH": ("#F1DFB8", "#5E3C00", None),
    "BUY": ("#DCEBE2", "#14502F", None), "ADD": ("#DCEBE2", "#14502F", None),
    "HOLD": ("#FFFFFF", "#4A4F57", "#CFCABB"),
}
WORDS = {"en": {"SELL": "SELL", "REDUCE": "REDUCE", "REVIEW": "REVIEW", "WATCH": "WATCH", "BUY": "BUY", "ADD": "ADD",
                "HOLD": "HOLD"}}
RENDERERS = (("brief", brief.action_row), ("e-mail", brief_email._action))
LABELS = brief._labels()


def row(**over) -> dict:
    base = {"action": "HOLD", "confidence": 61, "name": "Testwerk AG", "sub": "TW.SW · CH0000000017",
            "text": "A short rationale.", "caption": "Price 100.00 · stop 90.00", "closes": None, "stops": None,
            "above_stop_pct": 12.0, "stop_broken": False, "recovery_text": None, "override": None}
    base.update(over)
    return base


def broken(pct=-3.3, **over) -> dict:
    base = dict(action="SELL", above_stop_pct=pct, stop_broken=True, breach_level=164.5, breach_weeks_ago=2,
                run_date="2026-12-14T07:00:00", caption="Price 159.04 · low broken at 164.50")
    base.update(over)
    return row(**base)


def badge_of(html: str, renderer: str) -> str:
    tag = "div" if renderer == "brief" else "span"
    return re.search(rf'<{tag} style="(?:display: inline-flex; align-self: flex-start; |display: inline-block; )'
                     rf'([^"]*)">([^<]*)</{tag}>', html).group(0)


class Restore(unittest.TestCase):
    def setUp(self):
        self.addCleanup(i18n.set_lang, "en")
        i18n.set_lang("en")


class PaletteTests(Restore):
    def test_the_palette_has_the_values_of_the_table(self):
        self.assertEqual(set(badges.PALETTE), set(ACTIONS))
        for action, (bg, fg, edge) in TABLE.items():
            with self.subTest(action=action):
                self.assertEqual(tuple(badges.PALETTE[action]), (bg, fg, edge))

    def test_watch_is_amber_like_review_and_add_green_like_buy(self):
        self.assertEqual(badges.PALETTE["WATCH"], badges.PALETTE["REVIEW"])
        self.assertEqual(badges.PALETTE["ADD"], badges.PALETTE["BUY"])

    def test_every_badge_has_a_contrast_of_at_least_4_5(self):
        for action, b in badges.PALETTE.items():
            with self.subTest(action=action):
                self.assertGreaterEqual(badges.contrast(b.fg, b.bg), 4.5)
        self.assertAlmostEqual(badges.contrast("#000000", "#FFFFFF"), 21.0, places=1)

    def test_the_three_renderers_use_the_one_palette_object(self):
        self.assertIs(brief.badges, badges)
        self.assertIs(brief_email.badges, badges)
        self.assertIs(weekly.badges, badges)
        for action, (bg, fg, _edge) in TABLE.items():
            self.assertEqual(weekly.TAG[action], (bg, fg))

    def test_an_unknown_action_gets_the_neutral_hold_look(self):
        self.assertEqual(badges.badge_for("nonsense"), badges.PALETTE["HOLD"])
        self.assertEqual(badges.badge_for("sell"), badges.PALETTE["SELL"])


class BadgeRenderTests(Restore):
    def test_each_action_has_its_palette_in_the_brief_and_the_e_mail(self):
        for name, render in RENDERERS:
            for action, (bg, fg, edge) in TABLE.items():
                with self.subTest(renderer=name, action=action):
                    html = render(row(action=action), LABELS)
                    style = badge_of(html, name)
                    self.assertIn(f"background: {bg}; color: {fg}", style)
                    self.assertIn(f">{action}<", style)
                    if edge:  # a real border, not a shadow
                        self.assertIn(f"border: 1.5px solid {edge}", style)
                    else:
                        self.assertNotIn("border", style)
                    self.assertNotIn("shadow", style)
                    self.assertIn("font-size: 12px; font-weight: 600; letter-spacing: 0.1em", style)

    def test_an_outlined_badge_has_the_same_outer_size_as_a_plain_one(self):
        plain = badges.inline_style("BUY")
        edged = badges.inline_style("REDUCE")
        self.assertIn("padding: 4px 10px", plain)
        self.assertIn("padding: 2.5px 8.5px", edged)  # 1.5 px edge on each side makes up the rest

    def test_the_word_is_in_capitals_in_the_report_language(self):
        i18n.set_lang("de")
        for name, render in RENDERERS:
            for action in ACTIONS:
                with self.subTest(renderer=name, action=action):
                    shown = i18n.action(action).upper()
                    self.assertIn(f">{shown}<", render(row(action=action), LABELS))
        self.assertIn(">REDUZIEREN<", brief.action_row(row(action="REDUCE"), LABELS))

    def test_the_weekly_report_tags_use_the_palette_and_keep_the_line_colours(self):
        for action, (bg, fg, edge) in TABLE.items():
            with self.subTest(action=action):
                tag = weekly._tag(action)
                self.assertIn(f"background:{bg};color:{fg}", tag)
                self.assertEqual("border:1.5px solid " + edge in tag if edge else "border" in tag, bool(edge))
        self.assertEqual(weekly.ACTION_COLOUR["SELL"], weekly.RED)  # the lines of the price cards are not changed
        self.assertEqual(weekly.ACTION_COLOUR["WATCH"], weekly.NAVY)
        self.assertEqual(weekly.ACTION_COLOUR["REVIEW"], weekly.AMBER)


def brief_fill(html):
    return re.findall(r'left: ([\d.]+)%; width: ([\d.]+)%; top: 0; height: 8px; background: (#\w+)', html)


def mail_cells(html):
    """The cells of the e-mail bar in order: ('track'|'fill'|'tick', width percent or None, colour)."""
    table = re.search(r'<table role="presentation" class="zero-bar".*?</table>', html, re.S).group(0)
    out = []
    for cell in re.findall(r"<td [^>]*>.*?</td>", table, re.S):
        if "width:2px" in cell:
            out.append(("tick", None, re.search(r"background:(#\w+)", cell).group(1)))
        else:
            width = float(re.search(r'width="([\d.]+)%"', cell).group(1))
            colour = re.search(r"background:(#\w+)", cell).group(1)
            out.append(("track" if colour == brief.TRACK else "fill", width, colour))
    return out


class BarTests(Restore):
    # (action, distance, broken, side, fill length, colour, value colour)
    CASES = (
        ("HOLD", 30.0, False, "right", 40.0, brief.NAVY, brief.INK),       # far above: clamped at the 40% of room
        ("HOLD", 20.0, False, "right", 40.0, brief.NAVY, brief.INK),
        ("HOLD", 15.0, False, "right", 30.0, brief.NAVY, brief.INK),
        ("HOLD", 12.0, False, "right", 24.0, brief.AMBER, "#8A5700"),      # near the level: amber under 15
        ("HOLD", 0.2, False, "right", 2.0, brief.AMBER, "#8A5700"),        # minimum fill
        ("HOLD", 0.0, False, None, 0.0, None, "#8A5700"),                  # exactly zero: no fill
        ("HOLD", -2.5, False, "left", 5.0, brief.AMBER, "#8A5700"),
        ("HOLD", -45.0, False, "left", 60.0, brief.AMBER, "#8A5700"),      # clamped at the 60% of room
        ("SELL", 8.0, False, "right", 16.0, brief.RED, brief.RED),         # a SELL that is not broken: red
        ("SELL", -3.3, True, "left", 6.6, brief.RED, brief.RED),           # broken, below the level
        ("SELL", 1.4, True, "right", 2.8, brief.GREEN, brief.GREEN),       # broken and back above: green
        ("HOLD", 0.0, True, None, 0.0, None, brief.GREEN),                 # broken at exactly zero: green value
    )

    def test_plan_matrix(self):
        for action, pct, is_broken, side, length, colour, tone in self.CASES:
            with self.subTest(action=action, pct=pct, broken=is_broken):
                plan = brief.bar_plan(row(action=action, above_stop_pct=pct, stop_broken=is_broken))
                self.assertAlmostEqual(plan["length"], length, places=6)
                if length:
                    self.assertEqual(plan["colour"], colour)
                self.assertEqual(plan["tone"], tone)
                if side == "left":
                    self.assertAlmostEqual(plan["start"] + plan["length"], 60.0)  # the fill ends at the mark
                elif side == "right":
                    self.assertEqual(plan["start"], 60.0)

    def test_the_length_is_two_percent_of_the_track_per_point_within_the_room(self):
        for pct in (-45, -30, -29.9, -1, -0.1, 0.1, 1, 19.9, 20, 20.1, 80):
            with self.subTest(pct=pct):
                room = 60 if pct < 0 else 40
                want = min(max(abs(pct) * 2, 2), room)
                self.assertAlmostEqual(brief.bar_plan(row(above_stop_pct=pct))["length"], want, places=6)

    def test_brief_bar_has_the_track_the_zero_mark_and_the_fill_beside_it(self):
        for action, pct, is_broken, side, length, colour, tone in self.CASES:
            with self.subTest(action=action, pct=pct, broken=is_broken):
                html = brief.action_row(row(action=action, above_stop_pct=pct, stop_broken=is_broken), LABELS)
                self.assertIn(f"height: 8px; background: {brief.TRACK}; border-radius: 4px; overflow: hidden", html)
                self.assertIn(f"left: 60%; margin-left: -1px; top: -2px; width: 2px; height: 12px; background: {brief.INK}",
                              html)
                found = brief_fill(html)
                if side is None:
                    self.assertEqual(found, [])
                else:
                    [(start, width, fill)] = found
                    self.assertAlmostEqual(float(width), length, places=2)
                    self.assertEqual(fill, colour)
                    self.assertAlmostEqual(float(start), 60 - length if side == "left" else 60, places=2)
                self.assertRegex(html, rf'font-weight: 600; color: {tone}">')

    def test_e_mail_bar_cells_match_the_geometry(self):
        for action, pct, is_broken, side, length, colour, tone in self.CASES:
            with self.subTest(action=action, pct=pct, broken=is_broken):
                html = brief_email._action(row(action=action, above_stop_pct=pct, stop_broken=is_broken), LABELS)
                cells = mail_cells(html)
                kinds = [c[0] for c in cells]
                self.assertEqual(kinds.count("tick"), 1)
                self.assertEqual(cells[kinds.index("tick")][2], brief.INK)
                before = sum(c[1] for c in cells[:kinds.index("tick")])
                after = sum(c[1] for c in cells[kinds.index("tick") + 1:])
                self.assertAlmostEqual(before + (0 if side == "right" else 0), 60.0 if side != "left" else 60.0, places=1)
                self.assertAlmostEqual(before + after, 100.0, places=1)
                fills = [c for c in cells if c[0] == "fill"]
                if side is None:
                    self.assertEqual(fills, [])
                else:
                    [(_k, width, fill)] = fills
                    self.assertAlmostEqual(width, length, places=1)
                    self.assertEqual(fill, colour)
                    self.assertEqual(kinds.index("fill") < kinds.index("tick"), side == "left")
                self.assertRegex(html, rf'<td align="right" style="[^"]*color: {tone}">')

    def test_unknown_distance_is_a_muted_dash_with_the_track_and_the_mark_but_no_fill(self):
        for name, render in RENDERERS:
            with self.subTest(renderer=name):
                html = render(row(action="SELL", above_stop_pct=None), LABELS)
                self.assertIn(f"color: {brief.MUTED}", html)
                self.assertIn(">–<", html)
                self.assertIn(brief.TRACK, html)
                self.assertIn(brief.INK, html)
                if name == "brief":
                    self.assertEqual(brief_fill(html), [])
                    self.assertIn("left: 60%", html)
                else:
                    self.assertEqual([c for c in mail_cells(html) if c[0] == "fill"], [])

    def test_the_bar_is_the_same_in_german_and_english(self):
        for name, render in RENDERERS:
            for pct in (-3.3, 0.0, 12.0, 25.0):
                with self.subTest(renderer=name, pct=pct):
                    card = row(above_stop_pct=pct)
                    i18n.set_lang("de")
                    de = brief_fill(render(card, LABELS)) if name == "brief" else mail_cells(render(card, LABELS))
                    i18n.set_lang("en")
                    en = brief_fill(render(card, LABELS)) if name == "brief" else mail_cells(render(card, LABELS))
                    self.assertEqual(de, en)

    def test_the_e_mail_bar_uses_table_cells_only(self):
        for pct in (-3.3, 0.0, 12.0, None):
            html = brief_email._action(row(above_stop_pct=pct), LABELS)
            bar = html[html.index('class="zero-bar"'):]
            bar = bar[:bar.index("</table>")]
            for banned in ("display", "flex", "grid", "position", "shadow", "float", "calc("):
                with self.subTest(pct=pct, banned=banned):
                    self.assertNotIn(banned, bar)

    def test_the_e_mail_row_is_well_formed(self):
        for card in (row(), broken(), broken(1.4, recovery_text="↺ Back at or above 164.50 (provisional) · x")):
            html = brief_email._action(card, LABELS)
            self.assertEqual(len(re.findall(r"<table\b", html)), len(re.findall(r"</table>", html)))
            self.assertEqual(len(re.findall(r"<tr>", html)), len(re.findall(r"</tr>", html)))
            self.assertEqual(len(re.findall(r"<td\b", html)), len(re.findall(r"</td>", html)))

    def test_the_numbers_the_labels_and_the_captions_do_not_change(self):
        html = brief.action_row(broken(), LABELS)
        for text in ("From broken low", "−3.3%", "Price 159.04 · low broken at 164.50", "Testwerk AG", "A short rationale."):
            self.assertIn(text, html)
        self.assertIn("Above stop", brief.action_row(row(), LABELS))


class BreachWeeksTests(unittest.TestCase):
    def test_weeks_from_the_run_date_and_the_age(self):
        # Monday 14 Dec 2026 is in ISO week 51: the last completed week is 50, and 50 + 4 is week 1 of 2027
        self.assertEqual(stop_view.breach_weeks("2026-12-14T07:00:00", 0), (50, 1))
        self.assertEqual(stop_view.breach_weeks("2026-12-14T07:00:00", 1), (49, 53))
        self.assertEqual(stop_view.breach_weeks("2026-12-14T07:00:00", 3), (47, 51))

    def test_four_weeks_are_added_across_a_year_change(self):
        # 2026 has 53 ISO weeks: 2026-W53 starts on Monday 28 Dec 2026, 2027-W01 on 4 Jan 2027
        self.assertEqual(stop_view.breach_weeks(date(2027, 1, 18), 0), (2, 6))
        self.assertEqual(stop_view.breach_weeks(date(2027, 1, 4), 0), (53, 4))    # W53 of 2026 + 4 weeks = 2027-W04
        self.assertEqual(stop_view.breach_weeks(date(2027, 1, 11), 1), (53, 4))
        self.assertEqual(stop_view.breach_weeks(date(2026, 12, 28), 0), (52, 3))  # 2026-W52 + 4 weeks = 2027-W03
        self.assertEqual(stop_view.breach_weeks(date(2025, 12, 29), 0), (52, 4))  # 2025-W52 + 4 weeks = 2026-W04

    def test_a_week_is_completed_at_the_weekend_or_friday_from_23_00(self):
        self.assertEqual(stop_view.breach_weeks(datetime(2026, 12, 11, 22, 0), 0)[0], 49)
        self.assertEqual(stop_view.breach_weeks(datetime(2026, 12, 11, 23, 0), 0)[0], 50)
        self.assertEqual(stop_view.breach_weeks(datetime(2026, 12, 12, 8, 0), 0)[0], 50)
        self.assertEqual(stop_view.breach_weeks(datetime(2026, 12, 13, 8, 0), 0)[0], 50)
        self.assertEqual(stop_view.breach_weeks(datetime(2026, 12, 14, 8, 0), 0)[0], 50)


PILL_EN = "✕ 9-month low 164.50 broken · week 50 · signal until week 1"
PILL_DE = "✕ 9-Monats-Tief 164,50 gebrochen · KW 50 · Signal bis KW 1"
BREACH_BG, BREACH_FG = "#F4DAD7", "#8C1A13"


class BreachPillTests(Restore):
    def test_text_colours_shape_and_place_in_english_and_german(self):
        for lang, text in (("en", PILL_EN), ("de", PILL_DE)):
            i18n.set_lang(lang)
            for name, render in RENDERERS:
                with self.subTest(language=lang, renderer=name):
                    labels = brief._labels()
                    html = render(broken(breach_weeks_ago=0), labels)
                    self.assertRegex(html, rf"border-radius: 999px; font-size: 11.5px; font-weight: 600; "
                                           rf"background: {BREACH_BG}; color: {BREACH_FG}[^>]*>{re.escape(text)}<")
                    self.assertIn("padding: 3px 9px", html)
                    # under the rationale and above the distance line
                    self.assertLess(html.index("A short rationale."), html.index(text))
                    self.assertLess(html.index(text), html.index(labels["from_broken_low"]))

    def test_the_level_follows_the_number_format_of_the_language(self):
        i18n.set_lang("en")
        self.assertIn("low 1 164.50 broken", brief.breach_text(broken(breach_level=1164.5, breach_weeks_ago=0)))
        i18n.set_lang("de")
        self.assertIn("Tief 164,50 gebrochen", brief.breach_text(broken(breach_weeks_ago=0)))
        self.assertIn("Tief 1.164,50 gebrochen", brief.breach_text(broken(breach_level=1164.5, breach_weeks_ago=0)))

    def test_the_weeks_for_a_breach_0_1_and_3_weeks_ago_and_over_a_year_change(self):
        cases = (("2026-12-14T07:00:00", 0, "week 50", "week 1"), ("2026-12-14T07:00:00", 1, "week 49", "week 53"),
                 ("2026-12-14T07:00:00", 3, "week 47", "week 51"), ("2027-01-11T07:00:00", 1, "week 53", "week 4"),
                 ("2027-01-04T07:00:00", 0, "week 53", "week 4"), ("2027-01-11T07:00:00", 0, "week 1", "week 5"))
        for run, ago, first, last in cases:
            with self.subTest(run=run, ago=ago):
                text = brief.breach_text(broken(breach_weeks_ago=ago, run_date=run))
                self.assertIn(f"· {first} ·", text)
                self.assertTrue(text.endswith(f"signal until {last}"), text)

    def test_never_both_pills_and_none_when_not_broken_or_without_a_level(self):
        recovery = "↺ Back at or above 164.50 (provisional) · signal ends on a weekly close at or above 164.50"
        for name, render in RENDERERS:
            with self.subTest(renderer=name):
                both = render(broken(1.4, recovery_text=recovery, breach_weeks_ago=0), LABELS)
                self.assertIn(recovery, both)
                self.assertNotIn("9-month low", both)
                self.assertNotIn(BREACH_BG, both)
                self.assertNotIn("9-month low", render(row(), LABELS))
                self.assertNotIn("9-month low", render(row(breach_level=164.5, breach_weeks_ago=1,
                                                           run_date="2026-12-14T07:00:00"), LABELS))
                self.assertNotIn("9-month low", render(broken(breach_level=None), LABELS))
                self.assertNotIn("9-month low", render(broken(breach_weeks_ago=None), LABELS))

    def test_the_recovery_pill_keeps_its_text_and_takes_the_round_shape(self):
        recovery = "↺ Back at or above 164.50 (provisional) · signal ends on a weekly close at or above 164.50"
        for name, render in RENDERERS:
            with self.subTest(renderer=name):
                html = render(broken(1.4, recovery_text=recovery), LABELS)
                self.assertRegex(html, rf"border-radius: 999px; font-size: 11.5px; font-weight: 600; "
                                       rf"background: #DCEBE2; color: #14502F[^>]*>{re.escape(recovery)}<")

    def test_the_german_text_has_a_key_in_the_translations(self):
        key = "✕ 9-month low {level} broken · week {w1} · signal until week {w2}"
        self.assertEqual(i18n.DE[key], "✕ 9-Monats-Tief {level} gebrochen · KW {w1} · Signal bis KW {w2}")

    def test_the_weekly_report_and_the_web_view_have_no_breach_pill(self):
        self.assertNotIn("9-month low {level} broken", Path(weekly.__file__).read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
