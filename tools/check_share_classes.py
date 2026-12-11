"""Read-only check for wrong share-class matches in the stored data (issue #63, follow-up of #39).

    python3 tools/check_share_classes.py --db <path to agent.db>

Looks for an ordinary share and a preference share of the same company (the same name key once the
preference token "vz" is removed) that the stored data has mixed up:

  R1  stock list:   a suggestion's name and the stock-list row it was matched to (detail.universe.name)
                    differ in share class.
  R2  Dispo list:   a holding with a newsletter recommendation whose key is not an ISIN in dispo, while
                    dispo has the same company in the other share class.
  R3  shared symbol: one market symbol is stored for a preference name and for an ordinary name of the
                    same company (symbols, name_symbols, transactions, suggestions, snapshots).

Every finding is "possible": a name without a class marker counts as ordinary, so the owner judges it.
The database is opened read-only (SQLite mode=ro) and is never written. Output goes to the terminal only.
Exit codes: 0 no findings, 1 findings, 2 the check could not read everything (or the file is missing).
"""
import argparse
import json
import sqlite3
import sys
from collections import Counter
from pathlib import Path
from urllib.parse import quote

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from boersen_agent.newsletter import is_preference, name_key  # noqa: E402

EXIT_OK, EXIT_FINDINGS, EXIT_UNREADABLE = 0, 1, 2
RULES = ("R1", "R2", "R3")
RULE_TITLES = {"R1": "stock list match", "R2": "holding in dispo", "R3": "shared market symbol"}
ORDINARY, PREFERENCE = "ordinary", "preference"


def share_class(name: str) -> str:
    return PREFERENCE if is_preference(name) else ORDINARY


def company(name: str) -> str:
    """The name key without the preference token: the same company in either share class."""
    return " ".join(t for t in name_key(name).split() if t != "vz")


def open_readonly(path: Path) -> sqlite3.Connection:
    # Percent-encode the whole path (as web/store_ro.py database_ok), so that '#', '?' or '%' cannot change it.
    uri = "file:" + quote(str(path.resolve()), safe="/") + "?mode=ro"
    db = sqlite3.connect(uri, uri=True)
    db.row_factory = sqlite3.Row
    return db


def load_detail(text, table: str, unreadable: Counter):
    """A stored JSON object, or None when it cannot be read (counted, never skipped silently)."""
    if not text:
        return {}
    try:
        value = json.loads(text)
    except (TypeError, ValueError):
        value = None
    if not isinstance(value, dict):
        unreadable[table] += 1
        return None
    return value


def fetch(db, table: str, sql: str, errors: list[str]) -> list[dict]:
    try:
        return [dict(r) for r in db.execute(sql)]
    except sqlite3.Error as e:
        errors.append(f"{table}: {e}")
        return []


def bad_type(value) -> bool:
    """A stored value that is present but not text (a number or a list where a name should be)."""
    return value is not None and not isinstance(value, str)


class Findings:
    """Distinct findings: the same ordered pair of names found again in another run is one finding with more
    sources. The direction matters: "A matched to B" and "B matched to A" are two findings."""

    def __init__(self):
        self.items: dict[tuple, dict] = {}

    def add(self, rule: str, names: list[tuple[str, str]], source: str) -> None:
        key = (rule, tuple(names))
        item = self.items.setdefault(key, {"rule": rule, "names": names, "sources": []})
        if source not in item["sources"]:
            item["sources"].append(source)

    def sorted_items(self) -> list[dict]:
        return sorted(self.items.values(), key=lambda i: (i["rule"], [n for n, _ in i["names"]]))


