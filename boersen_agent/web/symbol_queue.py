"""The symbol queue (#208): the price symbols still marked unverified, to confirm or change in the web view.

GET /symbols lists them with the read-only connection. Two POST routes write, one row each: Confirm keeps the symbol
and marks it verified; Change stores a new symbol, source 'user', verified. A save happens only when the row still
holds the symbol the page showed (`expected`), so a row that changed since is never overwritten. The database is
opened for writing only inside the POST handlers (Store.open_existing: never created here).

A new symbol is first used by the next daily run; the old price series stays unchanged. No provider call here.
"""
from __future__ import annotations

import logging
import re
import sqlite3

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from .. import i18n
from ..store import Store
from . import auth, pages
from .store_ro import ReadOnlyStore
from .trades import CSRF_MESSAGE, WRITE_MESSAGE

log = logging.getLogger(__name__)
router = APIRouter()
CHANGED_MESSAGE = "This row changed. Reload the page."
SYMBOL_MESSAGE = "A symbol is 1 to 20 letters, digits or . ^ = - _, with no space. Nothing was saved."
# The two tables, by the form's `kind`: the table and its key column. Only these names reach the SQL text.
TABLES = {"isin": ("symbols", "isin"), "name": ("name_symbols", "name_key")}
SYMBOL = re.compile(r"[A-Za-z0-9.^=_-]{1,20}")


def checked_symbol(text: str | None) -> str | None:
    """The symbol in upper case when it is 1 to 20 letters, digits or . ^ = - _ with no space; else None."""
    if text is None or not SYMBOL.fullmatch(text):
        return None
    return text.upper()


def confirm(store: Store, kind: str, key: str, expected: str) -> bool:
    """Mark one row verified and keep its symbol, name, currency and source. True when a row was saved."""
    table, column = TABLES[kind]
    with store.db:
        cur = store.db.execute(f"UPDATE {table} SET verified=1 WHERE {column}=? AND symbol=? AND verified=0",
                               (key, expected))
    return cur.rowcount == 1


def change(store: Store, kind: str, key: str, expected: str, symbol: str) -> bool:
    """Store a new symbol for one row: source 'user', verified. Name and currency are kept. True when saved."""
    table, column = TABLES[kind]
    with store.db:
        cur = store.db.execute(f"UPDATE {table} SET symbol=?, source='user', verified=1 "
                               f"WHERE {column}=? AND symbol=? AND verified=0", (symbol, key, expected))
    return cur.rowcount == 1


def _csrf_ok(request: Request, given: str | None) -> bool:
    return request.app.state.sessions.csrf_valid(request.cookies.get(auth.COOKIE), given)


def _csrf_token(request: Request) -> str:
    return request.app.state.sessions.csrf_token(request.cookies.get(auth.COOKIE))


def _render(request: Request, rows: list[dict], *, status: int = 200, errors: list[str] | None = None,
            row_error: dict | None = None):
    return pages._page(request, "symbol_queue.html", i18n._("Symbols"), status_code=status, rows=rows,
                       errors=errors or [], row_error=row_error, csrf=_csrf_token(request))


def _listing(request: Request, *, status: int = 200, errors: list[str] | None = None,
             row_error: dict | None = None):
    rows: list[dict] | None
    try:
        store = ReadOnlyStore.open(request.app.state.cfg.db_path)
        try:
            rows = store.unverified_symbols()
        finally:
            store.close()
    except sqlite3.Error:  # e.g. the database is locked: the page still answers, with no list
        rows = None
    return _render(request, rows, status=status, errors=errors, row_error=row_error)


async def _fields(request: Request) -> dict:
    form = await request.form()
    return {k: v for k, v in form.items() if isinstance(v, str)}


@router.get("/symbols", response_class=HTMLResponse)
def symbols_page(request: Request):
    if not pages._authed(request):
        return RedirectResponse("/login", status_code=303)
    return _listing(request)


async def _save(request: Request, action: str):
    """Confirm or change one row. Every refusal writes nothing; a success redirects to the queue (303)."""
    if not pages._authed(request):
        return RedirectResponse("/login", status_code=303)
    fields = await _fields(request)
    if not _csrf_ok(request, fields.get("csrf")):
        return _listing(request, status=400, errors=[i18n._(CSRF_MESSAGE)])
    kind, key, expected = fields.get("kind", ""), fields.get("key", ""), fields.get("expected", "")
    if kind not in TABLES or not key:
        return _listing(request, status=409, errors=[i18n._(CHANGED_MESSAGE)])
    symbol = None
    if action == "change":
        symbol = checked_symbol(fields.get("symbol"))
        if symbol is None:  # refused before any write; the typed value stays in its form
            typed = {"kind": kind, "key": key, "value": fields.get("symbol", ""), "text": i18n._(SYMBOL_MESSAGE)}
            return _listing(request, status=400, row_error=typed)
    try:
        store = Store.open_existing(request.app.state.cfg.db_path)
    except (FileNotFoundError, sqlite3.Error):
        return _listing(request, status=409, errors=[i18n._(WRITE_MESSAGE)])
    try:
        if action == "confirm":
            saved = confirm(store, kind, key, expected)
        else:
            saved = change(store, kind, key, expected, symbol)
    except sqlite3.Error:
        return _listing(request, status=409, errors=[i18n._(WRITE_MESSAGE)])
    finally:
        store.close()
    if not saved:  # the row is gone, verified already, or its symbol changed since the page was shown
        return _listing(request, status=409, errors=[i18n._(CHANGED_MESSAGE)])
    log.info("symbol queue: a row was %s", "confirmed" if action == "confirm" else "changed")
    return RedirectResponse("/symbols", status_code=303)


@router.post("/symbols/confirm", response_class=HTMLResponse)
async def confirm_row(request: Request):
    return await _save(request, "confirm")


@router.post("/symbols/change", response_class=HTMLResponse)
async def change_row(request: Request):
    return await _save(request, "change")
