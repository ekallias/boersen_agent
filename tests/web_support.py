"""Shared fixtures for the web view tests: a throwaway data folder, seeded with synthetic data only."""
import shutil
import tempfile
from pathlib import Path
from types import SimpleNamespace

from boersen_agent.config import Config
from boersen_agent.store import Store
from boersen_agent.web import auth
from boersen_agent.web.app import create_app

PASSWORD = "test-password-not-secret"
DAILY_DATE = "2026-11-05"
ISSUE_KEY = "2026-22"
ISSUE_RUN = "2026-05-30"
ISSUE_KEY_DATE = "2026-05-29"
TEST_SECRET = b"test-secret-only"


def make_root() -> Path:
    root = Path(tempfile.mkdtemp(prefix="ba-web-test-"))
    (root / "data").mkdir()
    (root / "reports").mkdir()
    return root


def make_cfg(root: Path) -> Config:
    return Config(data_dir=root / "data", reports_dir=root / "reports", paperless_url=None,
                  paperless_token=None, correspondent="test", upload_reports=False, report_tags=[],
                  provider="test", provider_token=None, auto_lookup=False, history_years=1, symbols={})


def make_app(root: Path, password_hash: str | None = None, cookie_secure: bool = False):
    """password_hash None: a hash of PASSWORD. Pass "" to disable sign-in. cookie_secure: the Secure switch."""
    if password_hash is None:
        password_hash = auth.hash_password(PASSWORD, n=2 ** 10)
    return create_app(make_cfg(root), password_hash=password_hash, secret=TEST_SECRET,
                      cookie_secure=cookie_secure)


def seed(root: Path) -> None:
    """One daily run with one action card, one snapshot, one newsletter issue with analysis."""
    store = Store(root / "data" / "agent.db")
    daily = {
        "headline": "Testlauf Tagesbericht", "summary": "Synthetische Zusammenfassung.",
        "market_view": {"stance": "neutral", "confidence": 50, "reasoning": "Testwerte."},
        "risks": ["Testrisiko"], "questions_for_user": ["Testfrage?"],
        "position_calls": [{"key": "DE0000000001", "name": "Beispiel AG", "action": "SELL",
                            "confidence": 70, "rationale": "Testbegründung", "rule_action": "SELL",
                            "rule_agreement": "agrees", "override_reason": ""}],
    }
    store.save_analysis(DAILY_DATE, "daily", SimpleNamespace(model="test-model", data=daily, usage={}),
                        "2026-11-05T08:00:00+01:00")
    store.save_suggestions(DAILY_DATE, "daily", [{"key": "DE0000000001", "name": "Beispiel AG",
                                                  "action": "SELL", "confidence": 70,
                                                  "isin": "DE0000000001", "symbol": None}])
    store.save_snapshot(DAILY_DATE, 1000.0, {})
    issue_data = {
        "headline": "Testausgabe", "summary": "Synthetische Ausgabe.", "newsletter_summary": ["Punkt eins"],
        "market_view": {"stance": "cautious", "confidence": 40, "reasoning": "Test."},
        "position_calls": [], "new_ideas": [{"key": "name:testwert", "name": "Testwert", "action": "WATCH",
                                             "confidence": 55, "rationale": "Testidee"}],
        "newsletter_picks": [{"key": "name:testpick", "name": "Testpick", "action": "SELL", "confidence": 60,
                              "rationale": "Testpick-Begründung", "verdict": "confirmed"},
                             {"key": "name:norec", "name": "Ohneempfehlung", "action": "BUY", "confidence": 45,
                              "rationale": "Ohne gespeicherte Empfehlung", "verdict": "questionable"}],
    }
    with store.db:
        store.db.execute("INSERT INTO issues VALUES (?,?,?,?,?,?,?)",
                         (ISSUE_KEY, "2026-05-29", None, "2026-05-30T08:00:00+02:00", "{}", "{}", "[]"))
    store.save_analysis(ISSUE_RUN, "issue", SimpleNamespace(model="test-model", data=issue_data,
                                                                       usage={}), "2026-05-30T09:00:00+02:00")
    store.save_suggestions(ISSUE_RUN, f"issue:{ISSUE_KEY}", [
        {"key": "name:testwert", "name": "Testwert", "action": "WATCH", "confidence": 55,
         "isin": None, "symbol": None},
        {"key": "name:testpick", "name": "Testpick", "action": "SELL", "confidence": 60,
         "isin": None, "symbol": None, "newsletter_rec": "K"},
        {"key": "name:norec", "name": "Ohneempfehlung", "action": "BUY", "confidence": 45,
         "isin": None, "symbol": None},
    ])
    store.close()


def issue_chart_figs(stocks: int = 24) -> dict:
    """Generated chart inputs of the test issue, in the shape the agent passes to chart_data.save (issue #66)."""
    universe = [{"list": "700er-Liste", "list_rank": i + 1, "name": f"Testtitel {i + 1:02d}", "rs": 120.0 - i * 2.5,
                 "ht": "H", "kuv": round(0.5 + i * 0.05, 2), "kbv": 1.5} for i in range(stocks)]
    return {
        "gesamt_rows": [{"date": "2026-05-02", "score": [2, 1]}, {"date": "2026-05-16", "score": [1, 2]},
                        {"date": ISSUE_KEY_DATE, "score": [3, 0]}],
        "zins_rows": [("2026-05-02", 0.30, 0.42), ("2026-05-16", 0.12, 0.25), (ISSUE_KEY_DATE, -0.05, 0.02)],
        "scatter": {"universe": universe,
                    "highlights": {"newsletter buy (K)": [universe[0]], "your holdings": [universe[1]],
                                   "new candidates": [universe[2], universe[3]]},
                    "top_n": 10, "kuv_max": 2.0},
    }


def write_reports(root: Path) -> None:
    reports = root / "reports"
    (reports / f"{DAILY_DATE}_daily-brief.pdf").write_bytes(b"%PDF-1.4 test")
    (reports / f"{DAILY_DATE}_daily-brief.md").write_text("# Test\n", encoding="utf-8")
    (reports / f"{ISSUE_KEY}_newsletter-report.pdf").write_bytes(b"%PDF-1.4 test")


def cleanup(root: Path) -> None:
    shutil.rmtree(root, ignore_errors=True)
