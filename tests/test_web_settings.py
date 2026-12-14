"""The Settings page (#68): sign-in and CSRF, validation per field, one-step save, reset, no run, no other values.

Generated data only, in throwaway folders. Sentinel strings stand in for secrets and config values: none of them
may appear in a response or a log line.
"""
import logging
import re
import time
import unittest
from unittest import mock

from fastapi.testclient import TestClient

from boersen_agent import agent as agent_mod, config, i18n, settings_override as so
from boersen_agent.web import auth
from boersen_agent.web.app import create_app
from tests import web_support as ws

SENTINELS = ["SENTINEL-SMTP-PW", "sentinel-recipient@example.test", "SENTINEL-PAPERLESS-TOKEN",
             "SENTINEL-PROVIDER-TOKEN", "SENTINEL-AI-GATEWAY"]


def market(rows=None) -> dict:
    """The six market-strip rows of the form, as the page sends them: rows not given are empty."""
    rows = list(DEFAULT_ROWS if rows is None else rows)
    out = {}
    for i in range(1, 7):
        label, symbol, kind = rows[i - 1] if i <= len(rows) else ("", "", "")
        out.update({f"label_{i}": label, f"symbol_{i}": symbol, f"kind_{i}": kind})
    return out


DEFAULT_ROWS = [(i["label"], i["symbol"], i["kind"]) for i in config.DEFAULT_MARKET_ITEMS]


def valid_form(**over) -> dict:
    """The whole form with the current values, so a save that changes nothing stores nothing."""
    form = {"language": "en", "conclusion_page": "5", **market()}
    form.update(over)
    return form


class SettingsWebBase(unittest.TestCase):
    def setUp(self):
        self.root = ws.make_root()
        self.cfg = ws.make_cfg(self.root)
        self.cfg.smtp_password = SENTINELS[0]
        self.cfg.email_to = [SENTINELS[1]]
        self.cfg.paperless_token = SENTINELS[2]
        self.cfg.provider_token = SENTINELS[3]
        self.cfg.ai_base_url = SENTINELS[4]
        self.app = create_app(self.cfg, password_hash=auth.hash_password(ws.PASSWORD, n=2 ** 10),
                              secret=ws.TEST_SECRET, cookie_secure=False)
        self.client = TestClient(self.app)
        self.client.post("/login", data={"password": ws.PASSWORD})
        self.addCleanup(i18n.set_lang, "en")  # a German save leaves the process language set to de
        self.file = self.root / "data" / so.FILE_NAME
        self.logs: list[str] = []
        self.handler = _Capture(self.logs)
        self.log = logging.getLogger("boersen_agent.web.settings")
        self.log.addHandler(self.handler)
        self.log.setLevel(logging.DEBUG)

    def tearDown(self):
        self.log.removeHandler(self.handler)
        ws.cleanup(self.root)

    def token(self, client=None) -> str:
        page = (client or self.client).get("/settings")
        return re.search(r'name="csrf" value="([^"]*)"', page.text).group(1)

    def post(self, path: str, data: dict, client=None, token=True):
        body = dict(data)
        if token:
            body["csrf"] = self.token(client)
        return (client or self.client).post(path, data=body, follow_redirects=False)


class _Capture(logging.Handler):
    def __init__(self, sink: list):
        super().__init__(logging.DEBUG)
        self.sink = sink

    def emit(self, record):
        self.sink.append(record.getMessage())


