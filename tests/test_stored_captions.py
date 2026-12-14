"""The chart caption of a security (#219): one builder, `stop_view.stop_caption`, and the read-time rewrite of a stored
caption for a broken security in the web view. Stored runs are not changed; a broken security shows the words a new
run writes. Generated data only: no network, no data/agent.db outside the temp folder, no config.toml."""
import dataclasses
import hashlib
import subprocess
import sys
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from boersen_agent import i18n
from boersen_agent.stop_view import stop_caption
from boersen_agent.store import Store
from boersen_agent.web import auth
from boersen_agent.web.app import create_app
from tests import web_support as ws
from tests.overview_support import save_daily

ROOT = Path(__file__).resolve().parent.parent

# Stored live values of a broken security: price 96.60, broken low 100.00 (the stored rolling stop 95.00 includes the
# breach close, as runs before #173 stored it).
BROKEN_OLD = {"price": 96.6, "stop": 95.0, "dist_to_stop_pct": 1.7, "stop_breach_confirmed": True,
              "breach_weeks_ago": 0, "breach_level": 100.0}
NOT_BROKEN = {"price": 10.2, "stop": 10.0, "dist_to_stop_pct": 2.0, "stop_breach_confirmed": False,
              "breach_weeks_ago": None, "breach_level": None}
OLD_BROKEN_CAPTION = "Price 96.60 · stop 95.00"
NEW_BROKEN_CAPTION = "Price 96.60 · low broken at 100.00"


class StopCaptionTests(unittest.TestCase):
    def tearDown(self):
        i18n.set_lang("en")

    def test_broken_security_shows_the_broken_low(self):
        self.assertEqual(stop_caption(BROKEN_OLD), NEW_BROKEN_CAPTION)

    def test_security_that_is_not_broken_shows_the_stored_stop(self):
        self.assertEqual(stop_caption(NOT_BROKEN), "Price 10.20 · stop 10.00")

    def test_no_price_or_no_stop_gives_an_empty_caption(self):
        self.assertEqual(stop_caption({"price": None, "stop": 10.0}), "")
        self.assertEqual(stop_caption({"price": 10.2, "stop": None}), "")
        self.assertEqual(stop_caption(None), "")

    def test_german_words_and_numbers(self):
        i18n.set_lang("de")
        self.assertEqual(stop_caption(BROKEN_OLD), "Kurs 96,60 · Tief gebrochen bei 100,00")
        self.assertEqual(stop_caption(NOT_BROKEN), "Kurs 10,20 · Stopp 10,00")

    def test_the_builder_does_not_import_the_web_package(self):
        code = ("import sys; import boersen_agent.stop_view as s; "
                "print(s.stop_caption({'price': 1.0, 'stop': 0.5})); "
                "print(any(m.startswith('boersen_agent.web') for m in sys.modules))")
        out = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, check=True)
        self.assertEqual(out.stdout.split(), ["Price", "1.00", "·", "stop", "0.50", "False"])


