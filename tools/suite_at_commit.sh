#!/bin/bash
# Run the full test suite on one commit, in the background, while the working tree keeps going (#116 follow-up).
#
#     setsid nohup tools/suite_at_commit.sh <commit> <log-file> >/dev/null 2>&1 &
#
# The commit is exported with `git archive` into a new folder under $TMPDIR, so the working tree, the index and
# the current branch are not touched, and uncommitted files cannot leak into the run. The log starts with
# HEAD=<full sha> and ends with EXIT=<code> (0 when every selected test passed), so a reader can tell which
# commit a log is for. The folder is removed after a passing run and kept after a failing one, with its path
# printed in the log.
#
# Poll the log for the EXIT line with `tail -n 1 <log-file>`. The runner itself (tools/run_tests.py) decides
# the worker count; set PYTHON to pick the interpreter (default: python3 on PATH).
set -u

if [ $# -ne 2 ]; then
    echo "usage: $0 <commit> <log-file>" >&2
    exit 2
fi

repo=$(cd "$(dirname "$0")/.." && pwd)
log=$2
python=${PYTHON:-python3}
# A failure before the run starts must not leave an older log whose EXIT=0 could be read as this run's result.
rm -f "$log"

full=$(git -C "$repo" rev-parse --verify --quiet "$1^{commit}") || {
    echo "not a commit: $1" >&2
    exit 2
}
short=${full:0:7}
work=$(mktemp -d "${TMPDIR:-/tmp}/ba-suite-$short-XXXXXX") || exit 2

{
    echo "HEAD=$full"
    git -C "$repo" archive "$full" | tar -x -C "$work" || { echo "EXIT=2"; exit 2; }
    cd "$work" || { echo "EXIT=2"; exit 2; }
    "$python" tools/run_tests.py full
    code=$?
    if [ "$code" -eq 0 ]; then
        cd / && rm -rf "$work"
    else
        echo "kept the folder for the failing run: $work"
    fi
    echo "EXIT=$code"
    exit "$code"
} > "$log" 2>&1