class SignInTests(SettingsWebBase):
    def test_page_needs_sign_in(self):
        anon = TestClient(self.app)
        r = anon.get("/settings", follow_redirects=False)
        self.assertEqual(r.status_code, 303)
        self.assertEqual(r.headers["location"], "/login")

    def test_saving_needs_sign_in_and_writes_nothing(self):
        anon = TestClient(self.app)
        r = anon.post("/settings", data={**valid_form(language="de"), "csrf": "x"}, follow_redirects=False)
        self.assertEqual(r.status_code, 303)
        self.assertFalse(self.file.exists())
        r = anon.post("/settings/reset", data={"setting": "report.language", "csrf": "x"}, follow_redirects=False)
        self.assertEqual(r.status_code, 303)

    def test_page_is_linked_from_the_navigation_when_signed_in(self):
        self.assertIn('href="/settings"', self.client.get("/").text)

    def test_signed_out_cookie_with_old_csrf_token_writes_nothing(self):
        cookie = self.client.cookies.get(auth.COOKIE)
        csrf = self.token()
        self.assertEqual(self.client.post("/api/logout").status_code, 204)

        replay = TestClient(self.app, cookies={auth.COOKIE: cookie})
        r = replay.post("/settings", data={**valid_form(language="de"), "csrf": csrf}, follow_redirects=False)
        self.assertEqual(r.status_code, 303)
        self.assertEqual(r.headers["location"], "/login")
        self.assertFalse(self.file.exists())

        r_reset = replay.post("/settings/reset", data={"setting": "report.language", "csrf": csrf},
                              follow_redirects=False)
        self.assertEqual(r_reset.status_code, 303)
        self.assertEqual(r_reset.headers["location"], "/login")


class CsrfTests(SettingsWebBase):
    def test_form_without_a_token_is_rejected_and_nothing_is_saved(self):
        r = self.post("/settings", valid_form(language="de"), token=False)
        self.assertEqual(r.status_code, 400)
        self.assertIn("out of date", r.text)
        self.assertFalse(self.file.exists())

    def test_token_from_another_session_is_rejected(self):
        other = TestClient(self.app)  # a second, valid session (a different cookie)
        other.cookies.set(auth.COOKIE, self.app.state.sessions.issue(now=time.time() + 60))
        stolen = self.token(other)
        self.assertNotEqual(stolen, self.token())
        r = self.client.post("/settings", data={**valid_form(language="de"), "csrf": stolen})
        self.assertEqual(r.status_code, 400)
        self.assertFalse(self.file.exists())

    def test_reset_without_a_token_is_rejected(self):
        so.save(self.file, {"report.language": "de"})
        r = self.post("/settings/reset", {"setting": "report.language"}, token=False)
        self.assertEqual(r.status_code, 400)
        self.assertEqual(so.read(self.file), {"report.language": "de"})

    def test_token_is_tied_to_the_session_cookie(self):
        sessions = self.app.state.sessions
        self.assertTrue(sessions.csrf_valid("a.b", sessions.csrf_token("a.b")))
        self.assertFalse(sessions.csrf_valid("a.b", sessions.csrf_token("c.d")))
        self.assertFalse(sessions.csrf_valid(None, "anything"))


class ValidationTests(SettingsWebBase):
    CASES = [
        ("language", {"language": "fr"}, "Report language"),
        ("conclusion page zero", {"conclusion_page": "0"}, "Conclusion page"),
        ("conclusion page text", {"conclusion_page": "five"}, "Conclusion page"),
        ("no market items", market([]), "Market items"),
        ("market symbol missing", {"symbol_2": ""}, "Market item 2 symbol"),
        ("market label too long", {"label_1": "x" * 41}, "Market item 1 label"),
        ("market kind unknown", {"kind_1": "bond"}, "Market item 1 kind"),
    ]

    def test_each_invalid_field_names_the_field_and_saves_nothing(self):
        for name, change, label in self.CASES:
            with self.subTest(name):
                r = self.post("/settings", valid_form(**change))
                self.assertEqual(r.status_code, 400)
                self.assertIn("Nothing was saved", r.text)
                self.assertIn(label, r.text)
                self.assertFalse(self.file.exists())

    def test_entries_stay_on_error(self):
        r = self.post("/settings", valid_form(language="de", conclusion_page="0",
                                              **market([("Mein Wert", "ABC.X", "index")])))
        self.assertEqual(r.status_code, 400)
        self.assertIn('value="0"', r.text)
        self.assertIn('value="Mein Wert"', r.text)
        self.assertIn('value="ABC.X"', r.text)

    def test_error_keeps_the_file_that_was_there(self):
        so.save(self.file, {"report.language": "de"})
        before = self.file.read_bytes()
        self.post("/settings", valid_form(language="fr"))
        self.assertEqual(self.file.read_bytes(), before)


