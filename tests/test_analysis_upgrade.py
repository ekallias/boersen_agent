"""Issue #179: an database written before per-issue analyses has one analysis per date (scope `issue`). Opening it for
writing copies that analysis to the issue's own row, but only for a date with exactly one issue that has suggestions.
Nothing old is changed or deleted, a second opening changes nothing, and the read-only view never copies.
Synthetic data only: a temporary database, no live run and no real database."""
import json
import sqlite3
import tempfile
import types
import unittest
from contextlib import closing
from pathlib import Path

from boersen_agent.store import Store
from boersen_agent.web.store_ro import ReadOnlyStore

DAY_ONE = "2026-11-02"    # one issue with suggestions: the old row is copied
DAY_SHARED = "2026-11-05"  # two issues with suggestions: nothing is copied
DAY_EMPTY = "2026-11-09"   # no suggestions at all: nothing is copied
A, B = "2026-30", "2026-31"


def item(name: str) -> dict:
    return {"key": f"name:{name}", "name": name, "action": "WATCH", "confidence": 55, "isin": None, "symbol": None,
            "in_portfolio": False, "newsletter_rec": None}


def analysis(model: str, headline: str):
    return types.SimpleNamespace(model=model, data={"headline": headline}, usage={})


class UpgradeBase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "data" / "agent.db"
        store = Store(self.path)  # a database that has never seen the upgrade
        store.save_suggestions(DAY_ONE, f"issue:{A}", [item("Eins")])
        store.save_suggestions(DAY_SHARED, f"issue:{A}", [item("Zwei")])
        store.save_suggestions(DAY_SHARED, f"issue:{B}", [item("Drei")])
        store.close()
        # the rows an older version wrote: one analysis per date, under scope 'issue'
        for day, model, headline in ((DAY_ONE, "old-model", "Alt eins"), (DAY_SHARED, "old-model", "Alt geteilt"),
                                     (DAY_EMPTY, "old-model", "Alt ohne Vorschläge")):
            self.write_raw(day, "issue", model, headline)

    def write_raw(self, run_date: str, scope: str, model: str, headline: str) -> None:
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("INSERT INTO analyses VALUES (?,?,?,?,?,?)",
                       (run_date, scope, model, json.dumps({"headline": headline}), "{}",
                        f"{run_date}T18:00:00+01:00"))

    def rows(self) -> list:
        with closing(sqlite3.connect(self.path)) as db:
            return db.execute("SELECT * FROM analyses ORDER BY run_date, scope").fetchall()

    def open_writer(self) -> Store:
        store = Store(self.path)
        self.addCleanup(store.close)
        return store


class CopyOnOpen(UpgradeBase):
    def test_a_one_issue_date_gets_its_own_copy_and_the_old_row_stays(self):
        before = self.rows()
        store = self.open_writer()
        own = store.analysis(DAY_ONE, f"issue:{A}")
        self.assertIsNotNone(own)
        self.assertEqual((own["model"], own["data"]["headline"]), ("old-model", "Alt eins"))
        self.assertEqual(own["created_at"], f"{DAY_ONE}T18:00:00+01:00")
        self.assertEqual(store.issue_analysis(DAY_ONE, A), own)
        old = [r for r in self.rows() if r[1] == "issue"]
        self.assertEqual(old, [r for r in before if r[1] == "issue"])

    def test_a_shared_date_and_a_date_without_suggestions_are_not_copied(self):
        store = self.open_writer()
        self.assertIsNone(store.analysis(DAY_SHARED, f"issue:{A}"))
        self.assertIsNone(store.analysis(DAY_SHARED, f"issue:{B}"))
        self.assertIsNone(store.analysis(DAY_EMPTY, f"issue:{A}"))
        self.assertIsNone(store.issue_analysis(DAY_SHARED, A))
        self.assertIsNone(store.issue_analysis(DAY_SHARED, B))
        self.assertIn((DAY_SHARED, "issue", "old-model", json.dumps({"headline": "Alt geteilt"}), "{}",
                       f"{DAY_SHARED}T18:00:00+01:00"), self.rows())
        self.assertIn((DAY_EMPTY, "issue", "old-model", json.dumps({"headline": "Alt ohne Vorschläge"}), "{}",
                       f"{DAY_EMPTY}T18:00:00+01:00"), self.rows())

    def test_a_second_opening_changes_nothing(self):
        Store(self.path).close()
        after_first = self.rows()
        Store(self.path).close()
        self.assertEqual(self.rows(), after_first)
        self.assertEqual(sum(1 for r in after_first if r[1] == f"issue:{A}"), 1)

    def test_an_own_row_is_never_overwritten(self):
        self.write_raw(DAY_ONE, f"issue:{A}", "own-model", "Eigen")
        store = self.open_writer()
        own = store.analysis(DAY_ONE, f"issue:{A}")
        self.assertEqual((own["model"], own["data"]["headline"]), ("own-model", "Eigen"))


class UpgradeDay(UpgradeBase):
    def test_an_issue_run_before_and_after_the_upgrade_on_one_date(self):
        # A was analysed by the old version (one row for the date). The upgrade opens the database, then B runs.
        store = self.open_writer()
        store.save_issue_run(DAY_ONE, f"issue:{B}", analysis("new-model", "Neu B"), f"{DAY_ONE}T19:00:00+01:00",
                             [item("Drei")])
        self.assertEqual(store.issue_analysis(DAY_ONE, A)["data"]["headline"], "Alt eins")
        self.assertEqual(store.issue_analysis(DAY_ONE, B)["data"]["headline"], "Neu B")
        self.assertEqual(store.issue_analysis(DAY_ONE, B)["model"], "new-model")
        old = [r for r in self.rows() if r[0] == DAY_ONE and r[1] == "issue"]
        self.assertEqual([r[3] for r in old], [json.dumps({"headline": "Alt eins"})])

    def test_an_issue_without_suggestions_on_a_one_issue_date_gets_no_old_analysis(self):
        store = self.open_writer()
        self.assertIsNone(store.issue_analysis(DAY_ONE, B))


class ReadOnlyView(UpgradeBase):
    def test_the_read_only_view_shows_the_old_row_and_never_copies(self):
        before = self.rows()
        ro = ReadOnlyStore.open(self.path)
        self.addCleanup(ro.close)
        self.assertEqual(ro.issue_analysis(DAY_ONE, A)["data"]["headline"], "Alt eins")
        self.assertIsNone(ro.issue_analysis(DAY_SHARED, A))
        self.assertIsNone(ro.issue_analysis(DAY_SHARED, B))
        self.assertEqual(self.rows(), before)
        ro.close()
        self.open_writer()  # the first normal writing opening copies, as on any other day
        self.assertIn(f"issue:{A}", [r[1] for r in self.rows() if r[0] == DAY_ONE])


if __name__ == "__main__":
    unittest.main()
