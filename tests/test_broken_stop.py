"""A broken 9-month low (#173): after a weekly close breaks the low, the pages and reports show the broken low and
the distance from it, and the stored live numbers stay as they were. All prices here are generated."""
import json
import re
import sqlite3
import unittest
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from fastapi.testclient import TestClient

from boersen_agent import agent as agent_mod
from boersen_agent import analyst, brief, brief_email, i18n, report
from boersen_agent import rules as R
from boersen_agent.stop_view import shown_stop
from boersen_agent.web.store_ro import ReadOnlyStore
from tests import positions_support as ps
from tests import web_support as ws
from tests.overview_support import live, save_daily
from tests.test_agent import AgentFixture, FakeAI

# 39 weeks at 110, then a low at 100, a weekly close of 95 that breaks it, and 96.6 the next week.
BREACH = [110.0] * 39 + [100.0, 95.0, 96.6]


def stored_live(closes):
    """The live numbers the daily run stores for a series: the rolling stop includes the breach close."""
    info = R.nine_month(closes)
    price = closes[-1]
    return {"price": price, "stop": info.level, "dist_to_stop_pct": (price - info.level) / info.level * 100,
            "stop_breach_confirmed": info.confirmed_breach, "breach_weeks_ago": info.breach_weeks_ago,
            "breach_level": info.breach_level}


BROKEN = stored_live(BREACH)  # level 95.0 stored, broken at 100.0, price 96.6
NEAR = live(10.5, 10.2, 2.9)  # not broken: a plain near-stop row


class StopViewTests(unittest.TestCase):
    def test_breach_close_is_broken_at_the_low_and_distance_is_from_it(self):
        self.assertEqual(BROKEN["stop"], 95.0)  # the stored rolling stop, unchanged (criterion 13)
        self.assertTrue(BROKEN["stop_breach_confirmed"])
        view = shown_stop(BROKEN)
        self.assertEqual(view["stop"], 100.0)
        self.assertAlmostEqual(view["dist_to_stop_pct"], -3.4, places=6)
        self.assertTrue(view["stop_broken"])

    def test_a_second_lower_close_moves_the_broken_low_to_it(self):
        info = R.nine_month(BREACH + [94.0])
        view = shown_stop(stored_live(BREACH + [94.0]))
        self.assertEqual(info.breach_level, 95.0)
        self.assertEqual(view["stop"], 95.0)
        self.assertAlmostEqual(view["dist_to_stop_pct"], (94.0 - 95.0) / 95.0 * 100, places=6)

    def test_a_weekly_close_back_above_the_low_is_not_broken(self):
        closes = [110.0] * 39 + [100.0, 95.0, 101.0]
        stored = stored_live(closes)
        self.assertFalse(stored["stop_breach_confirmed"])
        self.assertEqual(shown_stop(stored)["stop_broken"], False)
        self.assertEqual(shown_stop(stored)["stop"], stored["stop"])

    def test_an_expired_breach_is_not_broken(self):
        closes = [110.0] * 39 + [100.0, 95.0] + [96.0] * 5  # the breach is older than the 4-week memory
        stored = stored_live(closes)
        self.assertFalse(stored["stop_breach_confirmed"])
        self.assertFalse(shown_stop(stored)["stop_broken"])

    def test_an_intraweek_price_back_above_the_low_stays_broken_with_a_positive_distance(self):
        view = shown_stop(dict(BROKEN, price=101.0))
        self.assertTrue(view["stop_broken"])
        self.assertEqual(view["stop"], 100.0)
        self.assertAlmostEqual(view["dist_to_stop_pct"], 1.0, places=6)

    def test_no_live_price_keeps_the_stored_values(self):
        row = dict(BROKEN, price=None)
        self.assertEqual(shown_stop(row), {"stop": 95.0, "dist_to_stop_pct": row["dist_to_stop_pct"],
                                           "stop_broken": False})

    def test_a_security_that_is_not_broken_shows_what_it_showed(self):
        self.assertEqual(shown_stop(NEAR), {"stop": 10.2, "dist_to_stop_pct": 2.9, "stop_broken": False})
        self.assertEqual(shown_stop(None), {"stop": None, "dist_to_stop_pct": None, "stop_broken": False})

    def test_rule_results_and_the_stored_live_dict_are_unchanged(self):
        before = dict(BROKEN)
        info = R.nine_month(BREACH)
        shown_stop(BROKEN)
        self.assertEqual(BROKEN, before)
        self.assertEqual((info.level, info.confirmed_breach, info.breach_level), (95.0, True, 100.0))


