"""The backup command (#37): consistent copy of agent.db and reports, nothing overwritten. Generated data only."""
import contextlib
import hashlib
import io
import shutil
import sqlite3
import threading
import unittest
from datetime import datetime
from pathlib import Path

from fastapi.testclient import TestClient

from boersen_agent import cli
from boersen_agent.backup import run_backup
from boersen_agent.store import Store
from tests import web_support as ws

NOW = datetime(2026, 12, 10, 8, 30, 5)
FOLDER = "2026-12-10_083005"


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def integrity(path: Path) -> str:
    con = sqlite3.connect(path)
    try:
        return con.execute("PRAGMA integrity_check").fetchone()[0]
    finally:
        con.close()


class BackupTestCase(unittest.TestCase):
    def setUp(self):
        self.root = ws.make_root()
        self.addCleanup(ws.cleanup, self.root)
        ws.seed(self.root)
        ws.write_reports(self.root)
        self.cfg = ws.make_cfg(self.root)
        self.dest = self.root.parent / (self.root.name + "-backups")
        self.addCleanup(shutil.rmtree, self.dest, True)

    def run_quiet(self, dest, now=NOW, cfg=None):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = run_backup(cfg or self.cfg, dest, now)
        return code, out.getvalue(), err.getvalue()


class BackupCopyTests(BackupTestCase):
    def test_writes_dated_folder_with_consistent_database_and_reports(self):
        code, out, _ = self.run_quiet(self.dest)
        self.assertEqual(code, 0)
        target = self.dest / FOLDER
        self.assertEqual(out.strip(), str(target))
        self.assertEqual(integrity(target / "agent.db"), "ok")
        src = sqlite3.connect(self.root / "data" / "agent.db")
        dst = sqlite3.connect(target / "agent.db")
        try:
            for table in ("analyses", "suggestions", "snapshots"):
                self.assertEqual(src.execute(f"SELECT COUNT(*) FROM {table}").fetchone(),
                                 dst.execute(f"SELECT COUNT(*) FROM {table}").fetchone(), table)
        finally:
            src.close()
            dst.close()
        for name in ("2026-11-05_daily-brief.pdf", "2026-11-05_daily-brief.md", "2026-22_newsletter-report.pdf"):
            self.assertEqual(digest(target / "reports" / name), digest(self.root / "reports" / name), name)

    def test_source_database_is_not_changed(self):
        before = digest(self.root / "data" / "agent.db")
        self.run_quiet(self.dest)
        self.assertEqual(digest(self.root / "data" / "agent.db"), before)

    def test_config_and_env_files_are_not_copied(self):
        (self.root / "config.toml").write_text("[paths]\n", encoding="utf-8")
        (self.root / ".env").write_text("SECRET=not-for-backups\n", encoding="utf-8")
        (self.root / "data" / ".env").write_text("SECRET=not-for-backups\n", encoding="utf-8")
        code, _, _ = self.run_quiet(self.dest)
        self.assertEqual(code, 0)
        names = {p.name for p in (self.dest / FOLDER).rglob("*")}
        self.assertNotIn("config.toml", names)
        self.assertNotIn(".env", names)

    def test_nothing_existing_is_overwritten(self):
        target = self.dest / FOLDER
        target.mkdir(parents=True)
        (target / "keep.txt").write_text("earlier backup", encoding="utf-8")
        code, _, err = self.run_quiet(self.dest)
        self.assertEqual(code, 1)
        self.assertIn("nothing was overwritten", err)
        self.assertEqual((target / "keep.txt").read_text(encoding="utf-8"), "earlier backup")
        self.assertFalse((target / "agent.db").exists())

    def test_second_backup_in_a_new_second_gets_its_own_folder(self):
        self.assertEqual(self.run_quiet(self.dest)[0], 0)
        self.assertEqual(self.run_quiet(self.dest, now=datetime(2026, 12, 10, 8, 30, 6))[0], 0)
        self.assertEqual(sorted(p.name for p in self.dest.iterdir()),
                         [FOLDER, "2026-12-10_083006"])


