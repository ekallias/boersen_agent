"""Web settings file (#68): web-settings.toml in the data folder overrides four settings from config.toml.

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

    def test_invalid_language_names_the_key(self):
        self.assert_error('[report]\nlanguage = "fr"\n', "report.language")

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
