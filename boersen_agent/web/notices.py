"""The notices the web view can show until they are acknowledged (#268, part 1 of #267).

This module builds what the pop-ups will show and remembers what was acknowledged. It has no page, no template and
no script: the display is #269.

`current_notices(store, today)` reads the stored data (read-only) and returns the notices that apply now:

- `failed-run:<started_at>`: the newest recorded run did not finish (the rule of the inline notice, #83).
- `stale-data:<run_date>`: the latest daily run is older than one trading day (the rule of the inline notice, #81).
- `breach:`, `breach-provisional:`, `recovery:`, `near-stop:` + `<key>:<ISO week>`: the stop state of a held security
  on the latest daily run, from `stop_view.stop_event`. The ISO week is the one of that run date, so an
  acknowledged stop notice stays hidden to the end of its week and comes back as a new notice the next week.

The ids of acknowledged notices are kept in `acknowledged-notices.json` in the data folder (never in `agent.db`),
written like the sign-out record: a temporary file, then a replace. No quantity, EUR value or portfolio total is
part of a notice.
"""
from __future__ import annotations

import json
import logging
import os
import secrets
from datetime import date, datetime, timedelta
from pathlib import Path


from .. import config, stop_view, trading_days
from ..i18n import _
from . import api
from .pages import BERLIN

log = logging.getLogger(__name__)

FILE_NAME = "acknowledged-notices.json"
KEEP_DAYS = 90

# Display order: the failed run first, then the stop states by weight, stale data, near the stop.
ORDER = ("failed-run", "breach", "breach-provisional", "recovery", "stale-data", "near-stop")

# The texts a notice carries, listed for the German table test (i18n.DE).
TEXT_KEYS = (
    "Latest run failed.",
    "Data is out of date",
    "Stop broken",
    "Stop broken (provisional)",
    "Back at the broken low (provisional)",
    "Near the stop",
)
_STATE_TEXT = {
    "breach": "Stop broken",
    "breach-provisional": "Stop broken (provisional)",
    "recovery": "Back at the broken low (provisional)",
    "near-stop": "Near the stop",
}


def _week(run_day: str) -> str:
    iso = date.fromisoformat(run_day[:10]).isocalendar()
    return f"{iso[0]}-W{iso[1]:02d}"


def _notice(nid, kind, subject, state, price=None, stop=None):
    return {"id": nid, "kind": kind, "order": ORDER.index(kind), "subject": subject, "state": state,
            "price": price, "stop": stop}


def current_notices(store, today: date | None = None, near_stop_pct: float | None = None) -> list[dict]:
    """The notices that apply now, in display order. Read-only; shows no quantity, EUR value or total."""
    today = today or datetime.now(BERLIN).date()
    if near_stop_pct is None:
        near_stop_pct = float(config.DEFAULT_RULES["near_stop_pct"])
    out: list[dict] = []
    run = store.latest_run()
    if run is not None and not run["ok"]:
        out.append(_notice(f"failed-run:{run['started_at']}", "failed-run", "", _("Latest run failed.")))
    latest = api.latest_run(store)
    if latest is None:
        return _sorted(out)
    run_day = latest["run_date"]
    if trading_days.stale_days(date.fromisoformat(str(run_day)[:10]), today) is not None:
        out.append(_notice(f"stale-data:{run_day}", "stale-data", "", _("Data is out of date")))
    week = _week(run_day)
    for sugg in store.suggestions(run_day, "daily"):
        detail = sugg["detail"] or {}
        if not detail.get("in_portfolio"):
            continue
        live = detail.get("live")
        event = stop_view.stop_event(live, near_stop_pct)
        if event is None:
            continue
        out.append(_notice(f"{event}:{sugg['key']}:{week}", event, sugg["name"], _(_STATE_TEXT[event]),
                           live.get("price"), stop_view.shown_stop(live)["stop"]))
    return _sorted(out)


def _sorted(items: list[dict]) -> list[dict]:
    return sorted(items, key=lambda n: (n["order"], n["subject"].lower(), n["id"]))


def _path(data_dir) -> Path:
    return Path(data_dir) / FILE_NAME


def _read(data_dir) -> dict[str, str]:
    """The stored entries {id: time}. A missing file means none. A file that cannot be read, is not JSON, or has
    any other shape than {"acknowledged": {id: time}} is damaged: none, with a warning that names the file (never
    its content); the next write replaces it."""
    path = _path(data_dir)
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        entries = raw["acknowledged"]
        if not isinstance(raw, dict) or not isinstance(entries, dict) or not all(
                isinstance(k, str) and isinstance(v, str) for k, v in entries.items()):
            raise ValueError("wrong shape")
        return dict(entries)
    except FileNotFoundError:
        return {}
    except (OSError, ValueError, KeyError, TypeError):
        log.warning("%s is damaged and is read as empty; the next acknowledgement replaces it", path)
        return {}


def acknowledged_ids(data_dir) -> set[str]:
    return set(_read(data_dir))


def acknowledge(data_dir, notice_id: str, shown_ids, now: datetime | None = None) -> bool:
    """Remember one acknowledged notice. An id that is not currently shown is ignored (nothing is written).
    Entries older than 90 days are dropped at each write. Returns whether the id was recorded."""
    if notice_id not in set(shown_ids):
        return False
    now = now or datetime.now(BERLIN)
    if now.tzinfo is None:  # a naive time is read as Berlin time, so it compares with the stored times
        now = now.replace(tzinfo=BERLIN)
    cutoff = now - timedelta(days=KEEP_DAYS)
    entries = {}
    for k, v in _read(data_dir).items():
        try:
            when = datetime.fromisoformat(v)
            if when.tzinfo is None:
                when = when.replace(tzinfo=BERLIN)
            if when >= cutoff:
                entries[k] = v
        except ValueError:
            continue
    entries[notice_id] = now.isoformat()
    path = _path(data_dir)
    tmp = path.with_name(f".{path.name}.{secrets.token_hex(4)}.tmp")
    try:
        tmp.write_text(json.dumps({"acknowledged": entries}, indent=1), encoding="utf-8")
        os.replace(tmp, path)
    except OSError as e:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise RuntimeError(f"cannot write {path}: {e.strerror or 'write failed'}") from None
    return True
