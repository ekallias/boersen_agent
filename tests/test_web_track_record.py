"""The track record page and JSON (#207): signed-in only, read-only, names escaped, German texts. Generated data in a
throwaway folder; no network, no AI call."""
import dataclasses
import re
import unittest
from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient

from boersen_agent import i18n
from boersen_agent.store import Store
from boersen_agent.web import auth
from boersen_agent.web.app import create_app
from tests import web_support as ws

ISIN_A = "DE0000000001"
RUN = "2026-01-05"


def seed_calls(root, rows, prices, splits=()):
    """rows: (key, name, action, rule_action) on RUN; prices: isin -> [(date, close)]."""
    store = Store(root / "data" / "agent.db")
    data = {"headline": "x", "summary": "x", "market_view": {"stance": "neutral", "confidence": 50, "reasoning": "x"},
            "risks": [], "questions_for_user": [], "newsletter_picks": [], "new_ideas": [],
            "position_calls": [{"key": k, "name": n, "action": a, "confidence": 50, "rationale": "x",
                                "rule_action": r, "rule_agreement": "agrees", "override_reason": ""}
                               for k, n, a, r in rows]}
    store.save_analysis(RUN, "daily", SimpleNamespace(model="test", data=data, usage={}), f"{RUN}T08:00:00+01:00")
    store.save_suggestions(RUN, "daily", [{"key": k, "name": n, "action": a, "confidence": 50, "isin": k,
                                           "symbol": None, "live": None} for k, n, a, _ in rows])
    for isin, points in prices.items():
        store.save_prices(f"nosymbol:{isin}", points, "2026-02-03")
    for s in splits:
        store.add_split(isin=s, symbol=None, name=None, ratio_new=2, ratio_old=1, date="2026-01-20", recorded="x")
    store.close()


class TrackRecordBase(unittest.TestCase):
    def setUp(self):
        self.root = ws.make_root()
        self.addCleanup(ws.cleanup, self.root)
        self.app = ws.make_app(self.root)

    def signed_in(self):
        client = TestClient(self.app, follow_redirects=False)
        self.assertEqual(client.post("/api/login", json={"password": ws.PASSWORD}).status_code, 200)
        return client


class SignedOutTests(TrackRecordBase):
    def test_the_page_redirects_to_sign_in(self):
        r = TestClient(self.app, follow_redirects=False).get("/track-record")
        self.assertEqual((r.status_code, r.headers["location"]), (303, "/login"))

    def test_the_api_is_refused(self):
        r = TestClient(self.app, follow_redirects=False).get("/api/track-record")
        self.assertEqual(r.status_code, 401)


class EmptyTests(TrackRecordBase):
    def test_an_empty_database_says_not_enough_history(self):
        r = self.signed_in().get("/track-record")
        self.assertEqual(r.status_code, 200)
        self.assertIn("Not enough history yet", r.text)

    def test_the_api_gives_null_rates_and_zero_counts(self):
        body = self.signed_in().get("/api/track-record").json()
        h = body["horizons"]["28"]
        self.assertIsNone(h["ai"]["rate"])
        self.assertEqual((h["rules"]["scored"], h["rules"]["open"]), (0, 0))
        self.assertIsNone(body["first_run"])