class ReportCellsTests(unittest.TestCase):
    def test_brief_row_reads_from_broken_low_in_red_with_a_fill_left_of_the_zero_mark(self):
        labels = brief._labels()
        card = {"action": "HOLD", "confidence": "61", "name": "Alpha", "sub": "", "text": "", "override": None,
                "above_stop_pct": -3.4, "stop_broken": True, "caption": "Price 96.60 · low broken at 100.00",
                "closes": None, "stops": None}
        for name, render in (("brief", brief.action_row), ("e-mail", brief_email._action)):
            with self.subTest(renderer=name):
                html = render(card, labels)
                self.assertIn("From broken low", html)
                self.assertNotIn("Above stop", html)
                self.assertRegex(html, rf'color: {brief.RED}">[^<]*−3\.4%<')
                self.assertIn("Price 96.60 · low broken at 100.00", html)
                self.assertNotIn(brief.NAVY, html.replace(brief.INK, ""))  # no navy fill
        plan = brief.bar_plan(card)  # 3.4 points x 2% = 6.8% of the track, left of the mark at 60%
        self.assertEqual((plan["colour"], round(plan["start"], 2), round(plan["length"], 2)), (brief.RED, 53.2, 6.8))
        self.assertIn(f"left: 53.20%; width: 6.80%; top: 0; height: 8px; background: {brief.RED}", brief.action_row(card, labels))
        self.assertIn(f'<td width="6.8%" valign="middle" style="width:6.8%; height:12px; font-size:0; line-height:0">'
                      f'<div style="height:8px; font-size:0; line-height:0; background:{brief.RED}">',
                      brief_email._action(card, labels))

    def test_a_broken_row_back_at_or_above_its_level_shows_value_and_fill_in_green(self):
        labels = brief._labels()
        for pct, text in ((1.4, "+1.4%"), (0.0, "+0%")):
            card = {"action": "SELL", "confidence": "70", "name": "Beta", "sub": "", "text": "", "override": None,
                    "above_stop_pct": pct, "stop_broken": True, "caption": "Price 101.40 · low broken at 100.00",
                    "closes": None, "stops": None}
            for name, render in (("brief", brief.action_row), ("e-mail", brief_email._action)):
                with self.subTest(renderer=name, pct=pct):
                    html = render(card, labels)
                    self.assertIn("From broken low", html)
                    self.assertRegex(html, rf'color: {brief.GREEN}">{re.escape(text)}<')
                    self.assertIn("Price 101.40 · low broken at 100.00", html)
                    self.assertEqual(brief.RED in html.replace(f"background: {brief.RED}; color: #FFFFFF", ""), False)
                    self.assertEqual(f"background: {brief.GREEN}" in html or f"background:{brief.GREEN}" in html, pct > 0)

    def test_markdown_cell_shows_the_broken_low_and_distance(self):
        stop, dist = report._live_cell(SimpleNamespace(live=BROKEN))[1:]
        self.assertEqual(stop, "100.00 (broken)")
        self.assertEqual(dist, "-3.4%")

    def test_markdown_cell_signs_a_positive_broken_distance(self):
        up = dict(BROKEN, price=101.0)  # back above the broken low within the week
        self.assertEqual(report._live_cell(SimpleNamespace(live=up))[2], "+1.0%")
        self.assertEqual(report._live_cell(SimpleNamespace(live=dict(BROKEN, price=100.0)))[2], "0.0%")

    def test_markdown_cell_keeps_the_unsigned_distance_for_a_security_that_is_not_broken(self):
        self.assertEqual(report._live_cell(SimpleNamespace(live=NEAR))[2], "2.9%")

    def test_fact_pack_reads_the_broken_low_and_distance(self):
        facts = analyst.live_facts(BROKEN)
        self.assertEqual(facts["stop"], 100.0)
        self.assertEqual(facts["dist_to_stop_pct"], -3.4)
        self.assertEqual(facts["breach_level"], 100.0)  # the other stored fields stay

    def test_fact_pack_is_unchanged_for_a_security_that_is_not_broken(self):
        # recovery_provisional is always carried for live data (#174); it is False here
        self.assertEqual(
            analyst.live_facts(NEAR),
            {"price": 10.5, "stop": 10.2, "dist_to_stop_pct": 2.9, "recovery_provisional": False},
        )
        self.assertIsNone(analyst.live_facts(None))


