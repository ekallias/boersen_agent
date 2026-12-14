"""The stock view (#30): every stock of the latest ingested newsletter issue, from the Dispo list and the RS
(relative strength) list. Newsletter data, read-only, no guessing.

The calculated relative strength (#161) is the one value from stored prices: rules.relative_strength on the stored
closes of the stock's series, from the pipeline's start date (Market.start), with the rs_months rule. It is shown only
on the stock page and in GET /api/stocks/{key} as calculated_rs; it is never in the stock list and never replaces or
ranks against the newsletter's RS. Reads only, no provider call.

Matching: a Dispo stock is joined to an RS row only when its full name (ignoring case and extra spaces)
matches exactly one Dispo row and exactly one RS row. name_key is not used here: it merges 'Henkel' and
'Henkel Vz' (bug #39). Anything else stays as separate entries.

Keys: the ISIN for a Dispo stock. An RS row has no ISIN, so its key is built from its list and full name.

ISIN of an RS-only stock (#159): the ISIN of the one `symbols` row whose name matches exactly (fold). It is only for
showing and searching the stock and for the links to its stored call and security page. It never changes the key,
and the price series (chart, price warning, calculated RS) use the key, not this ISIN. name_symbols is not used.
"""
from __future__ import annotations

import hashlib
import json
from collections import Counter
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from .. import i18n
from ..names import nice_name
from ..rules import relative_strength
from . import formats
from .store_ro import PriceFlags, ReadOnlyStore

BERLIN = ZoneInfo("Europe/Berlin")
RS_PRICE_MAX_AGE_DAYS = 10  # the newest stored close may be this old at most; an older one gives no value (#161)
REASON_SHORT_HISTORY = "short_history"  # no symbol, no closes, or too little history for the median
REASON_OLD_PRICE = "old_price"  # the newest stored close is more than RS_PRICE_MAX_AGE_DAYS old


def fold(name: str | None) -> str:
    """Exact-name comparison: case and runs of spaces ignored, nothing else."""
    return " ".join((name or "").split()).casefold()


def rs_key(list_name: str, name: str) -> str:
    digest = hashlib.sha256(f"{list_name}\n{fold(name)}".encode("utf-8")).hexdigest()[:16]
    return f"rs-{digest}"


def _entries(store: ReadOnlyStore, issue_key: str) -> list[dict]:
    """One entry per stock: a Dispo row (with its unique RS match, if any) or an RS row no Dispo row claims.
    An RS-only entry gets the ISIN of its one exact-name symbols row (#159); its key is unchanged."""
    dispo = store.dispo_rows(issue_key)
    rs = store.universe_rows(issue_key)
    dispo_count = Counter(fold(d["name"]) for d in dispo)
    rs_index: dict[str, list[int]] = {}
    for i, u in enumerate(rs):
        rs_index.setdefault(fold(u["name"]), []).append(i)
    symbol_isins: dict[str, list[str]] = {}
    for s in store.symbol_names():
        symbol_isins.setdefault(fold(s["name"]), []).append(s["isin"])

    out: list[dict] = []
    used: set[int] = set()
    seen_keys: set[str] = set()
    for d in dispo:
        f = fold(d["name"])
        idx = rs_index.get(f, [])
        match = rs[idx[0]] if dispo_count[f] == 1 and len(idx) == 1 else None
        if match is not None:
            used.add(idx[0])
        seen_keys.add(d["isin"])
        out.append({"key": d["isin"], "name": d["name"], "isin": d["isin"], "sector": d["sector"] or None,
                    "lists": [d["list"]] + ([match["list"]] if match else []),
                    "dispo": d, "rs": match})
    for i, u in enumerate(rs):
        if i in used:
            continue
        key = rs_key(u["list"], u["name"])
        if key in seen_keys:  # same list and full name twice in one issue: keep both, tell them apart by rank
            key = f"{key}-{u['list_rank']}"
        seen_keys.add(key)
        found = symbol_isins.get(fold(u["name"]), [])
        out.append({"key": key, "name": u["name"], "isin": found[0] if len(found) == 1 else None,
                    "sector": None, "lists": [u["list"]], "dispo": None, "rs": u})
    return out


def _issue(store: ReadOnlyStore) -> dict | None:
    return store.latest_issue_summary()


def stocks_payload(store: ReadOnlyStore, q: str | None = None, list_name: str | None = None) -> dict:
    """The stocks of the latest issue, filtered by part of the name or ISIN (q) and by a newsletter list.
    Empty, with issue_key None, when there is no issue. No limit: every stock is returned."""
    iss = _issue(store)
    entries = _entries(store, iss["issue_key"]) if iss else []
    needle = fold(q)
    items = []
    for e in entries:
        if list_name and list_name not in e["lists"]:
            continue
        if needle and needle not in fold(e["name"]) and needle not in (e["isin"] or "").casefold():
            continue
        items.append({"key": e["key"], "name": nice_name(e["name"]), "isin": e["isin"],
                      "sector": i18n._(e["sector"]) if e["sector"] else None,
                      "lists": [i18n._(x) for x in e["lists"]]})
    items.sort(key=lambda i: (fold(i["name"]), i["key"]))
    all_lists = sorted({x for e in entries for x in e["lists"]})
    return {
        "issue_key": iss["issue_key"] if iss else None,
        "issue_date": iss["issue_date"] if iss else None,
        "q": q or "",
        "list": list_name or None,
        "list_options": [{"value": x, "label": i18n._(x)} for x in all_lists],
        "items": items,
    }


