"""Backup of the stored data: a consistent copy of agent.db and of the reports folder (#37).

    python -m boersen_agent --config config.toml backup --dest /path/to/backups

Writes one new folder <dest>/<YYYY-MM-DD_HHMMSS>/ with agent.db and reports/ inside. The database is opened
read-only and copied with SQLite's backup API, so the copy is consistent even while a pipeline job writes.
Nothing that already exists is deleted or overwritten. config.toml and env files are never copied.
"""
from __future__ import annotations

import os
import shutil
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

DB_NAME = "agent.db"
REPORTS_NAME = "reports"


class BackupError(Exception):
    """A backup step failed; the message says what and where."""


def folder_name(now: datetime) -> str:
    return now.strftime("%Y-%m-%d_%H%M%S")


def copy_database(src: Path, dst: Path) -> None:
    """Copy the SQLite database src to the new file dst, read-only on the source side, then check the copy."""
    if not src.is_file():
        raise BackupError(f"no database at {src}")
    try:
        source = sqlite3.connect(src.resolve().as_uri() + "?mode=ro", uri=True, timeout=30)
    except sqlite3.Error as e:
        raise BackupError(f"cannot open the database read-only: {e}") from e
    try:
        target = sqlite3.connect(dst)
        try:
            source.backup(target)
            result = target.execute("PRAGMA integrity_check").fetchone()[0]
        finally:
            target.close()
    except sqlite3.Error as e:
        raise BackupError(f"the database copy failed: {e}") from e
    finally:
        source.close()
    if result != "ok":
        raise BackupError(f"the copy failed PRAGMA integrity_check: {result}")


def _skip_links(skipped: list[str]):
    """copytree ignore callback: symbolic links are left out, so a link to a secret file copies nothing."""
    def ignore(directory: str, names: list[str]) -> list[str]:
        links = [n for n in names if os.path.islink(os.path.join(directory, n))]
        skipped.extend(os.path.join(directory, n) for n in links)
        return links
    return ignore


def run_backup(cfg, dest: Path, now: datetime) -> int:
    """Back up cfg's database and reports folder into a new dated folder under dest. Returns the exit code."""
    src_db = cfg.db_path
    if not src_db.is_file():
        print(f"error: no database at {src_db}; nothing was backed up", file=sys.stderr)
        return 1
    reports_src = cfg.reports_dir.resolve()
    dest_resolved = dest.resolve()
    if dest_resolved == reports_src or reports_src in dest_resolved.parents:
        print(f"error: the destination {dest} is inside the reports folder {reports_src}; "
              "choose another folder", file=sys.stderr)
        return 1
    try:
        dest.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        print(f"error: cannot use the destination {dest}: {e}", file=sys.stderr)
        return 1
    if not os.access(dest, os.W_OK | os.X_OK):
        print(f"error: the destination {dest} is not writable", file=sys.stderr)
        return 1
    target = dest / folder_name(now)
    try:
        target.mkdir()
    except FileExistsError:
        print(f"error: {target} already exists; nothing was overwritten. Run again in a new second.",
              file=sys.stderr)
        return 1
    except OSError as e:
        print(f"error: cannot create {target}: {e}", file=sys.stderr)
        return 1
    skipped: list[str] = []
    try:
        copy_database(src_db, target / DB_NAME)
        reports_target = target / REPORTS_NAME
        if cfg.reports_dir.is_dir():
            shutil.copytree(cfg.reports_dir, reports_target, ignore=_skip_links(skipped))
        else:
            reports_target.mkdir()
            print(f"note: no reports folder at {cfg.reports_dir}; the backup has an empty reports folder",
                  file=sys.stderr)
    except (BackupError, OSError) as e:
        print(f"error: the backup is incomplete in {target}: {e}", file=sys.stderr)
        return 1
    for link in skipped:
        print(f"note: skipped the symbolic link {link}; links are not copied", file=sys.stderr)
    print(target)
    return 0
