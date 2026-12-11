"""Run records (#83): the run and finish commands record each attempt in agent.db; a failed write never changes the
result of the command, and never hides the error of a failed run. Generated data only. The Agent is patched, so
no network and no live pipeline runs."""
import contextlib
import io
import sqlite3
import unittest
from pathlib import Path
from unittest import mock

from boersen_agent import cli
from boersen_agent.agent import Agent
from boersen_agent.store import Store
from tests import web_support as ws


def runs(path: Path) -> list[tuple]:
    con = sqlite3.connect(path)
    try:
        return con.execute("SELECT command, started_at, finished_at, ok FROM runs ORDER BY id").fetchall()
    finally:
        con.close()


class StoreRunRecordTests(unittest.TestCase):
    def setUp(self):
        self.root = ws.make_root()
        self.addCleanup(ws.cleanup, self.root)
        self.path = self.root / "data" / "agent.db"

    def test_record_run_writes_one_row(self):
        store = Store(self.path)
        self.addCleanup(store.close)
        store.record_run("run", "2026-12-10T08:00:00", "2026-12-10T08:05:00", False)
        self.assertEqual(runs(self.path), [("run", "2026-12-10T08:00:00", "2026-12-10T08:05:00", 0)])

    def test_run_table_stores_no_error_text(self):
        store = Store(self.path)
        self.addCleanup(store.close)
        store.record_run("finish", "2026-12-10T08:00:00", "2026-12-10T08:05:00", False)
        con = sqlite3.connect(self.path)
        try:
            columns = [r[1] for r in con.execute("PRAGMA table_info(runs)")]
        finally:
            con.close()
        self.assertEqual(columns, ["id", "command", "started_at", "finished_at", "ok"])

    def test_database_written_before_the_table_gets_it_and_keeps_its_data(self):
        store = Store(self.path)
        store.add_transaction(date="2026-11-02", kind="buy", isin="DE0000000001", symbol=None, name="Beispiel AG",
                              quantity=2.0, price=10.0, currency="EUR", fee=0.0, note=None, asset="stock")
        store.db.execute("DROP TABLE runs")  # the shape of a database from before #83
        store.db.commit()
        store.close()
        reopened = Store(self.path)
        self.addCleanup(reopened.close)
        self.assertEqual(len(reopened.transactions()), 1)
        reopened.record_run("run", "2026-12-10T08:00:00", "2026-12-10T08:05:00", True)
        self.assertEqual(len(runs(self.path)), 1)


class CliRunRecordTests(unittest.TestCase):
    def setUp(self):
        self.root = ws.make_root()
        self.addCleanup(ws.cleanup, self.root)
        self.config = self.root / "config.toml"
        self.config.write_text('[paths]\ndata_dir = "data"\nreports_dir = "reports"\n', encoding="utf-8")
        self.path = self.root / "data" / "agent.db"

    def main(self, *argv, run=None, finish=None, record=None):
        """Run the CLI with Agent.run / Agent.finish returning (or raising) the given value. record: an exception
        that Store.record_run raises instead of writing."""
        def effect(value):
            def call(*_args, **_kwargs):
                if isinstance(value, BaseException):
                    raise value
                return value
            return call

        out, err = io.StringIO(), io.StringIO()
        with contextlib.ExitStack() as stack:
            stack.enter_context(mock.patch.object(Agent, "run", side_effect=effect(run)))
            stack.enter_context(mock.patch.object(Agent, "finish", side_effect=effect(finish)))
            if record is not None:
                stack.enter_context(mock.patch.object(Store, "record_run", side_effect=record))
            stack.enter_context(contextlib.redirect_stdout(out))
            stack.enter_context(contextlib.redirect_stderr(err))
            code = cli.main(["--config", str(self.config), *argv])
        return code, err.getvalue()

    def test_successful_run_is_recorded_as_ok(self):
        code, _ = self.main("run", run=[])
        self.assertEqual(code, 0)
        rows = runs(self.path)
        self.assertEqual([(r[0], r[3]) for r in rows], [("run", 1)])
        self.assertLessEqual(rows[0][1], rows[0][2])

    def test_failed_run_is_recorded_and_the_error_is_still_printed(self):
        code, err = self.main("run", run=RuntimeError("synthetic failure"))
        self.assertEqual(code, 1)
        self.assertIn("error: synthetic failure", err)
        rows = runs(self.path)
        self.assertEqual([(r[0], r[3]) for r in rows], [("run", 0)])
        self.assertNotIn("synthetic", str(rows))

    def test_unexpected_exception_is_recorded_and_still_propagates(self):
        with self.assertRaises(KeyError):
            self.main("run", run=KeyError("synthetic"))
        self.assertEqual([(r[0], r[3]) for r in runs(self.path)], [("run", 0)])

    def test_failure_then_success_leaves_the_success_as_newest(self):
        self.main("run", run=RuntimeError("first"))
        code, _ = self.main("run", run=[])
        self.assertEqual(code, 0)
        self.assertEqual([(r[0], r[3]) for r in runs(self.path)], [("run", 0), ("run", 1)])

    def test_finish_is_recorded_on_success_and_on_failure(self):
        code, _ = self.main("finish", finish={"problems": []})
        self.assertEqual(code, 0)
        code, err = self.main("finish", finish=ValueError("synthetic analysis error"))
        self.assertEqual(code, 1)
        self.assertIn("error: synthetic analysis error", err)
        self.assertEqual([(r[0], r[3]) for r in runs(self.path)], [("finish", 1), ("finish", 0)])

    def test_other_commands_are_not_recorded(self):
        code, _ = self.main("symbols", "list")
        self.assertEqual(code, 0)
        self.assertEqual(runs(self.path), [])

    def test_failed_record_write_does_not_hide_the_original_error(self):
        locked = sqlite3.OperationalError("database is locked: synthetic path")
        code, err = self.main("run", run=RuntimeError("the real error"), record=locked)
        self.assertEqual(code, 1)
        self.assertIn("error: the real error", err)
        self.assertIn("warning: could not record this run", err)
        self.assertNotIn("database is locked", err)

    def test_failed_record_write_does_not_fail_a_good_run(self):
        locked = sqlite3.OperationalError("database is locked: synthetic path")
        code, err = self.main("run", run=[], record=locked)
        self.assertEqual(code, 0)
        self.assertIn("warning: could not record this run", err)
        self.assertNotIn("database is locked", err)


if __name__ == "__main__":
    unittest.main()
