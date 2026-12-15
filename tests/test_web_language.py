"""The web view follows the report language (issue #148): English pages stay as they were, German pages show German
in the navigation, titles, badges, Settings page and messages, and the JSON API keeps its keys, codes and English
error messages. No browser: these read the rendered HTML through the test client (see test_browser for the browser run).
"""
import dataclasses
import re
import unittest
from datetime import date
from types import SimpleNamespace
from unittest import mock

from fastapi.testclient import TestClient

from boersen_agent import i18n, marketdata
from boersen_agent.web import formats, pages
from boersen_agent.store import Store
from boersen_agent.web import settings as web_settings
from tests import overview_support
from tests import web_support as ws
from tests.test_web_settings import valid_form

DAILY_PATH = f"/daily/{ws.DAILY_DATE}"
PAGES = ["/", DAILY_PATH, f"/issues/{ws.ISSUE_KEY}", "/positions", "/recommendations", "/stocks", "/archive", "/settings"]
NAV_EN = ["Overview", "Positions", "Recommendations", "Stocks", "Trades", "Archive", "Settings"]
NAV_DE = ["Übersicht", "Positionen", "Empfehlungen", "Aktien", "Transaktionen", "Archiv", "Einstellungen"]
ENGLISH_NOTE = "The web view stays in English."


class LanguageWebBase(unittest.TestCase):
    def setUp(self):
        self.root = ws.make_root()
        self.addCleanup(ws.cleanup, self.root)
        self.addCleanup(i18n.set_lang, "en")  # a German request leaves the process language set to de
        ws.seed(self.root)
        self.app = ws.make_app(self.root)
        self.client = TestClient(self.app)
        # No network in these tests (#191 review). The Overview's market strip gets generated closes, and any HTTP
        # call made through marketdata or urllib fails the test instead of reaching a real provider.
        self.http_calls: list = []
        self.strip_symbols: list[str] = []

        def refuse(*args, **kwargs):
            self.http_calls.append((args, kwargs))
            raise AssertionError("a web language test must not call the network")

        def generated_closes(cfg):
            def fetch(symbol: str):
                self.strip_symbols.append(symbol)
                return [("2026-11-09", 100.0), ("2026-11-10", 101.0)]
            return fetch

        for target, fake in (("boersen_agent.marketdata.http_get", refuse), ("urllib.request.urlopen", refuse),
                             ("boersen_agent.web.market_strip.provider_closes", generated_closes)):
            patcher = mock.patch(target, fake)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.addCleanup(self.assertEqual, self.http_calls, [])
        # Sign in only after the guard is in place: the login redirect renders the Overview, and that load fills
        # the market strip. Before this order it reached the real provider (#191 round 2).
        self.client.post("/login", data={"password": ws.PASSWORD})

    def set_language(self, code: str) -> None:
        """Change the report language in the running app's config, as a saved Settings change does."""
        self.app.state.cfg = dataclasses.replace(self.app.state.cfg, report_language=code)

    def token(self) -> str:
        page = self.client.get("/settings")
        return re.search(r'name="csrf" value="([^"]*)"', page.text).group(1)

    def save_settings(self, **over):
        form = valid_form(**over)
        form["csrf"] = self.token()
        return self.client.post("/settings", data=form, follow_redirects=False)


class EnglishPagesTests(LanguageWebBase):
    def test_english_pages_unchanged(self):
        for path in PAGES:
            html = self.client.get(path).text
            self.assertIn('<html lang="en"', html, path)
            for label in NAV_EN:
                self.assertIn(f">{label}</a>", html, path)
            for label in NAV_DE:
                self.assertNotIn(f">{label}</a>", html, path)
        self.assertIn("<title>Daily brief ", self.client.get(DAILY_PATH).text)
        self.assertIn("<title>Positions · Börsen Agent</title>", self.client.get("/positions").text)


