"""The notices data layer (#268): stop events, the current notices, the acknowledged store. Generated data only."""
import hashlib
import json
import os
import sqlite3
import unittest
from datetime import date, datetime, timedelta
from unittest import mock

from boersen_agent import i18n, stop_view
from boersen_agent.store import Store
from boersen_agent.web import notices, pages
from boersen_agent.web.store_ro import ReadOnlyStore
from tests import web_support as ws

NEAR = 3.0


def live(**kw):
    base = {"price": 100.0, "stop": 80.0, "dist_to_stop_pct": 20.0}
    base.update(kw)
    return base


class StopEventTests(unittest.TestCase):
    def test_none_without_live_values_or_price(self):
        self.assertIsNone(stop_view.stop_event(None, NEAR))
        self.assertIsNone(stop_view.stop_event({}, NEAR))
        self.assertIsNone(stop_view.stop_event({"price": None, "dist_to_stop_pct": 1.0}, NEAR))

    def test_confirmed_breach(self):
        l = live(stop_breach_confirmed=True, breach_level=90.0)
        self.assertEqual(stop_view.stop_event(l, NEAR), "breach")

    def test_recovery_after_breach(self):
        l = live(stop_breach_confirmed=True, breach_level=90.0, recovery_provisional=True)
        self.assertEqual(stop_view.stop_event(l, NEAR), "recovery")

    def test_provisional_breach(self):
        self.assertEqual(stop_view.stop_event(live(stop_breach_provisional=True), NEAR), "breach-provisional")

    def test_near_stop(self):
        self.assertEqual(stop_view.stop_event(live(dist_to_stop_pct=2.0), NEAR), "near-stop")
        self.assertIsNone(stop_view.stop_event(live(dist_to_stop_pct=3.0), NEAR))
        self.assertIsNone(stop_view.stop_event(live(), NEAR))

    def test_broken_stop_is_not_near_stop(self):
        l = live(stop_breach_confirmed=True, breach_level=90.0, dist_to_stop_pct=1.0)
        self.assertEqual(stop_view.stop_event(l, NEAR), "breach")


class NoticeBase(unittest.TestCase):
    def setUp(self):
        self.root = ws.make_root()
        self.addCleanup(ws.cleanup, self.root)
        ws.seed(self.root)
        self.db = self.root / "data" / "agent.db"
        self.today = date(2026, 11, 5)

    def sugg(self, items, day=ws.DAILY_DATE):
        st = Store(self.db)
        st.save_suggestions(day, "daily", items)
        st.db.close()

    def held(self, key, name, **liv):
        return {"key": key, "name": name, "action": "hold", "confidence": "high", "in_portfolio": True,
                "quantity": 12.0, "live": live(**liv)}

    def record_run(self, ok, started):
        con = sqlite3.connect(self.db)
        con.execute("INSERT INTO runs (command, started_at, finished_at, ok) VALUES (?,?,?,?)",
                    ("run", started, started, ok))
        con.commit()
        con.close()

    def notices(self, today=None):
        store = ReadOnlyStore.open(self.db)
        return notices.current_notices(store, today or self.today)


