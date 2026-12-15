import tempfile
import unittest
from pathlib import Path

from boersen_agent import config

MINIMAL = "[paths]\ndata_dir = \"data\"\n"


def _load_text(text: str):
    d = tempfile.mkdtemp()
    p = Path(d) / "config.toml"
    p.write_text(text, encoding="utf-8")
    return config.load(str(p))


class ConfigKeyTests(unittest.TestCase):
    def test_minimal_config_loads(self):
        self.assertEqual(_load_text(MINIMAL).provider, "yahoo")

    def test_misspelt_key_in_a_section_is_named(self):
        with self.assertRaisesRegex(ValueError, r"\[paperless\].*upload_reportz"):
            _load_text(MINIMAL + "[paperless]\nupload_reportz = true\n")

    def test_misspelt_section_is_named(self):
        with self.assertRaisesRegex(ValueError, r"unknown config sections.*emial"):
            _load_text(MINIMAL + "[emial]\nto = \"a@example.com\"\n")

    def test_section_must_be_a_table(self):
        with self.assertRaisesRegex(ValueError, r"\[report\] must be a table"):
            _load_text("report = 5\n")

    def test_known_keys_in_every_section_load(self):
        text = (MINIMAL
                + "[market]\nprovider = \"yahoo\"\nhistory_years = 3\n"
                + "[ai]\nenabled = false\neffort_daily = \"low\"\n"
                + "[report]\nlanguage = \"de\"\nconclusion_page = 5\n"
                + "[email]\nenabled = false\ndaily_format = \"html\"\n"
                + "[brief]\n[[brief.market_items]]\nlabel = \"DAX\"\nsymbol = \"^GDAXI\"\nkind = \"index\"\n")
        c = _load_text(text)
        self.assertEqual(c.report_language, "de")
        self.assertEqual(c.email_daily_format, "html")


class WebPublicUrlTests(unittest.TestCase):
    """#198: [web] public_url is optional; it is the address of the e-mail's "Open in browser" button."""

    def test_not_set_is_none(self):
        self.assertIsNone(_load_text(MINIMAL).web_public_url)
        self.assertIsNone(_load_text(MINIMAL + "[web]\n").web_public_url)
        self.assertIsNone(_load_text(MINIMAL + '[web]\npublic_url = ""\n').web_public_url)

    def test_it_loads_and_loses_its_trailing_slash(self):
        self.assertEqual(_load_text(MINIMAL + '[web]\npublic_url = "https://b.example.com/"\n').web_public_url,
                         "https://b.example.com")
        self.assertEqual(_load_text(MINIMAL + '[web]\npublic_url = "http://192.168.1.5:8080/app//"\n').web_public_url,
                         "http://192.168.1.5:8080/app")

    def test_another_scheme_or_a_bare_host_fails_and_names_the_key(self):
        for value in ("ftp://x", "boersen.example.com", "https://", "//x"):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, r"web\.public_url"):
                _load_text(MINIMAL + f'[web]\npublic_url = "{value}"\n')
        with self.assertRaisesRegex(ValueError, r"web\.public_url"):
            _load_text(MINIMAL + "[web]\npublic_url = 5\n")

    def test_an_unknown_web_key_fails(self):
        with self.assertRaisesRegex(ValueError, r"unknown keys in \[web\].*puplic_url"):
            _load_text(MINIMAL + '[web]\npuplic_url = "https://b.example.com"\n')

    def test_the_example_shows_it_commented_out(self):
        path = Path(__file__).resolve().parent.parent / "config.example.toml"
        text = path.read_text(encoding="utf-8")
        self.assertIn('# public_url = "https://', text)
        self.assertIsNone(config.load(str(path)).web_public_url)


class DailyFormatKeyTests(unittest.TestCase):
    """#264: the daily brief is always HTML. The key stays accepted so old files load; it has no effect."""

    def test_pdf_and_html_load(self):
        for value in ("pdf", "html"):
            with self.subTest(value=value):
                self.assertEqual(_load_text(MINIMAL + f'[email]\ndaily_format = "{value}"\n').email_daily_format, value)

    def test_another_value_is_rejected_with_the_existing_message(self):
        with self.assertRaisesRegex(ValueError, "email.daily_format must be"):
            _load_text(MINIMAL + '[email]\ndaily_format = "docx"\n')

    def test_the_example_config_loads_and_offers_no_pdf_choice_for_the_daily_brief(self):
        path = Path(__file__).resolve().parent.parent / "config.example.toml"
        text = path.read_text(encoding="utf-8")
        self.assertIn("always goes out as an HTML e-mail body", text)
        self.assertNotIn('"pdf" attaches', text)
        self.assertEqual(config.load(str(path)).email_daily_format, "html")


