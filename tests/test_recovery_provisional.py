"""The provisional recovery above a broken 9-month low (#174): while the breach is still active, a price back at or
above the broken level in the open week is shown in the daily brief, the AI facts and the system prompt. The rule
still says SELL. All prices here are generated; no AI call, no network."""
import dataclasses
import re
import sqlite3
import subprocess
import unittest
from datetime import date, datetime, time, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import anthropic

from boersen_agent import agent as agent_mod
from boersen_agent import analyst, brief, brief_email, i18n
from boersen_agent import suggest as S
from boersen_agent.web.store_ro import ReadOnlyStore
from tests import test_suggest as ts
from tests.test_agent import AgentFixture, FakeAI

MON = date(2026, 1, 5)  # a Monday; the weekly closes are Fridays
# 38 weeks at 30, then a 9-month low of 24.68 that the next week's close (24.00) breaks.
BREAK = [30.0] * 38 + [24.68, 24.00]


def daily_series(closes, open_prices=()):
    """One price per completed week (its Friday), then the open week's prices (Monday on)."""
    out = [((MON + timedelta(weeks=i, days=4)).isoformat(), c) for i, c in enumerate(closes)]
    open_monday = MON + timedelta(weeks=len(closes))
    out += [((open_monday + timedelta(days=j)).isoformat(), p) for j, p in enumerate(open_prices)]
    return out


def wednesday_noon(n_closes):
    return datetime.combine(MON + timedelta(weeks=n_closes, days=2), time(12, 0))


def flag(closes, open_prices, asof=None):
    daily = daily_series(closes, open_prices)
    lv = S.live_metrics(daily, asof or wednesday_noon(len(closes)), 39, 15, None)
    return lv.recovery_provisional


class LiveFlagTests(unittest.TestCase):
    """live_metrics: the flag is on when the breach is active, the open week is at or above the broken level."""

    def test_open_week_at_or_above_the_broken_low_is_on(self):
        self.assertTrue(flag(BREAK, [25.0, 25.03]))  # above
        self.assertTrue(flag(BREAK, [24.90, 24.68]))  # exactly at the level

    def test_open_week_below_the_broken_low_is_off(self):
        self.assertFalse(flag(BREAK, [25.0, 24.50]))

    def test_a_completed_weekly_close_at_the_level_ends_the_breach(self):
        self.assertFalse(flag(BREAK + [24.68], [25.03]))

    def test_a_completed_weekly_close_below_the_level_keeps_the_breach(self):
        self.assertTrue(flag(BREAK + [24.67], [25.03]))

    def test_breach_four_weeks_old_is_still_active(self):
        self.assertTrue(flag(BREAK + [24.20] * 4, [25.03]))

    def test_breach_five_weeks_old_is_past_the_memory(self):
        self.assertFalse(flag(BREAK + [24.20] * 5, [25.03]))

    def test_no_active_breach_is_off(self):
        self.assertFalse(flag([30.0] * 40, [31.0]))  # never broken

    def test_no_open_week_is_off(self):
        # Saturday after the last completed week: nothing is open
        saturday = datetime.combine(MON + timedelta(weeks=len(BREAK) - 1, days=5), time(12, 0))
        self.assertFalse(flag(BREAK, [], asof=saturday))
        # Friday from 23:00: the open week is final, and its close (25.03) ends the breach
        friday_late = datetime.combine(MON + timedelta(weeks=len(BREAK), days=4), time(23, 0))
        self.assertFalse(flag(BREAK, [25.0, 25.03], asof=friday_late))

    def test_no_price_yet_this_week_is_off(self):
        monday_early = datetime.combine(MON + timedelta(weeks=len(BREAK)), time(9, 0))
        self.assertFalse(flag(BREAK, [], asof=monday_early))

    def test_rule_results_are_the_same_with_and_without_the_flag(self):
        lv = S.live_metrics(daily_series(BREAK, [25.0, 25.03]), wednesday_noon(len(BREAK)), 39, 15, None)
        self.assertTrue(lv.recovery_provisional)
        with_flag = ts.ev(live=lv).as_dict()
        without = ts.ev(live=dataclasses.replace(lv, recovery_provisional=False)).as_dict()
        self.assertEqual(with_flag["action"], "SELL")
        for k in ("action", "confidence", "reasons", "score"):
            if k in with_flag:
                self.assertEqual(with_flag[k], without[k], k)
        self.assertEqual(with_flag["reasons"], without["reasons"])


