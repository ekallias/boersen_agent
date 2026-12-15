"""The track record page and JSON (#207): how often the daily calls were right 4 and 12 weeks later.

Read-only: the stored daily calls, analyses, closes and splits are read through ReadOnlyStore; the counting is done by
trackrecord.compute. Signed-out callers are refused like the other pages and endpoints.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from .. import i18n, trackrecord
from . import pages
from .api import get_store, require_session
from .store_ro import PriceFlags, ReadOnlyStore

router = APIRouter()
CALL_SECTIONS = ("position_calls", "newsletter_picks", "new_ideas")


def _ai_calls_by_run(store: ReadOnlyStore) -> dict[str, dict[str, dict]]:
    """run date -> key -> the analyst's call, from the stored daily analyses (first section that names the key)."""
    out: dict[str, dict[str, dict]] = {}
    for run in store.analysis_runs("daily"):
        data = run.get("data") if isinstance(run.get("data"), dict) else {}
        calls = out.setdefault(run["run_date"], {})
        for section in CALL_SECTIONS:
            for call in data.get(section) or []:
                if isinstance(call, dict) and call.get("key"):
                    calls.setdefault(call["key"], call)
    return out


def track_payload(store: ReadOnlyStore, flags: PriceFlags) -> dict:
    """The JSON of /api/track-record. Works on any stored data; an empty database gives empty figures."""
    ai_calls = _ai_calls_by_run(store)
    rows = []
    for stored in store.daily_suggestion_rows():
        call = ai_calls.get(stored["run_date"], {}).get(stored["key"])
        if call is not None:
            rows.append({"run_date": stored["run_date"], "key": stored["key"],
                         "ai": call.get("action"), "rules": call.get("rule_action") or stored["action"]})
        else:
            rows.append({"run_date": stored["run_date"], "key": stored["key"], "ai": None,
                         "rules": stored["action"]})

    refs = {r["key"]: r for r in store.suggestion_refs()}
    securities: dict[str, dict] = {}
    split_rows = store.split_records()
    for key in {r["key"] for r in rows}:
        ref = refs.get(key, {})
        series = flags.series(ref.get("name"), ref.get("isin"))
        dates = []
        for s in split_rows:
            if s.get("date") and (flags.series(s.get("name"), s.get("isin")) == series
                                  or (ref.get("isin") and s.get("isin") == ref.get("isin"))):
                dates.append(s["date"])
        securities[key] = {"closes": store.price_closes(series), "splits": dates}

    return trackrecord.compute(rows, securities)


def _view(result: dict) -> dict:
    """The page's view of the counts: the horizons with their labels, in the order of the spec."""
    labels = {28: i18n._("4 weeks"), 84: i18n._("12 weeks")}
    horizons = [dict(result["horizons"][str(h)], label=labels[h]) for h in trackrecord.HORIZONS]
    # #312: the "not enough history" sentence only when no call is scored at either horizon, by either figure.
    empty = all(h[figure]["scored"] == 0 for h in horizons for figure in ("ai", "rules"))
    return {"horizons": horizons, "first_run": result["first_run"], "last_run": result["last_run"],
            "empty": empty}


@router.get("/track-record", response_class=HTMLResponse)
def track_record_page(request: Request, store: ReadOnlyStore = Depends(pages._store)):
    if not pages._authed(request):
        return RedirectResponse("/login", status_code=303)
    result = track_payload(store, pages._prices(request, store))
    return pages._page(request, "track_record.html", i18n._("Track record"), tr=_view(result))


@router.get("/api/track-record", dependencies=[Depends(require_session)])
def track_record_api(request: Request, store: ReadOnlyStore = Depends(get_store)):
    return track_payload(store, pages._prices(request, store))

