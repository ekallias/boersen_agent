#!/usr/bin/env python3
"""The test suite in its sets, serially or in parallel (#116). Works from any folder; it runs from the repo root.

    python3 tools/run_tests.py full              every test; the command a merge runs on the head SHA
    python3 tools/run_tests.py fast              every test except the browser modules (no Chromium needed)
    python3 tools/run_tests.py browser           the browser modules (Playwright and Chromium)
    python3 tools/run_tests.py full --jobs 1     one process, no workers
    python3 tools/run_tests.py full --slowest 10 also print the 10 slowest tests
    python3 tools/run_tests.py <mode> --list     print the test ids of the set and run nothing

--jobs defaults to "auto": the CPU count this process may use (cgroup quota included), limited to one worker per
GiB of memory the cgroup or the host allows. Tests are shared out by their recorded seconds in
tools/test_timings.json (a test without a record counts as one second). A class whose setUpClass starts a shared
run stays in one worker. Each worker gets its own TMPDIR; LiveServer asks the OS for a free port, so workers
cannot clash on ports.

Exit code 0 when every selected test passed or was skipped, 1 otherwise.
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TIMINGS = Path(__file__).resolve().parent / "test_timings.json"
DEFAULT_SECONDS = 1.0
GIB_PER_WORKER = 1.0

# The modules that drive Chromium through Playwright. tests/test_run_tests.py checks this list against the
# source files, so a new browser module cannot silently land in the fast set.
BROWSER_MODULES = frozenset({
    "tests.test_brief_email_browser",
    "tests.test_brief_fonts_browser",
    "tests.test_browser",
    "tests.test_chart_toolbar_browser",
    "tests.test_chart_touch_browser",
    "tests.test_detail_pages_browser",
    "tests.test_narrow_layout_browser",
    "tests.test_overview_browser",
    "tests.test_positions_browser",
    "tests.test_price_flag_browser",
    "tests.test_recommendations_browser",
    "tests.test_row_hover_browser",
    "tests.test_stale_notice_browser",
    "tests.test_stock_chart_browser",
    "tests.test_stock_links_browser",
    "tests.test_stocks_browser",
    "tests.test_trade_form_browser",
    "tests.test_web_language_browser",
    "tests.test_web_notices_browser",
    "tests.test_web_overview_market_browser",
})


def iter_cases(suite):
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            yield from iter_cases(item)
        else:
            yield item


def discover():
    os.chdir(ROOT)
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    suite = unittest.TestLoader().discover(start_dir="tests", pattern="test*.py", top_level_dir=".")
    return list(iter_cases(suite))


def select(mode, cases):
    if mode == "full":
        return cases
    want_browser = mode == "browser"
    return [c for c in cases if (type(c).__module__ in BROWSER_MODULES) == want_browser]


# ---- one process: run cases and record the seconds of each -------------------------------------------------

def make_result_class(times):
    class TimedResult(unittest.TextTestResult):
        def startTest(self, test):
            self._started = time.monotonic()
            super().startTest(test)

        def stopTest(self, test):
            times[test.id()] = round(time.monotonic() - self._started, 2)
            super().stopTest(test)
    return TimedResult


def run_cases(cases, verbosity=1, stream=None):
    times = {}
    runner = unittest.TextTestRunner(stream=stream, verbosity=verbosity, resultclass=make_result_class(times))
    start = time.monotonic()
    result = runner.run(unittest.TestSuite(cases))
    # A class whose setUpClass raises SkipTest is reported by unittest as one entry, "setUpClass (module.Class)".
    # Its tests never start, so testsRun does not count them: count them here as skipped, so that
    # ran + skipped covers every selected test.
    skipped_classes = {t.id()[len("setUpClass ("):-1] for t, _ in result.skipped
                       if not isinstance(t, unittest.TestCase)}
    class_skipped = [c.id() for c in cases if c.id() not in times
                     and f"{type(c).__module__}.{type(c).__qualname__}" in skipped_classes]
    return {
        "ran": result.testsRun + len(class_skipped),
        "failures": [t.id() for t, _ in result.failures],
        "errors": [t.id() for t, _ in result.errors],
        "skipped": [t.id() for t, _ in result.skipped if isinstance(t, unittest.TestCase)] + class_skipped,
        "times": times,
        "wall": round(time.monotonic() - start, 1),
    }


def run_shard(shard_file, report_file):
    wanted = set(json.loads(Path(shard_file).read_text(encoding="utf-8")))
    cases = [c for c in discover() if c.id() in wanted]
    if {c.id() for c in cases} != wanted:
        print("shard lists tests this checkout does not have", file=sys.stderr)
        return 2
    report = run_cases(cases)
    Path(report_file).write_text(json.dumps(report), encoding="utf-8")
    return 0 if not (report["failures"] or report["errors"]) else 1


# ---- sharing the tests out -----------------------------------------------------------------------------------

def shares_setup(cls):
    """True when a class starts a run in setUpClass, so its tests must share one process."""
    return any("setUpClass" in vars(k) for k in cls.__mro__ if k is not unittest.TestCase)


def units(cases):
    grouped = {}
    for c in cases:
        cls = type(c)
        key = f"{cls.__module__}.{cls.__qualname__}" if shares_setup(cls) else c.id()
        grouped.setdefault(key, []).append(c.id())
    return grouped


def load_timings():
    try:
        return json.loads(TIMINGS.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def split(cases, jobs):
    timings = load_timings()

    def seconds(ids):
        return sum(timings.get(i, DEFAULT_SECONDS) for i in ids)

    load = [0.0] * jobs
    shards = [[] for _ in range(jobs)]
    for key, ids in sorted(units(cases).items(), key=lambda kv: (-seconds(kv[1]), kv[0])):
        n = min(range(jobs), key=lambda k: (load[k], k))
        shards[n].extend(ids)
        load[n] += seconds(ids)
    return [s for s in shards if s]


# ---- how many workers -----------------------------------------------------------------------------------------

def cpu_count():
    n = len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else (os.cpu_count() or 1)
    try:
        quota, period = Path("/sys/fs/cgroup/cpu.max").read_text().split()
        if quota != "max":
            n = min(n, max(1, int(quota) // int(period)))
    except (OSError, ValueError):
        pass
    return n


def memory_gib():
    limits = []
    try:
        raw = Path("/sys/fs/cgroup/memory.max").read_text().strip()
        if raw != "max":
            limits.append(int(raw) / 2**30)
    except (OSError, ValueError):
        pass
    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            if line.startswith("MemAvailable:"):
                limits.append(int(line.split()[1]) / 2**20)
    except (OSError, ValueError):
        pass
    return min(limits) if limits else None


def default_jobs():
    cpus = cpu_count()
    mem = memory_gib()
    by_memory = cpus if mem is None else int(mem // GIB_PER_WORKER)
    return max(1, min(cpus, by_memory))


# ---- many processes -----------------------------------------------------------------------------------------

def run_parallel(mode, cases, jobs):
    run_dir = Path(tempfile.mkdtemp(prefix="ba-tests-"))
    started = []
    for n, ids in enumerate(split(cases, jobs), 1):
        wdir = run_dir / f"worker-{n}"
        (wdir / "tmp").mkdir(parents=True)
        shard = wdir / "shard.json"
        shard.write_text(json.dumps(ids), encoding="utf-8")
        report = wdir / "report.json"
        log_path = wdir / "log.txt"
        log = open(log_path, "w", encoding="utf-8")
        env = dict(os.environ, TMPDIR=str(wdir / "tmp"), BA_TEST_WORKER=str(n))
        cmd = [sys.executable, str(Path(__file__).resolve()), mode,
               "--shard", str(shard), "--report", str(report)]
        proc = subprocess.Popen(cmd, cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT)
        started.append((n, proc, log, report, log_path, ids))
    parts = []
    for n, proc, log, report, log_path, ids in started:
        proc.wait()
        log.close()
        if report.exists():
            data = json.loads(report.read_text(encoding="utf-8"))
        else:
            data = {"ran": 0, "failures": [], "errors": [f"worker {n} wrote no report"], "skipped": [],
                    "times": {}, "wall": 0.0}
        data["worker"] = n
        data["log"] = str(log_path)
        data["expected"] = len(ids)
        parts.append(data)
    return parts, run_dir


def combine(parts, expected):
    total = {"ran": sum(p["ran"] for p in parts), "failures": [], "errors": [], "skipped": [], "times": {}}
    for p in parts:
        for key in ("failures", "errors", "skipped"):
            total[key].extend(p[key])
        total["times"].update(p["times"])
    total["short"] = total["ran"] != expected
    return total


# ---- output -------------------------------------------------------------------------------------------------

def report_lines(mode, total, jobs, wall, slowest):
    ok = not (total["failures"] or total["errors"] or total.get("short"))
    lines = []
    if jobs > 1:
        for p in sorted(total.get("parts", []), key=lambda p: p["worker"]):
            lines.append(f"  worker {p['worker']}: ran {p['ran']}, failures {len(p['failures'])}, "
                         f"errors {len(p['errors'])}, skipped {len(p['skipped'])}, wall {p['wall']} s")
    for key in ("failures", "errors"):
        for test_id in total[key]:
            lines.append(f"{key[:-1].upper()}: {test_id}")
    if total.get("short"):
        lines.append(f"ran {total['ran']} tests but {total['expected']} were selected")
    lines.append(f"{mode}: ran {total['ran']}, failures {len(total['failures'])}, errors {len(total['errors'])}, "
                 f"skipped {len(total['skipped'])}, workers {jobs}, wall {wall:.1f} s")
    lines.append("OK" if ok else "FAILED")
    if slowest:
        lines.append(f"{slowest} slowest:")
        for test_id, secs in sorted(total["times"].items(), key=lambda kv: -kv[1])[:slowest]:
            lines.append(f"  {secs:7.2f} s  {test_id}")
    return ok, lines


def main(argv=None):
    ap = argparse.ArgumentParser(description="Run the boersen_agent test suite in one of its sets.")
    ap.add_argument("mode", choices=("fast", "browser", "full"))
    ap.add_argument("--list", action="store_true", help="print the test ids of the set and run nothing")
    ap.add_argument("--jobs", default="auto", help="worker processes: a number, or auto (the default)")
    ap.add_argument("--slowest", type=int, default=0, metavar="N", help="also print the N slowest tests")
    ap.add_argument("--record-timings", action="store_true",
                    help="write the seconds of each test to tools/test_timings.json (commit the file)")
    ap.add_argument("--shard", type=Path, help=argparse.SUPPRESS)
    ap.add_argument("--report", type=Path, help=argparse.SUPPRESS)
    args = ap.parse_args(argv)

    if args.shard:
        return run_shard(args.shard, args.report)

    cases = select(args.mode, discover())
    if args.list:
        for case in sorted(cases, key=lambda c: c.id()):
            print(case.id())
        return 0

    jobs = default_jobs() if args.jobs == "auto" else max(1, int(args.jobs))
    jobs = min(jobs, len(cases))
    started = time.monotonic()
    run_dir = None
    if jobs == 1:
        total = run_cases(cases)
        total["short"] = total["ran"] != len(cases)
        total["expected"] = len(cases)
        wall = time.monotonic() - started
        ok, lines = report_lines(args.mode, total, jobs, wall, args.slowest)
        print("\n".join(lines))
    else:
        parts, run_dir = run_parallel(args.mode, cases, jobs)
        total = combine(parts, len(cases))
        total["expected"] = len(cases)
        total["parts"] = parts
        wall = time.monotonic() - started
        ok, lines = report_lines(args.mode, total, jobs, wall, args.slowest)
        print("\n".join(lines))
        if ok:
            shutil.rmtree(run_dir, ignore_errors=True)
        else:
            print(f"worker logs: {run_dir}")
            for p in parts:
                if p["failures"] or p["errors"]:
                    print(f"  worker {p['worker']} log: {p['log']}")

    if args.record_timings:
        TIMINGS.write_text(json.dumps(dict(sorted(total["times"].items())), indent=1) + "\n", encoding="utf-8")
        print(f"timings written: {len(total['times'])} tests")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
