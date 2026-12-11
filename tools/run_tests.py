#!/usr/bin/env python3
"""The test suite in its sets (#116). Works from any folder; it always runs from the repo root.

    python3 tools/run_tests.py fast          every test except the browser modules (no Playwright needed)
    python3 tools/run_tests.py browser       the browser modules (Playwright and Chromium; skipped with a reason without them)
    python3 tools/run_tests.py full          both sets in one run: the command a merge runs on the head SHA
    python3 tools/run_tests.py full --list   print the test ids of the set and run nothing

Exit code 0 when every selected test passed or was skipped, 1 otherwise.
"""
import argparse
import os
import sys
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# The modules that drive Chromium through Playwright. tests/test_run_tests.py checks this list against the
# source files, so a new browser module cannot silently land in the fast set.
BROWSER_MODULES = frozenset({
    "tests.test_browser",
    "tests.test_overview_browser",
    "tests.test_positions_browser",
    "tests.test_stocks_browser",
})


def iter_cases(suite):
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            yield from iter_cases(item)
        else:
            yield item


def select(mode):
    os.chdir(ROOT)
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    suite = unittest.TestLoader().discover(start_dir="tests", pattern="test*.py", top_level_dir=".")
    cases = list(iter_cases(suite))
    if mode == "full":
        return cases
    want_browser = mode == "browser"
    return [c for c in cases if (type(c).__module__ in BROWSER_MODULES) == want_browser]


def main(argv=None):
    ap = argparse.ArgumentParser(description="Run the boersen_agent test suite in one of its sets.")
    ap.add_argument("mode", choices=("fast", "browser", "full"))
    ap.add_argument("--list", action="store_true", help="print the test ids of the set and run nothing")
    args = ap.parse_args(argv)
    cases = select(args.mode)
    if args.list:
        for case in sorted(cases, key=lambda c: c.id()):
            print(case.id())
        return 0
    start = time.monotonic()
    result = unittest.TextTestRunner(verbosity=1).run(unittest.TestSuite(cases))
    wall = time.monotonic() - start
    print(f"{args.mode}: ran {result.testsRun}, failures {len(result.failures)}, errors {len(result.errors)}, "
          f"skipped {len(result.skipped)}, wall {wall:.1f} s")
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    sys.exit(main())
