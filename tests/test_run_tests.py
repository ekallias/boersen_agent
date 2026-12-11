"""The browser set of tools/run_tests.py: every test module that drives Playwright is in it, and no other (#116)."""
import unittest
from pathlib import Path

from tools import run_tests

BROWSER_MARKERS = ("playwright", "BrowserTestCase")


class BrowserSetTests(unittest.TestCase):
    def test_the_browser_set_is_exactly_the_modules_that_use_playwright(self):
        here = Path(__file__).resolve()
        found = set()
        for path in here.parent.glob("test_*.py"):
            if path == here:
                continue
            text = path.read_text(encoding="utf-8")
            if any(marker in text for marker in BROWSER_MARKERS):
                found.add(f"tests.{path.stem}")
        self.assertEqual(found, set(run_tests.BROWSER_MODULES))


class ShardTests(unittest.TestCase):
    """The parallel runner: every test runs in exactly one worker, and a shared run never splits (#116)."""

    @classmethod
    def setUpClass(cls):
        cls.cases = run_tests.select("full", run_tests.discover())

    def test_every_selected_test_is_in_exactly_one_shard(self):
        shards = run_tests.split(self.cases, 6)
        flat = [test_id for shard in shards for test_id in shard]
        self.assertEqual(sorted(flat), sorted(c.id() for c in self.cases))
        self.assertLessEqual(len(shards), 6)

    def test_a_class_that_starts_a_shared_run_stays_in_one_shard(self):
        shards = run_tests.split(self.cases, 6)
        home = {test_id: n for n, shard in enumerate(shards) for test_id in shard}
        where = {}
        for c in self.cases:
            if run_tests.shares_setup(type(c)):
                where.setdefault(type(c), set()).add(home[c.id()])
        self.assertTrue(where, "the suite has classes with a shared run")
        for cls, workers in where.items():
            self.assertEqual(len(workers), 1, cls.__qualname__)

    def test_one_job_keeps_every_test_in_one_shard(self):
        shards = run_tests.split(self.cases, 1)
        self.assertEqual(len(shards), 1)
        self.assertEqual(len(shards[0]), len(self.cases))

    def test_the_default_job_count_is_at_least_one(self):
        self.assertGreaterEqual(run_tests.default_jobs(), 1)


if __name__ == "__main__":
    unittest.main()