class StoredCaptionPageTests(unittest.TestCase):
    """A stored daily run whose chart inputs carry the caption an older run wrote, read through the web view."""

    def setUp(self):
        self.root = ws.make_root()
        self.addCleanup(ws.cleanup, self.root)
        self.db_path = self.root / "data" / "agent.db"
        # A: broken, old caption. B: not broken, stored caption. C: broken, empty stored caption.
        # D: broken, new-style caption already stored. E: no live values, stored caption.
        save_daily(self.root, [("A", "Alpha", "SELL", 70, BROKEN_OLD), ("B", "Beta", "BUY", 60, NOT_BROKEN),
                               ("C", "Gamma", "SELL", 50, BROKEN_OLD), ("D", "Delta", "SELL", 40, BROKEN_OLD),
                               ("E", "Epsilon", "BUY", 30, None)])
        store = Store(self.db_path)
        store.save_chart_inputs(ws.DAILY_DATE, "daily", [
            {"kind": "brief_action", "key": "A", "data": {"key": "A", "caption": OLD_BROKEN_CAPTION}},
            {"kind": "brief_action", "key": "B", "data": {"key": "B", "caption": "Price 10.20 · stop 10.00"}},
            {"kind": "brief_action", "key": "C", "data": {"key": "C", "caption": ""}},
            {"kind": "brief_action", "key": "D", "data": {"key": "D", "caption": NEW_BROKEN_CAPTION}},
            {"kind": "brief_action", "key": "E", "data": {"key": "E", "caption": "Price 5.00 · stop 4.00"}},
        ])
        store.close()

    def client(self, language="en"):
        cfg = dataclasses.replace(ws.make_cfg(self.root), report_language=language)
        app = create_app(cfg, password_hash=auth.hash_password(ws.PASSWORD, n=2 ** 10),
                         secret=ws.TEST_SECRET, cookie_secure=False)
        client = TestClient(app)
        self.assertEqual(client.post("/login", data={"password": ws.PASSWORD}).status_code, 200)
        return client

    def daily_captions(self, client):
        calls = client.get(f"/api/daily/{ws.DAILY_DATE}").json()["calls"]
        return {c["key"]: c["caption"] for c in calls}

    def test_daily_and_security_show_the_broken_low_and_not_the_old_stop(self):
        client = self.client()
        captions = self.daily_captions(client)
        self.assertEqual(captions["A"], NEW_BROKEN_CAPTION)
        self.assertNotIn("stop 95.00", captions["A"])
        security = client.get("/api/securities/A").json()
        self.assertEqual(security["call"]["caption"], NEW_BROKEN_CAPTION)

    def test_overview_attention_row_shows_the_broken_low(self):
        rows = {r["key"]: r["caption"] for r in self.client().get("/api/overview").json()["attention"]}
        self.assertEqual(rows["A"], NEW_BROKEN_CAPTION)

    def test_stored_caption_is_shown_unchanged_when_not_broken_or_not_stored_as_broken(self):
        captions = self.daily_captions(self.client())
        self.assertEqual(captions["B"], "Price 10.20 · stop 10.00")  # not broken
        self.assertEqual(captions["C"], "")                          # broken but empty: stays empty
        self.assertEqual(captions["D"], NEW_BROKEN_CAPTION)          # already the new words
        self.assertEqual(captions["E"], "Price 5.00 · stop 4.00")    # no live values: as stored

    def test_german_page_uses_german_words_and_no_english_caption_words(self):
        captions = self.daily_captions(self.client("de"))
        self.assertEqual(captions["A"], "Kurs 96,60 · Tief gebrochen bei 100,00")
        self.assertNotIn("low broken at", captions["A"])
        self.assertNotIn("Price", captions["A"])
        self.addCleanup(i18n.set_lang, "en")

    def test_viewing_the_pages_writes_nothing(self):
        def digest(paths):
            return {p: hashlib.sha256(p.read_bytes()).hexdigest() for p in paths}
        reports = self.root / "reports"
        (reports / "2026-11-05_daily-brief.pdf").write_bytes(b"%PDF-test")
        watched = [self.db_path, reports / "2026-11-05_daily-brief.pdf"]
        before = digest(watched)
        client = self.client()
        client.get(f"/api/daily/{ws.DAILY_DATE}")
        client.get("/api/overview")
        client.get("/api/securities/A")
        self.assertEqual(digest(watched), before)
        self.assertEqual(self.daily_captions(client)["A"], NEW_BROKEN_CAPTION)  # the rewrite still applies
        store = Store(self.db_path)
        stored = {i["key"]: i["data"]["caption"] for i in store.chart_inputs(ws.DAILY_DATE, "daily")
                  if i["kind"] == "brief_action"}
        store.close()
        self.assertEqual(stored["A"], OLD_BROKEN_CAPTION)  # the stored caption itself is unchanged


if __name__ == "__main__":
    unittest.main()