class WebBrokenStopTests(unittest.TestCase):
    """Overview, Positions and the API, with stored runs whose live numbers carry a broken low."""

    def setUp(self):
        self.root = ws.make_root()
        self.addCleanup(ws.cleanup, self.root)

    def client(self):
        app = ws.make_app(self.root)
        client = TestClient(app)
        self.assertEqual(client.post("/login", data={"password": ws.PASSWORD}).status_code, 200)
        return client

    def test_overview_attention_row_shows_the_broken_low(self):
        save_daily(self.root, [("A", "Alpha", "SELL", 70, BROKEN), ("B", "Beta", "BUY", 60, NEAR)])
        rows = {r["key"]: r for r in self.client().get("/api/overview").json()["attention"]}
        self.assertEqual((rows["A"]["stop"], rows["A"]["stop_broken"]), (100.0, True))
        self.assertAlmostEqual(rows["A"]["dist_to_stop_pct"], -3.4, places=6)
        self.assertEqual((rows["B"]["stop"], rows["B"]["stop_broken"]), (10.2, False))
        self.assertEqual(rows["B"]["dist_to_stop_pct"], 2.9)

        page = self.client().get("/").text
        self.assertIn("Low broken at 100.00", page)
        self.assertRegex(page, r"3\.4\u2009% below the broken low \(since 1 wks\)")  # #197

    def test_positions_row_and_nearest_stop_skip_the_broken_low(self):
        ps.seed_positions(self.root, calls=[(ps.ALPHA, "Alpha", "SELL", 70, BROKEN),
                                            (ps.BETA, "Beta", "HOLD", 50, NEAR)])
        body = self.client().get("/api/positions").json()
        rows = {r["key"]: r for r in body["rows"]}
        self.assertTrue(rows[ps.ALPHA]["stop_broken"])
        self.assertFalse(rows[ps.BETA]["stop_broken"])
        self.assertEqual(body["summary"]["nearest_stop"]["key"], ps.BETA)
        self.assertFalse(body["summary"]["stops_all_broken"])
        page = self.client().get("/positions").text
        self.assertRegex(page, r"Broken · −3\.4\u2009%")
        self.assertNotRegex(page, r"Near · −3\.4\u2009%")

    def test_nearest_stop_tile_says_all_lows_broken_when_only_broken_rows_have_a_distance(self):
        ps.seed_positions(self.root, calls=[(ps.ALPHA, "Alpha", "SELL", 70, BROKEN)])
        body = self.client().get("/api/positions").json()
        self.assertIsNone(body["summary"]["nearest_stop"])
        self.assertTrue(body["summary"]["stops_all_broken"])
        self.assertIn("All lows broken", self.client().get("/positions").text)
        self.assertNotIn("No stop price yet", self.client().get("/positions").text)


