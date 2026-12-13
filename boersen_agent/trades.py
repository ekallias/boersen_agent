"""Buys and sales recorded or corrected from the web view (#69).

The web view checks each entry here, then writes through the same code as the command line:
`portfolio.record_trade` for a new trade and `Store.update_transaction` for a corrected buy. Each save runs
in one batch, so a trade and its price symbol are written together or not at all.

Rules (a rule that fails names its field; nothing is written):
- quantity: a finite number above 0; price and fee: finite, not negative (fee defaults to 0)
- date: YYYY-MM-DD, a real date, not in the future (defaults to today)
- ISIN (if given): 2 letters, 9 letters or digits, 1 digit, stored upper-case; symbol: no spaces
- cash rows (symbol CASH) cannot be entered here
- currency: 3 letters, and the same as the other trades of that security
- a sale may not exceed the holding on its date or later (checked over the whole timeline, for the
  security it was sold from and, on an edit, the one it is moved to)
- an edit only changes a buy; an edit form whose row changed since it was opened is refused
"""
from __future__ import annotations

import hashlib
import json
import math
import re
from datetime import date
from decimal import Decimal

from . import i18n, portfolio
from .portfolio import Holding, classify, holdings_from

ISIN_RE = re.compile(r"[A-Z]{2}[A-Z0-9]{9}[0-9]")
CURRENCY_RE = re.compile(r"[A-Z]{3}")
DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")
MAX_NAME = 80
MAX_SYMBOL = 30
TOL = 1e-9
TRADE_KINDS = ("initial", "buy", "sell")
VERSION_KEYS = ("id", "kind", "date", "isin", "symbol", "name", "quantity", "price", "currency", "fee", "asset")


class TradeError(ValueError):
    """A rule that stops the save. `field` names the form field the reason is about ("" for the whole trade)."""

    def __init__(self, field: str, reason: str):
        super().__init__(reason)
        self.field = field
        self.reason = reason


def key_of(row: dict) -> str | None:
    """The security key, as portfolio.holdings uses it: the ISIN, else the symbol."""
    return row.get("isin") or row.get("symbol")


def version(row: dict) -> str:
    """A fingerprint of one trade row. An edit form carries it; a changed row makes the save refuse."""
    return hashlib.sha256(json.dumps([row.get(k) for k in VERSION_KEYS], default=str).encode()).hexdigest()


def _fmt(x: float) -> str:
    return f"{x:,.4f}".rstrip("0").rstrip(".")


# ---------------------------------------------------------------- entry parsing

def _text(form: dict, name: str, label: str, limit: int, *, required: bool = True) -> str:
    value = (form.get(name) or "").strip()
    if not value:
        if required:
            raise TradeError(name, f"{label} is required.")
        return ""
    if len(value) > limit:
        raise TradeError(name, f"{label} must be at most {limit} characters.")
    if any(ord(c) < 32 or ord(c) == 127 for c in value):
        raise TradeError(name, f"{label} must not contain control characters.")
    return value


# Ambiguous (refused, #176): one separator and exactly three digits after 1 to 3 digits (1,000  1.234  12.345)
AMBIGUOUS_RE = re.compile(r"[+-]?[1-9]\d{0,2}[.,]\d{3}")
# Dots as thousands separators in groups of three, with an optional decimal comma (1.234,56  1.234.567)
GROUPED_RE = re.compile(r"[+-]?[1-9]\d{0,2}(?:\.\d{3})+(?:,\d+)?")


def _number(form: dict, name: str, label: str, *, default: float | None = None) -> float:
    raw = (form.get(name) or "").strip()
    if not raw:
        if default is not None:
            return default
        raise TradeError(name, f"{label} is required.")
    value = _read_number(raw, name, label)
    if not math.isfinite(value):
        raise TradeError(name, f"{label} must be a finite number.")
    return value


def _read_number(raw: str, name: str, label: str) -> float:
    """A typed number, read the same way for every field and in both languages (#176).

    A decimal comma is `12,5`; a dot alone is a decimal point (`12.5`, `1.2340`). A dot is a thousands
    separator only in groups of three with a decimal comma or a second dot (`1.234,56`, `1.234.567`).
    One separator and exactly three digits (`1,000`, `1.234`) is refused as ambiguous. Anything else
    that is not a plain number (`1,234.56`, `1,234,567`, `12.5,3`) is refused.
    """
    if AMBIGUOUS_RE.fullmatch(raw):
        raise TradeError(name, _ambiguous_reason(raw))
    dots, commas = raw.count("."), raw.count(",")
    if dots and (commas or dots > 1):
        if not GROUPED_RE.fullmatch(raw):
            raise TradeError(name, f"{label} must be a number.")
        text = raw.replace(".", "").replace(",", ".")
    elif commas:
        if commas > 1:
            raise TradeError(name, f"{label} must be a number.")
        text = raw.replace(",", ".")
    else:
        text = raw
    try:
        return float(text)
    except ValueError:
        raise TradeError(name, f"{label} must be a number.") from None


