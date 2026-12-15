"""The track record page and JSON (#207): signed-in only, read-only, names escaped, German texts. Generated data in a
throwaway folder; no network, no AI call."""
import json
import unittest
from types import SimpleNamespace

from fastapi.testclient import TestClient

from boersen_agent.store import Store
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
