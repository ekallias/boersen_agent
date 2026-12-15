"""The trade pages (#69): record a buy or sale, and correct a recorded buy. The only writes besides the Settings
page and sign-in. Every save is a second step: the entry is checked and shown for review, and only the review's
Save writes, once. A review token is single use, so a double click, a reload or a back does not write twice.

Writes open the existing database for writing (never created here); a locked database writes nothing.
"""
from __future__ import annotations

import logging
import re
import secrets
import sqlite3
import threading
import time
from datetime import datetime

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse

from .. import i18n, trades
from ..portfolio import holdings_from, same_security
from ..store import Store
from . import auth, pages
from .store_ro import ReadOnlyStore

log = logging.getLogger(__name__)
router = APIRouter()
PENDING_SECONDS = 15 * 60
CSRF_MESSAGE = "This form is out of date or was not sent from this page. Reload the page and try again."
CORRECTION_TOKEN_MESSAGE = ("This review is for a correction of a recorded buy, so nothing was saved here. "
                            "Use the Save button of that correction review.")
BUSY_MESSAGE = "The database is locked by another program. Nothing was saved; try again in a moment."
WRITE_MESSAGE = "The database could not be written. Nothing was saved."
NO_DB_MESSAGE = "There is no database yet, so nothing can be recorded. Nothing was saved."
NOT_EDITABLE = "Only recorded buys can be changed. Nothing was changed."
NOTICES = {
    "recorded": "Trade recorded. The holdings shown here are up to date; positions and reports update after the next "
                "daily run. Reports already made do not change.",
    "edited": "Trade corrected. Holdings, average prices, cash and realized gains are recalculated here; positions "
              "and reports update after the next daily run. Reports already made do not change.",
    "already": "This trade was already saved, or its review expired. Nothing was written again.",
    "not_editable": NOT_EDITABLE,
}
LABELS = {"isin": "ISIN", "symbol": "Symbol", "name": "Name", "quantity": "Quantity", "price": "Price",
          "fee": "Fee", "currency": "Currency", "date": "Date", "security": "Security"}


class Pending:
    """Reviews waiting for their Save. Each token works once and expires after PENDING_SECONDS."""

    def __init__(self):
        self._items: dict[str, tuple[float, dict]] = {}
        self._lock = threading.Lock()

    def put(self, data: dict) -> str:
        token = secrets.token_urlsafe(24)
        with self._lock:
            self._prune()
            self._items[token] = (time.time() + PENDING_SECONDS, data)
        return token

    def take(self, token: str) -> dict | None:
        with self._lock:
            self._prune()
            item = self._items.pop(token, None)
        return item[1] if item else None

    def restore(self, token: str, data: dict) -> None:
        with self._lock:
            self._items[token] = (time.time() + PENDING_SECONDS, data)

    def _prune(self) -> None:
        now = time.time()
        for token in [t for t, (until, _) in self._items.items() if until < now]:
            del self._items[token]


def _pending(request: Request) -> Pending:
    if not hasattr(request.app.state, "trade_pending"):
        request.app.state.trade_pending = Pending()
    return request.app.state.trade_pending


def _csrf_ok(request: Request, given: str | None) -> bool:
    return request.app.state.sessions.csrf_valid(request.cookies.get(auth.COOKIE), given)


def _csrf_token(request: Request) -> str:
    return request.app.state.sessions.csrf_token(request.cookies.get(auth.COOKIE))


def _today():
    return datetime.now().date()


def _message(e: Exception) -> str:
    """The reason, with its field's label when the rule names a field."""
    field = getattr(e, "field", "")
    reason = getattr(e, "reason", None) or str(e)
    return f"{i18n._(LABELS[field])}: {reason}" if field in LABELS else reason


def _correction_token_page(request: Request, token: str, data: dict):
    """A correction token sent to the record save: refused, and the token stays usable for its own Save (#110)."""
    _pending(request).restore(token, data)
    return pages._page(request, "trade_error.html", i18n._("Trades"), status_code=400,
                       message=i18n._(CORRECTION_TOKEN_MESSAGE))


def _busy_page(request: Request, status: int = 409):
    """A read or write hit a database that another program holds. Nothing was changed."""
    return pages._page(request, "trade_error.html", i18n._("Trades"), status_code=status,
                       message=i18n._(BUSY_MESSAGE))


def _read_rows(request: Request) -> list[dict]:
    store = ReadOnlyStore.open(request.app.state.cfg.db_path)
    try:
        return store.transactions()
    finally:
        store.close()


def _read_splits(request: Request) -> list[dict]:
    store = ReadOnlyStore.open(request.app.state.cfg.db_path)
    try:
        return store.split_records()
    finally:
        store.close()


def _held(rows: list[dict], splits: list[dict]) -> dict:
    return {h.key: h for h in holdings_from(rows, splits) if not h.is_cash}