class FactPackTests(unittest.TestCase):
    def test_live_facts_carry_the_flag_next_to_the_breach_fields(self):
        lv = {"price": 25.03, "stop": 24.68, "dist_to_stop_pct": 1.4, "stop_breach_confirmed": True,
              "breach_level": 24.68, "recovery_provisional": True}
        facts = analyst.live_facts(lv)
        self.assertIs(facts["recovery_provisional"], True)
        self.assertEqual((facts["stop_breach_confirmed"], facts["breach_level"]), (True, 24.68))

    def test_a_stored_live_dict_without_the_key_gets_false(self):
        facts = analyst.live_facts({"price": 10.5, "stop": 10.2, "dist_to_stop_pct": 2.9})
        self.assertIs(facts["recovery_provisional"], False)

    def test_security_without_live_data_has_no_live_block(self):
        self.assertIsNone(analyst.live_facts(None))

    def test_daily_and_issue_packs_use_the_same_block(self):
        s = S.Suggestion(key="K", name="Testwerk", action="SELL", confidence=70,
                         live={"price": 25.03, "stop": 24.68, "stop_breach_confirmed": True, "breach_level": 24.68,
                               "recovery_provisional": True})
        self.assertIs(analyst._sug(s)["live"]["recovery_provisional"], True)

    def test_system_prompt_explains_the_flag(self):
        text = analyst.system_prompt()
        self.assertIn("live.recovery_provisional", text)
        self.assertIn("provisionally back at or above", text)
        self.assertIn("Only a completed weekly close", text)
        self.assertIn("do not call the recovery confirmed", text)
        self.assertIn("do not override SELL because of this flag alone", text)


class BriefRowTests(unittest.TestCase):
    LIVE = {"recovery_provisional": True, "breach_level": 24.68, "stop_breach_confirmed": True}

    def card(self, **kw):
        base = {"action": "SELL", "confidence": "70", "name": "Testwerk", "sub": "", "text": "Rule still says SELL.",
                "override": None, "above_stop_pct": 1.4, "stop_broken": True,
                "caption": "Price 25.03 · low broken at 24.68", "closes": None, "stops": None,
                "recovery_text": None}
        base.update(kw)
        return base

    def test_pill_text_in_english(self):
        self.assertEqual(brief.recovery_text(self.LIVE),
                         "↺ Back at or above 24.68 (provisional) · signal ends on a weekly close at or above 24.68")

    def test_pill_text_in_german_uses_the_german_number_format(self):
        i18n.set_lang("de")
        try:
            self.assertEqual(brief.recovery_text(self.LIVE),
                             "↺ Wieder ab 24,68 (vorläufig) · Signal endet bei Wochenschluss ab 24,68")
        finally:
            i18n.set_lang("en")

    def test_no_pill_without_the_flag_or_the_key_or_a_level(self):
        self.assertIsNone(brief.recovery_text({"recovery_provisional": False, "breach_level": 24.68}))
        self.assertIsNone(brief.recovery_text({"stop_breach_confirmed": True, "breach_level": 24.68}))
        self.assertIsNone(brief.recovery_text({"recovery_provisional": True, "breach_level": None}))
        self.assertIsNone(brief.recovery_text(None))

    def test_pdf_row_shows_the_pill_with_its_level_and_only_when_flagged(self):
        labels = brief._labels()
        flagged = brief.action_row(self.card(recovery_text=brief.recovery_text(self.LIVE)), labels)
        self.assertIn("↺ Back at or above 24.68 (provisional)", flagged)
        plain = brief.action_row(self.card(), labels)
        self.assertNotIn("↺", plain)
        self.assertNotIn("Back at or above", plain)

    def test_email_row_shows_the_same_pill_in_a_mail_safe_layout(self):
        labels = brief._labels()
        flagged = brief_email._action(self.card(recovery_text=brief.recovery_text(self.LIVE)), labels)
        self.assertIn("↺ Back at or above 24.68 (provisional) · signal ends on a weekly close at or above 24.68",
                      flagged)
        self.assertNotIn("display: flex", flagged)
        self.assertNotIn("display: grid", flagged)
        plain = brief_email._action(self.card(), labels)
        self.assertNotIn("↺", plain)

    def test_a_broken_row_with_the_recovery_pill_never_also_shows_the_breach_pill(self):
        labels = brief._labels()
        row = self.card(recovery_text=brief.recovery_text(self.LIVE), breach_level=24.68, breach_weeks_ago=0,
                        run_date="2026-07-22T10:00:00")
        for html in (brief.action_row(row, labels), brief_email._action(row, labels)):
            self.assertIn("↺ Back at or above", html)
            self.assertNotIn("✕ 9-month low", html)
        row["recovery_text"] = None
        for html in (brief.action_row(row, labels), brief_email._action(row, labels)):
            self.assertIn("✕ 9-month low 24.68 broken", html)
            self.assertNotIn("↺", html)

    def test_pill_colours_are_the_green_of_the_brief(self):
        self.assertEqual((brief.RECOVERY_BG, brief.RECOVERY_FG), ("#DCEBE2", "#14502F"))


