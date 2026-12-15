"""Read-only access to agent.db for the web view. Never writes.

If the database file does not exist yet, the view runs on an empty in-memory copy of the schema, so every
endpoint answers with its empty shape instead of failing (docs/api-contract.md, "Empty database").
"""
from __future__ import annotations

import json
import sqlite3
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import quote

from ..backfill import is_isin
from ..newsletter import name_key
from ..portfolio import open_findings
from ..splits import warning_text
from ..store import SCHEMA, issue_analysis_of
from ..symbols import stored_symbol

# A stock whose stored history starts this many days after Market.start is not flagged: a provider's first day is
# the first trading day on or after the start (the same 10-day allowance as Market.has_full_history, #154).
HISTORY_START_TOLERANCE_DAYS = 10
SHORT_HISTORY = "history does not reach back to the requested start"


def database_ok(path: Path) -> bool:
    """True only when agent.db exists and answers a real query. Never creates the file.

    A missing file, a folder, an unreadable file or a file that is not SQLite gives False. (sqlite3 opens
    a non-database file without error; only a query reveals it.)
    """
    try:
        path = Path(path)
        if not path.is_file():  # raises PermissionError in an unsearchable folder: handled below
            return False
        # Percent-encode the whole path so that '#', '?' or '%' in a folder or file name cannot change the target.
        uri = "file:" + quote(str(path.resolve()), safe="/") + "?mode=ro"
        db = sqlite3.connect(uri, uri=True)
        try:
            db.execute("PRAGMA schema_version").fetchone()
        finally:
            db.close()
        return True
    except (OSError, sqlite3.Error):
        return False


def _decode(row: dict | None, field: str = "data") -> dict | None:
    if row is not None and isinstance(row.get(field), str):
        row[field] = json.loads(row[field])
    return row


