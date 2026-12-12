"""The stock-to-market-symbol mapping, shared by the pipeline (agent.py) and the web view (#155).

A stock maps to a market symbol through the `symbols` table (by ISIN) first, then through the `name_symbols`
table (by name key). A name row is used only for the same share class (preference or ordinary), see
newsletter.is_preference. Only plain SELECTs here, so the read-only web connection can use the same rules.
Works on any sqlite3 connection whose rows can be read with dict(row).
"""
from __future__ import annotations

from .newsletter import is_preference, name_key


def isin_row(db, isin: str) -> dict | None:
    r = db.execute("SELECT * FROM symbols WHERE isin=?", (isin,)).fetchone()
    return dict(r) if r else None


def name_row(db, name: str) -> dict | None:
    """The name_symbols row of this name's key, whatever its share class."""
    r = db.execute("SELECT * FROM name_symbols WHERE name_key=?", (name_key(name),)).fetchone()
    return dict(r) if r else None


def same_share_class(row: dict | None, name: str) -> bool:
    """A row cached for the other share class (old rows keep the plain key) is never used. The stored name tells."""
    return row is not None and is_preference(row["name"] or "") == is_preference(name)


def stored_symbol(db, isin: str | None, name: str | None) -> tuple[str | None, bool]:
    """The stored symbol and whether it is verified: the ISIN row, else the same-class name row. No provider call."""
    if isin:
        row = isin_row(db, isin)
        if row:
            return row["symbol"], bool(row["verified"])
    if name:
        row = name_row(db, name)
        if same_share_class(row, name):
            return row["symbol"], bool(row["verified"])
    return None, False