def _split_note(buy: dict, splits: list[dict]) -> str | None:
    """A buy that comes before a recorded split: its quantity and price are the stored values, on the old count (#168)."""
    later = [s for s in splits if s["date"] > buy["date"]
             and same_security(buy["isin"] or buy["symbol"], buy.get("isin"), buy.get("symbol"), s)]
    if not later:
        return None
    s = later[0]
    return i18n._("The quantity and price are as recorded, before the {ratio} split on {date}.").format(
        ratio=f"{s['ratio_new']:g}:{s['ratio_old']:g}", date=s["date"])


def _fields(form) -> dict:
    return {k: v for k, v in form.items() if isinstance(v, str)}


def _busy(error: Exception) -> bool:
    return isinstance(error, sqlite3.OperationalError) and ("locked" in str(error) or "busy" in str(error))


def _form_page(request: Request, *, mode: str, fields: dict, errors: list[str], status: int = 200,
               edit_id: int | None = None, version: str = "", rows: list[dict] | None = None,
               splits: list[dict] | None = None, quiet_fee: bool = False):
    try:
        if rows is None:
            rows = _read_rows(request)
        if splits is None:
            splits = _read_splits(request)
    except sqlite3.Error:
        return _busy_page(request)
    options = [{"value": "new", "label": i18n._("New security")}] + [
        {"value": h.key, "label": f"{h.name} ({h.isin or h.symbol}, {h.currency})"} for h in _held(rows, splits).values()]
    title = i18n._("Correct a buy") if mode == "edit" else i18n._("Record a trade")
    action = f"/trades/edit/{edit_id}/review" if mode == "edit" else "/trades/record/review"
    row = next((r for r in rows if r["id"] == edit_id), None) if mode == "edit" else None
    split_note = _split_note(row, splits) if row is not None else None
    return pages._page(request, "trade_form.html", title, status_code=status, mode=mode, fields=fields,
                       errors=[i18n._(e) for e in errors], options=options, action=action, edit_id=edit_id,
                       version=version, csrf=_csrf_token(request), today=_today().isoformat(), split_note=split_note,
                       quiet_fee=quiet_fee)


def _review_page(request: Request, *, data: dict, token: str, errors: list[str] | None = None, status: int = 200):
    v = data["values"]
    kind = data["kind"]
    total = data["total"]
    edit_id = data.get("edit_id")
    mode = "edit" if edit_id is not None else "record"
    action = f"/trades/edit/{edit_id}/save" if mode == "edit" else "/trades/record/save"
    lines = {"quantity": v["quantity"], "price": v["price"], "fee": v["fee"], "currency": v["currency"],
             "date": v["date"], "total": total, "name": v.get("name") or "", "isin": v.get("isin") or "",
             "symbol": v.get("symbol") or ""}
    return pages._page(request, "trade_review.html", i18n._("Check the trade"), status_code=status, mode=mode,
                       kind=kind, lines=lines, old=data.get("old"), preview=data.get("preview", {}), token=token,
                       errors=[i18n._(e) for e in errors or []], action=action, edit_id=edit_id,
                       csrf=_csrf_token(request))


def _store_problem(request: Request, data: dict, token: str, error: Exception):
    """The review again, with the reason. The token is kept, so Save can be tried again."""
    _pending(request).restore(token, data)
    text = BUSY_MESSAGE if _busy(error) else WRITE_MESSAGE
    return _review_page(request, data=data, token=token, errors=[text], status=409)


# ---------------------------------------------------------------- list and record

@router.get("/trades", response_class=HTMLResponse)
def trades_page(request: Request, notice: str | None = None):
    if not pages._authed(request):
        return RedirectResponse("/login", status_code=303)
    try:
        rows = _read_rows(request)
        splits = _read_splits(request)
    except sqlite3.Error:
        return _busy_page(request)
    buys = sorted((r for r in rows if r["kind"] == "buy"),
                  key=lambda r: (r["date"], r["id"]), reverse=True)
    held = [h for h in holdings_from(rows, splits) if not h.is_cash]
    buy_notes = {b["id"]: _split_note(b, splits) for b in buys}
    split_rows = [{"date": s["date"], "name": s["name"] or s["symbol"] or s["isin"],
                   "ratio": f"{s['ratio_new']:g}:{s['ratio_old']:g}"} for s in splits]
    notice_text = NOTICES.get(notice or "")
    # The price-data flags (#155) read the stored data through a read-only connection, kept open until rendered.
    store = ReadOnlyStore.open(request.app.state.cfg.db_path)
    try:
        return pages._page(request, "trades.html", i18n._("Trades"), buys=buys, held=held, splits=split_rows,
                           buy_notes=buy_notes, notice=i18n._(notice_text) if notice_text else None,
                           prices=pages._prices(request, store))
    finally:
        store.close()