class GermanPagesTests(LanguageWebBase):
    def test_german_pages_nav_and_titles(self):
        self.set_language("de")
        for path in PAGES:
            html = self.client.get(path).text
            self.assertIn('<html lang="de"', html, path)
            for label in NAV_DE:
                self.assertIn(f">{label}</a>", html, path)
            for label in NAV_EN:
                self.assertNotIn(f">{label}</a>", html, path)
        self.assertIn("<title>Tagesbrief ", self.client.get(DAILY_PATH).text)
        self.assertIn("<title>Positionen · Börsen Agent</title>", self.client.get("/positions").text)

    def test_settings_change_applies_without_restart(self):
        r = self.save_settings(language="de")
        self.assertEqual(r.status_code, 303)
        self.assertEqual(self.app.state.cfg.report_language, "de")
        html = self.client.get("/").text  # the same app object: no restart
        self.assertIn('<html lang="de"', html)
        self.assertIn(">Übersicht</a>", html)

    def test_no_language_leak_between_requests(self):
        for code in ["de", "en", "de", "en"]:
            self.set_language(code)
            html = self.client.get("/").text
            self.assertIn(f'<html lang="{code}"', html)
            self.assertEqual(i18n.LANG, code)
        self.set_language("de")
        self.client.get("/")
        self.set_language("en")
        self.assertIn(">Overview</a>", self.client.get("/").text)

    def test_stored_rule_reason_translated_on_security_page(self):
        store = Store(self.root / "data" / "agent.db")
        store.save_suggestions(ws.DAILY_DATE, "daily", [{
            "key": "DE0000000001", "name": "Beispiel AG", "action": "SELL", "confidence": 70,
            "isin": "DE0000000001", "symbol": None,
            "reasons": [{"text": "Sicherheitssystem negative (2 of 3 warnings)"}]}])
        store.close()
        page = self.client.get("/securities/DE0000000001").text
        self.assertIn("Sicherheitssystem negative (2 of 3 warnings)", page)
        self.set_language("de")
        page = self.client.get("/securities/DE0000000001").text
        self.assertIn("Sicherheitssystem negativ (2 von 3 Warnungen)", page)
        self.assertNotIn("Sicherheitssystem negative (2 of 3 warnings)", page)

    def test_action_badges_german(self):
        self.set_language("de")
        html = self.client.get(DAILY_PATH).text
        self.assertIn('<span class="badge SELL">VERKAUFEN</span>', html)
        self.assertNotIn('<span class="badge SELL">SELL</span>', html)


class SettingsPageTests(LanguageWebBase):
    def test_settings_select_and_language_names(self):
        for code in ["en", "de"]:
            self.set_language(code)
            html = self.client.get("/settings").text
            self.assertRegex(html, r'<option value="en"[^>]*>English</option>', code)
            self.assertRegex(html, r'<option value="de"[^>]*>Deutsch</option>', code)

    def test_settings_page_german(self):
        self.set_language("de")
        html = self.client.get("/settings").text
        self.assertIn('<html lang="de"', html)
        self.assertIn("Einstellungen speichern", html)
        self.assertNotIn("Save settings", html)
        self.assertNotIn("Report language", html)
        self.assertNotIn(ENGLISH_NOTE, html)
        self.assertNotIn("The web view stays in English", html)

    def test_settings_messages_german(self):
        self.set_language("de")
        r = self.client.post("/settings", data={"language": "de"})  # no form token: refused
        self.assertEqual(r.status_code, 400)
        self.assertIn(i18n.DE[web_settings.CSRF_MESSAGE], r.text)
        self.assertNotIn(web_settings.CSRF_MESSAGE, r.text)
        form = valid_form(conclusion_page="abc")
        form["csrf"] = self.token()
        r = self.client.post("/settings", data=form, follow_redirects=False)
        self.assertEqual(r.status_code, 400)
        self.assertIn("Schlussseite", r.text)
        self.assertIn("muss eine ganze Seitenzahl ab 1 oder", r.text)
        self.assertNotIn("must be a whole page number", r.text)

    def test_settings_saved_notice_german(self):
        r = self.save_settings(language="de")
        self.assertEqual(r.status_code, 303)
        page = self.client.get("/settings?notice=saved").text
        self.assertIn("Gespeichert. Die neuen Werte gelten ab dem nächsten Tages- oder Wochenlauf", page)
        self.assertIn("Bereits erstellte Berichte ändern sich nicht", page)
        self.assertNotIn("Reports already made do not change", page)

    def test_settings_help_is_true(self):
        self.set_language("de")
        self.app.state.cfg = dataclasses.replace(self.app.state.cfg, ai_enabled=False)
        html = self.client.get("/settings").text
        self.assertIn(i18n.DE["AI is off ([ai] enabled = false in config.toml), so the model choice has no effect."],
                      html)
        self.assertNotIn("AI is off", html)