class BackupFailureTests(BackupTestCase):
    def test_missing_database_gives_message_and_creates_nothing(self):
        (self.root / "data" / "agent.db").unlink()
        code, _, err = self.run_quiet(self.dest)
        self.assertEqual(code, 1)
        self.assertIn("no database", err)
        self.assertFalse(self.dest.exists())
        self.assertFalse((self.root / "data" / "agent.db").exists())  # read-only open never creates a file

    def test_unwritable_destination_gives_message(self):
        blocker = self.root.parent / (self.root.name + "-not-a-folder")
        blocker.write_text("a file, not a folder", encoding="utf-8")
        self.addCleanup(blocker.unlink, missing_ok=True)
        code, _, err = self.run_quiet(blocker)
        self.assertEqual(code, 1)
        self.assertIn("cannot use the destination", err)
        self.assertEqual(blocker.read_text(encoding="utf-8"), "a file, not a folder")

    def test_destination_inside_reports_is_refused(self):
        inside = self.root / "reports" / "backups"
        code, _, err = self.run_quiet(inside)
        self.assertEqual(code, 1)
        self.assertIn("inside the reports folder", err)
        self.assertFalse(inside.exists())
        self.assertEqual(self.run_quiet(self.root / "reports")[0], 1)

    def test_symbolic_links_in_reports_are_not_copied(self):
        secret = self.root / "secret.toml"
        secret.write_text("token = 'not-for-backups'\n", encoding="utf-8")
        (self.root / "reports" / "link.toml").symlink_to(secret)
        code, _, err = self.run_quiet(self.dest)
        self.assertEqual(code, 0)
        self.assertIn("skipped the symbolic link", err)
        target = self.dest / FOLDER
        self.assertFalse((target / "reports" / "link.toml").exists())
        for copied in target.rglob("*"):
            if copied.is_file():
                self.assertNotIn(b"not-for-backups", copied.read_bytes(), copied)

    def test_copy_while_another_connection_writes(self):
        stop = threading.Event()
        started = threading.Event()
        errors, written = [], []

        def writer():
            store = Store(self.root / "data" / "agent.db")
            try:
                i = 0
                while not stop.is_set():  # keeps writing until the backup has finished
                    store.save_snapshot(f"2027-{(i // 28) % 12 + 1:02d}-{i % 28 + 1:02d}", 1000.0 + i, {})
                    i += 1
                    written.append(i)
                    if i >= 5:
                        started.set()
            except Exception as e:  # reported below; the backup itself is what is under test
                errors.append(e)
            finally:
                store.close()

        thread = threading.Thread(target=writer)
        thread.start()
        try:
            self.assertTrue(started.wait(30), "the writer never started")
            code, _, err = self.run_quiet(self.dest)
        finally:
            stop.set()
            thread.join(60)
        self.assertEqual(errors, [])
        self.assertEqual(code, 0, err)
        self.assertGreaterEqual(len(written), 5)
        self.assertEqual(integrity(self.dest / FOLDER / "agent.db"), "ok")


class RestoreTests(BackupTestCase):
    def test_documented_restore_opens_the_web_view_on_the_copy(self):
        self.assertEqual(self.run_quiet(self.dest)[0], 0)
        backup = self.dest / FOLDER
        restored = ws.make_root()
        self.addCleanup(ws.cleanup, restored)
        # The restore steps from README.md: stop the service, copy agent.db and the reports folder back.
        shutil.copy2(backup / "agent.db", restored / "data" / "agent.db")
        for f in (backup / "reports").iterdir():
            shutil.copy2(f, restored / "reports" / f.name)
        client = TestClient(ws.make_app(restored))
        self.assertEqual(client.post("/login", data={"password": ws.PASSWORD}).status_code, 200)
        self.assertEqual(client.get("/api/overview").status_code, 200)
        self.assertEqual(client.get(f"/api/daily/{ws.DAILY_DATE}").status_code, 200)
        self.assertEqual(client.get("/api/reports/2026-22_newsletter-report.pdf").status_code, 200)


class BackupCliTests(BackupTestCase):
    def write_config(self):
        path = self.root / "config.toml"
        path.write_text('[paths]\ndata_dir = "data"\nreports_dir = "reports"\n', encoding="utf-8")
        return path

    def test_cli_backup_subcommand(self):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(["--config", str(self.write_config()), "backup", "--dest", str(self.dest)])
        self.assertEqual(code, 0, err.getvalue())
        folders = list(self.dest.iterdir())
        self.assertEqual(len(folders), 1)
        self.assertEqual(integrity(folders[0] / "agent.db"), "ok")

    def test_cli_missing_database_exits_nonzero(self):
        (self.root / "data" / "agent.db").unlink()
        err = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
            code = cli.main(["--config", str(self.write_config()), "backup", "--dest", str(self.dest)])
        self.assertEqual(code, 1)
        self.assertIn("no database", err.getvalue())


if __name__ == "__main__":
    unittest.main()