class MarketStocksTests(unittest.TestCase):
    """[[market.stocks]]: stocks that get the full history (#154)."""

    BASE = MINIMAL + "[market]\nprovider = \"csv\"\n"

    def test_entry_parses_and_the_isin_is_uppercased(self):
        c = _load_text(self.BASE + '[[market.stocks]]\nisin = "de0005140008"\nsymbol = "DBK.DE"\n'
                                   'name = "Deutsche Bank"\n')
        self.assertEqual(c.market_stocks, [{"isin": "DE0005140008", "symbol": "DBK.DE", "name": "Deutsche Bank"}])

    def test_name_is_optional(self):
        c = _load_text(self.BASE + '[[market.stocks]]\nisin = "DE0005140008"\nsymbol = "DBK.DE"\n')
        self.assertIsNone(c.market_stocks[0]["name"])

    def test_missing_isin_is_named(self):
        with self.assertRaisesRegex(ValueError, r"entry 1: missing \['isin'\]"):
            _load_text(self.BASE + '[[market.stocks]]\nsymbol = "DBK.DE"\n')

    def test_missing_symbol_is_named(self):
        with self.assertRaisesRegex(ValueError, r"entry 1: missing \['symbol'\]"):
            _load_text(self.BASE + '[[market.stocks]]\nisin = "DE0005140008"\n')

    def test_isin_with_a_wrong_check_digit_is_rejected(self):
        with self.assertRaisesRegex(ValueError, r"entry 1: not a valid ISIN: 'DE0005140001'"):
            _load_text(self.BASE + '[[market.stocks]]\nisin = "DE0005140001"\nsymbol = "DBK.DE"\n')

    def test_unknown_key_is_rejected(self):
        with self.assertRaisesRegex(ValueError, r"unknown keys in \[\[market.stocks\]\] entry 1: \['exchange'\]"):
            _load_text(self.BASE + '[[market.stocks]]\nisin = "DE0005140008"\nsymbol = "DBK.DE"\nexchange = "F"\n')


if __name__ == "__main__":
    unittest.main()


class ConcentrationRuleTests(unittest.TestCase):
    """[rules] max_position_weight_pct (#209): default 25.0, a number from 0 to 100, 0 = off."""

    def test_default_is_25(self):
        self.assertEqual(_load_text(MINIMAL).rules["max_position_weight_pct"], 25.0)

    def test_a_valid_override_loads(self):
        self.assertEqual(_load_text(MINIMAL + "[rules]\nmax_position_weight_pct = 30\n").rules["max_position_weight_pct"], 30.0)

    def test_zero_and_one_hundred_are_allowed(self):
        self.assertEqual(_load_text(MINIMAL + "[rules]\nmax_position_weight_pct = 0\n").rules["max_position_weight_pct"], 0.0)
        self.assertEqual(_load_text(MINIMAL + "[rules]\nmax_position_weight_pct = 100\n").rules["max_position_weight_pct"], 100.0)

    def test_outside_the_range_names_the_key(self):
        for value in ("-1", "101"):
            with self.subTest(value=value):
                with self.assertRaisesRegex(ValueError, "max_position_weight_pct"):
                    _load_text(MINIMAL + f"[rules]\nmax_position_weight_pct = {value}\n")

    def test_a_string_names_the_key(self):
        with self.assertRaisesRegex(ValueError, "max_position_weight_pct"):
            _load_text(MINIMAL + '[rules]\nmax_position_weight_pct = "25"\n')

    def test_a_boolean_names_the_key(self):
        with self.assertRaisesRegex(ValueError, "max_position_weight_pct"):
            _load_text(MINIMAL + "[rules]\nmax_position_weight_pct = true\n")

    def test_an_unknown_rule_key_is_still_refused(self):
        with self.assertRaisesRegex(ValueError, "unknown rule keys"):
            _load_text(MINIMAL + "[rules]\nmax_position_weight = 25\n")
