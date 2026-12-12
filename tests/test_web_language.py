"""The web view follows the report language (issue #148): English pages stay as they were, German pages show German
in the navigation, titles, badges, Settings page and messages, and the JSON API keeps its keys, codes and English
error messages. No browser: these read the rendered HTML through the test client (see test_browser for the browser run).
"""
import dataclasses
import re
import unittest

from fastapi.testclient import TestClient

from boersen_agent import i18n
from boersen_agent.store import Store
from boersen_agent.web import settings as web_settings
from tests import web_support as ws
from tests.test_web_settings import valid_form

DAILY_PATH = f"/daily/{ws.DAILY_DATE}"
PAGES = ["/", DAILY_PATH, f"/issues/{ws.ISSUE_KEY}", "/positions", "/stocks", "/archive", "/settings"]
NAV_EN = ["Overview", "Positions", "Stocks", "Archive", "Settings"]
NAV_DE = ["Übersicht", "Positionen", "Aktien", "Archiv", "Einstellungen"]
ENGLISH_NOTE = "The web view stays in English."


class LanguageWebBase(unittest.TestCase):
    def setUp(self):
        self.root = ws.make_root()
        self.addCleanup(ws.cleanup, self.root)
        self.addCleanup(i18n.set_lang, "en")  # a German request leaves the process language set to de
        ws.seed(self.root)
        self.app = ws.make_app(self.root)
        self.client = TestClient(self.app)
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


if __name__ == "__main__":
    unittest.main()