class WebSignedBrokenDistanceTests(unittest.TestCase):
    """A positive distance from a broken low carries its '+' on each page, like the other signed figures."""

    def setUp(self):
        self.root = ws.make_root()
        self.addCleanup(ws.cleanup, self.root)

    def client(self):
        client = TestClient(ws.make_app(self.root))
        self.assertEqual(client.post("/login", data={"password": ws.PASSWORD}).status_code, 200)
        return client

    def test_overview_positions_and_security_card_sign_a_positive_broken_distance(self):
        up = dict(BROKEN, price=101.0)  # back above the broken low, still broken (criterion 11)
        ps.seed_positions(self.root, calls=[(ps.ALPHA, "Alpha", "SELL", 70, up)])  # one run feeds all pages
        client = self.client()
        row = {r["key"]: r for r in client.get("/api/overview").json()["attention"]}[ps.ALPHA]
        self.assertTrue(row["stop_broken"])
        self.assertAlmostEqual(row["dist_to_stop_pct"], 1.0, places=6)
        self.assertRegex(client.get("/").text, r"1\.0\u2009% above the broken low \(since 1 wks\)")  # #197

        prow = {r["key"]: r for r in client.get("/api/positions").json()["rows"]}[ps.ALPHA]
        self.assertTrue(prow["stop_broken"])
        self.assertRegex(client.get("/positions").text, r"Broken · \+1\.0\u2009%")

        card = client.get(f"/api/securities/{ps.ALPHA}").json()["call"]
        self.assertTrue(card["stop_broken"])
        self.assertEqual(card["stop"], 100.0)
        self.assertAlmostEqual(card["dist_to_stop_pct"], 1.0, places=6)
        self.assertRegex(client.get(f"/securities/{ps.ALPHA}").text, r"\+1\.0\u2009% from broken low")


class GermanBrokenStopTests(unittest.TestCase):
    def test_german_labels(self):
        i18n.set_lang("de")
        try:
            self.assertEqual(i18n._("Low broken at"), "Tief gebrochen bei")
            self.assertEqual(i18n._("low broken at"), "Tief gebrochen bei")
            self.assertEqual(i18n._("from broken low"), "zum gebrochenen Tief")
            self.assertEqual(i18n._("From broken low"), "Zum gebrochenen Tief")
            self.assertEqual(i18n._("Broken"), "Gebrochen")
            self.assertEqual(i18n._("All lows broken"), "Alle Tiefs gebrochen")
            self.assertEqual(i18n._("(broken)"), "(gebrochen)")
        finally:
            i18n.set_lang("en")

    def test_markdown_cell_is_german(self):
        i18n.set_lang("de")
        try:
            _price, stop, dist = report._live_cell(SimpleNamespace(live=BROKEN))
            self.assertEqual(stop, "100.00 (gebrochen)")
            self.assertEqual(dist, "-3.4%")
            self.assertEqual(report._live_cell(SimpleNamespace(live=NEAR))[1], "10.20")  # not broken: no suffix
        finally:
            i18n.set_lang("en")
        self.assertEqual(report._live_cell(SimpleNamespace(live=NEAR))[1], "10.20")


class BrokenStopDailyRun(AgentFixture):
    """The daily run on the generated fixture: BSP crashes in its last weeks, so its low is broken."""

    def test_stored_live_is_kept_and_the_brief_and_markdown_show_the_broken_low(self):
        self.cfg.email_enabled, self.cfg.email_daily_format = True, "html"
        with mock.patch.multiple(agent_mod.mailer, send_report=mock.DEFAULT, send_html=mock.DEFAULT):
            self.run_agent(FakeAI())
        day = "2026-11-05"
        key = "US0000000009"
        stored = ReadOnlyStore(sqlite3.connect(self.cfg.db_path)).suggestions(day, "daily")
        live_stored = next(s for s in stored if s["key"] == key)["detail"]["live"]
        self.assertTrue(live_stored["stop_breach_confirmed"])  # precondition: this security is broken
        breach, price = live_stored["breach_level"], live_stored["price"]
        self.assertNotEqual(live_stored["stop"], breach)  # the stored rolling stop still includes the breach close

        cards = {it["key"]: it["data"] for it in self.store.chart_inputs(day, "daily") if it["kind"] == "brief_action"}
        card = cards[key]
        self.assertTrue(card["stop_broken"])
        self.assertEqual(card["above_stop_pct"], round((price - breach) / breach * 100, 1))
        caption = f"Price {price:,.2f} · low broken at {breach:,.2f}"
        self.assertEqual(card["caption"], caption)

        stem = self.cfg.reports_dir / f"{day}_daily-brief"
        email = Path(f"{stem}-email.html").read_text(encoding="utf-8")
        self.assertIn("From broken low", email)
        self.assertIn(caption, email)