class ApiStaysEnglishTests(LanguageWebBase):
    def test_json_api_keys_and_errors_unchanged(self):
        def shape(value):
            if isinstance(value, dict):
                return {k: shape(v) for k, v in value.items()}
            if isinstance(value, list):
                return [shape(value[0])] if value else []
            return type(value).__name__

        en = self.client.get(f"/api/daily/{ws.DAILY_DATE}").json()
        en_missing = self.client.get("/api/daily/2000-01-01")
        self.set_language("de")
        de = self.client.get(f"/api/daily/{ws.DAILY_DATE}").json()
        de_missing = self.client.get("/api/daily/2000-01-01")
        self.assertEqual(shape(en), shape(de))
        self.assertEqual(en_missing.status_code, de_missing.status_code)
        self.assertEqual(en_missing.json()["error"], de_missing.json()["error"])
        self.assertEqual(en_missing.json()["message"], de_missing.json()["message"])
        self.assertEqual(en_missing.json()["message"], "No daily run for that date.")



# ---------------------------------------------------------------- whole pages in German (#191)
AI_RUN = "2026-11-12"      # a daily run with AI analysis (risk off, every call and agreement)
RULES_RUN = "2026-11-11"   # an earlier daily run with rules values only (no AI analysis)
RULES_LATEST = "2026-11-13"  # the latest run, rules values only (for the rules-only page)
SNAP_DATE = "2026-11-10"   # a snapshot older than the latest run, with holdings of every class
LEFT_OVER_WORDS = ["Risk on", "Risk off", "Cautious", "Confirmed", "Questionable", "Contradicted", "Agrees",
                   "Adds nuance", "Overrides", "Funds", "Fund", "Diversified", "Bond", "Stock", "Close", "10 W avg",
                   "39 W avg", "Observation", "Positive votes", "rules only", "Confidence", "confidence", "Verdict",
                   "Rules said", "Scope", "Latest run", "Snapshot", "Calls from", "Incomplete", "Not found",
                   "No portfolio", "No ", " pts", "Issue ", "Newsletter issue", "Rules only"]


def visible_text(html: str) -> str:
    html = re.sub(r"<script.*?</script>|<style.*?</style>", " ", html, flags=re.S)
    return re.sub(r"<[^>]+>", " ", html)