class CurrentNoticesTests(NoticeBase):
    def test_no_notice_for_a_quiet_seed(self):
        self.assertEqual(self.notices(), [])

    def test_stop_notices_in_order_with_ids_per_week(self):
        self.sugg([self.held("B", "Zeta", dist_to_stop_pct=1.0),
                   self.held("A", "Alpha", stop_breach_confirmed=True, breach_level=90.0),
                   self.held("C", "Beta", stop_breach_provisional=True),
                   self.held("D", "Gamma", stop_breach_confirmed=True, breach_level=90.0, recovery_provisional=True),
                   {"key": "X", "name": "Not held", "action": "hold", "confidence": "low", "live": live(dist_to_stop_pct=1.0)}])
        got = self.notices()
        self.assertEqual([n["kind"] for n in got], ["breach", "breach-provisional", "recovery", "near-stop"])
        self.assertEqual(got[0]["id"], "breach:A:2026-W45")
        self.assertEqual(got[0]["subject"], "Alpha")

    def test_no_quantity_or_total_in_a_notice(self):
        self.sugg([self.held("A", "Alpha", dist_to_stop_pct=1.0)])
        text = json.dumps(self.notices())
        self.assertNotIn("quantity", text)
        self.assertNotIn("12.0", text)

    def test_failed_run_and_its_clearing(self):
        self.record_run(0, "2026-11-06T08:00:00")
        got = self.notices()
        self.assertEqual([n["id"] for n in got], ["failed-run:2026-11-06T08:00:00"])
        self.record_run(1, "2026-11-07T08:00:00")
        self.assertEqual(self.notices(), [])

    def test_stale_data_matches_the_inline_notice(self):
        store = ReadOnlyStore.open(self.db)
        for d in (date(2026, 11, 6), date(2026, 11, 9), date(2026, 11, 10), date(2026, 11, 20)):
            with self.subTest(today=d):
                inline = pages._stale_notice(store, d)
                ids = [n["id"] for n in notices.current_notices(store, d)]
                self.assertEqual(inline is not None, f"stale-data:{ws.DAILY_DATE}" in ids)

    def test_failed_run_matches_the_inline_notice(self):
        store = ReadOnlyStore.open(self.db)
        self.assertIsNone(pages._failed_run_notice(store))
        self.record_run(0, "2026-11-06T08:00:00")
        self.assertIsNotNone(pages._failed_run_notice(ReadOnlyStore.open(self.db)))

    def test_price_and_stop_fields_hold_numbers_not_the_stop_view(self):
        self.sugg([self.held("A", "Alpha", dist_to_stop_pct=1.0, price=100.0, stop=99.0),
                   self.held("B", "Beta", stop_breach_confirmed=True, breach_level=90.0, price=85.0, stop=80.0)])
        by_kind = {n["kind"]: n for n in self.notices()}
        self.assertEqual((by_kind["near-stop"]["price"], by_kind["near-stop"]["stop"]), (100.0, 99.0))
        self.assertEqual((by_kind["breach"]["price"], by_kind["breach"]["stop"]), (85.0, 90.0))  # the broken low

    def test_two_calls_give_the_same_ids_in_the_same_order(self):
        self.sugg([self.held("B", "Zeta", dist_to_stop_pct=1.0), self.held("A", "Alpha", dist_to_stop_pct=1.0),
                   self.held("C", "Beta", stop_breach_confirmed=True, breach_level=90.0)])
        self.record_run(0, "2026-11-06T08:00:00")
        first = [n["id"] for n in self.notices()]
        self.assertEqual(first, [n["id"] for n in self.notices()])
        self.assertEqual(len(first), 4)

    def test_an_empty_store_gives_no_notice(self):
        root = ws.make_root()
        self.addCleanup(ws.cleanup, root)
        Store(root / "data" / "agent.db").close()
        self.assertEqual(notices.current_notices(ReadOnlyStore.open(root / "data" / "agent.db"), self.today), [])

    def test_a_held_security_with_no_live_values_gives_no_notice(self):
        self.sugg([{"key": "A", "name": "Alpha", "action": "hold", "confidence": "low", "in_portfolio": True},
                   {"key": "B", "name": "Beta", "action": "hold", "confidence": "low", "in_portfolio": True,
                    "live": {}}])
        self.assertEqual(self.notices(), [])

    def test_the_same_stop_state_in_two_iso_weeks_gives_two_ids(self):
        self.sugg([self.held("A", "Alpha", dist_to_stop_pct=1.0)])
        week45 = self.notices()[0]["id"]
        self.sugg([self.held("A", "Alpha", dist_to_stop_pct=1.0)], day="2026-11-12")
        got = self.notices(date(2026, 11, 12))[0]["id"]
        self.assertEqual((week45, got), ("near-stop:A:2026-W45", "near-stop:A:2026-W46"))

    def test_reading_leaves_the_database_untouched(self):
        self.sugg([self.held("A", "Alpha", dist_to_stop_pct=1.0)])
        before = hashlib.sha256(self.db.read_bytes()).hexdigest()
        self.notices()
        self.assertEqual(hashlib.sha256(self.db.read_bytes()).hexdigest(), before)

    def test_the_near_stop_notice_follows_the_stored_near_stop_pct(self):
        from boersen_agent import config
        cfg = config.with_settings(config.load(None), {"rules.near_stop_pct": 6.0})
        self.sugg([self.held("A", "Alpha", dist_to_stop_pct=5.0)])
        store = ReadOnlyStore.open(self.db)
        default = notices.current_notices(store, self.today, config.load(None).rule("near_stop_pct"))
        stored = notices.current_notices(store, self.today, cfg.rule("near_stop_pct"))
        self.assertEqual([n["kind"] for n in default], [])
        self.assertEqual([n["kind"] for n in stored], ["near-stop"])

    def test_german_texts_exist(self):
        for key in notices.TEXT_KEYS:
            with self.subTest(key=key):
                self.assertIn(key, i18n.DE)