def check(db: sqlite3.Connection) -> tuple[Findings, Counter, list[str]]:
    findings, unreadable, errors = Findings(), Counter(), []

    suggestions = fetch(db, "suggestions",
                        "SELECT run_date, scope, key, name, detail FROM suggestions", errors)
    dispo = fetch(db, "dispo", "SELECT issue_key, isin, name FROM dispo", errors)
    symbols = fetch(db, "symbols", "SELECT isin, name, symbol FROM symbols", errors)
    name_symbols = fetch(db, "name_symbols", "SELECT name_key, name, symbol FROM name_symbols", errors)
    transactions = fetch(db, "transactions",
                         "SELECT date, name, symbol FROM transactions", errors)
    snapshots = fetch(db, "snapshots", "SELECT date, detail FROM snapshots", errors)

    # Suggestions: R1 and R2 need the detail; R3 uses detail.symbol.
    dispo_isins = {r["isin"] for r in dispo if r.get("isin")}
    dispo_by_company: dict[str, list[dict]] = {}
    for r in dispo:
        if bad_type(r.get("name")):
            unreadable["dispo"] += 1
            continue
        if r.get("name") and company(r["name"]):
            dispo_by_company.setdefault(company(r["name"]), []).append(r)

    occurrences: dict[str, list[tuple[str, str]]] = {}  # symbol -> [(name, source)]

    def note_symbol(symbol, name, source, table):
        if bad_type(symbol) or bad_type(name):
            unreadable[table] += 1
            return
        if symbol and name and symbol.strip():
            occurrences.setdefault(symbol.strip().upper(), []).append((name, source))

    for r in suggestions:
        detail = load_detail(r["detail"], "suggestions", unreadable)
        if detail is None or not r["name"]:
            continue
        universe = detail.get("universe")
        uni_name = universe.get("name") if isinstance(universe, dict) else None
        if not isinstance(universe, (dict, type(None))) or bad_type(uni_name) or bad_type(r["name"]):
            unreadable["suggestions"] += 1
            continue
        source = f"suggestions {r['run_date']} {r['scope']}"
        # R1: stock-list match of another share class.
        if uni_name and company(r["name"]) and company(r["name"]) == company(uni_name) \
                and share_class(r["name"]) != share_class(uni_name):
            findings.add("R1", [(r["name"], share_class(r["name"])), (uni_name, share_class(uni_name))], source)
        # R2: a holding with a recommendation, not matched by ISIN to dispo, while dispo has the other class.
        if detail.get("in_portfolio") and detail.get("newsletter_rec") and r["key"] not in dispo_isins:
            for d in dispo_by_company.get(company(r["name"]), []):
                if share_class(d["name"]) != share_class(r["name"]):
                    names = [(r["name"], share_class(r["name"])), (d["name"], share_class(d["name"]))]
                    findings.add("R2", names, source)
                    findings.add("R2", names, f"dispo {d['issue_key']}")
        # R3 input.
        note_symbol(detail.get("symbol"), r["name"], source, "suggestions")

    for r in symbols:
        note_symbol(r.get("symbol"), r.get("name"), f"symbols {r['isin']}", "symbols")
    for r in name_symbols:
        note_symbol(r.get("symbol"), r.get("name") or r.get("name_key"), "name_symbols", "name_symbols")
    for r in transactions:
        note_symbol(r.get("symbol"), r.get("name"), f"transactions {r['date']}", "transactions")
    for r in snapshots:
        detail = load_detail(r["detail"], "snapshots", unreadable)
        if detail is None:
            continue
        rows = detail.get("rows")
        if rows is None:
            continue
        if not isinstance(rows, list):
            unreadable["snapshots"] += 1
            continue
        for row in rows:
            if not isinstance(row, dict):
                unreadable["snapshots"] += 1
                continue
            note_symbol(row.get("symbol"), row.get("name"), f"snapshots {r['date']}", "snapshots")

    # R3: one symbol, two share classes of one company.
    for symbol, entries in occurrences.items():
        by_company: dict[str, dict] = {}
        for name, source in entries:
            comp = company(name)
            if not comp:
                continue
            slot = by_company.setdefault(comp, {"names": {}, "sources": []})
            slot["names"].setdefault(name, share_class(name))
            if source not in slot["sources"]:
                slot["sources"].append(source)
        for slot in by_company.values():
            classes = set(slot["names"].values())
            if classes == {ORDINARY, PREFERENCE}:
                names = sorted(slot["names"].items())
                for source in slot["sources"]:
                    findings.add("R3", names, f"{source} (symbol {symbol})")

    return findings, unreadable, errors


def describe(item: dict) -> str:
    names = item["names"]
    if item["rule"] == "R1":
        return f'"{names[0][0]}" ({names[0][1]}) matched to stock list "{names[1][0]}" ({names[1][1]})'
    if item["rule"] == "R2":
        return f'holding "{names[0][0]}" ({names[0][1]}), dispo has "{names[1][0]}" ({names[1][1]})'
    return "same symbol for " + " and ".join(f'"{n}" ({c})' for n, c in names)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="Read-only check for wrong share-class matches in stored data (issue #63).")
    parser.add_argument("--db", required=True, type=Path,
                        help="SQLite database to check; required, opened read-only, never written")
    args = parser.parse_args(argv)

    try:
        exists = args.db.is_file()
    except OSError:
        exists = False
    if not exists:
        print(f"No database file at {args.db}. Nothing was read or created.")
        return EXIT_UNREADABLE
    try:
        db = open_readonly(args.db)
        db.execute("PRAGMA schema_version").fetchone()
    except sqlite3.Error as e:
        print(f"Cannot read {args.db} as a SQLite database ({e}). Nothing was changed.")
        return EXIT_UNREADABLE
    try:
        findings, unreadable, errors = check(db)
    finally:
        db.close()

    for item in findings.sorted_items():
        print(f"[{item['rule']}] {RULE_TITLES[item['rule']]}: {describe(item)}")
        print(f"      seen in: {'; '.join(item['sources'])}")
    for error in errors:
        print(f"Could not read a table: {error}")
    for table, count in sorted(unreadable.items()):
        print(f"Could not read {count} stored row(s) in {table} (broken or wrong type); they were not checked.")
    counts = Counter(item["rule"] for item in findings.sorted_items())
    print(f"Findings per rule: " + ", ".join(f"{rule} {counts.get(rule, 0)}" for rule in RULES))

    if errors or unreadable:
        return EXIT_UNREADABLE
    return EXIT_FINDINGS if findings.items else EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