class RecoveryDailyRun(AgentFixture):
    """The daily run on the generated fixture. BSP's low is broken there (see test_broken_stop); the flag is set
    on it by wrapping live_metrics, since the fixture's last price is below the level."""

    def flagged_metrics(self, real):
        def wrapped(*args, **kwargs):
            lv = real(*args, **kwargs)
            if lv is not None and lv.stop_breach_confirmed:
                return dataclasses.replace(lv, recovery_provisional=True)
            return lv
        return wrapped

    def test_flagged_row_shows_the_pill_in_the_card_and_the_e_mail(self):
        self.cfg.email_enabled, self.cfg.email_daily_format = True, "html"
        real = agent_mod.live_metrics
        with mock.patch.object(agent_mod, "live_metrics", side_effect=self.flagged_metrics(real)), \
             mock.patch.multiple(agent_mod.mailer, send_report=mock.DEFAULT, send_html=mock.DEFAULT):
            self.run_agent(FakeAI())
        day = "2026-11-05"
        cards = {it["key"]: it["data"] for it in self.store.chart_inputs(day, "daily") if it["kind"] == "brief_action"}
        bsp = cards["US0000000009"]
        stored = ReadOnlyStore(sqlite3.connect(self.cfg.db_path)).suggestions(day, "daily")
        lv = next(x for x in stored if x["key"] == "US0000000009")["detail"]["live"]
        self.assertTrue(lv["recovery_provisional"])
        self.assertEqual(bsp["recovery_text"], brief.recovery_text(lv))
        self.assertIn("24.68" if lv["breach_level"] == 24.68 else f"{lv['breach_level']:.2f}", bsp["recovery_text"])
        # the fake AI call differs from the rule here (HOLD against the rule's SELL): the pill still shows
        self.assertNotEqual(bsp["action"], "SELL")
        email = Path(self.cfg.reports_dir / f"{day}_daily-brief-email.html").read_text(encoding="utf-8")
        self.assertIn("↺ Back at or above", email)

    def test_without_the_flag_no_row_has_the_pill(self):
        self.cfg.email_enabled, self.cfg.email_daily_format = True, "html"
        with mock.patch.multiple(agent_mod.mailer, send_report=mock.DEFAULT, send_html=mock.DEFAULT):
            self.run_agent(FakeAI())
        day = "2026-11-05"
        cards = [it["data"] for it in self.store.chart_inputs(day, "daily") if it["kind"] == "brief_action"]
        self.assertTrue(cards)
        self.assertTrue(all(not c.get("recovery_text") for c in cards))
        email = Path(self.cfg.reports_dir / f"{day}_daily-brief-email.html").read_text(encoding="utf-8")
        self.assertNotIn("↺", email)

    def test_four_flagged_rows_still_fit_one_page(self):
        real_daily = brief.daily_data
        pill = brief.recovery_text({"recovery_provisional": True, "breach_level": 24.68})
        rationale = ("Rule still says SELL: the 9-month low broke at 24.68 and the price is back at 25.03 this week. "
                     "Only a weekly close at or above 24.68 ends the signal, so keep the sell order until then.")

        def four_flagged(*args, **kwargs):
            data = real_daily(*args, **kwargs)
            self.assertTrue(data["actions"], "the fixture has at least one action row")
            row = dict(data["actions"][0], recovery_text=pill, text=rationale)  # a typical two-sentence rationale
            data["actions"] = [dict(row) for _ in range(4)]
            return data

        with mock.patch.object(brief, "daily_data", side_effect=four_flagged):
            paths = self.run_agent(FakeAI())
        daily_html = next(p for p in paths if p.name.endswith("daily-brief.html"))
        daily_pdf = daily_html.with_name("print-check.pdf")  # the daily run writes no PDF (#264); print the page here
        brief.write_pdf(daily_html, daily_pdf)
        pages = subprocess.run(["pdfinfo", str(daily_pdf)], capture_output=True, text=True, check=True).stdout
        self.assertIn("Pages:           1", pages)
        text = subprocess.run(["pdftotext", str(daily_pdf), "-"], capture_output=True, text=True, check=True).stdout
        self.assertGreaterEqual(text.count("Back at or above 24.68"), 4)