def add_holdings_and_runs(root, ai_run: str = AI_RUN, rules_run: str = RULES_RUN) -> None:
    """Generated data only: a snapshot with every asset class and an unpriced holding, an AI run in risk off
    with every call and rule agreement, a rules-only run, and an issue run with all three verdicts."""
    store = Store(root / "data" / "agent.db")
    rows = [
        {"key": "DE0000000001", "name": "Beispiel AG", "asset": "stock", "value_eur": 500.0, "quantity": 10,
         "price": 50.0, "currency": "EUR", "isin": "DE0000000001"},
        {"key": "LU0000000002", "name": "Testfonds", "asset": "fund", "value_eur": 300.0, "quantity": 3,
         "price": 100.0, "currency": "EUR", "isin": "LU0000000002"},
        {"key": "IE0000000003", "name": "Testanleihe", "asset": "bond", "value_eur": 200.0, "quantity": 2,
         "price": 100.0, "currency": "EUR", "isin": "IE0000000003"},
        {"key": "cash:eur", "name": "Cash EUR", "asset": "cash", "cash": True, "value_eur": 100.0, "quantity": 100,
         "price": 1.0, "currency": "EUR"},
        {"key": "DE0000000004", "name": "Ohne Kurs AG", "asset": "stock", "value_eur": None, "quantity": 2,
         "price": None, "currency": "EUR", "isin": "DE0000000004"},
    ]
    store.save_snapshot(SNAP_DATE, 1100.0, {"rows": rows})
    calls = [
        {"key": "DE0000000001", "name": "Beispiel AG", "action": "SELL", "confidence": 70, "rationale": "Testgrund",
         "rule_action": "REDUCE", "rule_agreement": "overrides", "override_reason": "Gewinn sichern"},
        {"key": "LU0000000002", "name": "Testfonds", "action": "HOLD", "confidence": 55, "rationale": "Test",
         "rule_action": "HOLD", "rule_agreement": "agrees", "override_reason": ""},
        {"key": "IE0000000003", "name": "Testanleihe", "action": "REVIEW", "confidence": 45, "rationale": "Test",
         "rule_action": "REVIEW", "rule_agreement": "adds_nuance", "override_reason": ""},
        {"key": "DE0000000004", "name": "Ohne Kurs AG", "action": "ADD", "confidence": 40, "rationale": "Test",
         "rule_action": "ADD", "rule_agreement": "agrees", "override_reason": ""},
    ]
    daily = {"headline": "Testlauf Risiko", "summary": "Synthetisch.",
             "market_view": {"stance": "risk_off", "confidence": 35, "reasoning": "Test."},
             "risks": ["Testrisiko"], "questions_for_user": ["Testfrage?"], "position_calls": calls}
    store.save_analysis(ai_run, "daily", SimpleNamespace(model="test-model", data=daily, usage={}),
                        f"{ai_run}T08:00:00+01:00")
    store.save_suggestions(ai_run, "daily", [
        {"key": c["key"], "name": c["name"], "action": c["rule_action"], "confidence": 50, "isin": None,
         "symbol": None} for c in calls])
    store.save_suggestions(rules_run, "daily", [
        {"key": "DE0000000001", "name": "Beispiel AG", "action": "SELL", "confidence": 65, "isin": None,
         "symbol": None},
        {"key": "LU0000000002", "name": "Testfonds", "action": "WATCH", "confidence": 40, "isin": None,
         "symbol": None}])
    issue = {"headline": "Testausgabe", "summary": "Synthetisch.", "newsletter_summary": ["Punkt eins"],
             "market_view": {"stance": "cautious", "confidence": 40, "reasoning": "Test."},
             "position_calls": [{"key": "DE0000000001", "name": "Beispiel AG", "action": "SELL", "confidence": 60,
                                 "rationale": "Test", "rule_action": "REDUCE", "rule_agreement": "agrees",
                                 "override_reason": ""}],
             "new_ideas": [], "newsletter_picks": [
                 {"key": "name:testpick", "name": "Testpick", "action": "SELL", "confidence": 60,
                  "rationale": "Testpick-Begründung", "verdict": "confirmed"},
                 {"key": "name:norec", "name": "Ohneempfehlung", "action": "BUY", "confidence": 45,
                  "rationale": "Ohne gespeicherte Empfehlung", "verdict": "questionable"},
                 {"key": "name:contra", "name": "Gegenteil", "action": "REDUCE", "confidence": 50,
                  "rationale": "Test", "verdict": "contradicted"}]}
    items = [{"key": "name:testpick", "name": "Testpick", "action": "SELL", "confidence": 60, "isin": None,
              "symbol": None, "newsletter_rec": "K"},
             {"key": "name:norec", "name": "Ohneempfehlung", "action": "BUY", "confidence": 45, "isin": None,
              "symbol": None},
             {"key": "name:contra", "name": "Gegenteil", "action": "REDUCE", "confidence": 50, "isin": None,
              "symbol": None, "newsletter_rec": "V"}]
    store.save_issue_run(ws.ISSUE_RUN, f"issue:{ws.ISSUE_KEY}",
                         SimpleNamespace(model="test-model", data=issue, usage={}),
                         "2026-05-30T09:00:00+02:00", items)
    store.close()


class SinceTheLastBriefGermanTests(LanguageWebBase):
    """The "since the last brief" block in German (#204): own two runs, no other data."""

    def setUp(self):
        super().setUp()
        from tests import changes_support as cs
        cs.seed_changes(self.root, days=("2026-11-06", "2026-11-07"))  # after the base seed's run
        self.set_language("de")

    def german(self, path: str) -> str:
        r = self.client.get(path)
        self.assertEqual(r.status_code, 200)
        self.assertIn('<html lang="de"', r.text)
        return visible_text(r.text)

    def test_since_the_last_brief_block_german(self):  # #204, criterion 9
        text = self.german("/")
        block = re.sub(r"\s+:", ":", re.sub(r"\s+", " ", text[text.index("Seit dem letzten Brief"):text.index("Beachten")]))
        for want in ("Alpha: HALTEN → VERKAUFEN", "Beta: VERKAUFEN → HALTEN", "Konfidenz 50 → 61",
                     "Gesamtsystem: Positiv → Negativ", "Gamma: +200 EUR"):
            self.assertIn(want, block)
        for word in LEFT_OVER_WORDS + ["Since", "Confidence", "Positive", "Negative", "SELL", "HOLD", "REDUCE"]:
            self.assertIsNone(re.search(r"(?<![\w-])" + re.escape(word), block), word)


