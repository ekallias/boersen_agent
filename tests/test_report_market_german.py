"""German market section (#278): the Gesamtsystem state word and the Saisonfaktor text come from translation keys,
so the German report has no English `positive`, `negative`, `unknown` or `(Nov–Apr)` forms there. The English
report is unchanged. Generated market-state objects only."""
import unittest
from types import SimpleNamespace

from boersen_agent import i18n, report

SAFE = SimpleNamespace(state=1, detail="stub")

# (gesamt_positive, gesamt_score, season_positive)
CASES = [
    (True, (5, 3), True),
    (False, (3, 5), False),
    (None, None, True),
    (True, (4, 1), False),
    (False, (1, 4), True),
    (None, None, False),
]


def state(gesamt_positive, gesamt_score, season_positive):
    return SimpleNamespace(gesamt_positive=gesamt_positive, gesamt_score=gesamt_score, season_positive=season_positive,
                           safety_core=SAFE, safety_strict=False, components={}, levels={}, provisional=[], notes=[])


def lines_for(lang, ms):
    i18n.set_lang(lang)
    try:
        return report.market_section(ms, None)
    finally:
        i18n.set_lang("en")


def line(lines, prefix):
    return next(x for x in lines if x.startswith(prefix))


GESAMT_DE = {True: "positiv", False: "negativ", None: "unbekannt"}
GESAMT_EN = {True: "positive", False: "negative", None: "unknown"}
SEASON_DE = {True: "positiv (Nov–Apr)", False: "negativ (Mai–Okt)"}
SEASON_EN = {True: "positive (Nov–Apr)", False: "negative (May–Oct)"}


class GermanMarketSectionTests(unittest.TestCase):
    def tearDown(self):
        i18n.set_lang("en")

    def test_german_state_word_and_season_have_no_english(self):
        for gesamt_positive, gesamt_score, season_positive in CASES:
            with self.subTest(gesamt=gesamt_positive, season=season_positive):
                lines = lines_for("de", state(gesamt_positive, gesamt_score, season_positive))
                gesamt = line(lines, "- **Gesamtsystem:**")
                self.assertIn(f" {GESAMT_DE[gesamt_positive]} (newsletter: ", gesamt)
                saison = line(lines, "- **Saisonfaktor:**")
                self.assertEqual(saison, f"- **Saisonfaktor:** {SEASON_DE[season_positive]}")
                for english in ("positive", "negative", "unknown"):
                    self.assertNotIn(english, gesamt)
                    self.assertNotIn(english, saison)
                self.assertNotIn("positive (Nov–Apr)", " ".join(lines))
                self.assertNotIn("negative (May–Oct)", " ".join(lines))

    def test_english_market_section_is_unchanged(self):
        for gesamt_positive, gesamt_score, season_positive in CASES:
            with self.subTest(gesamt=gesamt_positive, season=season_positive):
                lines = lines_for("en", state(gesamt_positive, gesamt_score, season_positive))
                score = "?" if gesamt_score is None else f"{gesamt_score[0]}:{gesamt_score[1]}"
                self.assertEqual(line(lines, "- **Gesamtsystem:**"),
                                 f"- **Gesamtsystem:** {score} {GESAMT_EN[gesamt_positive]} (newsletter: ?)")
                self.assertEqual(line(lines, "- **Saisonfaktor:**"),
                                 f"- **Saisonfaktor:** {SEASON_EN[season_positive]}")
