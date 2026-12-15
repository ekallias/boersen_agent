"""The notice pop-ups of the web view (#269, part 2 of #267): the region every signed-in page shows, and the one
POST route that acknowledges a notice. What the notices are and where the acknowledged ids live is #268
(`notices.py`); this module only shows them and calls `notices.acknowledge`.

The region is a stack of small notices, each with its own "Got it" button (a form post, so it works without
JavaScript). `static/notices.js` improves it: the post is sent in the background and only that notice goes.
"""
from __future__ import annotations

import logging

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from .. import i18n
from . import auth, notices, pages
from .store_ro import ReadOnlyStore

log = logging.getLogger(__name__)
router = APIRouter()
LIMIT = 8  # the notices listed at once; the rest is counted in "N more notices"
CSRF_MESSAGE = "This form is out of date or was not sent from this page. Reload the page and try again."
SAVE_ERROR = "Could not save this. Try again."
FETCH_HEADER = "x-notice-fetch"  # set by notices.js: the answer is the new region, not a redirect
_TONE = {"failed-run": "error", "breach": "error"}  # the others are amber, like the stale-data notice

# The fixed texts of the region, for the German table test (i18n.DE); the notice sentences are in notices.TEXT_KEYS.
TEXT_KEYS = ("Notices", "Got it", "{n} more notices", SAVE_ERROR)


def _current(request: Request) -> list[dict]:
    """The current notices minus the acknowledged ones. Never raises: a page must not fail because of a notice."""
    cfg = request.app.state.cfg
    try:
        store = ReadOnlyStore.open(cfg.db_path)
        try:
            found = notices.current_notices(store, pages._today(), float(cfg.rules["near_stop_pct"]))
        finally:
            store.close()
        return found
    except Exception as e:  # noqa: BLE001 - a notice problem is logged, never shown
        log.warning("notices could not be computed (%s)", type(e).__name__)
        return []


def _hidden(request: Request) -> set[str]:
    return notices.acknowledged_ids(request.app.state.cfg.data_dir)


def region(request: Request) -> dict | None:
    """What the region template needs, or None when there is nothing to show (then no region is rendered)."""
    found = _current(request)
    gone = _hidden(request)
    unread = [n for n in found if n["id"] not in gone]
    if not unread:
        return None
    token = request.app.state.sessions.csrf_token(request.cookies.get(auth.COOKIE))
    items = [{"id": n["id"], "tone": _TONE.get(n["kind"], "stale"),
              "text": f"{n['subject']}: {n['state']}" if n["subject"] else n["state"]} for n in unread[:LIMIT]]
    more = len(unread) - len(items)
    return {"shown": items, "more": more, "more_text": i18n._("{n} more notices").format(n=more) if more else "",
            "csrf": token}


def safe_next(value: str | None) -> str:
    """A path on this site, or "/": one leading slash, no second slash or backslash, no scheme, no control character."""
    if not value or not value.startswith("/") or value.startswith("//") or "\\" in value:
        return "/"
    if any(ord(c) < 32 or ord(c) == 127 for c in value):
        return "/"
    return value


def _refusal(request: Request, message: str, status: int):
    return pages._page(request, "notice_error.html", i18n._("Notices"), status_code=status, message=i18n._(message))


@router.post("/notices/acknowledge", response_class=HTMLResponse)
async def acknowledge(request: Request):
    if not pages._authed(request):
        return RedirectResponse("/login", status_code=303)
    form = await request.form()
    fields = {k: v for k, v in form.items() if isinstance(v, str)}
    target = safe_next(fields.get("next"))
    fetch = request.headers.get(FETCH_HEADER) == "1"
    sessions = request.app.state.sessions
    if not sessions.csrf_valid(request.cookies.get(auth.COOKIE), fields.get("csrf")):
        if fetch:
            return Response(status_code=400)
        return _refusal(request, CSRF_MESSAGE, 400)
    try:
        notices.acknowledge(request.app.state.cfg.data_dir, fields.get("id", ""),
                            [n["id"] for n in _current(request)])
    except RuntimeError as e:
        log.warning("a notice could not be acknowledged (%s)", e)  # names the file, never shown to the person
        if fetch:
            return Response(status_code=500)
        return _refusal(request, SAVE_ERROR, 500)
    if fetch:  # the new region, so the script can show a notice that was beyond the limit
        view = region(request)
        html = pages.templates.get_template("_notices.html").render(notice_region=view, notice_next=target, _=i18n._) if view else ""
        return HTMLResponse(html)
    return RedirectResponse(target, status_code=303)