GERMAN_PILL = "↺ Wieder ab 24,68 (vorläufig) · Signal endet bei Wochenschluss ab 24,68"
ENGLISH_PILL = "↺ Back at or above 24.68 (provisional) · signal ends on a weekly close at or above 24.68"
LIVE_FLAG = {"recovery_provisional": True, "breach_level": 24.68, "stop_breach_confirmed": True}


def _flagged(real, level=24.68):
    """Wrap agent_mod.live_metrics so the BSP low reads as a provisional recovery at a fixed level. The generated
    fixture breaks at a level that differs between runs (24.68 or 129.75), so the German text is pinned here."""
    def wrapped(*args, **kwargs):
        lv = real(*args, **kwargs)
        if lv is not None and lv.stop_breach_confirmed:
            return dataclasses.replace(lv, recovery_provisional=True, breach_level=level)
        return lv
    return wrapped


def assert_pill(test, html, text):
    """The pill is an element with the brief's green (background #DCEBE2, text #14502F) and carries the text."""
    test.assertRegex(html, r"background: #DCEBE2; color: #14502F[^>]*>" + re.escape(text))


def no_credentials_client(*args, **kwargs):
    """Stands in for anthropic.Anthropic with no credentials, as the SDK behaves: the constructor refuses with the same
    TypeError, so analyst maps it to AnalystError and no messages request is ever sent."""
    raise TypeError("Could not resolve authentication method: no API key")


class _FlaggedRun(AgentFixture):
    """Daily runs on the generated fixture, with or without the provisional flag, in one report language."""

    def run_daily(self, lang="en", ai=None, flagged=True):
        self.cfg.email_enabled, self.cfg.email_daily_format, self.cfg.report_language = True, "html", lang
        # The breach level is pinned on purpose (see the PR body): the German text is checked at 24,68.
        live = _flagged(agent_mod.live_metrics) if flagged else agent_mod.live_metrics
        with mock.patch.object(agent_mod, "live_metrics", side_effect=live), \
             mock.patch.multiple(agent_mod.mailer, send_report=mock.DEFAULT, send_html=mock.DEFAULT):
            return self.run_agent(ai)

    def read_report(self, name):
        return (self.cfg.reports_dir / f"2026-11-05_{name}").read_text(encoding="utf-8")