class GermanReportTests(AgentFixture):
    def tearDown(self):
        i18n.set_lang("en")
        super().tearDown()

    def test_german_report_has_no_english_broken(self):
        self.cfg.report_language = "de"
        self.run_agent(FakeAI())
        # the stop tables are in the newsletter report; BSP crashes in the fixture, so its low is broken
        md = (self.cfg.reports_dir / "2026-22_newsletter-report.md").read_text(encoding="utf-8")
        self.assertIn("(gebrochen)", md)
        self.assertNotIn("(broken)", md)

    def test_german_market_context_safety_word(self):
        seen = []
        real = report.daily

        def capture(ctx, *args, **kwargs):
            seen.append(ctx)
            return real(ctx, *args, **kwargs)

        with mock.patch.object(report, "daily", capture):
            self.run_agent(FakeAI())
        ctx, args = seen[0], (self.cfg, agent_mod.datetime(2026, 11, 5, 18, 0))
        for lang, expected in (("de", ("positiv", "negativ", "unbekannt")), ("en", ("positive", "negative", "unknown"))):
            i18n.set_lang(lang)
            for value, word in zip((1, -1, None), expected):
                with mock.patch.object(type(ctx.market), "safety_effective", new_callable=mock.PropertyMock,
                                       return_value=value):
                    line = next(x for x in report.daily(ctx, *args).splitlines() if "Sicherheitssystem" in x)
                self.assertIn(f"Sicherheitssystem {word};", line)
                if lang == "de":
                    for english in ("positive", "negative", "unknown"):
                        self.assertNotIn(english, line)


class LabelledAI(FakeAI):
    """FakeAI, but the second holding (Testwerk, not broken) is called BUY, so the weekly run charts it too."""
    KEY = "CH0000000017"

    @contextmanager
    def _stream(self, **kw):
        with super()._stream(**kw) as stream:
            msg = stream.get_final_message()
            data = json.loads(msg.content[0].text)
            for call in data["position_calls"]:
                if call["key"] == self.KEY:
                    call["action"] = "BUY"
            msg.content[0].text = json.dumps(data)
            yield stream