class GermanWholePagesTests(LanguageWebBase):
    """Every page in German with generated data: no English leftovers, and the German wording where it belongs."""

    def setUp(self):
        super().setUp()
        add_holdings_and_runs(self.root)
        self.set_language("de")

    def german(self, path: str) -> str:
        r = self.client.get(path)
        self.assertLess(r.status_code, 500, path)
        self.assertIn('<html lang="de"', r.text, path)
        return visible_text(r.text)

    def test_no_english_leftovers_on_any_page(self):
        paths = ["/", "/daily/" + AI_RUN, "/daily/" + RULES_RUN, f"/issues/{ws.ISSUE_KEY}", "/positions",
                 "/positions?asset=stock", "/positions?asset=fund", "/positions?asset=bond", "/positions?asset=cash",
                 "/positions?stocks=60&bonds=30&cash=10", "/stocks", "/archive", "/settings", "/trades",
                 "/securities/DE0000000001", "/securities/LU0000000002", "/securities/IE0000000003",
                 "/securities/DE0000000004", "/daily/2000-01-01", "/issues/nope", "/securities/NOPE",
                 "/stocks/NOPE"]
        for path in paths:
            text = self.german(path)
            for word in LEFT_OVER_WORDS:
                self.assertIsNone(re.search(r"(?<![\w-])" + re.escape(word), text), (path, word))

    def test_value_history_chart_note_and_tooltip_german(self):  # #200
        store = Store(self.root / "data" / "agent.db")
        store.save_snapshot("2026-11-17", 1200.0, {"rows": []})  # a second known total: the chart is drawn
        store.close()
        html = self.client.get("/").text
        text = visible_text(html)
        self.assertIn("Schattiert: Wochenenden. Gestrichelt: Tage ohne Stand.", text)
        self.assertIn("05.11.2026 · 1.000,00 EUR", text)  # the tooltip text, in the chart
        self.assertNotIn("10.11.2026 · 1", text)  # the unknown total on 10 Nov has no tooltip
        self.assertIn("17.11.2026 · 1.200,00 EUR", text)
        self.assertNotIn("Shaded", text)
        self.assertNotIn("Dashed", text)
        self.assertNotIn("Nov 2026", text)  # no English date format in the chart
        self.set_language("en")
        text = visible_text(self.client.get("/").text)
        self.assertIn("Shaded: weekends. Dashed: days without a snapshot.", text)
        self.assertIn("5 Nov 2026 · 1,000.00 EUR", text)
        self.assertNotIn("Schattiert", text)

    def test_trade_form_number_echo_german(self):  # #202
        text = self.german("/trades/record")
        for word in ("read as", "Ambiguous", "Not a number"):
            self.assertNotIn(word, text)
        self.assertIn("Menge", text)  # the field labels are unchanged
        for typed, expected in (("1.234,56", "✓ gelesen als 1.234,56"), ("1,234", "? Mehrdeutig: 1,234 oder 1.234?"),
                                ("abc", "✗ Keine Zahl")):
            r = self.client.get("/trades/read-number", params={"value": typed})
            self.assertEqual(r.json()["text"], expected)
            for word in ("read as", "Ambiguous", "Not a number", " or "):
                self.assertNotIn(word, r.json()["text"])
        self.set_language("en")
        r = self.client.get("/trades/read-number", params={"value": "1,234"})
        self.assertEqual(r.json()["text"], "? Ambiguous: 1.234 or 1,234?")
        self.assertNotIn("oder", r.text)

    def test_market_view_and_confidence_german(self):
        text = self.german("/")
        self.assertIn("Defensiv · Konfidenz 35", text)
        self.assertNotIn("Risk off", text)
        daily = self.german("/daily/" + AI_RUN)
        self.assertIn("Defensiv", daily)
        self.assertIn("Konfidenz 35", daily)

    def test_rule_signals_german_on_brief_and_issue(self):
        daily = self.client.get("/daily/" + AI_RUN).text
        text = visible_text(daily)
        self.assertIn("REDUZIEREN", text)
        self.assertNotIn("REDUCE", text)
        self.assertIn("HALTEN", text)
        self.assertIn("PRÜFEN", text)
        self.assertIn("AUFSTOCKEN", text)
        issue = visible_text(self.client.get(f"/issues/{ws.ISSUE_KEY}").text)
        for word in ["Bestätigt", "Fraglich", "Widersprochen"]:
            self.assertIn(word, issue)
        self.assertIn("REDUZIEREN", issue)

    def test_rule_agreements_german_on_security_page(self):
        overrides = visible_text(self.client.get("/securities/DE0000000001").text)
        self.assertIn("Überstimmt", overrides)
        self.assertIn("(Stimmt zu)", visible_text(self.client.get("/securities/LU0000000002").text))
        self.assertIn("Ergänzt", visible_text(self.client.get("/securities/IE0000000003").text))

    def test_positions_asset_classes_filter_and_what_if_german(self):
        text = self.german("/positions")
        for word in ["Aktie", "Fonds", "Anleihe", "Cash", "Diversifiziert", "Fonds"]:
            self.assertIn(word, text)
        self.assertIn("Unvollständig: kein Kurs für Ohne Kurs AG.", text)
        self.assertIn("Depotstand 10.11.2026; Empfehlungen aus dem Tagesbrief vom 12.11.2026.", text)
        what_if = self.german("/positions?stocks=60&bonds=30&cash=10")
        self.assertIn("Pkt.", what_if)
        self.assertIn("Fonds", what_if)
        self.assertIn("Fonds sind Teil der aktuellen Anteile", what_if)

    def test_german_not_found_pages(self):
        self.assertIn("Hier fehlt: Tagesbrief für dieses Datum.", self.german("/daily/2000-01-01"))
        self.assertIn("Hier fehlt: Newsletter-Ausgabe.", self.german("/issues/nope"))
        self.assertIn("Hier fehlt: Wertpapier.", self.german("/securities/NOPE"))
        self.assertIn("Hier fehlt: Aktie in der neuesten Ausgabe.", self.german("/stocks/NOPE"))

    def test_scope_and_history_german_on_security_page(self):
        text = visible_text(self.client.get("/securities/DE0000000001").text)
        self.assertIn("Tagesbrief", text)
        self.assertNotIn("daily", text)

    def test_english_pages_keep_their_wording(self):
        self.set_language("en")
        text = visible_text(self.client.get("/").text)
        self.assertIn("Risk off · confidence 35", text)
        pos = visible_text(self.client.get("/positions").text)
        self.assertIn("Incomplete: no price for Ohne Kurs AG.", pos)
        self.assertIn("Snapshot 10 Nov 2026; calls from the daily brief of 12 Nov 2026.", pos)
        self.assertIn("Stock", pos)
        self.assertIn("Fund", pos)
        self.assertIn("pts", visible_text(self.client.get("/positions?stocks=60&bonds=30&cash=10").text))
        sec = visible_text(self.client.get("/securities/DE0000000001").text)
        self.assertIn("Overrides", sec)
        self.assertIn("daily", sec)