def _ambiguous_reason(raw: str) -> str:
    """Names the typed value and both readings the field accepts: the large number, and the decimal."""
    sign = raw[0] if raw[0] in "+-" else ""
    integer, digits = re.split(r"[.,]", raw.lstrip("+-"))
    large = f"{sign}{integer}{digits}"
    decimal = sign + (integer if digits == "000" else f"{integer}.{digits}0")
    if i18n.is_de():
        decimal = decimal.replace(".", ",")
    return i18n._("{typed} is ambiguous. Write {large} for the large number, or {decimal} for the decimal.").format(
        typed=raw, large=large, decimal=decimal)


def form_number(value: float) -> str:
    """A stored number as the Edit form shows it (#176): plain digits with no thousands separator, a decimal
    comma in German, and a three-digit decimal part gets a zero, so the form never shows an ambiguous value.
    The shortest round-trip digits are kept, so an unchanged save stores the same number (10.0 stays 10.0)."""
    text = format(Decimal(repr(float(value))), "f")
    if "." in text and len(text.split(".")[1]) == 3:
        text += "0"
    return text.replace(".", ",") if i18n.is_de() else text


def _isin(form: dict) -> str | None:
    raw = (form.get("isin") or "").strip().upper()
    if not raw:
        return None
    if not ISIN_RE.fullmatch(raw):
        raise TradeError("isin", "ISIN must be 12 characters: 2 letters, 9 letters or digits, then 1 digit.")
    return raw


def _symbol(form: dict) -> str | None:
    raw = (form.get("symbol") or "").strip()
    if not raw:
        return None
    if len(raw) > MAX_SYMBOL or any(c.isspace() or ord(c) < 32 for c in raw):
        raise TradeError("symbol", f"Symbol must be at most {MAX_SYMBOL} characters, with no spaces.")
    return raw


def _currency(form: dict, held: Holding | None) -> str:
    raw = (form.get("currency") or "").strip().upper()
    if not CURRENCY_RE.fullmatch(raw):
        raise TradeError("currency", "Currency must be 3 letters, such as EUR.")
    if held is not None and raw != held.currency:
        raise TradeError("currency", f"This holding is recorded in {held.currency}; the trade must be in {held.currency}.")
    return raw


def _date(form: dict, today: date) -> str:
    raw = (form.get("date") or "").strip()
    if not raw:
        return today.isoformat()
    if not DATE_RE.fullmatch(raw):
        raise TradeError("date", "Date must be YYYY-MM-DD.")
    try:
        day = date.fromisoformat(raw)
    except ValueError:
        raise TradeError("date", "Date is not a real calendar date.") from None
    if day > today:
        raise TradeError("date", "Date is in the future.")
    return day.isoformat()


def parse(form: dict, kind: str, today: date, held: dict[str, Holding], *, edit: bool = False) -> tuple[dict, list[TradeError]]:
    """The entry as values, or the list of reasons it is refused. Nothing is written here.

    A sale, or a buy of a holding already held, takes the holding's ISIN, symbol and name. An edit always
    takes the fields shown on its form. `held` maps each holding's key to its Holding.
    """
    values: dict = {}
    errors: list[TradeError] = []
    if kind not in ("buy", "sell"):  # an altered request: a reason in the list, like every other rule (#182)
        errors.append(TradeError("", "Choose Buy or Sell."))

    def take(name: str, fn) -> None:
        try:
            values[name] = fn()
        except TradeError as e:
            errors.append(e)

    picked: Holding | None = None
    if not edit:
        security = (form.get("security") or "").strip()
        if kind == "sell" or security != "new":
            picked = held.get(security)
            if picked is None:
                errors.append(TradeError("security", "Pick a holding you own." if kind == "sell"
                                         else "Pick a holding, or choose a new security."))
    values["held"] = picked is not None
    if picked is not None:
        values.update(isin=picked.isin, symbol=picked.symbol, name=picked.name, security=picked.key)
    else:
        values["security"] = "new"
        take("isin", lambda: _isin(form))
        take("symbol", lambda: _symbol(form))
        take("name", lambda: _text(form, "name", "Name", MAX_NAME))
        bad = {e.field for e in errors}
        if not values.get("isin") and not values.get("symbol") and not {"isin", "symbol"} & bad:
            errors.append(TradeError("symbol", "Enter an ISIN or a symbol."))
        if (values.get("symbol") or "").upper() == "CASH":
            errors.append(TradeError("symbol", "Cash rows cannot be entered here."))
    take("quantity", lambda: _quantity(form))
    take("price", lambda: _non_negative(form, "price", "Price"))
    take("fee", lambda: _non_negative(form, "fee", "Fee", default=0.0))
    take("currency", lambda: _currency(form, picked))
    take("date", lambda: _date(form, today))
    return values, errors


