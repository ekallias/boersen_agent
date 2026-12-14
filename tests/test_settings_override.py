"""Web settings file (#68, #99): web-settings.toml in the data folder overrides settings from config.toml.

Generated data only, in throwaway folders. config.toml is written by the test itself and must never change.
"""
import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from boersen_agent import config, settings_override as so

CONFIG = ('[paths]\ndata_dir = "data"\nreports_dir = "reports"\n'
          '[report]\nlanguage = "en"\nconclusion_page = 5\n'
          '[email]\ndaily_format = "pdf"\n'
          '[ai]\nmodel = "cfg-fallback"\nmodel_daily = "cfg-daily"\nmodel_issue = "cfg-issue"\n'
          '[brief]\n[[brief.market_items]]\nlabel = "DAX"\nsymbol = "^GDAXI"\nkind = "index"\n')


class SettingsFileTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "data").mkdir()
        self.cfg_path = self.root / "config.toml"
        self.cfg_path.write_text(CONFIG, encoding="utf-8")
        self.file = self.root / "data" / so.FILE_NAME

    def tearDown(self):
        self.tmp.cleanup()

    def load(self):
        return config.load(str(self.cfg_path))

    def write_file(self, text: str):
        self.file.write_text(text, encoding="utf-8")

    # ------------------------------------------------------------------ without the file
    def test_without_the_file_config_toml_applies_unchanged(self):
        c = self.load()
        self.assertFalse(self.file.exists())
        self.assertEqual(c.report_language, "en")
        self.assertEqual(c.conclusion_page, 5)
        self.assertEqual(c.email_daily_format, "pdf")
        self.assertEqual(c.market_items, [{"label": "DAX", "symbol": "^GDAXI", "kind": "index"}])
        self.assertEqual(set(c.settings_source.values()), {"config.toml"})

    def test_without_the_file_the_settings_match_a_config_without_the_overlay(self):
        with_overlay = self.load()
        with mock.patch.object(config, "apply_web_settings", side_effect=lambda cfg: cfg):
            plain = self.load()
        for key, name in config.SETTING_FIELDS.items():
            self.assertEqual(getattr(with_overlay, name), getattr(plain, name), key)

    # ------------------------------------------------------------------ valid overrides
    def test_valid_file_overrides_the_four_settings(self):
        self.write_file('[report]\nlanguage = "de"\nconclusion_page = "off"\n'
                        '[brief]\nmarket_items = [\n  { label = "EUR/CHF", symbol = "EURCHF=X", kind = "fx" },\n]\n'
                        '[email]\ndaily_format = "html"\n')
        c = self.load()
        self.assertEqual(c.report_language, "de")
        self.assertIsNone(c.conclusion_page)
        self.assertEqual(c.email_daily_format, "html")
        self.assertEqual(c.market_items, [{"label": "EUR/CHF", "symbol": "EURCHF=X", "kind": "fx"}])
        self.assertEqual(c.settings_source["report.language"], "web view")

    def test_model_overrides_apply_to_their_run_type_only(self):
        self.write_file('[ai]\nmodel_daily = "web-daily"\n')
        c = self.load()
        self.assertEqual(c.ai_model_daily, "web-daily")
        self.assertEqual(c.ai_model_issue, "cfg-issue")
        self.assertEqual(c.ai_model, "cfg-fallback")
        self.assertEqual(c.settings_source["ai.model_daily"], "web view")
        self.assertEqual(c.settings_source["ai.model_issue"], "config.toml")

    def test_model_base_values_are_the_config_toml_values(self):
        self.write_file('[ai]\nmodel_daily = "web-daily"\n')
        c = self.load()
        self.assertEqual(c.settings_base["ai.model_daily"], "cfg-daily")
        self.assertEqual(config.with_settings(c, {}).ai_model_daily, "cfg-daily")

    def test_reset_of_a_model_without_config_entry_falls_back_to_the_model_key(self):
        # config.toml names no model_issue: the stored choice has no base value, and a reset
        # leaves the weekly report on the [ai] model fallback.
        self.cfg_path.write_text(CONFIG.replace('model_daily = "cfg-daily"\n', '')
                                 .replace('model_issue = "cfg-issue"\n', ''), encoding="utf-8")
        self.write_file('[ai]\nmodel_issue = "web-issue"\n')
        c = self.load()
        self.assertIsNone(c.settings_base["ai.model_issue"])
        self.assertEqual(c.ai_model_issue, "web-issue")
        reset = config.with_settings(c, {})
        self.assertIsNone(reset.ai_model_issue)
        self.assertEqual(reset.ai_model, "cfg-fallback")

    def test_config_toml_is_never_written(self):
        before = hashlib.sha256(self.cfg_path.read_bytes()).hexdigest()
        self.write_file('[report]\nlanguage = "de"\n')
        self.load()
        so.save(self.file, {"report.language": "en"})
        self.assertEqual(hashlib.sha256(self.cfg_path.read_bytes()).hexdigest(), before)

    def test_base_values_for_reset_come_from_config_toml(self):
        self.write_file('[report]\nlanguage = "de"\n')
        c = self.load()
        self.assertEqual(c.settings_base["report.language"], "en")
        self.assertEqual(config.with_settings(c, {}).report_language, "en")

    # ------------------------------------------------------------------ errors name the file and the key
    def assert_error(self, text: str, key: str):
        self.write_file(text)
        with self.assertRaises(ValueError) as cm:
            self.load()
        message = str(cm.exception)
        self.assertIn(so.FILE_NAME, message)
        self.assertIn(key, message)
        self.assertNotIn(str(self.root), message)  # the folder is not shown
        return message

    def test_unknown_key_in_a_known_section_names_the_key(self):
        self.assert_error('[email]\nenabled = true\n', "email.enabled")

    def test_unknown_section_names_the_section(self):
        self.assert_error('[paperless]\nurl = "x"\n', "paperless")

    def test_key_that_belongs_to_config_toml_only_is_rejected(self):
        self.assert_error('[report]\nlanguage = "de"\nlanguage_extra = "x"\n', "report.language_extra")

    def test_another_ai_key_fails_to_load_without_its_value(self):
        message = self.assert_error('[ai]\nbase_url = "http://SECRET-GATEWAY.example:4000"\n', "ai.base_url")
        self.assertNotIn("SECRET-GATEWAY", message)

    def test_stored_model_must_be_text_of_at_most_100_characters(self):
        self.assert_error('[ai]\nmodel_daily = "   "\n', "ai.model_daily")
        self.assert_error('[ai]\nmodel_issue = "' + "x" * 101 + '"\n', "ai.model_issue")

    def test_stored_model_need_not_be_in_the_list(self):
        self.write_file('[ai]\nmodel_issue = "claude-no-longer-in-config-1"\n')
        self.assertEqual(self.load().ai_model_issue, "claude-no-longer-in-config-1")

    def test_invalid_language_names_the_key(self):
        self.assert_error('[report]\nlanguage = "fr"\n', "report.language")

    def test_the_daily_format_is_kept_in_the_file_with_either_value_and_has_no_effect(self):  # #264
        for value in ("pdf", "html"):
            with self.subTest(value=value):
                self.write_file(f'[email]\ndaily_format = "{value}"\n')
                self.assertEqual(self.load().email_daily_format, value)

    def test_invalid_daily_format_names_the_key(self):
        self.assert_error('[email]\ndaily_format = "docx"\n', "email.daily_format")

    def test_invalid_conclusion_page_names_the_key(self):
        for value in ('0', '-1', '"five"', 'true', '2.5'):
            self.assert_error(f'[report]\nconclusion_page = {value}\n', "report.conclusion_page")

    def test_market_items_must_have_one_to_six_valid_rows(self):
        self.assert_error('[brief]\nmarket_items = []\n', "brief.market_items")
        row = '{ label = "X", symbol = "S", kind = "index" }'
        self.assert_error("[brief]\nmarket_items = [" + ", ".join([row] * 7) + "]\n", "brief.market_items")
        self.assert_error('[brief]\nmarket_items = [{ label = "X", symbol = "", kind = "index" }]\n',
                          "brief.market_items")
        self.assert_error('[brief]\nmarket_items = [{ label = "X", symbol = "S", kind = "bond" }]\n',
                          "brief.market_items")
        self.assert_error('[brief]\nmarket_items = [{ label = "X", symbol = "S" }]\n', "brief.market_items")

    def test_invalid_toml_names_the_file(self):
        self.write_file("[report\nlanguage = ")
        with self.assertRaisesRegex(ValueError, so.FILE_NAME):
            self.load()

    # ------------------------------------------------------------------ write and read back
    def test_save_and_read_round_trip(self):
        values = {
            "report.language": "de",
            "report.conclusion_page": 7,
            "email.daily_format": "html",
            "brief.market_items": [{"label": 'Öl "Brent" \\ 1', "symbol": "BZ=F", "kind": "usd"},
                                   {"label": "EUR/USD", "symbol": "EURUSD=X", "kind": "fx"}],
        }
        so.save(self.file, values)
        self.assertEqual(so.read(self.file), values)

    def test_save_leaves_no_temporary_file_behind(self):
        so.save(self.file, {"report.language": "de"})
        self.assertEqual([p.name for p in self.file.parent.iterdir()], [so.FILE_NAME])

    def test_save_replaces_the_file_in_one_step(self):
        self.write_file('[report]\nlanguage = "de"\n')
        with mock.patch.object(so.os, "replace", wraps=so.os.replace) as replace:
            so.save(self.file, {"email.daily_format": "html"})
        self.assertEqual(replace.call_count, 1)
        self.assertEqual(replace.call_args.args[1], self.file)

    def test_failed_write_keeps_the_old_file_and_removes_the_temporary_file(self):
        self.write_file('[report]\nlanguage = "de"\n')
        before = self.file.read_text(encoding="utf-8")
        with mock.patch.object(so.os, "fsync", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                so.save(self.file, {"email.daily_format": "html"})
        self.assertEqual(self.file.read_text(encoding="utf-8"), before)
        self.assertEqual([p.name for p in self.file.parent.iterdir() if p.suffix == ".tmp"], [])

    def test_saving_no_values_removes_the_file(self):
        self.write_file('[report]\nlanguage = "de"\n')
        so.save(self.file, {})
        self.assertFalse(self.file.exists())
        self.assertEqual(self.load().report_language, "en")

    def test_model_choices_round_trip_and_keep_the_other_settings(self):
        so.save(self.file, {"report.language": "de", "ai.model_daily": "claude-sonnet-5-5",
                            "ai.model_issue": "claude-old-7"})
        values = so.read(self.file)
        self.assertEqual(values["ai.model_issue"], "claude-old-7")
        values.pop("ai.model_daily")
        so.save(self.file, values)
        c = self.load()
        self.assertEqual(c.report_language, "de")
        self.assertEqual(c.ai_model_issue, "claude-old-7")
        self.assertEqual(c.ai_model_daily, "cfg-daily")

    def test_reset_style_save_keeps_the_other_settings(self):
        so.save(self.file, {"report.language": "de", "email.daily_format": "html"})
        values = so.read(self.file)
        values.pop("report.language")
        so.save(self.file, values)
        c = self.load()
        self.assertEqual(c.report_language, "en")
        self.assertEqual(c.email_daily_format, "html")
        self.assertEqual(c.settings_source["email.daily_format"], "web view")
        self.assertEqual(c.settings_source["report.language"], "config.toml")


class ExampleModelsTests(unittest.TestCase):
    """The web view offers the models of config.example.toml (#99): the list in code must equal the file's."""

    def test_example_models_in_code_equal_config_example_toml(self):
        import tomllib
        example = tomllib.loads((Path(__file__).resolve().parents[1] / "config.example.toml").read_text(encoding="utf-8"))
        named = {example["ai"][k] for k in ("model", "model_daily", "model_issue") if k in example["ai"]}
        self.assertEqual(named, set(config.EXAMPLE_AI_MODELS))


class SplitAndRulesFileTests(unittest.TestCase):
    """The target split and the nine buy and sell rules in web-settings.toml (#170)."""
    SPLIT = "[strategy.targets]\nhigh_risk = 20.0\nstocks = 30.0\nsafe = 50.0\n"

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "data").mkdir()
        self.cfg_path = self.root / "config.toml"
        self.cfg_path.write_text(CONFIG + "[rules]\nrs_top_n = 180\nnasdaq_sell_weeks = 30\n", encoding="utf-8")
        self.file = self.root / "data" / so.FILE_NAME

    def tearDown(self):
        self.tmp.cleanup()

    def load(self):
        return config.load(str(self.cfg_path))

    def write_file(self, text: str):
        self.file.write_text(text, encoding="utf-8")

    def test_the_nine_rules_are_the_ticket_list_and_all_exist_in_config_toml(self):
        self.assertEqual(list(so.RULES), ["nine_month_weeks", "rs_months", "rs_top_n", "candidate_top_n",
                                          "max_new_candidates", "kuv_normal_max", "kbv_fair_max", "near_stop_pct",
                                          "no_new_high_weeks"])
        self.assertTrue(set(so.RULES) <= set(config.DEFAULT_RULES))
        self.assertEqual(so.TARGET_NAMES, tuple(config.DEFAULT_STRATEGY_TARGETS))

    def test_round_trip_of_split_and_rules_keeps_other_settings(self):
        values = {"report.language": "de", "ai.model_daily": "web-daily",
                  so.SPLIT_KEY: {"high_risk": 20.0, "stocks": 30.0, "safe": 50.0},
                  "rules.rs_top_n": 150, "rules.near_stop_pct": 4.5, "rules.kuv_normal_max": 2.5}
        so.save(self.file, values)
        self.assertEqual(so.read(self.file), values)
        text = self.file.read_text(encoding="utf-8")
        self.assertIn("[strategy.targets]", text)
        self.assertIn("[rules]", text)
        c = self.load()
        self.assertEqual(c.strategy_targets, {"high_risk": 20.0, "stocks": 30.0, "safe": 50.0})
        self.assertEqual((c.rules["rs_top_n"], c.rules["near_stop_pct"], c.rules["kuv_normal_max"]), (150, 4.5, 2.5))
        self.assertEqual(c.rules["rs_months"], config.DEFAULT_RULES["rs_months"])  # not stored: unchanged
        self.assertEqual(c.rules["nasdaq_sell_weeks"], 30)  # a rule of config.toml outside the web list
        self.assertEqual(c.report_language, "de")
        self.assertEqual(c.ai_model_daily, "web-daily")
        for key in (so.SPLIT_KEY, "rules.rs_top_n", "rules.near_stop_pct", "rules.kuv_normal_max"):
            self.assertEqual(c.settings_source[key], "web view", key)
        self.assertEqual(c.settings_source["rules.rs_months"], "config.toml")

    def test_base_values_are_the_config_toml_values(self):
        so.save(self.file, {so.SPLIT_KEY: {"high_risk": 20.0, "stocks": 30.0, "safe": 50.0}, "rules.rs_top_n": 150})
        c = self.load()
        self.assertEqual(c.settings_base[so.SPLIT_KEY], config.DEFAULT_STRATEGY_TARGETS)
        self.assertEqual(c.settings_base["rules.rs_top_n"], 180)  # config.toml, not the stored 150
        again = config.with_settings(c, {})
        self.assertEqual(again.rules["rs_top_n"], 180)
        self.assertEqual(again.strategy_targets, config.DEFAULT_STRATEGY_TARGETS)
        self.assertEqual(set(again.settings_source.values()), {"config.toml"})
        self.assertEqual(config.with_settings(c, {"rules.rs_top_n": 99}).rules["rs_top_n"], 99)
        self.assertEqual(c.rules["rs_top_n"], 150)  # with_settings built a new Config, the old one is unchanged

    def test_base_settings_of_a_config_made_before_the_split_was_settable_fill_in_the_new_keys(self):
        c = self.load()
        old = {k: v for k, v in c.settings_base.items() if k in ("report.language", "brief.market_items")}
        base = config.base_settings(__import__("dataclasses").replace(c, settings_base=old))
        self.assertEqual(base["rules.rs_top_n"], 180)
        self.assertEqual(base[so.SPLIT_KEY], config.DEFAULT_STRATEGY_TARGETS)

    def test_a_file_without_split_or_rules_loads_exactly_as_before(self):
        self.write_file('[report]\nlanguage = "de"\n')
        c = self.load()
        self.assertEqual(c.strategy_targets, config.DEFAULT_STRATEGY_TARGETS)
        self.assertEqual(c.rules["rs_top_n"], 180)
        self.assertEqual(c.settings_source[so.SPLIT_KEY], "config.toml")

    def test_config_toml_is_never_written(self):
        before = hashlib.sha256(self.cfg_path.read_bytes()).hexdigest()
        so.save(self.file, {so.SPLIT_KEY: {"high_risk": 20.0, "stocks": 30.0, "safe": 50.0}, "rules.rs_months": 12})
        self.load()
        self.assertEqual(hashlib.sha256(self.cfg_path.read_bytes()).hexdigest(), before)

    def test_integers_are_fine_for_the_split_and_the_decimal_rules(self):
        self.write_file("[strategy.targets]\nhigh_risk = 20\nstocks = 30\nsafe = 50\n[rules]\nkuv_normal_max = 3\n")
        c = self.load()
        self.assertEqual(c.strategy_targets, {"high_risk": 20.0, "stocks": 30.0, "safe": 50.0})
        self.assertEqual(c.rules["kuv_normal_max"], 3.0)

    def test_split_sum_tolerance_is_as_in_config_load(self):
        self.write_file("[strategy.targets]\nhigh_risk = 10.005\nstocks = 40.0\nsafe = 50.0\n")
        self.assertAlmostEqual(self.load().strategy_targets["high_risk"], 10.005)

    # ------------------------------------------------------------------ invalid files name the file and the key
    BAD = [
        ("unknown target name", "[strategy.targets]\nhigh_risk = 10\nstocks = 40\nsafe = 40\nbonds = 10\n",
         "strategy.targets", "bonds"),
        ("split not 100", "[strategy.targets]\nhigh_risk = 10\nstocks = 40\nsafe = 40\n", "strategy.targets", "add up"),
        ("split missing a target", "[strategy.targets]\nhigh_risk = 10\nstocks = 90\n", "strategy.targets", "missing"),
        ("split negative", "[strategy.targets]\nhigh_risk = -10\nstocks = 60\nsafe = 50\n", "strategy.targets", "0 or more"),
        ("split text", '[strategy.targets]\nhigh_risk = "10"\nstocks = 40\nsafe = 50\n', "strategy.targets", "number"),
        ("split bool", "[strategy.targets]\nhigh_risk = true\nstocks = 49\nsafe = 50\n", "strategy.targets", "number"),
        ("split not a table", "[strategy]\ntargets = 5\n", "strategy.targets", "table"),
        ("other strategy key", "[strategy]\ndiversified_weight = 0.5\n", "strategy.diversified_weight", "unknown key"),
        ("high risk isins", '[strategy]\nhigh_risk_isins = ["X"]\n', "strategy.high_risk_isins", "unknown key"),
        ("rule allowed in config.toml, not in the web list", "[rules]\nstale_newsletter_days = 10\n",
         "rules.stale_newsletter_days", "unknown key"),
        ("market rule", "[rules]\nnasdaq_sell_weeks = 10\n", "rules.nasdaq_sell_weeks", "unknown key"),
        ("unknown rule", "[rules]\nmystery = 1\n", "rules.mystery", "unknown key"),
        ("weeks too low", "[rules]\nnine_month_weeks = 3\n", "rules.nine_month_weeks", "4 to 104"),
        ("weeks too high", "[rules]\nnine_month_weeks = 105\n", "rules.nine_month_weeks", "4 to 104"),
        ("months zero", "[rules]\nrs_months = 0\n", "rules.rs_months", "1 to 36"),
        ("top n too high", "[rules]\nrs_top_n = 1001\n", "rules.rs_top_n", "1 to 1000"),
        ("candidates too high", "[rules]\ncandidate_top_n = 201\n", "rules.candidate_top_n", "1 to 200"),
        ("new ideas zero", "[rules]\nmax_new_candidates = 0\n", "rules.max_new_candidates", "1 to 50"),
        ("high weeks too high", "[rules]\nno_new_high_weeks = 261\n", "rules.no_new_high_weeks", "1 to 260"),
        ("whole number as a decimal", "[rules]\nrs_top_n = 150.5\n", "rules.rs_top_n", "whole number"),
        ("whole number as a bool", "[rules]\nrs_top_n = true\n", "rules.rs_top_n", "whole number"),
        ("whole number as text", '[rules]\nrs_top_n = "150"\n', "rules.rs_top_n", "whole number"),
        ("kuv zero", "[rules]\nkuv_normal_max = 0\n", "rules.kuv_normal_max", "above 0"),
        ("kbv too high", "[rules]\nkbv_fair_max = 50.5\n", "rules.kbv_fair_max", "up to 50"),
        ("near stop negative", "[rules]\nnear_stop_pct = -1\n", "rules.near_stop_pct", "above 0"),
        ("near stop bool", "[rules]\nnear_stop_pct = true\n", "rules.near_stop_pct", "number"),
        ("near stop text", '[rules]\nnear_stop_pct = "3"\n', "rules.near_stop_pct", "number"),
        ("near stop nan", "[rules]\nnear_stop_pct = nan\n", "rules.near_stop_pct", "number"),
    ]

    def test_an_invalid_file_fails_to_load_and_names_the_file_and_the_key(self):
        for name, text, key, reason in self.BAD:
            with self.subTest(name):
                self.write_file(text + '[ai]\nmodel_daily = "SENTINEL-OTHER-VALUE"\n')
                with self.assertRaises(ValueError) as caught:
                    self.load()
                message = str(caught.exception)
                self.assertIn(so.FILE_NAME, message)
                self.assertIn(key, message)
                self.assertIn(reason, message)
                self.assertNotIn("SENTINEL-OTHER-VALUE", message)  # never other values

    def test_range_edges_are_accepted(self):
        for text in ("[rules]\nnine_month_weeks = 4\n", "[rules]\nnine_month_weeks = 104\n",
                     "[rules]\nrs_months = 36\nrs_top_n = 1000\ncandidate_top_n = 200\nmax_new_candidates = 50\n",
                     "[rules]\nno_new_high_weeks = 260\nkuv_normal_max = 50\nkbv_fair_max = 0.01\nnear_stop_pct = 50\n"):
            with self.subTest(text):
                self.write_file(text)
                self.load()

    def test_number_from_text_accepts_a_decimal_comma_and_refuses_the_rest(self):
        self.assertEqual(so.number_from_text("rules.kuv_normal_max", " 2,5 ", "KUV"), 2.5)
        self.assertEqual(so.number_from_text("rules.rs_top_n", "150", "N"), 150)
        for key, text in (("rules.rs_top_n", "15.5"), ("rules.rs_top_n", "-3"), ("rules.rs_top_n", "1e2"),
                          ("rules.kuv_normal_max", "abc"), ("rules.kuv_normal_max", "nan"),
                          ("rules.kuv_normal_max", "inf"), ("rules.kuv_normal_max", ""), (so.SPLIT_KEY, "  "),
                          (so.SPLIT_KEY, None)):
            with self.subTest(key=key, text=text):
                with self.assertRaises(so.SettingsError):
                    so.number_from_text(key, text, "x")


class ApiContractForSettingsTests(unittest.TestCase):
    """docs/api-contract.md names the one exception to read-only (POST /settings) and the four settings."""

    def test_contract_documents_the_settings_exception(self):
        text = (Path(__file__).resolve().parents[1] / "docs" / "api-contract.md").read_text(encoding="utf-8")
        self.assertIn("POST /settings", text)
        self.assertIn("POST /settings/reset", text)
        for key in so.KEYS:
            self.assertIn(key, text)
        self.assertIn(so.FILE_NAME, text)


if __name__ == "__main__":
    unittest.main()