@router.get("/trades/record", response_class=HTMLResponse)
def record_form(request: Request):
    if not pages._authed(request):
        return RedirectResponse("/login", status_code=303)
    fields = {"kind": "buy", "security": "new", "currency": "EUR", "fee": "0", "date": _today().isoformat()}
    # #311: the untouched default Fee of a fresh New-trade form stays quiet until typed; a refused form does not.
    return _form_page(request, mode="record", fields=fields, errors=[], quiet_fee=True)


READ_NUMBER_MAX = 40   # longer text is answered as "not a number" without reading it


def _group(value: float) -> str:
    """A number as the form reads it (#202), grouped for the report language: at most 8 decimals, no trailing zeros."""
    text = f"{value:,.8f}".rstrip("0").rstrip(".")
    text = "0" if text in ("-0", "") else text
    return text.translate(str.maketrans(",.", ".,")) if i18n.is_de() else text


def number_echo(raw: str) -> dict:
    """How the form reads one typed number (#202): {"state": "ok" | "ambiguous" | "error" | "empty", "text": ...}.
    The reading is trades._number, the rule the submit uses, so page and form cannot drift. Reads and writes nothing."""
    text = raw.strip() if len(raw) <= READ_NUMBER_MAX else raw
    if not text:
        return {"state": "empty", "text": ""}
    if len(raw) > READ_NUMBER_MAX:
        return {"state": "error", "text": i18n._("✗ Not a number")}
    try:
        value = trades._number({"value": text}, "value", "Value")
    except trades.TradeError:
        if not trades.AMBIGUOUS_RE.fullmatch(text):
            return {"state": "error", "text": i18n._("✗ Not a number")}
        sign = text[0] if text[0] in "+-" else ""
        integer, digits = re.split(r"[.,]", text.lstrip("+-"))
        return {"state": "ambiguous", "text": i18n._("? Ambiguous: {decimal} or {large}?").format(
            decimal=_group(float(f"{sign}{integer}.{digits}")), large=_group(float(f"{sign}{integer}{digits}")))}
    return {"state": "ok", "text": i18n._("✓ read as {number}").format(number=_group(value))}


@router.get("/trades/read-number")
def read_number(request: Request, value: str = ""):
    """The live reading under a number field (#202). Needs the sign-in; no database, no token, no write."""
    headers = {"Cache-Control": "no-store"}
    if not pages._authed(request):
        return JSONResponse({"error": "unauthorized", "message": "Sign in first."}, status_code=401, headers=headers)
    return JSONResponse(number_echo(value), headers=headers)


@router.post("/trades/record/review", response_class=HTMLResponse)
async def record_review(request: Request):
    if not pages._authed(request):
        return RedirectResponse("/login", status_code=303)
    fields = _fields(await request.form())
    if not _csrf_ok(request, fields.get("csrf")):
        return _form_page(request, mode="record", fields=fields, errors=[CSRF_MESSAGE], status=400)
    kind = fields.get("kind", "buy")
    try:
        rows = _read_rows(request)
        splits = _read_splits(request)
    except sqlite3.Error:
        return _busy_page(request)
    values, errors = trades.parse(fields, kind, _today(), _held(rows, splits))
    if not errors:
        errors = trades.problems(rows, values, kind, splits=splits)
    if errors:
        return _form_page(request, mode="record", fields=fields, errors=[_message(e) for e in errors], status=400,
                          rows=rows, splits=splits)
    asset = trades.candidate(values, kind, rows)["asset"]
    data = {"kind": kind, "values": values, "fields": fields,
            "preview": trades.preview_record(rows, values, kind, splits),
            "total": trades.total_of(values, kind, asset)}
    token = _pending(request).put(data)
    return _review_page(request, data=data, token=token)


@router.post("/trades/record/save", response_class=HTMLResponse)
async def record_save(request: Request):
    if not pages._authed(request):
        return RedirectResponse("/login", status_code=303)
    fields = _fields(await request.form())
    if not _csrf_ok(request, fields.get("csrf")):
        return _form_page(request, mode="record", fields={}, errors=[CSRF_MESSAGE], status=400)
    token = fields.get("token", "")
    data = _pending(request).take(token) if token else None
    if data is None:
        return RedirectResponse("/trades?notice=already", status_code=303)
    if data.get("edit_id") is not None:
        return _correction_token_page(request, token, data)
    try:
        store = Store.open_existing(request.app.state.cfg.db_path)
    except FileNotFoundError:
        return _form_page(request, mode="record", fields=data["fields"], errors=[NO_DB_MESSAGE], status=400)
    except sqlite3.Error as e:
        return _store_problem(request, data, token, e)
    try:
        trades.record(store, data["kind"], data["values"], _today())
    except ValueError as e:  # TradeError is a ValueError: a rule that stopped the save, nothing written
        return _form_page(request, mode="record", fields=data["fields"], errors=[_message(e)], status=400)
    except sqlite3.Error as e:
        return _store_problem(request, data, token, e)
    finally:
        store.close()
    log.info("web trade recorded: %s", data["kind"])
    return RedirectResponse("/trades?notice=recorded", status_code=303)