def _quantity(form: dict) -> float:
    value = _number(form, "quantity", "Quantity")
    if value <= 0:
        raise TradeError("quantity", "Quantity must be above 0.")
    return value


def _non_negative(form: dict, name: str, label: str, *, default: float | None = None) -> float:
    value = _number(form, name, label, default=default)
    if value < 0:
        raise TradeError(name, f"{label} cannot be negative.")
    return value


# ---------------------------------------------------------------- rules over the whole timeline

def check_currency(values: dict, rows: list[dict], *, exclude_id: int | None = None) -> None:
    key = values.get("isin") or values.get("symbol")
    others = {t["currency"] for t in rows if t["kind"] in TRADE_KINDS and key_of(t) == key and t["id"] != exclude_id}
    if others and others != {values["currency"]}:
        raise TradeError("currency", f"The other trades of this security are in {', '.join(sorted(others))}; "
                                     f"this one must be too.")


def check_timeline(rows: list[dict], keys: set[str] | None = None, splits: list[dict] = ()) -> None:
    """Every sale must be covered by the holding on its date, with the recorded splits applied (#168).
    `rows` are all trades; `keys` limits the check to those securities."""
    trades_ = [t for t in rows if t["kind"] in TRADE_KINDS and (keys is None or key_of(t) in keys)]
    mine = [s for s in splits if any(portfolio.same_security(key_of(t), t["isin"], t["symbol"], s) for t in trades_)]
    found = portfolio.sale_problems(trades_, mine)
    if found:
        raise TradeError("quantity", f"The {found[0]}.")


def _new_id(rows: list[dict]) -> int:
    return max((r["id"] for r in rows), default=0) + 1


def candidate(values: dict, kind: str, rows: list[dict], row_id: int | None = None) -> dict:
    """The trade as it would be stored: a new row, or the edited row `row_id`."""
    rid = _new_id(rows) if row_id is None else row_id
    return _row_from(values, kind, rows, rid, _asset_for(values, rows, exclude_id=row_id))


def problems(rows: list[dict], values: dict, kind: str, row_id: int | None = None,
             splits: list[dict] = ()) -> list[TradeError]:
    """Currency and sale checks for an entry, without writing. Empty when the entry may be saved."""
    found: list[TradeError] = []
    new = candidate(values, kind, rows, row_id)
    try:
        check_currency(values, rows, exclude_id=row_id)
    except TradeError as e:
        found.append(e)
    old = next((r for r in rows if r["id"] == row_id), None) if row_id is not None else None
    working = [r for r in rows if r["id"] != row_id] + [new]
    keys = {key_of(new)} | ({key_of(old)} if old is not None else set())
    try:
        check_timeline(working, keys, splits)
    except TradeError as e:
        found.append(e)
    return found


def _asset_for(values: dict, rows: list[dict], exclude_id: int | None = None) -> str:
    key = values.get("isin") or values.get("symbol")
    for t in rows:
        if t["id"] != exclude_id and t["kind"] in TRADE_KINDS and key_of(t) == key:
            return t.get("asset") or "stock"
    return classify(values.get("name") or "", values.get("isin"), values.get("symbol"))


def _row_from(values: dict, kind: str, rows: list[dict], row_id: int, asset: str) -> dict:
    return {"id": row_id, "kind": kind, "date": values["date"], "isin": values.get("isin"),
            "symbol": values.get("symbol"), "name": values.get("name"), "quantity": values["quantity"],
            "price": values["price"], "currency": values["currency"], "fee": values["fee"], "asset": asset}


# ---------------------------------------------------------------- previews (no writes)

def preview_record(rows: list[dict], values: dict, kind: str, splits: list[dict] = ()) -> dict:
    """What the holding and cash look like after recording the entry (with the recorded splits applied)."""
    new = candidate(values, kind, rows)
    before = holdings_from(sorted(rows, key=lambda r: (r["date"], r["id"])), splits)
    after = holdings_from(sorted(rows + [new], key=lambda r: (r["date"], r["id"])), splits)
    return _summary(values, before, after, kind)