class AcknowledgedStoreTests(unittest.TestCase):
    def setUp(self):
        self.root = ws.make_root()
        self.addCleanup(ws.cleanup, self.root)
        self.dir = self.root / "data"
        self.now = datetime(2026, 11, 5, 10, 0, tzinfo=pages.BERLIN)

    def test_missing_file_means_none(self):
        self.assertEqual(notices.acknowledged_ids(self.dir), set())

    def test_acknowledge_remembers_a_shown_id(self):
        self.assertTrue(notices.acknowledge(self.dir, "a", ["a", "b"], self.now))
        self.assertEqual(notices.acknowledged_ids(self.dir), {"a"})

    def test_unknown_id_is_ignored_and_writes_nothing(self):
        self.assertFalse(notices.acknowledge(self.dir, "zzz", ["a"], self.now))
        self.assertFalse((self.dir / notices.FILE_NAME).exists())

    def test_entries_older_than_90_days_are_dropped_at_a_write(self):
        notices.acknowledge(self.dir, "old", ["old"], self.now - timedelta(days=91))
        notices.acknowledge(self.dir, "new", ["new"], self.now)
        self.assertEqual(notices.acknowledged_ids(self.dir), {"new"})

    def test_damaged_file_means_none_warns_by_name_and_is_replaced(self):
        path = self.dir / notices.FILE_NAME
        path.write_text("{not json secret-content", encoding="utf-8")
        with self.assertLogs(notices.log, "WARNING") as cm:
            self.assertEqual(notices.acknowledged_ids(self.dir), set())
        self.assertIn(notices.FILE_NAME, cm.output[0])
        self.assertNotIn("secret-content", cm.output[0])
        notices.acknowledge(self.dir, "a", ["a"], self.now)
        self.assertEqual(notices.acknowledged_ids(self.dir), {"a"})

    def test_a_valid_json_file_of_the_wrong_shape_is_damaged(self):
        path = self.dir / notices.FILE_NAME
        for content in ('{"acknowledged": ["x", "y"]}', '"just a string"', '["x"]', '{"acknowledged": {"x": 5}}',
                        '{"other": {}}', "null"):
            with self.subTest(content=content):
                path.write_text(content, encoding="utf-8")
                with self.assertLogs(notices.log, "WARNING") as cm:
                    self.assertEqual(notices.acknowledged_ids(self.dir), set())
                self.assertIn(notices.FILE_NAME, cm.output[0])
                self.assertNotIn("just a string", cm.output[0])
                self.assertTrue(notices.acknowledge(self.dir, "a", ["a"], self.now))
                self.assertEqual(notices.acknowledged_ids(self.dir), {"a"})
                path.unlink()

    def test_a_naive_time_is_read_as_berlin_time(self):
        notices.acknowledge(self.dir, "a", ["a"], self.now)
        self.assertTrue(notices.acknowledge(self.dir, "b", ["b"], datetime(2026, 11, 6, 9, 0)))
        self.assertEqual(notices.acknowledged_ids(self.dir), {"a", "b"})

    @unittest.skipIf(hasattr(os, "geteuid") and os.geteuid() == 0, "root can write to a read-only folder")
    def test_a_real_read_only_data_folder_raises_one_clear_error(self):
        self.dir.chmod(0o500)
        self.addCleanup(self.dir.chmod, 0o700)
        with self.assertRaises(RuntimeError) as cm:
            notices.acknowledge(self.dir, "a", ["a"], self.now)
        self.assertIn(notices.FILE_NAME, str(cm.exception))
        self.dir.chmod(0o700)
        self.assertEqual(list(self.dir.glob("*acknowledged*")), [])

    def test_unwritable_folder_raises_one_clear_error_and_leaves_no_temp_file(self):
        with mock.patch.object(os, "replace", side_effect=OSError(13, "Permission denied")):
            with self.assertRaises(RuntimeError) as cm:
                notices.acknowledge(self.dir, "a", ["a"], self.now)
        self.assertIn(notices.FILE_NAME, str(cm.exception))
        self.assertEqual([p.name for p in self.dir.iterdir() if p.name.endswith(".tmp")], [])


if __name__ == "__main__":
    unittest.main()