class SaveTests(SettingsWebBase):
    def test_valid_save_writes_one_file_and_applies_without_a_restart(self):
        with mock.patch.object(so.os, "replace", wraps=so.os.replace) as replace:
            r = self.post("/settings", valid_form(language="de", conclusion_page="off",
                                                  **market([("EUR/CHF", "EURCHF=X", "fx")])))
        self.assertEqual(r.status_code, 303)
        self.assertEqual(r.headers["location"], "/settings?notice=saved")
        self.assertEqual(replace.call_count, 1)
        values = so.read(self.file)
        self.assertEqual(values["report.language"], "de")
        self.assertEqual(values["report.conclusion_page"], so.OFF)
        self.assertEqual(values["brief.market_items"], [{"label": "EUR/CHF", "symbol": "EURCHF=X", "kind": "fx"}])
        self.assertEqual(self.app.state.cfg.report_language, "de")
        self.assertIsNone(self.app.state.cfg.conclusion_page)
        page = self.client.get("/settings?notice=saved").text
        self.assertNotIn("stays in English", page)  # the web view now follows the report language
        self.assertIn('<html lang="de"', page)
        self.assertIn("Gespeichert. Die neuen Werte gelten ab dem nächsten Tages- oder Wochenlauf", page)
        self.assertIn("Bereits erstellte Berichte ändern sich nicht", page)

    def test_config_toml_is_not_created_or_changed(self):
        self.post("/settings", valid_form(language="de"))
        self.assertFalse((self.root / "config.toml").exists())

    def test_values_equal_to_config_toml_are_not_stored(self):
        r = self.post("/settings", valid_form())
        self.assertEqual(r.status_code, 303)
        self.assertFalse(self.file.exists())
        self.assertEqual(set(self.app.state.cfg.settings_source.values()), {"config.toml"})

    def test_blank_market_rows_are_dropped_and_order_is_kept(self):
        self.post("/settings", valid_form(**market([("", "", ""), ("Brent", "BZ=F", "usd"),
                                                    ("S&P 500", "^GSPC", "index")])))
        items = so.read(self.file)["brief.market_items"]
        self.assertEqual([i["label"] for i in items], ["Brent", "S&P 500"])

    def test_text_is_stored_safely(self):
        self.post("/settings", valid_form(**market([('Öl "Brent" <b>', "BZ=F", "usd")])))
        items = so.read(self.file)["brief.market_items"]
        self.assertEqual(items, [{"label": 'Öl "Brent" <b>', "symbol": "BZ=F", "kind": "usd"}])
        self.assertNotIn("<b>", self.client.get("/settings").text)  # escaped on the page


_KIND_SELECT = re.compile(r'<select class="input" id="kind_(\d+)"[^>]*>(.*?)</select>', re.S)
_OPTION = re.compile(r'<option value="([^"]*)"( selected)?>')


def kinds_as_rendered(html: str) -> dict:
    """The kind selects as a browser submits them: the selected option, or the first one when none is selected."""
    out = {}
    for n, body in _KIND_SELECT.findall(html):
        options = _OPTION.findall(body)
        out[f"kind_{n}"] = next((value for value, selected in options if selected), options[0][0])
    return out


