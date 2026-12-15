"""What changed since the last brief (#204). One rule for the Overview page, the daily brief and its e-mail.

A pure module: plain dicts in, items out. It reads no database and knows no language; the adapters in
web/api.py and brief.py read the runs and the texts come from changes_text.py. Nothing is stored.

An item is {kind, key, name, from, to, confidence_from, confidence_to, delta_eur}; the fields that do not apply to
its kind are absent:
    sell_new, sell_cleared, action   key, name, from, to      (the shown action: the AI call of that run, else the rules value)
    confidence                       key, name, confidence_from, confidence_to   (same action, 10 points or more)
    safety                           key, name (the row's label), from, to   (regime states 1, 0, -1)
    value                            key, name, delta_eur     (the three largest changes in EUR between two snapshots)
"""
from __future__ import annotations

KINDS = ("sell_new", "sell_cleared", "action", "confidence", "safety", "value")
CONFIDENCE_STEP = 10      # points the shown confidence must move to be reported
VALUE_ITEMS = 3           # value items at most
PAGE_ITEMS = 8            # lines on the Overview page
BRIEF_ITEMS = 3           # items in the brief line and the e-mail line
SELL = "SELL"


def _action_items(before: dict, after: dict) -> list[dict]:
    """Holdings present in both runs. before/after: key -> {name, action, confidence}."""
    out = []
    for key in before.keys() & after.keys():
        old, new = before[key], after[key]
        a0, a1 = old.get("action"), new.get("action")
        name = new.get("name") or old.get("name") or key
        if a0 and a1 and a0 != a1:
            kind = "sell_new" if a1 == SELL else "sell_cleared" if a0 == SELL else "action"
            out.append({"kind": kind, "key": key, "name": name, "from": a0, "to": a1})
        elif a0 and a0 == a1:
            c0, c1 = old.get("confidence"), new.get("confidence")
            if _num(c0) and _num(c1) and abs(c1 - c0) >= CONFIDENCE_STEP:
                out.append({"kind": "confidence", "key": key, "name": name,
                            "confidence_from": c0, "confidence_to": c1})
    return out


def _num(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _safety_items(before: list[dict], after: list[dict]) -> list[dict]:
    """A regime row whose state differs between the two runs. Both states must be known (1, 0 or -1)."""
    old = {r["key"]: r for r in before or [] if r.get("key") is not None}
    out = []
    for row in after or []:
        prev = old.get(row.get("key"))
        if prev is None:
            continue
        s0, s1 = prev.get("now"), row.get("now")
        if s0 in (1, 0, -1) and s1 in (1, 0, -1) and not isinstance(s0, bool) and not isinstance(s1, bool) \
                and s0 != s1:
            out.append({"kind": "safety", "key": str(row["key"]), "name": row.get("label") or str(row["key"]),
                        "from": s0, "to": s1})
    return out


def _positions(rows: list[dict] | None) -> dict[str, dict]:
    """Position rows by ISIN, else by name. Cash is not a position. A name is matched case-insensitively."""
    out: dict[str, dict] = {}
    for r in rows or []:
        if not isinstance(r, dict) or r.get("cash"):
            continue
        ident = r.get("isin") or (r.get("name") or "").casefold()
        if ident:
            out.setdefault(ident, r)
    return out


def _value_items(before: list[dict] | None, after: list[dict] | None) -> list[dict]:
    """The positions with the largest absolute change in EUR. before/after are the position rows of the two
    snapshots, or None for a snapshot with an unknown total (then there are none)."""
    if before is None or after is None:
        return []
    old, new = _positions(before), _positions(after)
    out = []
    for ident in old.keys() & new.keys():
        v0, v1 = old[ident].get("value_eur"), new[ident].get("value_eur")
        if not _num(v0) or not _num(v1):
            continue
        delta = round(v1 - v0, 2)
        if delta == 0:
            continue
        row = new[ident]
        out.append({"kind": "value", "key": str(row.get("key") or ident), "name": row.get("name") or str(ident),
                    "delta_eur": delta})
    out.sort(key=lambda i: (-abs(i["delta_eur"]), i["name"].casefold()))
    return out[:VALUE_ITEMS]


def compute(calls_before: dict | None, calls_after: dict | None,
            regime_before: list[dict] | None = None, regime_after: list[dict] | None = None,
            rows_before: list[dict] | None = None, rows_after: list[dict] | None = None) -> list[dict]:
    """All changes, in the order sell_new, sell_cleared, action, confidence, safety, value.

    calls_*: held securities of one daily run, key -> {name, action, confidence} with the shown (picked) values;
    None for a run with no suggestions.
    regime_*: rows {key, label, now} of one run's chart inputs.
    rows_*: the position rows of a snapshot ({key, name, isin?, value_eur, cash?}), or None when the snapshot is
    missing or its total is unknown."""
    if calls_before is None or calls_after is None:  # no earlier run with suggestions: nothing to compare
        return []
    items = _action_items(calls_before, calls_after) + _safety_items(regime_before, regime_after) \
        + _value_items(rows_before, rows_after)
    order = {k: i for i, k in enumerate(KINDS)}
    items.sort(key=lambda i: (order[i["kind"]], -abs(i.get("delta_eur", 0)), i["name"].casefold(), i["key"]))
    return items


def limit(items: list[dict], n: int) -> tuple[list[dict], int]:
    """The first n items and how many were cut."""
    return items[:n], max(len(items) - n, 0)
