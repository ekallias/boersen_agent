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


if __name__ == "__main__":
    unittest.main()