class RecoveryGermanBriefTests(_FlaggedRun):
    def setUp(self):
        super().setUp()
        self.addCleanup(i18n.set_lang, "en")

    def test_german_brief_shows_the_pill_and_german_lang(self):
        self.run_daily("de", FakeAI())
        html = self.read_report("daily-brief.html")
        self.assertIn('<html lang="de">', html)
        self.assertIn(GERMAN_PILL, html)
        self.assertNotIn("Back at or above", html)
        self.assertNotIn("(provisional)", html)
        assert_pill(self, html, GERMAN_PILL)

    def test_german_e_mail_shows_the_pill_in_a_row_without_flex_or_grid(self):
        self.run_daily("de", FakeAI())
        email = self.read_report("daily-brief-email.html")
        self.assertIn(GERMAN_PILL, email)
        self.assertNotIn("Back at or above", email)
        self.assertNotIn("(provisional)", email)
        self.assertNotIn("display: flex", email)
        self.assertNotIn("display: grid", email)
        assert_pill(self, email, GERMAN_PILL)

    def test_german_row_without_the_flag_has_no_pill(self):
        self.run_daily("de", FakeAI(), flagged=False)
        html = self.read_report("daily-brief.html")
        email = self.read_report("daily-brief-email.html")
        self.assertIn('<html lang="de">', html)
        for text in (html, email):
            self.assertNotIn("↺", text)
            self.assertNotIn("Wieder ab", text)

    def test_english_run_after_a_german_run_is_english_again(self):
        self.run_daily("de", FakeAI())
        self.run_daily("en", FakeAI())
        html = self.read_report("daily-brief.html")
        self.assertIn('<html lang="en">', html)
        self.assertIn(ENGLISH_PILL, html)
        self.assertNotIn("Wieder ab", html)

    def test_fixed_level_german_row_text_in_brief_and_e_mail_renderers(self):
        captured = {}
        real_daily = brief.daily_data

        def capture(*args, **kwargs):
            captured["data"] = real_daily(*args, **kwargs)
            return captured["data"]

        with mock.patch.object(brief, "daily_data", side_effect=capture), \
             mock.patch.multiple(agent_mod.mailer, send_report=mock.DEFAULT, send_html=mock.DEFAULT):
            self.run_daily("de", FakeAI(), flagged=False)
        data = dict(captured["data"])
        self.assertTrue(data["actions"], "the fixture has at least one action row")
        i18n.set_lang("de")
        data["lang"] = "de"
        data["actions"] = [dict(data["actions"][0], recovery_text=brief.recovery_text(LIVE_FLAG))]
        self.assertIn(GERMAN_PILL, brief.render(data))
        self.assertIn(GERMAN_PILL, brief_email.render_email(data))


class RecoveryRulesOnlyTests(_FlaggedRun):
    """A run with no AI client (no key in the environment): the rules alone carry the pill and the SELL."""

    def setUp(self):
        super().setUp()
        self.addCleanup(i18n.set_lang, "en")

    def run_rules_only(self, lang="en", flagged=True):
        with mock.patch.dict("os.environ", {}, clear=True), \
             mock.patch.object(anthropic, "Anthropic", no_credentials_client):
            self.run_daily(lang, ai=None, flagged=flagged)

    def bsp_card(self):
        cards = {it["key"]: it["data"] for it in self.store.chart_inputs("2026-11-05", "daily")
                 if it["kind"] == "brief_action"}
        return cards["US0000000009"]

    def first_reason(self):
        stored = ReadOnlyStore(sqlite3.connect(self.cfg.db_path)).suggestions("2026-11-05", "daily")
        detail = next(x for x in stored if x["key"] == "US0000000009")["detail"]
        return brief.reason(detail["reasons"][0]["text"])

    def test_rules_only_run_shows_the_pill_in_the_html_card_and_the_e_mail(self):
        self.run_rules_only()
        html = self.read_report("daily-brief.html")
        email = self.read_report("daily-brief-email.html")
        for text in (html, email):
            self.assertIn(ENGLISH_PILL, text)
            assert_pill(self, text, ENGLISH_PILL)
        bsp = self.bsp_card()
        self.assertEqual(bsp["action"], "SELL")
        self.assertEqual(bsp["recovery_text"], ENGLISH_PILL)

    def test_rules_only_card_text_is_the_rules_first_reason(self):
        self.run_rules_only()
        reason = self.first_reason()
        self.assertTrue(reason)
        self.assertEqual(self.bsp_card()["text"], reason)
        for text in (self.read_report("daily-brief.html"), self.read_report("daily-brief-email.html")):
            self.assertIn(brief.esc(reason), text)

    def test_rules_only_run_sends_no_ai_request_and_has_no_ai_text(self):
        # The client constructor is still tried (twice in a run) and refuses without credentials, so no request is
        # ever sent; the report carries no AI text. Only the reports are asserted, not the attempts.
        self.run_rules_only()
        for name in ("daily-brief.html", "daily-brief-email.html"):
            text = self.read_report(name)
            self.assertNotIn("Test headline", text)
            self.assertNotIn("test rationale", text)

    def test_rules_only_run_without_the_flag_has_no_pill(self):
        self.run_rules_only(flagged=False)
        for name in ("daily-brief.html", "daily-brief-email.html"):
            self.assertNotIn("↺", self.read_report(name))

    def test_german_rules_only_run_shows_the_german_pill(self):
        self.run_rules_only("de")
        for name in ("daily-brief.html", "daily-brief-email.html"):
            text = self.read_report(name)
            self.assertIn(GERMAN_PILL, text)
            assert_pill(self, text, GERMAN_PILL)


if __name__ == "__main__":
    unittest.main()