class GermanRulesOnlyLatestTests(LanguageWebBase):
    """The latest daily run has no AI analysis: the rules-only line and the history label are German."""

    def setUp(self):
        super().setUp()
        add_holdings_and_runs(self.root, ai_run=AI_RUN, rules_run=RULES_LATEST)
        self.set_language("de")

    def test_rules_only_line_and_history_german(self):
        text = visible_text(self.client.get("/securities/DE0000000001").text)
        expected = i18n.DE["rules only (no AI call in {date} {scope})"].format(date="13.11.2026", scope="Tagesbrief")
        self.assertIn(expected, text)
        self.assertIn("nur Regeln", text)
        self.assertNotIn("rules only", text)
        self.assertNotIn("daily", text)
        self.assertIn(i18n.DE["Rules only today."], visible_text(self.client.get("/").text))


class GermanNoSnapshotTests(unittest.TestCase):
    def setUp(self):
        self.root = ws.make_root()
        self.addCleanup(ws.cleanup, self.root)
        self.addCleanup(i18n.set_lang, "en")
        self.app = ws.make_app(self.root)
        self.client = TestClient(self.app)
        self.client.post("/login", data={"password": ws.PASSWORD})
        self.app.state.cfg = dataclasses.replace(self.app.state.cfg, report_language="de")

    def test_no_snapshot_german(self):
        text = visible_text(self.client.get("/positions").text)
        self.assertIn(i18n.DE["No portfolio snapshot yet."], text)
        self.assertNotIn("No portfolio snapshot", text)