class BlankMarketRowTests(SettingsWebBase):
    """A browser always submits every kind select, so a cleared row must be skipped on its label and symbol."""

    def form_as_rendered(self, rows) -> dict:
        form = valid_form(**market(rows))
        form.update(kinds_as_rendered(self.client.get("/settings").text))
        return form

    def test_fewer_than_six_filled_rows_save_as_the_page_sends_them(self):
        r = self.post("/settings", self.form_as_rendered([("Brent", "BZ=F", "usd"), ("S&P 500", "^GSPC", "index")]))
        self.assertEqual(r.status_code, 303, r.text[:300])
        items = so.read(self.file)["brief.market_items"]
        self.assertEqual([(i["label"], i["symbol"]) for i in items], [("Brent", "BZ=F"), ("S&P 500", "^GSPC")])

    def test_row_cleared_after_being_filled_is_skipped(self):
        r = self.post("/settings", self.form_as_rendered([("Brent", "BZ=F", "usd"), ("S&P 500", "^GSPC", "index"),
                                                          ("EUR/CHF", "EURCHF=X", "fx")]))
        self.assertEqual(r.status_code, 303, r.text[:300])
        # Clear row 2 on the page as it now shows: its kind select still submits "index".
        form = self.form_as_rendered([("Brent", "BZ=F", "usd"), ("", "", "index"), ("EUR/CHF", "EURCHF=X", "fx")])
        self.assertEqual(form["kind_2"], "index")
        r = self.post("/settings", form)
        self.assertEqual(r.status_code, 303, r.text[:300])
        items = so.read(self.file)["brief.market_items"]
        self.assertEqual([i["label"] for i in items], ["Brent", "EUR/CHF"])

    def test_row_with_a_label_but_no_symbol_is_still_an_error(self):
        r = self.post("/settings", self.form_as_rendered([("Brent", "", "usd")]))
        self.assertEqual(r.status_code, 400)
        self.assertIn("Market item 1 symbol", r.text)
        self.assertFalse(self.file.exists())


class ResetTests(SettingsWebBase):
    def test_reset_returns_one_setting_to_config_toml(self):
        self.post("/settings", valid_form(language="de", conclusion_page="off",
                                          **market([("EUR/CHF", "EURCHF=X", "fx")])))
        r = self.post("/settings/reset", {"setting": "report.language"})
        self.assertEqual(r.status_code, 303)
        self.assertEqual(r.headers["location"], "/settings?notice=reset")
        self.assertEqual(self.app.state.cfg.report_language, "en")
        values = so.read(self.file)
        self.assertNotIn("report.language", values)
        self.assertIn("report.conclusion_page", values)

    def test_last_reset_removes_the_file(self):
        self.post("/settings", valid_form(language="de"))
        self.post("/settings/reset", {"setting": "report.language"})
        self.assertFalse(self.file.exists())
        self.assertEqual(self.app.state.cfg.settings_source["report.language"], "config.toml")

    def test_unknown_setting_is_refused(self):
        r = self.post("/settings/reset", {"setting": "email.enabled"})
        self.assertEqual(r.status_code, 400)
        self.assertFalse(self.file.exists())

    def test_reset_shows_the_config_toml_value(self):
        self.post("/settings", valid_form(conclusion_page="9"))
        page = self.client.get("/settings").text
        self.assertIn("page 9", page)
        self.assertIn("config.toml value", page)


class NoRunTests(SettingsWebBase):
    def test_saving_and_resetting_start_no_run(self):
        boom = mock.Mock(side_effect=AssertionError("a run was started"))
        with mock.patch.object(agent_mod.Agent, "run", boom), \
             mock.patch.object(agent_mod.Agent, "daily", boom), \
             mock.patch.object(agent_mod.Agent, "biweekly", boom):
            self.assertEqual(self.post("/settings", valid_form(language="de")).status_code, 303)
            self.assertEqual(self.post("/settings/reset", {"setting": "report.language"}).status_code, 303)
        boom.assert_not_called()
        self.assertFalse((self.root / "data" / "agent.db").exists())
        self.assertEqual(list((self.root / "reports").iterdir()), [])


_MODEL_SELECT = re.compile(r'<select[^>]*name="(model_daily|model_issue)"[^>]*>(.*?)</select>', re.S)


def model_options(html: str) -> dict:
    """The drop-down values per model field, as a browser lists them."""
    return {name: re.findall(r'<option value="([^"]*)"', body) for name, body in _MODEL_SELECT.findall(html)}


