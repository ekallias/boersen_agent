"""SQLite state: newsletter issues, price cache, symbol map, portfolio transactions, suggestions."""
from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import quote

SCHEMA = """
CREATE TABLE IF NOT EXISTS issues (
    issue_key TEXT PRIMARY KEY,         -- '2026-22'
    issue_date TEXT NOT NULL,           -- ISO date printed in the issue
    doc_id INTEGER,                     -- paperless document id
    ingested_at TEXT NOT NULL,
    dashboard TEXT NOT NULL,            -- JSON
    depot TEXT,                         -- JSON (cash/stock split, index level)
    warnings TEXT NOT NULL              -- JSON list
);
CREATE TABLE IF NOT EXISTS seen_docs (doc_id INTEGER PRIMARY KEY, issue_key TEXT, note TEXT);
CREATE TABLE IF NOT EXISTS dispo (
    issue_key TEXT, isin TEXT, name TEXT, list TEXT, sector TEXT, rec_date TEXT,
    rec_price REAL, price_today REAL, kgv REAL, stop_9m REAL, rec TEXT,
    PRIMARY KEY (issue_key, isin)
);
CREATE TABLE IF NOT EXISTS universe (
    issue_key TEXT, list TEXT, list_rank INTEGER, name TEXT, rs REAL, ht TEXT, kuv REAL, kbv REAL
);
CREATE INDEX IF NOT EXISTS universe_issue ON universe(issue_key);
CREATE TABLE IF NOT EXISTS sectors (issue_key TEXT, name TEXT, rs REAL, kuv REAL, kbv REAL);
CREATE TABLE IF NOT EXISTS calls (issue_key TEXT, kind TEXT, name TEXT);
CREATE TABLE IF NOT EXISTS symbols (
    isin TEXT PRIMARY KEY, name TEXT, symbol TEXT NOT NULL, currency TEXT,
    source TEXT NOT NULL,               -- 'user' | 'lookup'
    verified INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS name_symbols (
    name_key TEXT PRIMARY KEY, name TEXT, symbol TEXT NOT NULL, source TEXT NOT NULL,
    verified INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS prices (
    series TEXT, date TEXT, close REAL, PRIMARY KEY (series, date)
);
CREATE TABLE IF NOT EXISTS fetch_log (series TEXT PRIMARY KEY, fetched_on TEXT);
CREATE TABLE IF NOT EXISTS price_status (                  -- why a series has no price data (#154)
    series TEXT PRIMARY KEY,            -- 'yahoo:SYMBOL', or 'nosymbol:<ISIN or name key>'
    reason TEXT NOT NULL,               -- 'no symbol set' | 'provider returned no data' | 'provider error: ...'
    checked TEXT NOT NULL,              -- ISO date of the last try
    accepted INTEGER NOT NULL DEFAULT 0 -- 1: the owner accepted it; never retried
);
CREATE TABLE IF NOT EXISTS watchlist (                     -- stocks added by hand: watchlist add (#154)
    isin TEXT PRIMARY KEY, symbol TEXT NOT NULL, name TEXT, added_on TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS history_drops (                 -- history drop: ISIN, or 'name:<name key>' (#154)
    ident TEXT PRIMARY KEY, dropped_on TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS quote_currency (series TEXT PRIMARY KEY, currency TEXT);  -- '' = unknown
CREATE TABLE IF NOT EXISTS transactions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    date TEXT NOT NULL, kind TEXT NOT NULL,  -- initial | buy | sell | cash
    isin TEXT, symbol TEXT, name TEXT, quantity REAL NOT NULL, price REAL NOT NULL,
    currency TEXT NOT NULL, fee REAL NOT NULL DEFAULT 0, note TEXT,
    asset TEXT NOT NULL DEFAULT 'stock'     -- stock | fund | bond | cash
);
CREATE TABLE IF NOT EXISTS snapshots (date TEXT PRIMARY KEY, total_eur REAL, detail TEXT);
CREATE TABLE IF NOT EXISTS analyses (
    run_date TEXT, scope TEXT, model TEXT, data TEXT, usage TEXT, created_at TEXT,
    PRIMARY KEY (run_date, scope)
);
CREATE TABLE IF NOT EXISTS suggestions (
    run_date TEXT, scope TEXT, key TEXT, name TEXT, action TEXT, confidence INTEGER, detail TEXT,
    PRIMARY KEY (run_date, scope, key)
);
CREATE TABLE IF NOT EXISTS chart_inputs (
    run_date TEXT, scope TEXT,          -- as in suggestions: 'daily' | 'issue:<issue_key>'
    kind TEXT, key TEXT,                -- see chart_data.KINDS
    position INTEGER NOT NULL,          -- order within the kind
    data TEXT NOT NULL,                 -- JSON
    PRIMARY KEY (run_date, scope, kind, key)
);
CREATE TABLE IF NOT EXISTS runs (               -- one row per run or finish attempt (#83); no error text
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    command TEXT NOT NULL,                      -- 'run' | 'finish'
    started_at TEXT NOT NULL,                   -- local wall-clock, isoformat(timespec="seconds")
    finished_at TEXT NOT NULL,
    ok INTEGER NOT NULL                         -- 1 finished, 0 raised an error
);
CREATE TABLE IF NOT EXISTS splits (                -- recorded stock splits (#168); trades stay as they were
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    isin TEXT, symbol TEXT, name TEXT,
    ratio_new REAL NOT NULL, ratio_old REAL NOT NULL,  -- 10:1 = 10 new shares for 1 old
    date TEXT NOT NULL,                         -- first trading day on the new scale
    recorded TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS split_findings (        -- suspected unrecorded splits (#168), stored by the daily run
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    series TEXT NOT NULL,                       -- the price series, as PriceFlags.series
    isin TEXT, symbol TEXT, name TEXT,
    date TEXT NOT NULL,                         -- first close on the new scale
    ratio REAL NOT NULL,                        -- old price / new price (10 for a 10:1 split, 0.1 for 1:10)
    source TEXT NOT NULL,                       -- 'jump' | 'refetch'
    found TEXT NOT NULL,
    dismissed TEXT,                             -- set by `portfolio split --dismiss --apply`
    UNIQUE (series, date)
);
"""