def newsletter_stock(store: ReadOnlyStore, isin: str | None, name: str | None) -> dict | None:
    """The stock of the latest issue that is this security (#95), for the security page's Newsletter data link.
    Same ISIN, else exact name (fold); only one candidate. Unsure (no name, two candidates) gives None."""
    iss = _issue(store)
    if iss is None:
        return None
    rows = _entries(store, iss["issue_key"])
    # A Dispo entry's key is its ISIN (#159): when an RS-only stock has the same ISIN, the Dispo entry wins.
    keys = {e["key"] for e in rows if isin and e["key"] == isin}
    if not keys and isin:
        keys = {e["key"] for e in rows if e["isin"] == isin}
    if not keys and name:
        keys = {e["key"] for e in rows if fold(nice_name(e["name"])) == fold(nice_name(name))}
    if len(keys) != 1:
        return None
    key = keys.pop()
    entry = next(e for e in rows if e["key"] == key)
    return {"key": key, "name": nice_name(entry["name"])}


def _call_link(refs: list[dict], isin: str | None, name: str) -> dict | None:
    """The stored call for the same stock: same ISIN, else exact name. Linked only when it is unambiguous."""
    if isin:
        keys = {r["key"] for r in refs if r["key"] == isin or r["isin"] == isin}
        if len(keys) == 1:
            key = keys.pop()
            return {"key": key, "name": next(r["name"] for r in refs if r["key"] == key)}
    keys = {r["key"] for r in refs if fold(r["name"]) == fold(name)}
    if len(keys) == 1:
        key = keys.pop()
        return {"key": key, "name": next(r["name"] for r in refs if r["key"] == key)}
    return None


def calculated_rs(store: ReadOnlyStore, flags: PriceFlags, name: str, isin: str | None, rs_months: int,
                  today: date) -> dict:
    """The relative strength calculated from the stored closes (#161): { value, as_of, symbol, reason }.

    The closes are the stock's stored series from flags.start (the pipeline's Market.start), oldest first, and the
    value is rules.relative_strength on them, unchanged. value is None exactly when reason is set: REASON_SHORT_HISTORY
    (no symbol, no closes, or too little history) or REASON_OLD_PRICE (newest close older than RS_PRICE_MAX_AGE_DAYS).
    as_of is the date of the newest stored close (None without closes); symbol is None without a stored symbol.
    Read-only: no provider call."""
    series = flags.series(name, isin)
    symbol = None if series.startswith("nosymbol:") else series.partition(":")[2]
    closes = store.price_closes(series)  # oldest first, no NULL closes
    out = {"value": None, "as_of": closes[-1][0] if closes else None, "symbol": symbol, "reason": None}
    if not closes:
        out["reason"] = REASON_SHORT_HISTORY
    elif date.fromisoformat(closes[-1][0]) < today - timedelta(days=RS_PRICE_MAX_AGE_DAYS):
        out["reason"] = REASON_OLD_PRICE
    else:
        window = [(day, close) for day, close in closes if day >= flags.start.isoformat()]
        value = relative_strength(window, rs_months)
        if value is None:
            out["reason"] = REASON_SHORT_HISTORY
        else:
            out["value"] = value
    return out


def calculated_rs_text(c: dict, rs_months: int) -> str:
    """The muted note under the newsletter RS on the stock page (#161), in the report language."""
    if c["reason"] == REASON_OLD_PRICE:
        return i18n._("Calculated: no recent price.")
    if c["reason"] == REASON_SHORT_HISTORY:
        return i18n._("Calculated: not enough price history.")
    return i18n._("Calculated: {value} ({symbol}, close of {date}, price ÷ {months}-month median × 100)").format(
        value=formats.number(c["value"]), symbol=c["symbol"], date=formats.date_short(c["as_of"]), months=rs_months)


def stock_payload(store: ReadOnlyStore, key: str, cfg, today: date | None = None) -> dict | None:
    """One stock of the latest issue, with its Dispo and RS data and the calculated RS (#161). cfg gives the price
    provider, the history years and the rs_months rule; today defaults to the Berlin date. None when the key is not
    in that issue."""
    iss = _issue(store)
    if iss is None:
        return None
    entry = next((e for e in _entries(store, iss["issue_key"]) if e["key"] == key), None)
    if entry is None:
        return None
    d, rs = entry["dispo"], entry["rs"]
    name = entry["name"]
    today = today or datetime.now(BERLIN).date()
    flags = PriceFlags(store, cfg.provider, cfg.history_years, today)
    return {
        "key": key,
        "issue_key": iss["issue_key"],
        "issue_date": iss["issue_date"],
        "name": nice_name(name),
        "isin": entry["isin"],
        "dispo": None if d is None else {
            "list": i18n._(d["list"]), "sector": i18n._(d["sector"]) if d["sector"] else None,
            "rec": d["rec"], "rec_date": d["rec_date"], "rec_price": d["rec_price"],
            "price_in_issue": d["price_today"], "kgv": d["kgv"], "stop_9m": d["stop_9m"],
        },
        "universe": None if rs is None else {
            "list": i18n._(rs["list"]), "list_rank": rs["list_rank"], "rs": rs["rs"],
            "ht": rs["ht"] or None, "kuv": rs["kuv"], "kbv": rs["kbv"],
        },
        "call": _call_link(store.suggestion_refs(), entry["isin"], name),
        "calculated_rs": calculated_rs(store, flags, nice_name(name), key, cfg.rule("rs_months"), today),
    }