class ModelTests(SettingsWebBase):
    """The AI model drop-downs (#99): a list only, one stored value per run type, the config.toml value stores nothing."""

    def models(self, **values) -> dict:
        return {"model_daily": "claude-opus-5-5", "model_issue": "claude-opus-5-5", **values}

    def test_drop_downs_list_the_example_and_config_models_once(self):
        options = model_options(self.client.get("/settings").text)
        self.assertEqual(set(options), {"model_daily", "model_issue"})
        for name, values in options.items():
            with self.subTest(name):
                self.assertEqual(len(values), len(set(values)))
                for model in config.EXAMPLE_AI_MODELS:
                    self.assertIn(model, values)
                self.assertIn(self.cfg.ai_model, values)

    def test_a_stored_model_not_in_the_list_is_offered_as_the_current_choice(self):
        so.save(self.file, {"ai.model_issue": "retired-model-9"})
        self.app.state.cfg = config.apply_web_settings(self.cfg)  # as at start-up: the file is read
        page = self.client.get("/settings").text
        self.assertIn("retired-model-9", model_options(page)["model_issue"])
        self.assertRegex(page, r'<option value="retired-model-9" selected>')

    def test_unlisted_value_is_rejected_and_nothing_is_written(self):
        r = self.post("/settings/models", self.models(model_daily="my-own-free-text"))
        self.assertEqual(r.status_code, 400)
        self.assertIn("Model for the daily brief", r.text)
        self.assertFalse(self.file.exists())
        self.assertIsNone(self.app.state.cfg.ai_model_daily)  # nothing changed in the running config

    def test_chosen_model_is_stored_and_applied_and_the_config_value_is_not(self):
        r = self.post("/settings/models", self.models(model_daily="claude-sonnet-5-5"))
        self.assertEqual(r.status_code, 303)
        self.assertEqual(r.headers["location"], "/settings?notice=models_saved")
        self.assertEqual(so.read(self.file), {"ai.model_daily": "claude-sonnet-5-5"})
        self.assertEqual(self.app.state.cfg.ai_model_daily, "claude-sonnet-5-5")
        self.assertEqual(self.app.state.cfg.ai_model_issue, None)  # the config.toml value stays in use

    def test_reset_of_one_model_keeps_the_other(self):
        self.post("/settings/models", self.models(model_daily="claude-sonnet-5-5", model_issue="claude-sonnet-5-5"))
        r = self.post("/settings/reset", {"setting": "ai.model_daily"})
        self.assertEqual(r.status_code, 303)
        self.assertEqual(so.read(self.file), {"ai.model_issue": "claude-sonnet-5-5"})

    def test_saving_another_setting_keeps_a_stored_model_not_in_config_toml(self):
        so.save(self.file, {"ai.model_issue": "retired-model-9"})
        self.assertEqual(self.post("/settings", valid_form(language="de")).status_code, 303)
        values = so.read(self.file)
        self.assertEqual(values["ai.model_issue"], "retired-model-9")
        self.assertEqual(values["report.language"], "de")

    def test_saving_models_keeps_the_other_settings(self):
        self.post("/settings", valid_form(language="de"))
        self.post("/settings/models", self.models(model_daily="claude-sonnet-5-5"))
        values = so.read(self.file)
        self.assertEqual(values["report.language"], "de")
        self.assertEqual(values["ai.model_daily"], "claude-sonnet-5-5")

    def test_the_page_says_when_the_change_applies_and_what_it_costs(self):
        page = self.client.get("/settings").text
        self.assertIn("It applies from the next daily or weekly run", page)
        self.assertIn("changes AI cost and the analysis text", page)

    def test_note_when_ai_is_off(self):
        self.app.state.cfg.ai_enabled = False
        self.assertIn("has no effect", self.client.get("/settings").text)

    def test_note_in_hand_off_mode(self):
        self.app.state.cfg.ai_mode = "handoff"
        page = self.client.get("/settings").text
        self.assertIn("Hand-off mode: the model choice has no effect", page)

    def test_models_form_needs_sign_in_and_a_token(self):
        anon = TestClient(self.app)
        r = anon.post("/settings/models", data={**self.models(model_daily="claude-sonnet-5-5"), "csrf": "x"},
                      follow_redirects=False)
        self.assertEqual(r.status_code, 303)
        self.assertFalse(self.file.exists())
        r = self.post("/settings/models", self.models(model_daily="claude-sonnet-5-5"), token=False)
        self.assertEqual(r.status_code, 400)
        self.assertFalse(self.file.exists())