def preview_edit(rows: list[dict], row_id: int, values: dict, splits: list[dict] = ()) -> dict:
    """Old and new holding and cash for a corrected buy (with the recorded splits applied)."""
    old = next(r for r in rows if r["id"] == row_id)
    new_row = candidate(values, "buy", rows, row_id)
    changed = [new_row if r["id"] == row_id else r for r in rows]
    before = holdings_from(sorted(rows, key=lambda r: (r["date"], r["id"])), splits)
    after = holdings_from(sorted(changed, key=lambda r: (r["date"], r["id"])), splits)
    summary = _summary(values, before, after, "buy", key_before=key_of(old))
    return summary


def unit_for(asset: str) -> float:
    """Bond prices are in percent of nominal, so one unit of a bond costs 0.01 times its price (as portfolio)."""
    return 0.01 if asset == "bond" else 1.0


def total_of(values: dict, kind: str, asset: str) -> float:
    """What the trade moves in cash: quantity times price in the asset's unit, plus the fee for a buy, less it for a sale."""
    gross = values["quantity"] * values["price"] * unit_for(asset)
    return gross + values["fee"] if kind == "buy" else gross - values["fee"]


def already_held(rows: list[dict], values: dict) -> bool:
    """True when the entry's ISIN or symbol is already on a stored trade (the holding then keeps its price symbol)."""
    isin, symbol = values.get("isin"), values.get("symbol")
    return any(t["kind"] in TRADE_KINDS and ((isin and t.get("isin") == isin) or (symbol and t.get("symbol") == symbol))
               for t in rows)


def _find(holdings: list[Holding], key: str | None):
    return next((h for h in holdings if key is not None and h.key == key), None)


def _cash(holdings: list[Holding], currency: str):
    h = next((x for x in holdings if x.is_cash and x.currency == currency), None)
    return h.quantity if h is not None else None


def _summary(values: dict, before: list[Holding], after: list[Holding], kind: str, key_before: str | None = None) -> dict:
    key_after = values.get("isin") or values.get("symbol")
    b = _find(before, key_before or key_after)
    a = _find(after, key_after)
    return {
        "before": {"quantity": b.quantity if b else 0.0, "avg_price": b.avg_price if b else 0.0,
                   "cash": _cash(before, values["currency"])},
        "after": {"quantity": a.quantity if a else 0.0, "avg_price": a.avg_price if a else 0.0,
                  "cash": _cash(after, values["currency"])},
        "kind": kind,
    }


# ---------------------------------------------------------------- writes

def record(store, kind: str, values: dict, today: date) -> None:
    """Record the entry through portfolio.record_trade. The checks run inside the same write lock as the insert."""
    with store.batch():
        rows = store.transactions()
        found = problems(rows, values, kind, splits=store.splits())
        if found:
            raise found[0]
        keep_symbol = values["held"] or already_held(rows, values)
        portfolio.record_trade(store, kind, values["quantity"], values["price"], values["currency"], today,
                               isin=values.get("isin"), symbol=values.get("symbol"), name=values.get("name"),
                               fee=values["fee"], when=values["date"], set_price_symbol=not keep_symbol)


def edit(store, row_id: int, values: dict, expected_version: str) -> None:
    """Correct one buy in one batch. Refuses when the row changed since the form was opened."""
    with store.batch():
        rows = store.transactions()
        row = next((r for r in rows if r["id"] == row_id), None)
        if row is None or row["kind"] != "buy":
            raise TradeError("", "Only recorded buys can be changed.")
        if version(row) != expected_version:
            raise TradeError("", "This trade changed or was removed after the form was opened. Nothing was saved.")
        found = problems(rows, values, "buy", row_id, splits=store.splits())
        if found:
            raise found[0]
        asset = _asset_for(values, rows, exclude_id=row_id)
        identity_changed = (row.get("isin"), row.get("symbol")) != (values.get("isin"), values.get("symbol"))
        # Moving the buy onto an ISIN another row already holds keeps that holding's stored price symbol (#69).
        moves_onto_held = row.get("isin") != values.get("isin") and already_held(
            [r for r in rows if r["id"] != row_id], {"isin": values.get("isin"), "symbol": None})
        store.update_transaction(row_id, date=values["date"], isin=values.get("isin"), symbol=values.get("symbol"),
                                 name=values.get("name"), quantity=values["quantity"], price=values["price"],
                                 currency=values["currency"], fee=values["fee"], asset=asset)
        if identity_changed and values.get("isin") and values.get("symbol") and not moves_onto_held:
            store.set_symbol(values["isin"], values["symbol"], values.get("name"), values["currency"], "user", True)


def edit_values_from_row(row: dict) -> dict:
    """The form's starting values for a stored buy."""
    return {"date": row["date"], "isin": row.get("isin") or "", "symbol": row.get("symbol") or "",
            "name": row.get("name") or "", "quantity": row["quantity"], "price": row["price"],
            "currency": row["currency"], "fee": row["fee"]}
