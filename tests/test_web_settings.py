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
        for other in ("Paperless", "SMTP", "history_years", "fund_allocations", "high_risk_isins", "diversified_weight",
                      "base_url",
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
        self.assertIn(("/settings/split", ("POST",)), methods)
        self.assertIn(("/settings/rules", ("POST",)), methods)
        for text in ("POST /settings/split", "POST /settings/rules", "target_high_risk", "target_stocks",
                     "target_safe", "[strategy.targets]", "the only write besides sign-in", "strategy.targets",
                     *(f"rules.{name}" for name in so.RULES), *so.RULES):
            self.assertIn(text, contract, text)


MARKET_LEVEL_FIELDS = ("zins_smoothing_weeks", "nasdaq_sell_weeks", "nasdaq_buy_weeks", "dju_sell_weeks", "dju_buy_weeks",
                       "dax_sell_weeks", "dax_buy_weeks", "bond_weeks", "oil_weeks", "dollar_weeks",
                       "stale_newsletter_days", "diversified_weight", "high_risk_isins", "fund_allocations")
SPLIT_NAMES = ("target_high_risk", "target_stocks", "target_safe")


def split_form(**over) -> dict:
    form = {"target_high_risk": "10", "target_stocks": "40", "target_safe": "50"}
    form.update(over)
    return form


def rules_form(**over) -> dict:
    """All nine rule fields with the default values, as the page sends them."""
    form = {name: f"{config.DEFAULT_RULES[name]:g}" for name in so.RULES}
    form.update(over)
    return form


class SplitAndRulesBase(SettingsWebBase):
    def stored(self) -> dict:
        return so.read(self.file) if self.file.exists() else {}


class SplitAndRulesPageTests(SplitAndRulesBase):
    def test_the_page_has_the_three_split_fields_and_exactly_the_nine_rule_fields(self):
        text = self.client.get("/settings").text
        names = set(re.findall(r'<input class="input" id="[^"]*" name="([^"]*)"', text))
        self.assertTrue(set(SPLIT_NAMES) <= names)
        self.assertTrue(set(so.RULES) <= names)
        for other in MARKET_LEVEL_FIELDS:
            self.assertNotIn(other, text)
        self.assertEqual(len(re.findall(r'action="/settings/rules"', text)), 1)
        rules_part = text.split('action="/settings/rules"')[1].split("</form>")[0]
        self.assertEqual(set(re.findall(r'name="([^"]*)"', rules_part)) - {"csrf"}, set(so.RULES))

    def test_the_fields_show_the_effective_value_the_source_and_the_config_toml_value(self):
        self.assertEqual(self.post("/settings/split", split_form(target_high_risk="20", target_stocks="30")).status_code, 303)
        self.assertEqual(self.post("/settings/rules", rules_form(rs_top_n="150", kuv_normal_max="2,5")).status_code, 303)
        text = self.client.get("/settings").text
        self.assertIn('name="target_high_risk" type="text" inputmode="decimal" value="20"', text)
        self.assertIn('name="target_stocks" type="text" inputmode="decimal" value="30"', text)
        self.assertIn('name="rs_top_n" type="text" inputmode="decimal" value="150"', text)
        self.assertIn('name="kuv_normal_max" type="text" inputmode="decimal" value="2.5"', text)
        self.assertIn("config.toml value: 10", text)
        self.assertIn("config.toml value: 200", text)
        table = text.split("Where each value comes from")[1]
        row = re.search(r"<tr>\s*<td class=\"row-title\">Buy only from the strongest N \(RS rank\)</td>(.*?)</tr>", table, re.S)
        self.assertIsNotNone(row)
        self.assertIn("changed in the web view", row.group(1))
        self.assertIn(">150<", row.group(1))
        self.assertIn(">200<", row.group(1))
        split_row = re.search(r"<td class=\"row-title\">Target split</td>(.*?)</tr>", table, re.S).group(1)
        self.assertIn("High risk 20 %", split_row)
        self.assertIn("High risk 10 %", split_row)
        self.assertIn("changed in the web view", split_row)

    def test_the_page_is_in_german_with_german_errors(self):
        self.set_language("de")
        text = self.client.get("/settings").text
        for word in ("Zielverteilung", "Kauf- und Verkaufsregeln", "Verteilung speichern", "Regeln speichern",
                     "Stopp: Wochen des Tiefs (9-Monats-Regel)", "ganze Zahl von 4 bis 104",
                     "Zahl über 0, bis 50", "Hohes Risiko"):
            self.assertIn(word, text)
        for english in ("Target split", "Buy and sell rules", "Save split", "Save rules", "whole number from"):
            self.assertNotIn(english, text)
        r = self.post("/settings/rules", rules_form(rs_months="40", near_stop_pct="x"))
        self.assertEqual(r.status_code, 400)
        self.assertIn("Relative Stärke: Monate des Medians: muss eine ganze Zahl von 1 bis 36 sein, nicht", r.text)
        self.assertIn("muss eine Zahl sein, nicht", r.text)
        r = self.post("/settings/split", split_form(target_safe="40"))
        self.assertIn("die drei müssen zusammen 100 ergeben (sie ergeben 90)", r.text)
        self.assertFalse(self.file.exists())
        self.set_language("de")
        r = self.post("/settings/split", split_form(target_high_risk="20", target_stocks="30"))
        self.assertEqual(r.status_code, 303)
        self.assertIn("Zielverteilung gilt ab dem nächsten Tages- oder Wochenlauf",
                      self.client.get(r.headers["location"]).text)

    def test_the_page_text_says_when_a_change_applies_and_what_it_changes(self):
        text = self.client.get("/settings").text
        self.assertIn("A change applies from the next daily or weekly run and changes the strategy rows of the brief "
                      "and the reports. Saving starts no run.", text)
        self.assertIn("These rules decide which stocks are suggested to buy or sell.", text)
        self.assertIn("suggestions and reports already made do not change", text)
        self.assertIn("Saving starts no run and makes no AI call.", text)
        self.assertIn("the stock page calculates the relative strength when it is opened, so the months of the median "
                      "change that number at once", text)

    def test_no_high_risk_isin_and_no_other_config_value_is_shown(self):
        self.cfg.high_risk_isins = ["XS0000000SECRET"]
        text = self.client.get("/settings").text
        self.assertNotIn("XS0000000SECRET", text)
        for field in ("stale_newsletter_days", "diversified_weight"):
            self.assertNotIn(field, text)

    def set_language(self, code: str) -> None:
        import dataclasses
        self.app.state.cfg = dataclasses.replace(self.app.state.cfg, report_language=code)


class SplitFormTests(SplitAndRulesBase):
    BAD = [
        ("empty", {"target_stocks": ""}, "Target split"),
        ("missing", {"target_safe": None}, "Target split"),
        ("text", {"target_high_risk": "ten"}, "Target split"),
        ("negative", {"target_high_risk": "-10", "target_stocks": "60"}, "0 or more"),
        ("sum 99", {"target_safe": "49"}, "add up to 100"),
        ("sum 101", {"target_safe": "51"}, "add up to 100"),
    ]

    def test_an_invalid_split_gives_an_error_saves_nothing_and_keeps_the_entries(self):
        for name, change, reason in self.BAD:
            with self.subTest(name):
                form = {k: v for k, v in split_form(**change).items() if v is not None}
                r = self.post("/settings/split", form)
                self.assertEqual(r.status_code, 400)
                self.assertIn("Nothing was saved", r.text)
                self.assertIn(reason, r.text)
                self.assertFalse(self.file.exists())
                for field, value in form.items():
                    self.assertIn(f'name="{field}" type="text" inputmode="decimal" value="{value}"', r.text)

    def test_the_sum_tolerance_is_a_hundredth(self):
        self.assertEqual(self.post("/settings/split", split_form(target_high_risk="10.005")).status_code, 303)
        self.assertEqual(self.post("/settings/split", split_form(target_high_risk="10.02")).status_code, 400)

    def test_an_error_keeps_the_stored_file_and_the_other_forms_current_values(self):
        so.save(self.file, {"report.language": "de", "rules.rs_top_n": 150})
        before = self.file.read_bytes()
        r = self.post("/settings/split", split_form(target_safe="1"))
        self.assertEqual(r.status_code, 400)
        self.assertEqual(self.file.read_bytes(), before)
        self.assertIn('name="rs_top_n" type="text" inputmode="decimal" value="200"', r.text)  # the loaded config

    def test_a_valid_split_is_stored_in_one_step_and_applies_without_a_restart(self):
        so.save(self.file, {"report.language": "de", "brief.market_items": [{"label": "A", "symbol": "B", "kind": "fx"}]})
        with mock.patch.object(so.os, "replace", wraps=so.os.replace) as replace:
            r = self.post("/settings/split", split_form(target_high_risk="20", target_stocks="30,5", target_safe="49.5"))
        self.assertEqual(r.status_code, 303)
        self.assertEqual(r.headers["location"], "/settings?notice=split_saved")
        self.assertEqual(replace.call_count, 1)
        values = self.stored()
        self.assertEqual(values[so.SPLIT_KEY], {"high_risk": 20.0, "stocks": 30.5, "safe": 49.5})
        self.assertEqual(values["report.language"], "de")  # other stored settings stay
        self.assertEqual(values["brief.market_items"], [{"label": "A", "symbol": "B", "kind": "fx"}])
        self.assertEqual(self.app.state.cfg.strategy_targets, {"high_risk": 20.0, "stocks": 30.5, "safe": 49.5})
        self.assertEqual(self.app.state.cfg.settings_source[so.SPLIT_KEY], "web view")
        self.assertFalse((self.root / "config.toml").exists())

    def test_a_split_equal_to_config_toml_is_not_stored(self):
        self.assertEqual(self.post("/settings/split", split_form()).status_code, 303)
        self.assertFalse(self.file.exists())
        self.assertEqual(self.post("/settings/split", split_form(target_high_risk="10,0")).status_code, 303)
        self.assertFalse(self.file.exists())
        self.post("/settings/split", split_form(target_high_risk="20", target_stocks="30"))
        self.assertIn(so.SPLIT_KEY, self.stored())
        self.post("/settings/split", split_form())  # back to the config.toml value: the key goes away again
        self.assertFalse(self.file.exists())

    def test_reset_of_the_split_keeps_the_rules_and_removes_the_file_when_nothing_is_left(self):
        self.post("/settings/split", split_form(target_high_risk="20", target_stocks="30"))
        self.post("/settings/rules", rules_form(rs_top_n="150"))
        r = self.post("/settings/reset", {"setting": so.SPLIT_KEY})
        self.assertEqual(r.status_code, 303)
        self.assertEqual(self.stored(), {"rules.rs_top_n": 150})
        self.assertEqual(self.app.state.cfg.strategy_targets, config.DEFAULT_STRATEGY_TARGETS)
        self.assertIn('name="target_high_risk" type="text" inputmode="decimal" value="10"', self.client.get("/settings").text)
        self.post("/settings/reset", {"setting": "rules.rs_top_n"})
        self.assertFalse(self.file.exists())

    def test_sign_in_and_the_token_are_needed_and_nothing_is_written_without_them(self):
        anon = TestClient(self.app)
        r = anon.post("/settings/split", data=split_form(target_high_risk="20", target_stocks="30"), follow_redirects=False)
        self.assertEqual((r.status_code, r.headers["location"]), (303, "/login"))
        r = self.post("/settings/split", split_form(target_high_risk="20", target_stocks="30"), token=False)
        self.assertEqual(r.status_code, 400)
        self.assertIn("out of date", r.text)
        self.assertFalse(self.file.exists())

    def test_a_signed_out_cookie_with_an_old_token_writes_nothing(self):
        cookie = self.client.cookies.get(auth.COOKIE)
        csrf = self.token()
        self.assertEqual(self.client.post("/api/logout").status_code, 204)
        replay = TestClient(self.app, cookies={auth.COOKIE: cookie})
        for path, form in (("/settings/split", split_form(target_high_risk="20", target_stocks="30")),
                           ("/settings/rules", rules_form(rs_top_n="150")),
                           ("/settings/reset", {"setting": so.SPLIT_KEY})):
            r = replay.post(path, data={**form, "csrf": csrf}, follow_redirects=False)
            self.assertEqual((r.status_code, r.headers["location"]), (303, "/login"), path)
        self.assertFalse(self.file.exists())


class RulesFormTests(SplitAndRulesBase):
    BAD = [
        ("weeks 3", {"nine_month_weeks": "3"}, "Stop: weeks of the low (9-month rule)", "whole number from 4 to 104"),
        ("weeks 105", {"nine_month_weeks": "105"}, "Stop: weeks", "whole number from 4 to 104"),
        ("weeks decimal", {"nine_month_weeks": "39.5"}, "Stop: weeks", "must be a whole number"),
        ("months 0", {"rs_months": "0"}, "Relative strength: months of the median", "1 to 36"),
        ("months 37", {"rs_months": "37"}, "Relative strength", "1 to 36"),
        ("top n 1001", {"rs_top_n": "1001"}, "Buy only from the strongest N (RS rank)", "1 to 1000"),
        ("top n empty", {"rs_top_n": ""}, "Buy only from the strongest N (RS rank)", "must not be empty"),
        ("candidates 201", {"candidate_top_n": "201"}, "New ideas: top RS stocks to look at", "1 to 200"),
        ("new ideas 51", {"max_new_candidates": "51"}, "New ideas: at most", "1 to 50"),
        ("kuv 0", {"kuv_normal_max": "0"}, "Price/sales (KUV) up to", "above 0, up to 50"),
        ("kuv 50.1", {"kuv_normal_max": "50,1"}, "Price/sales (KUV) up to", "up to 50"),
        ("kbv text", {"kbv_fair_max": "viel"}, "Price/book (KBV) up to (financials)", "must be a number"),
        ("near stop negative", {"near_stop_pct": "-1"}, "Warn when within this % of the stop", "above 0"),
        ("high weeks 261", {"no_new_high_weeks": "261"}, "Review after weeks without a new high", "1 to 260"),
        ("true", {"rs_top_n": "true"}, "Buy only from the strongest N", "must be a whole number"),
    ]

    def test_each_invalid_rule_names_the_field_and_the_reason(self):
        for name, change, label, reason in self.BAD:
            with self.subTest(name):
                r = self.post("/settings/rules", rules_form(**change))
                self.assertEqual(r.status_code, 400)
                self.assertIn("Nothing was saved", r.text)
                self.assertIn(label, r.text)
                self.assertIn(reason, r.text)
                self.assertFalse(self.file.exists())

    def test_one_invalid_field_next_to_valid_changes_saves_none_and_keeps_all_entries(self):
        form = rules_form(rs_top_n="150", near_stop_pct="4,5", rs_months="99")
        r = self.post("/settings/rules", form)
        self.assertEqual(r.status_code, 400)
        self.assertFalse(self.file.exists())
        self.assertEqual(self.app.state.cfg.rules["rs_top_n"], 200)
        for field, value in (("rs_top_n", "150"), ("near_stop_pct", "4,5"), ("rs_months", "99")):
            self.assertIn(f'name="{field}" type="text" inputmode="decimal" value="{value}"', r.text)

    def test_every_invalid_field_is_listed(self):
        r = self.post("/settings/rules", rules_form(rs_months="0", rs_top_n="0", kuv_normal_max="0"))
        self.assertEqual(r.text.count("<li>"), 3)

    def test_an_error_keeps_the_file_that_was_there(self):
        so.save(self.file, {"report.language": "de", so.SPLIT_KEY: {"high_risk": 20.0, "stocks": 30.0, "safe": 50.0}})
        before = self.file.read_bytes()
        self.post("/settings/rules", rules_form(rs_months="0"))
        self.assertEqual(self.file.read_bytes(), before)

    def test_valid_rules_are_stored_in_one_step_and_apply_without_a_restart(self):
        so.save(self.file, {"report.conclusion_page": 7, "ai.model_daily": "web-daily"})
        change = rules_form(nine_month_weeks="26", rs_months="12", rs_top_n="150", candidate_top_n="20",
                            max_new_candidates="5", kuv_normal_max="2,5", kbv_fair_max="3", near_stop_pct="4.5",
                            no_new_high_weeks="40")
        with mock.patch.object(so.os, "replace", wraps=so.os.replace) as replace:
            r = self.post("/settings/rules", change)
        self.assertEqual(r.status_code, 303)
        self.assertEqual(r.headers["location"], "/settings?notice=rules_saved")
        self.assertEqual(replace.call_count, 1)
        want = {"nine_month_weeks": 26, "rs_months": 12, "rs_top_n": 150, "candidate_top_n": 20, "max_new_candidates": 5,
                "kuv_normal_max": 2.5, "kbv_fair_max": 3.0, "near_stop_pct": 4.5, "no_new_high_weeks": 40}
        values = self.stored()
        for name, value in want.items():
            self.assertEqual(values[f"rules.{name}"], value, name)
            self.assertEqual(self.app.state.cfg.rule(name), value, name)
        self.assertEqual(values["report.conclusion_page"], 7)
        self.assertEqual(values["ai.model_daily"], "web-daily")
        self.assertEqual(self.app.state.cfg.rule("nasdaq_sell_weeks"), config.DEFAULT_RULES["nasdaq_sell_weeks"])
        self.assertFalse((self.root / "config.toml").exists())
        page = self.client.get(r.headers["location"]).text
        self.assertIn("The rules apply from the next daily or weekly run and change which stocks are suggested to buy "
                      "or sell.", page)

    def test_a_rule_equal_to_config_toml_is_not_stored_and_only_the_changed_one_is(self):
        self.assertEqual(self.post("/settings/rules", rules_form(kuv_normal_max="2")).status_code, 303)  # 2.0 in config
        self.assertFalse(self.file.exists())
        self.post("/settings/rules", rules_form(rs_top_n="150", near_stop_pct="3"))
        self.assertEqual(self.stored(), {"rules.rs_top_n": 150})
        self.post("/settings/rules", rules_form())  # back to the config.toml values
        self.assertFalse(self.file.exists())

    def test_reset_of_one_rule_keeps_the_others(self):
        self.post("/settings/rules", rules_form(rs_top_n="150", near_stop_pct="5"))
        r = self.post("/settings/reset", {"setting": "rules.rs_top_n"})
        self.assertEqual(r.status_code, 303)
        self.assertEqual(self.stored(), {"rules.near_stop_pct": 5.0})
        self.assertEqual(self.app.state.cfg.rule("rs_top_n"), 200)
        self.assertEqual(self.app.state.cfg.rule("near_stop_pct"), 5.0)
        self.assertIn('name="rs_top_n" type="text" inputmode="decimal" value="200"', self.client.get("/settings").text)

    def test_a_rule_outside_the_web_list_cannot_be_reset_or_saved(self):
        r = self.post("/settings/reset", {"setting": "rules.nasdaq_sell_weeks"})
        self.assertEqual(r.status_code, 400)
        r = self.post("/settings/rules", {**rules_form(), "nasdaq_sell_weeks": "30", "stale_newsletter_days": "3"})
        self.assertEqual(r.status_code, 303)
        self.assertFalse(self.file.exists())

    def test_rules_form_needs_sign_in_and_a_token(self):
        anon = TestClient(self.app)
        r = anon.post("/settings/rules", data=rules_form(rs_top_n="150"), follow_redirects=False)
        self.assertEqual((r.status_code, r.headers["location"]), (303, "/login"))
        r = self.post("/settings/rules", rules_form(rs_top_n="150"), token=False)
        self.assertEqual(r.status_code, 400)
        self.assertFalse(self.file.exists())

    def test_saving_and_resetting_start_no_run_and_make_no_ai_call(self):
        boom = mock.Mock(side_effect=AssertionError("a run was started"))
        with mock.patch.object(agent_mod.Agent, "run", boom), \
             mock.patch.object(agent_mod.Agent, "daily", boom), \
             mock.patch.object(agent_mod.Agent, "biweekly", boom):
            self.assertEqual(self.post("/settings/rules", rules_form(rs_top_n="150")).status_code, 303)
            self.assertEqual(self.post("/settings/split", split_form(target_high_risk="20", target_stocks="30")).status_code, 303)
            self.assertEqual(self.post("/settings/reset", {"setting": "rules.rs_top_n"}).status_code, 303)
        boom.assert_not_called()
        self.assertFalse((self.root / "data" / "agent.db").exists())
        self.assertEqual(list((self.root / "reports").iterdir()), [])


class OtherFormsKeepSplitAndRulesTests(SplitAndRulesBase):
    def test_the_existing_forms_keep_a_stored_split_and_stored_rules(self):
        self.post("/settings/split", split_form(target_high_risk="20", target_stocks="30"))
        self.post("/settings/rules", rules_form(rs_top_n="150"))
        self.assertEqual(self.post("/settings", valid_form(language="de", conclusion_page="off")).status_code, 303)
        values = self.stored()
        self.assertEqual(values[so.SPLIT_KEY], {"high_risk": 20.0, "stocks": 30.0, "safe": 50.0})
        self.assertEqual(values["rules.rs_top_n"], 150)
        self.assertEqual(values["report.language"], "de")
        self.assertEqual(self.app.state.cfg.rule("rs_top_n"), 150)
        self.assertEqual(self.post("/settings/models", {"model_daily": "claude-sonnet-5-5",
                                                        "model_issue": "claude-opus-5-5"}).status_code, 303)
        values = self.stored()
        self.assertEqual(values["rules.rs_top_n"], 150)
        self.assertEqual(values[so.SPLIT_KEY]["high_risk"], 20.0)
        self.assertEqual(values["report.language"], "de")
        self.assertEqual(self.app.state.cfg.strategy_targets["stocks"], 30.0)

    def test_the_new_forms_keep_the_other_settings_and_each_other(self):
        self.post("/settings", valid_form(language="de"))
        self.post("/settings/models", {"model_daily": "claude-sonnet-5-5", "model_issue": "claude-opus-5-5"})
        self.post("/settings/split", split_form(target_high_risk="20", target_stocks="30"))
        self.post("/settings/rules", rules_form(rs_top_n="150"))
        self.post("/settings/split", split_form(target_high_risk="15", target_stocks="35"))
        values = self.stored()
        self.assertEqual(values["report.language"], "de")
        self.assertEqual(values["rules.rs_top_n"], 150)
        self.assertEqual(values[so.SPLIT_KEY]["high_risk"], 15.0)
        self.assertEqual(self.app.state.cfg.ai_model_daily, "claude-sonnet-5-5")

    def test_a_reset_of_another_setting_keeps_the_split_and_rules(self):
        self.post("/settings", valid_form(language="de"))
        self.post("/settings/split", split_form(target_high_risk="20", target_stocks="30"))
        self.post("/settings/reset", {"setting": "report.language"})
        self.assertEqual(set(self.stored()), {so.SPLIT_KEY})

    def test_no_response_or_log_line_holds_a_secret_or_the_data_folder(self):
        cfg = self.app.state.cfg
        cfg.high_risk_isins = ["XS0000000SECRET"]
        responses = [self.post("/settings/split", split_form(target_safe="1")).text,
                     self.post("/settings/split", split_form(target_high_risk="20", target_stocks="30")).text,
                     self.post("/settings/rules", rules_form(rs_top_n="0")).text,
                     self.post("/settings/rules", rules_form(rs_top_n="150")).text,
                     self.client.get("/settings?notice=rules_saved").text]
        for text in responses:
            for secret in (*SENTINELS, "XS0000000SECRET"):
                self.assertNotIn(secret, text)
            self.assertNotIn(str(self.root), text)
        for line in self.logs:
            self.assertNotIn(str(self.root), line)


class BackfillSettingsTests(SettingsWebBase):
    """The history backfill (#154) is set in config.toml and by the CLI, never on the Settings page."""

    def test_the_form_has_no_stock_list_or_history_field(self):
        text = self.client.get("/settings").text
        names = re.findall(r'\bname="([^"]*)"', text)
        self.assertTrue(names)
        for name in names:
            if name in {"target_high_risk", "target_stocks", "target_safe"}:
                continue  # the target split (#170): "stocks" is a share of the portfolio, not a stock list
            for word in ("stock", "history", "watchlist", "backfill"):
                self.assertNotIn(word, name.lower(), name)
        self.assertNotIn("history_years", text)
        self.assertNotIn("watchlist", text.lower())


if __name__ == "__main__":
    unittest.main()