class NoOtherValuesTests(SettingsWebBase):
    def test_no_other_config_value_or_secret_is_shown_returned_or_logged(self):
        responses = [
            self.client.get("/settings").text,
            self.post("/settings", valid_form(language="de")).text,
            self.client.get("/settings").text,
            self.post("/settings", valid_form(language="fr")).text,
            self.post("/settings/reset", {"setting": "report.language"}).text,
            self.client.get("/settings?notice=reset").text,
            self.post("/settings/models", {"model_daily": "claude-sonnet-5-5", "model_issue": "bad"}).text,
            self.post("/settings/models", {"model_daily": "claude-sonnet-5-5", "model_issue": "claude-opus-5-5"}).text,
        ]
        for text in responses:
            for secret in SENTINELS:
                self.assertNotIn(secret, text)
            self.assertNotIn(str(self.root), text)  # the data folder is not shown
        for line in self.logs:
            for secret in SENTINELS:
                self.assertNotIn(secret, line)
            self.assertNotIn(str(self.root), line)

    def test_the_page_shows_the_settings_and_the_two_model_choices_only(self):
        text = self.client.get("/settings").text
        for label in ("Report language", "Conclusion page", "Market strip",
                      "Model for the daily brief", "Model for the weekly report"):
            self.assertIn(label, text)
        for other in ("Paperless", "SMTP", "history_years", "fund_allocations", "strategy", "base_url",
                      "max_tokens", "effort", "server_fallbacks", "SENTINEL-AI-GATEWAY"):
            self.assertNotIn(other, text)

    def test_the_page_has_no_daily_format_field(self):
        text = self.client.get("/settings").text
        self.assertNotIn("Daily brief e-mail format", text)
        self.assertNotIn('name="daily_format"', text)
        so.save(self.file, {"email.daily_format": "pdf"})  # an old file still holds the key
        page = self.client.get("/settings")
        self.assertEqual(page.status_code, 200)
        self.assertNotIn("Daily brief e-mail format", page.text)

    def test_an_old_file_with_the_daily_format_loads_and_can_be_saved_over(self):
        for value in ("pdf", "html"):
            so.save(self.file, {"email.daily_format": value, "report.language": "de"})
            r = self.post("/settings", valid_form(language="en"))
            self.assertEqual(r.status_code, 303, value)
            saved = so.read(self.file) if self.file.exists() else {}
            self.assertNotIn("email.daily_format", saved)

    def test_the_web_view_follows_a_german_save(self):
        self.post("/settings", valid_form(language="de"))
        page = self.client.get("/settings").text
        self.assertIn('<html lang="de"', page)  # the tag may carry the no-js class (#82)
        self.assertIn(i18n.DE["Save settings"], page)
        self.assertNotIn("Save settings", page)


class ApiContractTests(unittest.TestCase):
    def test_settings_route_is_the_documented_exception(self):
        from pathlib import Path
        from boersen_agent.web import pages, settings
        methods = {(r.path, tuple(sorted(r.methods))) for r in settings.router.routes}
        self.assertIn(("/settings", ("GET",)), methods)
        self.assertIn(("/settings", ("POST",)), methods)
        self.assertIn(("/settings/reset", ("POST",)), methods)
        self.assertIn(("/settings/models", ("POST",)), methods)
        self.assertFalse(any(r.path.startswith("/settings") for r in pages.router.routes))
        contract = (Path(__file__).resolve().parents[1] / "docs" / "api-contract.md").read_text(encoding="utf-8")
        self.assertIn("POST /settings/reset", contract)
        self.assertIn("POST /settings/models", contract)


class BackfillSettingsTests(SettingsWebBase):
    """The history backfill (#154) is set in config.toml and by the CLI, never on the Settings page."""

    def test_the_form_has_no_stock_list_or_history_field(self):
        text = self.client.get("/settings").text
        names = re.findall(r'\bname="([^"]*)"', text)
        self.assertTrue(names)
        for name in names:
            for word in ("stock", "history", "watchlist", "backfill"):
                self.assertNotIn(word, name.lower(), name)
        self.assertNotIn("history_years", text)
        self.assertNotIn("watchlist", text.lower())


if __name__ == "__main__":
    unittest.main()