class GermanLeftoverUnitTests(unittest.TestCase):
    def tearDown(self):
        i18n.set_lang("en")

    def test_stance_and_verdict_labels(self):
        i18n.set_lang("de")
        self.assertEqual(formats.label("risk_on"), "Offensiv")
        self.assertEqual(formats.label("cautious"), "Vorsichtig")
        self.assertEqual(formats.label("risk_off"), "Defensiv")
        self.assertEqual(formats.label("neutral"), "Neutral")
        self.assertEqual(formats.label("contradicted"), "Widersprochen")
        self.assertEqual(formats.label("adds_nuance"), "Ergänzt")
        self.assertEqual(formats.label("agrees"), "Stimmt zu")
        self.assertEqual(formats.label("overrides"), "Überstimmt")

    def test_asset_action_scope_and_notes(self):
        i18n.set_lang("de")
        self.assertEqual(formats.asset_class("stock"), "Aktie")
        self.assertEqual(formats.asset_class("bond"), "Anleihe")
        self.assertEqual(formats.action_word("REDUCE"), "REDUZIEREN")
        self.assertEqual(formats.scope_label("issue:2026-22"), "Ausgabe 2026-22")
        self.assertEqual(formats.scope_label("daily"), "Tagesbrief")
        self.assertEqual(formats.signed_pts(20.0), "+20,0 Pkt.")
        self.assertEqual(formats.note("Some note nobody listed."), "Some note nobody listed.")

    def test_english_unchanged(self):
        self.assertEqual(formats.label("risk_off"), "Risk off")
        self.assertEqual(formats.asset_class("stock"), "Stock")
        self.assertEqual(formats.action_word("REDUCE"), "REDUCE")
        self.assertEqual(formats.scope_label("daily"), "daily")
        self.assertEqual(formats.scope_label("issue:2026-22"), "issue:2026-22")
        self.assertEqual(formats.signed_pts(20.0), "+20.0 pts")

    def test_every_chart_word_has_a_german_text(self):
        i18n.set_lang("de")
        missing = [t for t, g in pages.js_strings().items() if g == t and t not in ("Chart unavailable.",)]
        self.assertEqual(missing, [], "chart words without a German entry")


class NoNetworkGuardTests(LanguageWebBase):
    """The guard of LanguageWebBase (#191 review): the strip uses the generated closes and a real call is refused."""

    def test_overview_strip_asks_the_generated_closes(self):
        self.assertEqual(self.client.get("/").status_code, 200)
        self.assertTrue(self.strip_symbols)  # the strip asked the generated closes, not a provider

    def test_a_real_provider_call_is_refused(self):
        with self.assertRaises(AssertionError):
            marketdata.YahooProvider().history("^GSPC", date(2026, 1, 1))
        self.assertEqual(len(self.http_calls), 1)
        self.http_calls.clear()  # the refused call is the point of this test, not a leak