class WeeklyCaptionTests(AgentFixture):
    """The weekly price-card caption of a security (#220): one builder, `stop_view.stop_caption`, stored in the
    `stock_series` chart input of the issue run and printed in the issue report's price card."""
    DAY, ISSUE, BROKEN_KEY, OK_KEY = "2026-11-05", "2026-22", "US0000000009", "CH0000000017"

    def tearDown(self):
        i18n.set_lang("en")
        super().tearDown()

    def weekly(self, lang="en"):
        self.cfg.report_language = lang
        self.run_agent(LabelledAI())
        items = {it["data"]["key"]: it["data"] for it in self.store.chart_inputs(self.DAY, "issue:" + self.ISSUE)
                 if it["kind"] == "stock_series"}
        html = (self.cfg.reports_dir / f"{self.ISSUE}_newsletter-report.html").read_text(encoding="utf-8")
        return items, html

    def stored_live(self, key):
        stored = ReadOnlyStore(sqlite3.connect(self.cfg.db_path)).suggestions(self.DAY, "daily")
        return next(s for s in stored if s["key"] == key)["detail"]["live"]

    def price_card(self, html, caption):
        """The price card that carries this caption, as the issue report prints it."""
        return re.search(r"<div class='pcard'>(?:(?!<div class='pcard'>).)*?<div class='pc'>"
                         + re.escape(html_escape(caption)) + "</div>", html, re.S)

    def test_weekly_price_card_caption_of_a_broken_security(self):
        items, html = self.weekly()
        self.assertIn(self.BROKEN_KEY, items)  # precondition: BSP is charted (SELL) and its low is broken
        live_stored = self.stored_live(self.BROKEN_KEY)
        self.assertTrue(live_stored["stop_breach_confirmed"])
        caption = f"Price {live_stored['price']:,.2f} · low broken at {live_stored['breach_level']:,.2f}"
        self.assertEqual(items[self.BROKEN_KEY]["caption"], caption)
        self.assertIsNotNone(self.price_card(html, caption))
        self.assertNotIn(f"stop {live_stored['stop']:,.2f}", self.price_card(html, caption).group(0))

    def test_weekly_caption_of_a_security_that_is_not_broken(self):
        items, _html = self.weekly()
        self.assertIn(self.OK_KEY, items)  # precondition: charted (BUY) and its low is not broken
        live_stored = self.stored_live(self.OK_KEY)
        self.assertFalse(live_stored["stop_breach_confirmed"])
        self.assertEqual(items[self.OK_KEY]["caption"],
                         f"Price {live_stored['price']:,.2f} · stop {live_stored['stop']:,.2f}")

    def test_weekly_caption_is_empty_without_a_live_price(self):
        """A charted security with no live quote (no price, no stop): the stored caption is empty and its price card
        prints no caption line (#220)."""
        real_live = agent_mod.Agent._live

        def no_live_quote(agent, symbol):
            return None if symbol == "TW.SW" else real_live(agent, symbol)  # Testwerk's symbol in the fixture

        with mock.patch.object(agent_mod.Agent, "_live", autospec=True, side_effect=no_live_quote):
            items, html = self.weekly()
        self.assertIn(self.OK_KEY, items)  # precondition: still charted, with its closes
        self.assertEqual(items[self.OK_KEY]["caption"], "")
        cards = [c for c in html.split("<div class='pcard'>")[1:] if "Testwerk" in c]
        self.assertEqual(len(cards), 1)
        self.assertIn("<div class='pc'></div>", cards[0])

    def test_weekly_caption_is_german_and_has_no_english_caption_words(self):
        items, html = self.weekly("de")
        live_stored = self.stored_live(self.BROKEN_KEY)
        caption = f"Kurs {i18n.num(live_stored['price'], 2)} · Tief gebrochen bei {i18n.num(live_stored['breach_level'], 2)}"
        self.assertEqual(items[self.BROKEN_KEY]["caption"], caption)
        card = self.price_card(html, caption)
        self.assertIsNotNone(card)
        # the printed card, not only the stored string, has no English caption words
        self.assertNotIn("low broken at", card.group(0))
        self.assertNotIn("Price", card.group(0))
        self.assertNotIn("low broken at", items[self.BROKEN_KEY]["caption"])
        self.assertNotIn("Price", items[self.BROKEN_KEY]["caption"])
        # a security that is not broken shows "Kurs … · Stopp …" in the German card
        ok = self.stored_live(self.OK_KEY)
        ok_caption = f"Kurs {i18n.num(ok['price'], 2)} · Stopp {i18n.num(ok['stop'], 2)}"
        self.assertEqual(items[self.OK_KEY]["caption"], ok_caption)
        self.assertIsNotNone(self.price_card(html, ok_caption))

    def test_weekly_run_builds_the_caption_with_the_shared_builder(self):
        real = agent_mod.stop_caption
        with mock.patch.object(agent_mod, "stop_caption", wraps=real) as spy:
            self.weekly()
        self.assertTrue(spy.called)
        source = Path(agent_mod.__file__).read_text(encoding="utf-8")
        self.assertNotIn("low broken at", source)  # no inline caption text left in the weekly builder


def html_escape(text):
    import html
    return html.escape(text, quote=True)


if __name__ == "__main__":
    unittest.main()
