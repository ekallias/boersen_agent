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
