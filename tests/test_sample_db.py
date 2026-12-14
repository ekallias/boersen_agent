"""tools/sample_db.py: the made-up sample folder that the web view and the CLI run on (#229). Synthetic data only;
the build and the pages make no network connection (checked by refusing every socket connect)."""
import hashlib
import io
import os
import re
import socket
import sqlite3
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

from boersen_agent import cli, config
from tests import web_support as ws
from tests.browser_support import LONG_ISIN, NOT_FOUND_PAGE, SIGNED_IN_PAGES, STOCK_ISIN
from tools import sample_db as sd

FOREIGN_DB_TABLE = "other_app_table"


def _refuse(*_args, **_kwargs):
    raise AssertionError("the sample made a network connection")


class _NoNetwork:
    """Refuses socket connections for the length of a with-block."""

    def __enter__(self):
        self._patches = [mock.patch.object(socket.socket, "connect", _refuse),
                         mock.patch.object(socket.socket, "connect_ex", _refuse),
                         mock.patch.object(socket, "create_connection", _refuse)]
        for p in self._patches:
            p.start()
        return self

    def __exit__(self, *exc):
        for p in reversed(self._patches):
            p.stop()


def _rows(db_path: Path) -> dict[str, list]:
    """Every row of every table of a database, in rowid order, for comparing two builds."""
    con = sqlite3.connect(db_path)
    try:
        names = [r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]
        return {n: [tuple(r) for r in con.execute(f'SELECT * FROM "{n}" ORDER BY rowid')] for n in names}
    finally:
        con.close()


def _tree(folder: Path) -> set[str]:
    return {str(p.relative_to(folder)) for p in folder.rglob("*")}


class SampleTestCase(unittest.TestCase):
    """One sample built once for the read-only checks; each test that changes files builds its own."""

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory(prefix="ba-sample-test-")
        cls.folder = Path(cls._tmp.name) / "sample"
        with _NoNetwork():
            cls.toml = sd.build(cls.folder)

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def setUp(self):
        self.client = TestClient(sd.open_app(self.folder))
        self.assertEqual(self.client.post("/login", data={"password": ws.PASSWORD}).status_code, 200)


class SampleBuildTests(SampleTestCase):
    def test_pages_answer_200_without_network(self):
        pages = SIGNED_IN_PAGES + [("trades", "/trades")]
        with _NoNetwork():
            for name, path in pages:
                with self.subTest(page=name):
                    self.assertEqual(self.client.get(path).status_code, 200, path)
            name, path = NOT_FOUND_PAGE
            self.assertEqual(self.client.get(path).status_code, 404)

    def test_holdings_are_listed(self):
        html = self.client.get("/positions").text
        for name in ("Beispiel AG", "Testfonds", "Cash EUR"):
            with self.subTest(name=name):
                self.assertIn(name, html)
        trades = self.client.get("/trades").text
        self.assertIn("Beispiel AG", trades)

    def test_stock_page_draws_a_price_chart(self):
        html = self.client.get(f"/stocks/{STOCK_ISIN}").text
        self.assertIn('<svg width="720" height="240"', html)

    def test_price_warnings_show(self):
        self.assertIn("price-flag", self.client.get(f"/stocks/{LONG_ISIN}").text)  # no symbol
        self.assertIn("price-flag", self.client.get("/stocks/DE0000000009").text)  # provider error

    def test_market_strip_has_no_dash(self):
        html = self.client.get("/").text
        strip = re.search(r'<section class="market-strip".*?</section>', html, re.S)
        self.assertIsNotNone(strip)
        self.assertEqual(len(re.findall(r'class="market-cell[ "]', strip.group(0))), 6)
        self.assertNotIn("–", strip.group(0))

    def test_portfolio_show_exits_zero(self):
        out = io.StringIO()
        with redirect_stdout(out):
            code = cli.main(["--config", str(self.toml), "portfolio", "show"])
        self.assertEqual(code, 0)
        self.assertIn("Beispiel AG", out.getvalue())

    def test_paperless_environment_does_not_reach_the_sample(self):
        env = {"PAPERLESS_URL": "https://paperless.example.invalid", "PAPERLESS_TOKEN": "test-token-not-secret"}
        with mock.patch.dict(os.environ, env):
            cfg = config.load(self.toml)
        self.assertIsNone(cfg.paperless_url)
        self.assertIsNone(cfg.paperless_token)

    def test_files_stay_in_the_target_folder(self):
        allowed = {"agent.db", "sample.toml", ".sample_db", "csv", "reports"}
        top = {p.split(os.sep)[0] for p in _tree(self.folder)}
        self.assertLessEqual(top, allowed)
        self.assertTrue((self.folder / "csv" / "BSP.DE.csv").exists())
        self.assertTrue((self.folder / "reports" / f"{ws.DAILY_DATE}_daily-brief.pdf").exists())


class SampleRebuildTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="ba-sample-rebuild-")
        self.addCleanup(self._tmp.cleanup)
        self.folder = Path(self._tmp.name) / "sample"

    def test_second_build_gives_the_same_rows(self):
        with _NoNetwork():
            sd.build(self.folder)
            first = _rows(self.folder / "agent.db")
            sd.build(self.folder)
        self.assertEqual(_rows(self.folder / "agent.db"), first)

    def test_foreign_agent_db_is_refused_and_left_alone(self):
        self.folder.mkdir()
        db = self.folder / "agent.db"
        con = sqlite3.connect(db)
        con.execute(f"CREATE TABLE {FOREIGN_DB_TABLE} (x INTEGER)")
        con.execute(f"INSERT INTO {FOREIGN_DB_TABLE} VALUES (1)")
        con.commit()
        con.close()
        before = hashlib.sha256(db.read_bytes()).hexdigest()
        names_before = _tree(self.folder)
        err = io.StringIO()
        with redirect_stderr(err):
            code = sd.main([str(self.folder)])
        self.assertEqual(code, 1)
        self.assertIn("not built by tools/sample_db.py", err.getvalue())
        self.assertEqual(hashlib.sha256(db.read_bytes()).hexdigest(), before)
        self.assertEqual(_tree(self.folder), names_before)


if __name__ == "__main__":
    unittest.main()