# ---------------------------------------------------------------- edit a buy

@router.get("/trades/edit/{edit_id}", response_class=HTMLResponse)
def edit_form(request: Request, edit_id: int):
    if not pages._authed(request):
        return RedirectResponse("/login", status_code=303)
    try:
        store = ReadOnlyStore.open(request.app.state.cfg.db_path)
        try:
            row = store.transaction(edit_id)
        finally:
            store.close()
    except sqlite3.Error:
        return _busy_page(request)
    if row is None or row["kind"] != "buy":
        return RedirectResponse("/trades?notice=not_editable", status_code=303)
    stored = trades.edit_values_from_row(row)
    fields = {k: ("" if v is None else str(v)) for k, v in stored.items()}
    for k in ("quantity", "price", "fee"):  # read back by the same number rules, unchanged (#176)
        fields[k] = trades.form_number(stored[k])
    return _form_page(request, mode="edit", fields=fields, errors=[], edit_id=edit_id, version=trades.version(row))


@router.post("/trades/edit/{edit_id}/review", response_class=HTMLResponse)
async def edit_review(request: Request, edit_id: int):
    if not pages._authed(request):
        return RedirectResponse("/login", status_code=303)
    fields = _fields(await request.form())
    version = fields.get("version", "")
    if not _csrf_ok(request, fields.get("csrf")):
        return _form_page(request, mode="edit", fields=fields, errors=[CSRF_MESSAGE], status=400,
                          edit_id=edit_id, version=version)
    try:
        rows = _read_rows(request)
        splits = _read_splits(request)
    except sqlite3.Error:
        return _busy_page(request)
    row = next((r for r in rows if r["id"] == edit_id), None)
    if row is None or row["kind"] != "buy":
        return RedirectResponse("/trades?notice=not_editable", status_code=303)
    if version != trades.version(row):
        return _form_page(request, mode="edit", fields=fields, rows=rows, splits=splits, edit_id=edit_id,
                          version=trades.version(row), status=400,
                          errors=[i18n._("This trade changed or was removed after the form was opened. "
                                         "Nothing was saved.")])
    values, errors = trades.parse(fields, "buy", _today(), {}, edit=True)
    if not errors:
        errors = trades.problems(rows, values, "buy", edit_id, splits=splits)
    if errors:
        return _form_page(request, mode="edit", fields=fields, rows=rows, splits=splits, edit_id=edit_id,
                          version=version, errors=[_message(e) for e in errors], status=400)
    asset = trades.candidate(values, "buy", rows, edit_id)["asset"]
    old = trades.edit_values_from_row(row)
    old["total"] = trades.total_of(old, "buy", row.get("asset") or "stock")
    data = {"kind": "buy", "values": values, "fields": fields, "edit_id": edit_id, "version": version,
            "preview": trades.preview_edit(rows, edit_id, values, splits),
            "total": trades.total_of(values, "buy", asset), "old": old}
    token = _pending(request).put(data)
    return _review_page(request, data=data, token=token)


@router.post("/trades/edit/{edit_id}/save", response_class=HTMLResponse)
async def edit_save(request: Request, edit_id: int):
    if not pages._authed(request):
        return RedirectResponse("/login", status_code=303)
    fields = _fields(await request.form())
    if not _csrf_ok(request, fields.get("csrf")):
        return _form_page(request, mode="edit", fields={}, errors=[CSRF_MESSAGE], status=400, edit_id=edit_id)
    token = fields.get("token", "")
    data = _pending(request).take(token) if token else None
    if data is None or data.get("edit_id") != edit_id:
        return RedirectResponse("/trades?notice=already", status_code=303)
    try:
        store = Store.open_existing(request.app.state.cfg.db_path)
    except FileNotFoundError:
        return _form_page(request, mode="edit", fields=data["fields"], errors=[NO_DB_MESSAGE], status=400,
                          edit_id=edit_id, version=data["version"])
    except sqlite3.Error as e:
        return _store_problem(request, data, token, e)
    try:
        trades.edit(store, edit_id, data["values"], data["version"])
    except ValueError as e:  # TradeError: a rule that stopped the save, nothing written
        return _form_page(request, mode="edit", fields=data["fields"], errors=[_message(e)], status=400,
                          edit_id=edit_id, version=data["version"])
    except sqlite3.Error as e:
        return _store_problem(request, data, token, e)
    finally:
        store.close()
    log.info("web trade corrected")
    return RedirectResponse("/trades?notice=edited", status_code=303)