def issue_analysis_of(store, run_date: str, issue_key: str) -> dict | None:
    """The AI analysis an issue shows on a date (#179). Its own row (scope `issue:<key>`) when it has one. Otherwise
    the old single-issue row (scope `issue`), but only when this issue is the one issue with suggestions on that
    date; on a shared date with no own row there is none. Works for Store and ReadOnlyStore."""
    own = store.analysis(run_date, f"issue:{issue_key}")
    if own is not None:
        return own
    if store.issue_scopes_on(run_date) == [f"issue:{issue_key}"]:
        return store.analysis(run_date, "issue")
    return None


class Store:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)
        cols = {r[1] for r in self.db.execute("PRAGMA table_info(transactions)")}
        if "asset" not in cols:  # databases created before v0.1.1
            self.db.execute("ALTER TABLE transactions ADD COLUMN asset TEXT NOT NULL DEFAULT 'stock'")
            self.db.commit()
        self._copy_old_issue_analyses()
        self._batching = False

    def _copy_old_issue_analyses(self) -> None:
        """Copy each old single-issue analysis (scope `issue`, one per date) to its issue's own row (#179).

        Only for a date with exactly one issue that has suggestions. INSERT OR IGNORE: an own row is never
        overwritten and the copy adds nothing on the next opening. No old row is changed or deleted. Runs when the
        database is opened for writing; the read-only web view cannot copy, so it uses issue_analysis_of's fallback."""
        self.db.execute(
            "INSERT OR IGNORE INTO analyses (run_date, scope, model, data, usage, created_at) "
            "SELECT a.run_date, s.scope, a.model, a.data, a.usage, a.created_at FROM analyses a "
            "JOIN (SELECT run_date, MIN(scope) AS scope FROM suggestions WHERE scope LIKE 'issue:%' "
            "GROUP BY run_date HAVING COUNT(DISTINCT scope) = 1) s ON s.run_date = a.run_date "
            "WHERE a.scope = 'issue'")
        self.db.commit()

    @classmethod
    def open_existing(cls, path: Path, timeout: float = 2.0) -> "Store":
        """Open a database that already exists for writing (the web trade form, #69).

        Never creates the file or the schema: a missing file raises FileNotFoundError. A database another
        process holds locked raises sqlite3.OperationalError after `timeout` seconds.
        """
        path = Path(path)
        if not path.is_file():
            raise FileNotFoundError(str(path))
        uri = "file:" + quote(str(path.resolve()), safe="/") + "?mode=rw"
        store = cls.__new__(cls)
        store.db = sqlite3.connect(uri, uri=True, timeout=timeout)
        store.db.row_factory = sqlite3.Row
        store._batching = False
        if "transactions" not in {r[0] for r in store.db.execute("SELECT name FROM sqlite_master WHERE type='table'")}:
            store.db.close()
            raise sqlite3.DatabaseError("the database has no transactions table")
        return store

    def close(self) -> None:
        self.db.close()

    @contextmanager
    def _write(self):
        """One write. Inside batch() the writes wait for the batch's single commit."""
        if self._batching:
            yield
        else:
            with self.db:
                yield

    @contextmanager
    def batch(self):
        """Several writes that commit together or not at all. Takes the write lock at once (BEGIN IMMEDIATE)."""
        self.db.execute("BEGIN IMMEDIATE")
        self._batching = True
        try:
            yield
        except BaseException:
            self.db.rollback()
            raise
        else:
            self.db.commit()
        finally:
            self._batching = False

    # ---------------------------------------------------------------- issues
    def has_doc(self, doc_id: int) -> bool:
        return self.db.execute("SELECT 1 FROM seen_docs WHERE doc_id=?", (doc_id,)).fetchone() is not None

    def mark_doc(self, doc_id: int, issue_key: str | None, note: str) -> None:
        self.db.execute("INSERT OR REPLACE INTO seen_docs VALUES (?,?,?)", (doc_id, issue_key, note))
        self.db.commit()

    def has_issue(self, issue_key: str) -> bool:
        return self.db.execute("SELECT 1 FROM issues WHERE issue_key=?", (issue_key,)).fetchone() is not None

    def save_issue(self, issue, doc_id: int | None, now: str) -> None:
        k = issue.key
        with self.db:
            for t in ("issues", "dispo", "universe", "sectors", "calls"):
                self.db.execute(f"DELETE FROM {t} WHERE issue_key=?", (k,))
            self.db.execute(
                "INSERT INTO issues VALUES (?,?,?,?,?,?,?)",
                (k, issue.date, doc_id, now, json.dumps(issue.dashboard, ensure_ascii=False),
                 json.dumps(issue.depot, ensure_ascii=False), json.dumps(issue.warnings, ensure_ascii=False)))
            self.db.executemany(
                "INSERT OR REPLACE INTO dispo VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                [(k, d["isin"], d["name"], d["list"], d["sector"], d["rec_date"], d["rec_price"],
                  d["price_today"], d["kgv"], d["stop_9m"], d["rec"]) for d in issue.dispo])
            self.db.executemany(
                "INSERT INTO universe VALUES (?,?,?,?,?,?,?,?)",
                [(k, u["list"], u["list_rank"], u["name"], u["rs"], u["ht"], u["kuv"], u["kbv"])
                 for u in issue.universe])
            self.db.executemany("INSERT INTO sectors VALUES (?,?,?,?,?)",
                                [(k, s["name"], s["rs"], s["kuv"], s["kbv"]) for s in issue.sectors])
            self.db.executemany("INSERT INTO calls VALUES (?,?,?)",
                                [(k, kind, n) for kind, names in issue.calls.items() for n in names])

    def issue_keys(self) -> list[str]:
        return [r[0] for r in self.db.execute("SELECT issue_key FROM issues ORDER BY issue_date")]

    def latest_issue(self, before: str | None = None):
        q = "SELECT * FROM issues"
        args: tuple = ()
        if before:
            q += " WHERE issue_date < ?"
            args = (before,)
        r = self.db.execute(q + " ORDER BY issue_date DESC LIMIT 1", args).fetchone()
        return dict(r) if r else None

    def rows(self, table: str, issue_key: str) -> list[dict]:
        return [dict(r) for r in self.db.execute(f"SELECT * FROM {table} WHERE issue_key=?", (issue_key,))]

    # ---------------------------------------------------------------- prices
    def save_prices(self, series: str, points: list[tuple[str, float]], fetched_on: str) -> None:
        with self.db:
            self.db.executemany("INSERT OR REPLACE INTO prices VALUES (?,?,?)",
                                [(series, d, c) for d, c in points])
            self.db.execute("INSERT OR REPLACE INTO fetch_log VALUES (?,?)", (series, fetched_on))

    def replace_prices(self, series: str, points: list[tuple[str, float]], fetched_on: str) -> None:
        """Replace every stored close of one series in one transaction (#162: a full re-fetch after a split)."""
        with self.db:
            self.db.execute("DELETE FROM prices WHERE series=?", (series,))
            self.db.executemany("INSERT INTO prices VALUES (?,?,?)", [(series, d, c) for d, c in points])
            self.db.execute("INSERT OR REPLACE INTO fetch_log VALUES (?,?)", (series, fetched_on))

    def price_series(self) -> list[str]:
        return [r[0] for r in self.db.execute("SELECT DISTINCT series FROM prices ORDER BY series")]

    def prices(self, series: str, start: str | None = None) -> list[tuple[str, float]]:
        q, args = "SELECT date, close FROM prices WHERE series=?", [series]
        if start:
            q += " AND date >= ?"
            args.append(start)
        return [(r[0], r[1]) for r in self.db.execute(q + " ORDER BY date", args)]

    def quote_currency(self, series: str) -> str | None:
        r = self.db.execute("SELECT currency FROM quote_currency WHERE series=?", (series,)).fetchone()
        return None if r is None else (r[0] or None)

    def save_quote_currency(self, series: str, currency: str | None) -> None:
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO quote_currency VALUES (?,?)", (series, currency or ""))

    def fetched_on(self, series: str) -> str | None:
        r = self.db.execute("SELECT fetched_on FROM fetch_log WHERE series=?", (series,)).fetchone()
        return r[0] if r else None

    # ---------------------------------------------------------------- history backfill and no-data list (#154)
    def price_status_rows(self) -> dict[str, dict]:
        return {r["series"]: dict(r) for r in self.db.execute("SELECT * FROM price_status")}

    def price_status_set(self, series: str, reason: str, checked: str) -> None:
        """Record why a series has no price data. An accepted row keeps its accepted flag."""
        with self._write():
            self.db.execute(
                "INSERT INTO price_status (series, reason, checked, accepted) VALUES (?,?,?,0) "
                "ON CONFLICT(series) DO UPDATE SET reason=excluded.reason, checked=excluded.checked",
                (series, reason, checked))

    def price_status_clear(self, series: str) -> None:
        with self._write():
            self.db.execute("DELETE FROM price_status WHERE series=?", (series,))

    def price_status_accept(self, series: str, reason: str, checked: str) -> None:
        with self._write():
            self.db.execute(
                "INSERT INTO price_status (series, reason, checked, accepted) VALUES (?,?,?,1) "
                "ON CONFLICT(series) DO UPDATE SET accepted=1",
                (series, reason, checked))

    def price_status_accepted(self, series: str) -> bool:
        r = self.db.execute("SELECT accepted FROM price_status WHERE series=?", (series,)).fetchone()
        return bool(r and r[0])

    def price_status_prune(self, keep: set[str]) -> None:
        """Drop the rows of series that are no longer on the backfill list or in the portfolio."""
        stale = [r[0] for r in self.db.execute("SELECT series FROM price_status") if r[0] not in keep]
        with self._write():
            self.db.executemany("DELETE FROM price_status WHERE series=?", [(s,) for s in stale])

    def watchlist_add(self, isin: str, symbol: str, name: str | None, added_on: str) -> None:
        with self._write():
            self.db.execute("INSERT OR REPLACE INTO watchlist VALUES (?,?,?,?)", (isin, symbol, name, added_on))

    def watchlist(self) -> list[dict]:
        return [dict(r) for r in self.db.execute("SELECT * FROM watchlist ORDER BY isin")]

    def history_drops(self) -> set[str]:
        return {r[0] for r in self.db.execute("SELECT ident FROM history_drops")}

    def history_drop(self, ident: str, dropped_on: str) -> None:
        with self._write():
            self.db.execute("INSERT OR REPLACE INTO history_drops VALUES (?,?)", (ident, dropped_on))

    # ---------------------------------------------------------------- symbols
    def symbol_for_isin(self, isin: str):
        r = self.db.execute("SELECT * FROM symbols WHERE isin=?", (isin,)).fetchone()
        return dict(r) if r else None

    def set_symbol(self, isin: str, symbol: str, name: str | None, currency: str | None,
                   source: str, verified: bool) -> None:
        with self._write():
            self.db.execute("INSERT OR REPLACE INTO symbols VALUES (?,?,?,?,?,?)",
                            (isin, name, symbol, currency, source, int(verified)))

    def symbol_for_name(self, name_key: str):
        r = self.db.execute("SELECT * FROM name_symbols WHERE name_key=?", (name_key,)).fetchone()
        return dict(r) if r else None

    def set_name_symbol(self, name_key: str, name: str, symbol: str, source: str, verified: bool) -> None:
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO name_symbols VALUES (?,?,?,?,?)",
                            (name_key, name, symbol, source, int(verified)))

    # ---------------------------------------------------------------- portfolio
    def add_transaction(self, **t) -> None:
        with self._write():
            self.db.execute(
                "INSERT INTO transactions (date, kind, isin, symbol, name, quantity, price, currency, fee, note, asset)"
                " VALUES (:date,:kind,:isin,:symbol,:name,:quantity,:price,:currency,:fee,:note,:asset)",
                {"fee": 0.0, "note": None, "isin": None, "symbol": None, "name": None, "asset": "stock", **t})

    def transactions(self) -> list[dict]:
        return [dict(r) for r in self.db.execute("SELECT * FROM transactions ORDER BY date, id")]

    def transaction(self, transaction_id: int) -> dict | None:
        r = self.db.execute("SELECT * FROM transactions WHERE id=?", (transaction_id,)).fetchone()
        return dict(r) if r else None

    # ---------------------------------------------------------------- stock splits (#168)
    def add_split(self, **s) -> int:
        with self._write():
            cur = self.db.execute(
                "INSERT INTO splits (isin, symbol, name, ratio_new, ratio_old, date, recorded)"
                " VALUES (:isin,:symbol,:name,:ratio_new,:ratio_old,:date,:recorded)",
                {"isin": None, "symbol": None, "name": None, **s})
            return cur.lastrowid

    def splits(self) -> list[dict]:
        return self._rows_or_empty("SELECT * FROM splits ORDER BY date, id")

    def _rows_or_empty(self, sql: str) -> list[dict]:
        """Rows of a split table; [] when an older agent.db has no such table yet, so a web save still works (#168)."""
        try:
            return [dict(r) for r in self.db.execute(sql)]
        except sqlite3.OperationalError as e:
            if "no such table" in str(e):
                return []
            raise

    def split(self, split_id: int) -> dict | None:
        r = self.db.execute("SELECT * FROM splits WHERE id=?", (split_id,)).fetchone()
        return dict(r) if r else None

    def remove_split(self, split_id: int) -> None:
        with self._write():
            self.db.execute("DELETE FROM splits WHERE id=?", (split_id,))

    def add_split_finding(self, **f) -> bool:
        """Store a suspected split once per series and date. Returns True when a new row was written."""
        with self._write():
            cur = self.db.execute(
                "INSERT OR IGNORE INTO split_findings (series, isin, symbol, name, date, ratio, source, found)"
                " VALUES (:series,:isin,:symbol,:name,:date,:ratio,:source,:found)",
                {"isin": None, "symbol": None, "name": None, **f})
            return cur.rowcount == 1

    def split_findings(self) -> list[dict]:
        return self._rows_or_empty("SELECT * FROM split_findings ORDER BY date, id")

    def split_finding(self, finding_id: int) -> dict | None:
        r = self.db.execute("SELECT * FROM split_findings WHERE id=?", (finding_id,)).fetchone()
        return dict(r) if r else None

    def dismiss_split_finding(self, finding_id: int, when: str) -> None:
        with self._write():
            self.db.execute("UPDATE split_findings SET dismissed=? WHERE id=?", (when, finding_id))

    def update_transaction(self, transaction_id: int, **fields) -> None:
        """Change the given columns of one transaction row (the web edit of a buy, #69)."""
        allowed = {"date", "isin", "symbol", "name", "quantity", "price", "currency", "fee", "asset"}
        if set(fields) - allowed:
            raise ValueError(f"not editable: {sorted(set(fields) - allowed)}")
        assign = ", ".join(f"{k}=:{k}" for k in fields)
        with self._write():
            self.db.execute(f"UPDATE transactions SET {assign} WHERE id=:id", {**fields, "id": transaction_id})

    def save_snapshot(self, date: str, total_eur: float | None, detail: dict) -> None:
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO snapshots VALUES (?,?,?)",
                            (date, total_eur, json.dumps(detail, ensure_ascii=False)))

    # ---------------------------------------------------------------- AI analyses
    def save_analysis(self, run_date: str, scope: str, analysis, created_at: str) -> None:
        with self.db:
            self._write_analysis(run_date, scope, analysis, created_at)

    def _write_analysis(self, run_date: str, scope: str, analysis, created_at: str) -> None:
        self.db.execute("INSERT OR REPLACE INTO analyses VALUES (?,?,?,?,?,?)",
                        (run_date, scope, analysis.model, json.dumps(analysis.data, ensure_ascii=False),
                         json.dumps(analysis.usage), created_at))

    def last_analysis(self, before: str | None = None) -> dict | None:
        q, args = "SELECT data FROM analyses", ()
        if before:
            q, args = q + " WHERE run_date < ?", (before,)
        r = self.db.execute(q + " ORDER BY run_date DESC, created_at DESC LIMIT 1", args).fetchone()
        return json.loads(r[0]) if r else None

    def snapshots(self) -> list[tuple[str, float]]:
        return [(r[0], r[1]) for r in self.db.execute("SELECT date, total_eur FROM snapshots ORDER BY date")]

    # ---------------------------------------------------------------- suggestions
    def save_suggestions(self, run_date: str, scope: str, items: list[dict]) -> None:
        with self.db:
            self._write_suggestions(run_date, scope, items)

    def _write_suggestions(self, run_date: str, scope: str, items: list[dict]) -> None:
        self.db.execute("DELETE FROM suggestions WHERE run_date=? AND scope=?", (run_date, scope))
        self.db.executemany(
            "INSERT INTO suggestions VALUES (?,?,?,?,?,?,?)",
            [(run_date, scope, s["key"], s["name"], s["action"], s["confidence"],
              json.dumps(s, ensure_ascii=False, default=str)) for s in items])

    def save_issue_run(self, run_date: str, scope: str, analysis, created_at: str, items: list[dict]) -> None:
        """One issue run's suggestions and its AI analysis (None when the run has none), in one transaction
        (issue #87). The analysis is stored under the issue's own scope, `issue:<key>` (#179), so an issue run replaces
        only its own row. A run stopped part-way leaves neither, so no other issue can pick up a half-written one."""
        with self.db:
            self._write_suggestions(run_date, scope, items)
            if analysis is not None:
                self._write_analysis(run_date, scope, analysis, created_at)

    def previous_suggestions(self, scope: str, before: str) -> dict[str, dict]:
        r = self.db.execute("SELECT MAX(run_date) FROM suggestions WHERE scope=? AND run_date < ?",
                            (scope, before)).fetchone()
        if not r or not r[0]:
            return {}
        return {row["key"]: dict(row) for row in self.db.execute(
            "SELECT * FROM suggestions WHERE scope=? AND run_date=?", (scope, r[0]))}

    def previous_daily_run(self, before: str) -> str | None:
        """The latest daily run date before `before`: a date with suggestions or an analysis (#204)."""
        return self.db.execute(
            "SELECT MAX(d) FROM (SELECT run_date AS d FROM suggestions WHERE scope='daily' AND run_date < ? "
            "UNION SELECT run_date FROM analyses WHERE scope='daily' AND run_date < ?)", (before, before)).fetchone()[0]

    def suggestion_details(self, run_date: str, scope: str) -> list[dict]:
        """One run's suggestions as saved (Suggestion.as_dict), in the order they were saved."""
        return [json.loads(r[0]) for r in self.db.execute(
            "SELECT detail FROM suggestions WHERE run_date=? AND scope=? ORDER BY rowid", (run_date, scope))]

    def latest_suggestion_run(self, scope: str) -> str | None:
        return self.db.execute("SELECT MAX(run_date) FROM suggestions WHERE scope=?", (scope,)).fetchone()[0]

    def issue_scopes_on(self, run_date: str) -> list[str]:
        """The issue scopes that have suggestions on this date (a shared date has two or more)."""
        return [r[0] for r in self.db.execute(
            "SELECT DISTINCT scope FROM suggestions WHERE run_date=? AND scope LIKE 'issue:%'", (run_date,))]

    def analysis(self, run_date: str, scope: str) -> dict | None:
        r = self.db.execute("SELECT model, data, created_at FROM analyses WHERE run_date=? AND scope=?",
                            (run_date, scope)).fetchone()
        return None if r is None else {"model": r[0], "data": json.loads(r[1]), "created_at": r[2]}

    def issue_analysis(self, run_date: str, issue_key: str) -> dict | None:
        """The analysis an issue shows on a date (see issue_analysis_of, #179)."""
        return issue_analysis_of(self, run_date, issue_key)

    def snapshot_rows(self, date: str) -> list[dict]:
        r = self.db.execute("SELECT detail FROM snapshots WHERE date=?", (date,)).fetchone()
        return json.loads(r[0]).get("rows") or [] if r and r[0] else []

    # ---------------------------------------------------------------- chart inputs
    def save_chart_inputs(self, run_date: str, scope: str, items: list[dict]) -> None:
        """Replace one run's chart inputs. Each item: {kind, key, data}; order within a kind is kept."""
        counts: dict[str, int] = {}
        rows = []
        for it in items:
            pos = counts.get(it["kind"], 0)
            counts[it["kind"]] = pos + 1
            rows.append((run_date, scope, it["kind"], str(it["key"]), pos,
                         json.dumps(it["data"], ensure_ascii=False, default=str)))
        with self.db:
            self.db.execute("DELETE FROM chart_inputs WHERE run_date=? AND scope=?", (run_date, scope))
            self.db.executemany("INSERT OR REPLACE INTO chart_inputs VALUES (?,?,?,?,?,?)", rows)

    def chart_inputs(self, run_date: str, scope: str) -> list[dict]:
        out = []
        for r in self.db.execute("SELECT kind, key, position, data FROM chart_inputs "
                                 "WHERE run_date=? AND scope=? ORDER BY kind, position", (run_date, scope)):
            out.append({"kind": r[0], "key": r[1], "position": r[2], "data": json.loads(r[3])})
        return out

    def chart_runs(self) -> list[tuple[str, str]]:
        return [(r[0], r[1]) for r in self.db.execute(
            "SELECT DISTINCT run_date, scope FROM chart_inputs ORDER BY run_date DESC, scope")]

    # ---------------------------------------------------------------- run records (#83)
    def record_run(self, command: str, started_at: str, finished_at: str, ok: bool) -> None:
        """Record one run or finish attempt. The caller decides what a failure is and never stores error text."""
        with self._write():
            self.db.execute("INSERT INTO runs (command, started_at, finished_at, ok) VALUES (?,?,?,?)",
                            (command, started_at, finished_at, int(ok)))