class LabelAndEmptyTests(TrackRecordBase):
    """#312: German labels, the empty-page rule over both horizons, and the exclusive deviation labels."""

    def tearDown(self):
        i18n.set_lang("en")
        super().tearDown()

    def german_client(self) -> TestClient:
        cfg = dataclasses.replace(self.app.state.cfg, report_language="de")
        app = create_app(cfg, password_hash=auth.hash_password(ws.PASSWORD, n=2 ** 10),
                         secret=ws.TEST_SECRET, cookie_secure=False)
        client = TestClient(app, follow_redirects=False)
        self.assertEqual(client.post("/api/login", json={"password": ws.PASSWORD}).status_code, 200)
        return client

    def test_the_german_page_has_no_english_label(self):
        seed_calls(self.root, rows=[(ISIN_A, "Alpha", "BUY", "HOLD")],
                   prices={ISIN_A: [(RUN, 10.0), ("2026-02-02", 12.0)]})
        text = self.german_client().get("/track-record").text
        self.assertIn("Offen", text)
        self.assertIn("Nur die KI richtig", text)
        self.assertIn("Nur die Regeln richtig", text)
        self.assertNotRegex(text, r">Open<")
        self.assertNotIn("Only the AI right", text)

    def test_every_label_literal_of_the_page_has_a_german_entry(self):
        base = Path(__file__).resolve().parent.parent / "boersen_agent"
        literal = re.compile(r'_\("((?:[^"\\]|\\.)*)"\)')
        found = set()
        for name in ("web/templates/track_record.html", "web/track_record.py"):
            found |= set(literal.findall((base / name).read_text(encoding="utf-8")))
        self.assertTrue(found)
        missing = sorted(text for text in found if text not in i18n.DE)
        self.assertEqual(missing, [])

    def test_only_12_week_scores_still_show_the_tables(self):
        seed_calls(self.root, rows=[(ISIN_A, "Alpha", "BUY", "HOLD")],
                   prices={ISIN_A: [(RUN, 10.0), ("2026-03-30", 12.0)]})
        client = self.signed_in()
        body = client.get("/api/track-record").json()
        self.assertEqual((body["horizons"]["28"]["ai"]["scored"], body["horizons"]["28"]["ai"]["open"]), (0, 1))
        self.assertEqual(body["horizons"]["84"]["ai"]["scored"], 1)
        text = client.get("/track-record").text
        self.assertNotIn("Not enough history yet", text)
        self.assertIn('<table class="track-table">', text)
        self.assertIn("100 %", text)

    def test_only_open_calls_say_not_enough_history(self):
        seed_calls(self.root, rows=[(ISIN_A, "Alpha", "BUY", "HOLD")], prices={ISIN_A: [(RUN, 10.0)]})
        text = self.signed_in().get("/track-record").text
        self.assertIn("Not enough history yet", text)
        self.assertNotIn('<table class="track-table">', text)

    def test_the_deviation_labels_say_only(self):
        seed_calls(self.root, rows=[(ISIN_A, "Alpha", "BUY", "SELL")],
                   prices={ISIN_A: [(RUN, 10.0), ("2026-02-02", 12.0)]})
        self.assertIn("Only the AI right", self.signed_in().get("/track-record").text)
        self.assertIn("Only the rules right", self.signed_in().get("/track-record").text)

    def test_the_api_keys_and_values_are_unchanged(self):
        seed_calls(self.root, rows=[(ISIN_A, "Alpha", "BUY", "SELL")],
                   prices={ISIN_A: [(RUN, 10.0), ("2026-02-02", 12.0)]})
        body = self.signed_in().get("/api/track-record").json()
        self.assertEqual(set(body), {"horizons", "first_run", "last_run", "calls"})
        self.assertEqual(set(body["horizons"]), {"28", "84"})
        self.assertEqual(set(body["horizons"]["28"]),
                         {"horizon_days", "ai", "rules", "deviation"})
        self.assertEqual(set(body["horizons"]["28"]["deviation"]),
                         {"scored", "ai_right", "rules_right", "both_right", "neither_right",
                          "rules_no_call", "open", "excluded"})
        self.assertEqual((body["horizons"]["28"]["ai"]["hits"], body["horizons"]["28"]["ai"]["scored"]), (1, 1))
        self.assertEqual(body["horizons"]["28"]["deviation"]["ai_right"], 1)


class GermanTextTests(unittest.TestCase):
    def test_the_german_texts_exist(self):
        from boersen_agent import i18n
        self.assertEqual(i18n.DE["Not enough history yet: the first result comes after 4 weeks."],
                         "Noch nicht genug Verlauf: die erste Auswertung nach 4 Wochen.")
        self.assertEqual(i18n.DE["too few calls to judge"], "zu wenige Fälle")


class SeededTests(TrackRecordBase):
    def setUp(self):
        super().setUp()
        seed_calls(self.root,
                   rows=[(ISIN_A, "Alpha <i>AG</i>", "BUY", "HOLD")],
                   prices={ISIN_A: [(RUN, 10.0), ("2026-02-02", 12.0)]})

    def test_the_api_counts_the_ai_call_and_leaves_the_hold_rule_unscored(self):
        body = self.signed_in().get("/api/track-record").json()
        h = body["horizons"]["28"]
        self.assertEqual((h["ai"]["hits"], h["ai"]["scored"]), (1, 1))
        self.assertEqual(h["rules"]["scored"], 0)
        self.assertEqual(h["deviation"]["rules_no_call"], 1)
        self.assertEqual((body["first_run"], body["last_run"]), (RUN, RUN))

    def test_the_page_shows_the_figures_and_escapes_names(self):
        r = self.signed_in().get("/track-record")
        self.assertEqual(r.status_code, 200)
        self.assertIn("<h1>Track record</h1>", r.text)
        self.assertIn("100 %", r.text)
        self.assertIn("too few calls to judge", r.text)
        self.assertNotIn("<i>AG</i>", r.text)

    def test_the_page_has_the_nav_link(self):
        r = self.signed_in().get("/")
        self.assertIn('href="/track-record"', r.text)

    def test_a_recorded_split_excludes_the_call_on_the_page(self):
        root = ws.make_root()
        self.addCleanup(ws.cleanup, root)
        seed_calls(root, rows=[(ISIN_A, "Alpha", "BUY", "HOLD")],
                   prices={ISIN_A: [(RUN, 10.0), ("2026-02-02", 12.0)]}, splits=[ISIN_A])
        client = TestClient(ws.make_app(root), follow_redirects=False)
        self.assertEqual(client.post("/api/login", json={"password": ws.PASSWORD}).status_code, 200)
        body = client.get("/api/track-record").json()
        self.assertEqual((body["horizons"]["28"]["ai"]["excluded"], body["horizons"]["28"]["ai"]["hits"]), (1, 0))


if __name__ == "__main__":
    unittest.main()