class GermanEdgeCaseTests(LanguageWebBase):
    """Gaps in the German whole-page checks (#191 review): a stock page that opens, a snapshot with no rows, the
    issue scope label, and a missing rule value on the security page (German shows a dash, English stays as it was)."""

    def setUp(self):
        super().setUp()
        add_holdings_and_runs(self.root)
        self.set_language("de")

    def add_snapshot(self, day: str, rows: list) -> None:
        store = Store(self.root / "data" / "agent.db")
        store.save_snapshot(day, 1000.0, {"rows": rows})
        store.close()

    def test_stock_page_opens_in_german(self):
        entry = {"key": "rs-testpick", "name": "Testpick", "isin": None, "sector": None, "lists": ["700er-Liste"],
                 "dispo": None, "rs": None}
        with mock.patch("boersen_agent.web.stocks._entries", return_value=[entry]):
            r = self.client.get("/stocks/rs-testpick")
        self.assertEqual(r.status_code, 200)
        self.assertIn('<html lang="de"', r.text)
        text = visible_text(r.text)
        self.assertIn("Testpick", text)
        for word in LEFT_OVER_WORDS:
            self.assertIsNone(re.search(r"(?<![\w-])" + re.escape(word), text), word)

    def test_snapshot_with_no_rows_german_and_english(self):
        self.add_snapshot("2026-11-14", [])
        self.assertIn("Für diesen Depotstand sind keine Positionszeilen gespeichert.",
                      visible_text(self.client.get("/positions").text))
        self.set_language("en")
        self.assertIn("This snapshot has no position rows stored.",
                      visible_text(self.client.get("/positions").text))

    def test_issue_scope_label_german_and_english(self):
        text = visible_text(self.client.get("/securities/name%3Atestpick").text)
        self.assertIn("Ausgabe 2026-22", text)
        self.assertNotIn("issue:2026-22", text)
        self.set_language("en")
        self.assertIn("issue:2026-22", visible_text(self.client.get("/securities/name%3Atestpick").text))

    def test_issue_scope_text_on_a_rules_only_run(self):
        """Generated data: the newest run is a rules-only issue run, so its scope text shows on the security page."""
        store = Store(self.root / "data" / "agent.db")
        store.save_suggestions("2026-11-20", "issue:2026-22", [{"key": "name:testpick", "name": "Testpick",
                                                                "action": "BUY", "confidence": 50, "isin": None,
                                                                "symbol": None}])
        store.close()
        de = visible_text(self.client.get("/securities/name%3Atestpick").text)
        self.assertIn(i18n.DE["rules only (no AI call in {date} {scope})"].format(date="20.11.2026",
                                                                                  scope="Ausgabe 2026-22"), de)
        self.set_language("en")
        en = visible_text(self.client.get("/securities/name%3Atestpick").text)
        self.assertIn("rules only (no AI call in 20 Nov 2026 issue:2026-22)", en)

    def test_missing_rule_value_shows_a_dash_in_german_only(self):
        store = Store(self.root / "data" / "agent.db")
        store.save_suggestions("2026-11-13", "daily", [{"key": "DE0000000001", "name": "Beispiel AG", "action": None,
                                                        "confidence": 50, "isin": None, "symbol": None}])
        store.close()
        de = self.client.get("/securities/DE0000000001").text
        self.assertIn('Regeln sagten <span class="muted">–</span>', de)
        self.assertRegex(de, r'data-label="Regeln sagten">\s*<span class="muted">–</span></td>')
        self.set_language("en")
        en = self.client.get("/securities/DE0000000001").text
        self.assertNotIn('<p class="muted">Rules said', en)  # no card line, as before
        self.assertIn('<td data-label="Rules said"></td>', en)  # the English history cell stays empty




if __name__ == "__main__":
    unittest.main()


class PerformanceBlockLanguageTests(LanguageWebBase):
    """#206: the performance block reads in the report language, numbers in German format, the API stays English."""

    def seed_perf(self):
        overview_support.save_snapshots(self.root, [("2026-11-01", 1000.0, False), ("2026-11-09", 1042.0, False)])
        overview_support.save_prices(self.root, "test:^GSPC", [("2026-11-01", 4000.0), ("2026-11-09", 4124.0)])

    def test_english_block(self):
        self.seed_perf()
        html = self.client.get("/").text.replace("\u2009", " ")
        self.assertIn("<h2>Performance against benchmark</h2>", html)
        self.assertIn("Portfolio +4.2 % · S&amp;P 500 +3.1 % · Difference +1.1 points", html)
        self.assertIn("100 = 1 Nov 2026", html)
        self.assertIn("Time-weighted: deposits and withdrawals do not count.", html)
        self.assertIn("Portfolio 104.2", html)

    def test_german_block_with_comma_decimals(self):
        self.seed_perf()
        self.set_language("de")
        html = self.client.get("/").text
        self.assertIn("<h2>Entwicklung gegen Vergleichsindex</h2>", html)
        self.assertIn("Depot +4,2 % · S&amp;P 500 +3,1 % · Differenz +1,1 Punkte", html)
        self.assertIn("100 = 01.11.2026", html)
        self.assertIn("Zeitgewichtet: Ein- und Auszahlungen zählen nicht.", html)
        self.assertIn("Kursindex in US-Dollar, ohne Dividenden", html)
        self.assertIn("Depot 104,2", html)
        self.assertIn("Indexwerte anzeigen", html)
        self.assertNotIn("Difference +", html)

    def test_german_sentence_with_one_known_value_and_the_api_stays_english(self):
        self.set_language("de")
        html = self.client.get("/").text
        self.assertIn("Weniger als zwei bekannte Werte, daher gibt es noch keinen Vergleich", html)
        self.seed_perf()
        body = self.client.get("/api/overview").json()
        self.assertEqual(body["performance"]["benchmark_label"], "S&P 500")
        self.assertEqual(body["performance"]["difference_pp"], 1.1)