class ReadOnlyStore:
    def __init__(self, db: sqlite3.Connection):
        self.db = db
        self.db.row_factory = sqlite3.Row

    @classmethod
    def open(cls, path: Path) -> "ReadOnlyStore":
        path = Path(path)
        if path.is_file():
            return cls(sqlite3.connect(f"file:{path.resolve()}?mode=ro", uri=True, check_same_thread=False))
        mem = sqlite3.connect(":memory:", check_same_thread=False)
        mem.executescript(SCHEMA)
        return cls(mem)

    def close(self) -> None:
        self.db.close()

    def _rows(self, sql: str, args: tuple = ()) -> list[dict]:
        return [dict(r) for r in self.db.execute(sql, args)]

    def _one(self, sql: str, args: tuple = ()) -> dict | None:
        r = self.db.execute(sql, args).fetchone()
        return dict(r) if r else None

    # ---------------------------------------------------------------- trades (#69: read for the trade pages)
    def transactions(self) -> list[dict]:
        return self._rows("SELECT * FROM transactions ORDER BY date, id")

    def transaction(self, transaction_id: int) -> dict | None:
        return self._one("SELECT * FROM transactions WHERE id=?", (transaction_id,))

    # ---------------------------------------------------------------- symbol queue (#208)
    def unverified_symbols(self) -> list[dict]:
        """Every symbol row still marked unverified, from both tables. kind 'isin' (key = ISIN) or 'name'
        (key = name key, no ISIN). SELECT only."""
        return self._rows(
            "SELECT 'isin' AS kind, isin AS key, isin, name, symbol, source FROM symbols WHERE verified=0 "
            "UNION ALL SELECT 'name', name_key, NULL, name, symbol, source FROM name_symbols WHERE verified=0 "
            "ORDER BY name, key")

    # ---------------------------------------------------------------- run records (#83)
    def latest_run(self) -> dict | None:
        """The newest recorded run or finish attempt, or None when none is recorded. A database written before
        the runs table existed gives None too (no error): the notice simply does not show."""
        if self._one("SELECT 1 AS x FROM sqlite_master WHERE type='table' AND name='runs'") is None:
            return None
        return self._one("SELECT command, started_at, finished_at, ok FROM runs ORDER BY id DESC LIMIT 1")

    def successful_run_started_on(self, run_date: str) -> str | None:
        """Start time of the newest successful run or finish recorded on this date, None when there is none
        (or the database has no runs table). Used for the run time of a rules-only day (#177)."""
        if self._one("SELECT 1 AS x FROM sqlite_master WHERE type='table' AND name='runs'") is None:
            return None
        r = self._one("SELECT started_at FROM runs WHERE ok=1 AND started_at LIKE ? ORDER BY id DESC LIMIT 1",
                      (f"{run_date}%",))
        return r["started_at"] if r else None

    # ---------------------------------------------------------------- analyses
    def analysis(self, run_date: str, scope: str) -> dict | None:
        return _decode(self._one("SELECT run_date, scope, model, data, created_at FROM analyses "
                                 "WHERE run_date=? AND scope=?", (run_date, scope)))

    def issue_analysis(self, run_date: str, issue_key: str) -> dict | None:
        """The analysis an issue shows on a date: its own row, else the old row on a one-issue date (#179)."""
        return issue_analysis_of(self, run_date, issue_key)

    def issue_analysis_time_on(self, run_date: str) -> str | None:
        """The newest analysis time of any issue on this date (the sort time of a shared-date issue, #179)."""
        r = self._one("SELECT MAX(created_at) AS at FROM analyses WHERE run_date=? AND scope LIKE 'issue%'",
                      (run_date,))
        return r["at"] if r else None

    def analysis_runs(self, scope: str) -> list[dict]:
        return [_decode(r) for r in self._rows(
            "SELECT run_date, scope, model, data, created_at FROM analyses WHERE scope=? "
            "ORDER BY run_date DESC, created_at DESC", (scope,))]

    def latest_analysis(self, scope: str) -> dict | None:
        rows = self.analysis_runs(scope)
        return rows[0] if rows else None

    # ---------------------------------------------------------------- suggestions
    def suggestions(self, run_date: str, scope: str) -> list[dict]:
        out = []
        for r in self._rows("SELECT key, name, action, confidence, detail FROM suggestions "
                            "WHERE run_date=? AND scope=?", (run_date, scope)):
            r["detail"] = json.loads(r["detail"]) if r["detail"] else {}
            out.append(r)
        return out

    def issue_scopes_on(self, run_date: str) -> list[str]:
        """The issue scopes that have suggestions on this date (a shared date has two or more)."""
        return [r["scope"] for r in self._rows(
            "SELECT DISTINCT scope FROM suggestions WHERE run_date=? AND scope LIKE 'issue:%'", (run_date,))]

    def daily_suggestion_rows(self) -> list[dict]:
        """Every stored daily call (any date): run date, key and the stored action (#207, track record)."""
        return self._rows("SELECT run_date, key, action FROM suggestions WHERE scope='daily' "
                          "ORDER BY run_date, key")

    def suggestion_history(self, key: str) -> list[dict]:
        return self._rows("SELECT run_date, scope, action, confidence FROM suggestions WHERE key=? "
                          "ORDER BY run_date DESC, scope", (key,))

    def security_keys(self) -> set[str]:
        """The keys that have a security page (#95): a key with any stored call. Same rule as security_payload."""
        return {r["key"] for r in self._rows("SELECT DISTINCT key FROM suggestions")}

    def latest_suggestion_for(self, key: str) -> dict | None:
        r = self._one("SELECT run_date, scope, key, name, action, confidence, detail FROM suggestions "
                      "WHERE key=? ORDER BY run_date DESC, scope = 'daily' DESC LIMIT 1", (key,))
        if r:
            r["detail"] = json.loads(r["detail"]) if r["detail"] else {}
        return r

    def latest_suggestion_run(self, scope: str) -> str | None:
        r = self._one("SELECT MAX(run_date) AS d FROM suggestions WHERE scope=?", (scope,))
        return r["d"] if r else None

    def issue_suggestion_run(self, issue_key: str) -> str | None:
        return self.latest_suggestion_run(f"issue:{issue_key}")

    # ---------------------------------------------------------------- issues
    def issues(self, limit: int = 500) -> list[dict]:
        return self._rows("SELECT issue_key, issue_date, ingested_at FROM issues "
                          "ORDER BY issue_date DESC LIMIT ?", (limit,))

    def issue_dates(self) -> dict[str, str]:
        """The printed date of every ingested issue, by issue key: the archive dates newsletter reports by it (#180)."""
        return {r["issue_key"]: r["issue_date"] for r in self._rows("SELECT issue_key, issue_date FROM issues")}

    def daily_analysis_dates(self) -> set[str]:
        """The dates that have a stored daily analysis (one SELECT, the analysis JSON is not read): the archive links
        only these, because /daily/<date> needs one (#224)."""
        return {r["run_date"] for r in self._rows("SELECT run_date FROM analyses WHERE scope='daily'")}

    def issue(self, issue_key: str) -> dict | None:
        return self._one("SELECT issue_key, issue_date, ingested_at FROM issues WHERE issue_key=?", (issue_key,))

    def latest_issue_summary(self) -> dict | None:
        """The newest ingested issue (by its printed date), or None when there is none."""
        return self._one("SELECT issue_key, issue_date FROM issues ORDER BY issue_date DESC LIMIT 1")

    # ---------------------------------------------------------------- stocks (newsletter lists of one issue)
    def dispo_rows(self, issue_key: str) -> list[dict]:
        return self._rows("SELECT isin, name, list, sector, rec_date, rec_price, price_today, kgv, stop_9m, rec "
                          "FROM dispo WHERE issue_key=? ORDER BY rowid", (issue_key,))

    def universe_rows(self, issue_key: str) -> list[dict]:
        return self._rows("SELECT list, list_rank, name, rs, ht, kuv, kbv FROM universe WHERE issue_key=? "
                          "ORDER BY rowid", (issue_key,))

    def symbol_names(self) -> list[dict]:
        """The ISIN and name of every stored symbol row (#159), to find an RS-only stock's ISIN by exact name.
        name_symbols is not read: it has no ISIN. No table (an older agent.db): no rows."""
        if not self.has_table("symbols"):
            return []
        return self._rows("SELECT isin, name FROM symbols WHERE name IS NOT NULL ORDER BY isin")

    def previous_daily_run(self, before: str) -> str | None:
        """The latest daily run date before `before`: a date with suggestions or an analysis (#204)."""
        r = self._one("SELECT MAX(d) AS d FROM (SELECT run_date AS d FROM suggestions WHERE scope='daily' "
                      "AND run_date < ? UNION SELECT run_date FROM analyses WHERE scope='daily' AND run_date < ?)",
                      (before, before))
        return r["d"] if r else None

    def suggestion_refs(self) -> list[dict]:
        """Every stored call (any run) with its key, name and ISIN, for linking a stock page to /securities."""
        out = []
        for r in self._rows("SELECT DISTINCT key, name, detail FROM suggestions"):
            try:
                detail = json.loads(r["detail"]) if r["detail"] else {}
            except (TypeError, ValueError):
                detail = {}
            isin = detail.get("isin") if isinstance(detail, dict) else None
            out.append({"key": r["key"], "name": r["name"], "isin": isin})
        return out

    # ---------------------------------------------------------------- snapshots
    def snapshots(self) -> list[dict]:
        return self._rows("SELECT date, total_eur FROM snapshots ORDER BY date")

    def latest_snapshot(self) -> dict | None:
        return self._one("SELECT date, total_eur FROM snapshots ORDER BY date DESC LIMIT 1")

    def unpriced_snapshot_dates(self) -> set[str]:
        """Dates whose stored position rows include one with no EUR value (value_eur null), e.g. foreign
        cash without an exchange rate. The stored total of such a snapshot leaves that row out."""
        out = set()
        for r in self._rows("SELECT date, detail FROM snapshots WHERE detail IS NOT NULL"):
            try:
                data = json.loads(r["detail"])
            except (TypeError, ValueError):
                continue
            rows = data.get("rows") if isinstance(data, dict) else None
            if isinstance(rows, list) and any(isinstance(row, dict) and row.get("value_eur") is None
                                              for row in rows):
                out.add(r["date"])
        return out

    def snapshot_detail(self, date: str) -> dict:
        """The stored position rows of one day's snapshot; {} when there are none or they are unreadable."""
        row = self._one("SELECT detail FROM snapshots WHERE date=?", (date,))
        if not row or not row.get("detail"):
            return {}
        try:
            data = json.loads(row["detail"])
        except (TypeError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    # ---------------------------------------------------------------- chart inputs
    def chart_inputs(self, run_date: str, scope: str) -> list[dict]:
        out = []
        for r in self._rows("SELECT kind, key, position, data FROM chart_inputs "
                            "WHERE run_date=? AND scope=? ORDER BY kind, position", (run_date, scope)):
            out.append({"kind": r["kind"], "key": r["key"], "position": r["position"],
                        "data": json.loads(r["data"])})
        return out

    def has_chart_inputs(self, run_date: str, scope: str) -> bool:
        return self._one("SELECT 1 AS x FROM chart_inputs WHERE run_date=? AND scope=? LIMIT 1",
                         (run_date, scope)) is not None

    def latest_chart_run(self, scope: str) -> str | None:
        r = self._one("SELECT MAX(run_date) AS d FROM chart_inputs WHERE scope=?", (scope,))
        return r["d"] if r else None

    # ---------------------------------------------------------------- price data (#154 status, #155 flag)
    def has_table(self, name: str) -> bool:
        return self._one("SELECT 1 AS x FROM sqlite_master WHERE type='table' AND name=?", (name,)) is not None

    def price_status_reasons(self) -> dict[str, str]:
        """series -> reason for every series with a recorded reason (#154). {} when the table is missing."""
        if not self.has_table("price_status"):
            return {}
        return {r["series"]: r["reason"] for r in self._rows("SELECT series, reason FROM price_status")}

    def first_price_date(self, series: str) -> str | None:
        if not self.has_table("prices"):
            return None
        r = self._one("SELECT MIN(date) AS d FROM prices WHERE series=?", (series,))
        return r["d"] if r else None

    def price_closes(self, series: str) -> list[tuple[str, float]]:
        """Every stored close of a series as (date, close), oldest first (#160). Read-only. [] when the table is missing
        (an older agent.db)."""
        if not self.has_table("prices"):
            return []
        return [(r["date"], r["close"]) for r in
                self._rows("SELECT date, close FROM prices WHERE series=? AND close IS NOT NULL ORDER BY date",
                           (series,))]

    def prices(self, series: str) -> list[tuple[str, float]]:
        """The stored closes of one series as (date, close), oldest first (#206). A SELECT on the read-only
        connection: nothing is fetched or written. [] when the table is missing (an older agent.db)."""
        return self.price_closes(series)

    def split_records(self) -> list[dict]:
        """Recorded stock splits (#168). [] when the table is missing (an older agent.db)."""
        return self._rows("SELECT * FROM splits ORDER BY date, id") if self.has_table("splits") else []

    def split_findings(self) -> list[dict]:
        """Suspected unrecorded splits stored by the daily run (#168). [] when the table is missing."""
        return self._rows("SELECT * FROM split_findings ORDER BY date, id") if self.has_table("split_findings") else []


class PriceFlags:
    """Which stocks have unreliable price history (#155), for the warning icon. Read-only, from stored data only.

    A stock is flagged when its price_status row has a reason, or when its stored history starts after
    Market.start. The series key is the pipeline's: 'provider:SYMBOL' when the stock has a symbol (same mapping as
    the pipeline, symbols.stored_symbol), else 'nosymbol:<ISIN or name:key>'. No stored series and no status row: not
    flagged (not yet checked). With no price_status table at all, nothing is flagged.
    """

    def __init__(self, store: ReadOnlyStore, provider: str, history_years: int, today: date):
        self.store = store
        self.provider = provider
        self.start = today - timedelta(days=365 * history_years + 30)  # Market.start
        self.enabled = store.has_table("price_status")
        self._reasons: dict[str, str] | None = None
        self._open_splits: list[dict] | None = None  # suspected splits still shown (#168)

    def series(self, name: str | None, isin: str | None = None) -> str:
        """The stored price series of this stock (#160): 'provider:SYMBOL', else 'nosymbol:...'. isin may be any key:
        only an ISIN is used."""
        isin = isin if isin and is_isin(isin) else None
        symbol = None
        if self.store.has_table("symbols") and self.store.has_table("name_symbols"):  # an older agent.db may lack them
            symbol, _ = stored_symbol(self.store.db, isin, name)
        return (f"{self.provider}:{symbol}" if symbol
                else f"nosymbol:{isin or 'name:' + name_key(name or '')}")

    def _split_series(self, name: str | None, isin: str | None) -> set[str]:
        """Series a suspected split may be stored under: the stored symbol mapping, plus the symbol of a holding
        recorded by symbol only (no symbol-map row, so the mapping above does not know it; #168). A buy recorded
        without a name has a NULL name, so it is matched by its symbol (COALESCE(name, symbol))."""
        out = {self.series(name, isin)}
        if self.store.has_table("transactions"):
            for r in self.store._rows("SELECT DISTINCT symbol FROM transactions WHERE symbol IS NOT NULL"
                                      " AND (COALESCE(name, symbol) = ? OR (? IS NOT NULL AND isin = ?))",
                                      (name, isin, isin)):
                out.add(f"{self.provider}:{r['symbol']}")
        return out

    def reason(self, name: str | None, isin: str | None = None) -> str | None:
        """The reason this stock's price data is unreliable, or None. isin may be any key: only an ISIN is used.
        A suspected unrecorded split (#168) comes first: it is the most likely cause of a price jump."""
        if not (name or isin):
            return None
        if self._open_splits is None:
            self._open_splits = open_findings(self.store.split_findings(), self.store.split_records())
        if self._open_splits:
            series = self._split_series(name, isin)
            for finding in self._open_splits:
                if finding["series"] in series:
                    return warning_text(finding)
        if not self.enabled:
            return None
        if self._reasons is None:
            self._reasons = self.store.price_status_reasons()
        series = self.series(name, isin)
        if self._reasons.get(series):
            return self._reasons[series]
        first = self.store.first_price_date(series)
        if first is None:
            return None
        if first > (self.start + timedelta(days=HISTORY_START_TOLERANCE_DAYS)).isoformat():
            return SHORT_HISTORY
        return None
