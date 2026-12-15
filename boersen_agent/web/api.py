"""Phase 1 JSON API (docs/api-contract.md): read-only, except login and logout.

Every response is built from the same payload functions the HTML pages use, so the two cannot drift apart.
"""
from __future__ import annotations

import math
import re
from datetime import datetime
from pathlib import Path

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from pydantic import BaseModel

from .. import __version__, chart_data, changes, concentration, i18n, performance
from ..names import nice_name
from ..stop_view import breach_age, shown_stop, stop_broken, stop_caption
from . import auth
from .report_text import program_folders, served_text
from .recommendations import SOURCES as RECOMMENDATION_SOURCES, recommendations_payload
from .stocks import newsletter_stock, stock_payload, stocks_payload
from .store_ro import ReadOnlyStore, database_ok

router = APIRouter()

REPORT_NAME = re.compile(r"^\d{4}-\d{2}(-\d{2})?_(daily-brief|newsletter-report)\.(pdf|html|md)$")
FILE_KINDS = ("pdf", "html", "md")
OPEN_ACTIONS = ("SELL", "REDUCE", "REVIEW", "BUY")
CONTENT_TYPES = {"pdf": "application/pdf", "html": "text/html; charset=utf-8",
                 "md": "text/markdown; charset=utf-8"}
# Report HTML (#178): a brief written before its fonts were embedded still links Google Fonts. Those links are
# removed when the file is served; the file on disk is not changed. The header lets the page load only its own
# inline styles and data: fonts and images.
REMOTE_LINK = re.compile(r"<link\b[^>]*\bhref=[\"']https?://[^>]*>\s*", re.IGNORECASE)
REPORT_HTML_CSP = "default-src 'none'; style-src 'unsafe-inline'; font-src data:; img-src data:; sandbox"


class ApiError(Exception):
    STATUS = {"bad_request": 400, "unauthorized": 401, "not_found": 404, "too_many_attempts": 429,
              "internal": 500}

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.status = self.STATUS[code]
        self.message = message


def error_response(code: str, message: str) -> JSONResponse:
    status = ApiError.STATUS.get(code, 500)
    return JSONResponse(status_code=status, content={"error": code, "message": message})


# ---------------------------------------------------------------- dependencies
def get_store(request: Request):
    store = ReadOnlyStore.open(request.app.state.cfg.db_path)
    try:
        yield store
    finally:
        store.close()


def require_session(request: Request) -> None:
    if not request.app.state.sessions.valid(request.cookies.get(auth.COOKIE)):
        raise ApiError("unauthorized", "Sign in first.")


def reports_dir(request: Request) -> Path:
    return Path(request.app.state.cfg.reports_dir)


def do_login(state, ip: str, password: str) -> str:
    """Returns a session token. Raises ApiError on a rate-limited address or a wrong password."""
    if state.limiter.blocked(ip):
        raise ApiError("too_many_attempts", "Too many failed sign-ins. Try again in 10 minutes.")
    if not auth.check_password(password, state.password_hash):
        state.limiter.fail(ip)
        raise ApiError("unauthorized", "Wrong password.")
    state.limiter.reset(ip)
    return state.sessions.issue()


# ---------------------------------------------------------------- shape helpers
def _label(text: str | None) -> str | None:
    return i18n._(text) if text else text


def _averages(data: dict, n: int) -> dict | None:
    """The 10-week and 39-week averages as stored with the chart (issue #67), unchanged: each as long as the
    closes, a null point is a gap. None when the run stored no averages or they do not line up."""
    stored = data.get("averages") or {}
    out = {}
    for key in ("ma10", "ma39"):
        values = stored.get(key)
        if not isinstance(values, list) or len(values) != n:
            return None
        out[key] = values
    return out


def _series(data: dict) -> dict | None:
    if not data.get("closes"):
        return None
    n = len(data["closes"])
    return {"dates": data.get("dates"), "closes": data["closes"], "stops": data.get("stops", []),
            "today": data.get("today"), "averages": _averages(data, n)}


def _live(sugg: dict | None) -> dict:
    """The live numbers saved with a suggestion (suggest.Live); {} without a suggestion or price history."""
    return ((sugg or {}).get("detail") or {}).get("live") or {}


def _shown_caption(stored: str | None, live: dict) -> str:
    """The caption a page shows (#219). A stored run from before #173 kept `stop <new low>` for a broken security;
    a broken security is shown with the same words a new run writes. Nothing is stored or changed. An empty or
    not broken caption is shown as stored."""
    if stored and stop_broken(live):
        return stop_caption(live)
    return stored or ""


def _display_name(name: str | None) -> str | None:
    """The name as the report prints it: a broker spelling is tidied by nice_name. Stored data is not changed."""
    return nice_name(name) if name else name


def picked(analysis_call: dict | None, sugg: dict | None) -> dict:
    """The one action and confidence that every page shows for a security in one run (issue #71):
    the AI call when the run has one, else the rules value of the same run.
    source is "ai", "rules" (no AI call in that run), or None (the run has nothing for the security)."""
    c = analysis_call or {}
    s = sugg or {}
    if analysis_call:
        return {"action": c.get("action") or s.get("action"),
                "confidence": c.get("confidence", s.get("confidence")), "source": "ai"}
    if sugg:
        return {"action": s.get("action"), "confidence": s.get("confidence"), "source": "rules"}
    return {"action": None, "confidence": None, "source": None}


def _call(key: str, analysis_call: dict | None, sugg: dict | None, chart: dict | None) -> dict:
    c = analysis_call or {}
    s = sugg or {}
    detail = s.get("detail") or {}
    chart = chart or {}
    shown = picked(analysis_call, sugg)
    return {
        "key": key,
        "name": _display_name(c.get("name") or s.get("name") or chart.get("name")) or key,
        "isin": detail.get("isin"),
        "symbol": detail.get("symbol"),
        "action": shown["action"],
        "confidence": shown["confidence"],
        "source": shown["source"],
        "rationale": c.get("rationale", ""),
        "rule_action": c.get("rule_action") or s.get("action"),
        "rule_agreement": c.get("rule_agreement"),
        "override_reason": c.get("override_reason", ""),
        "series": _series(chart),
        "caption": _shown_caption(chart.get("caption"), _live(s)),
        "dist_to_stop_pct": shown_stop(_live(s))["dist_to_stop_pct"],
        "stop_broken": shown_stop(_live(s))["stop_broken"],
        "breach_weeks_ago": breach_age(_live(s)),
    }


def _analysis_out(data: dict | None) -> dict | None:
    if data is None:
        return None
    return {
        "headline": data.get("headline", ""),
        "summary": data.get("summary", ""),
        "market_view": data.get("market_view") or {"stance": None, "confidence": None, "reasoning": ""},
        "risks": data.get("risks", []),
        "questions_for_user": data.get("questions_for_user", []),
        "notes_for_next_run": data.get("notes_for_next_run", ""),
        "market_news": data.get("market_news", []),
        "newsletter_summary": data.get("newsletter_summary", []),
        "company_profiles": data.get("company_profiles", []),
    }


def _regime_rows(store: ReadOnlyStore, run_date: str | None, scope: str) -> list[dict]:
    if not run_date:
        return []
    return [{"key": r["key"], "label": _label(r["label"]), "now": r["now"], "newsletter": r["newsletter"],
             "source": r["source"], "source_label": _label(r.get("source_label") or r["source"]),
             "marker": r.get("marker"), "detail": _label(r.get("detail") or ""),
             "diverges": bool(r.get("diverges"))}
            for r in chart_data.load(store, run_date, scope)["regime"]]


def _files(reports: Path, stem: str) -> list[dict]:
    out = []
    for kind in FILE_KINDS:
        name = f"{stem}.{kind}"
        p = reports / name
        if p.is_file():
            out.append({"kind": kind, "name": name, "url": f"/api/reports/{name}", "bytes": p.stat().st_size})
    return out


def _daily_files(reports: Path, run_date: str) -> list[dict]:
    return _files(reports, f"{run_date}_daily-brief")


def _issue_files(reports: Path, issue_key: str) -> list[dict]:
    return _files(reports, f"{issue_key}_newsletter-report")


def _chart_map(store: ReadOnlyStore, run_date: str | None, scope: str) -> dict[str, dict]:
    """key -> chart entry (series, caption, name) for stock, idea and brief items of one run."""
    if not run_date:
        return {}
    loaded = chart_data.load(store, run_date, scope)
    out: dict[str, dict] = {}
    for group in ("brief_actions", "stock_series", "idea_series"):
        for item in loaded[group]:
            out.setdefault(str(item.get("key")), item)
    return out


def _sugg_map(store: ReadOnlyStore, run_date: str | None, scope: str) -> dict[str, dict]:
    if not run_date:
        return {}
    return {s["key"]: s for s in store.suggestions(run_date, scope)}


def latest_run(store: ReadOnlyStore) -> dict | None:
    """The latest daily run (#177): the newest date among stored daily suggestions and daily analyses.
    rules_only: no daily analysis has that date. run_at: the analysis time when it has one, else the start of the
    newest successful recorded run of that date, else None (the date alone is known). None with no daily run."""
    run_date = store.latest_suggestion_run("daily")
    analysis_day = store.latest_analysis("daily")
    if analysis_day and (not run_date or analysis_day["run_date"] > run_date):
        run_date = analysis_day["run_date"]
    if not run_date:
        return None
    analysis = store.analysis(run_date, "daily")
    run_at = (analysis or {}).get("created_at") or None
    if analysis is None:
        run_at = store.successful_run_started_on(run_date)
    return {"run_date": run_date, "run_at": run_at, "rules_only": analysis is None}


# ---------------------------------------------------------------- what changed since the last brief (#204)
def _held_calls(store: ReadOnlyStore, run_date: str) -> dict[str, dict] | None:
    """The held securities of one daily run with the action and confidence the pages show (picked). None when the
    run has no suggestions."""
    suggestions = store.suggestions(run_date, "daily")
    if not suggestions:
        return None
    analysis = store.analysis(run_date, "daily")
    calls = {c["key"]: c for c in ((analysis or {}).get("data") or {}).get("position_calls") or []
             if isinstance(c, dict) and c.get("key")}
    out = {}
    for s in suggestions:
        if (s["detail"] or {}).get("in_portfolio"):
            shown = picked(calls.get(s["key"]), s)
            out[s["key"]] = {"name": _display_name(s["name"]), "action": shown["action"],
                             "confidence": shown["confidence"]}
    return out


def _regime_states(store: ReadOnlyStore, run_date: str) -> list[dict]:
    return [{"key": r["key"], "label": r["label"], "now": r["now"]} for r in _regime_rows(store, run_date, "daily")]


def _snapshot_rows(store: ReadOnlyStore, snapshot: dict | None) -> list[dict] | None:
    """The position rows of one snapshot; None without one, or when its total is unknown."""
    if snapshot is None or snapshot["total_eur"] is None:
        return None
    rows = store.snapshot_detail(snapshot["date"]).get("rows")
    return rows if isinstance(rows, list) else None


def changes_since_last_brief(store: ReadOnlyStore, run_date: str | None) -> tuple[str | None, list[dict]]:
    """(date of the earlier daily run, items) for the run on run_date (changes.py). (None, []) without an earlier
    daily run or when it has no suggestions. At most the Overview's lines."""
    if not run_date:
        return None, []
    reference = store.previous_daily_run(run_date)
    before = _held_calls(store, reference) if reference else None
    if before is None:
        return None, []
    snapshots = store.snapshots()
    items = changes.compute(before, _held_calls(store, run_date) or {},
                            _regime_states(store, reference), _regime_states(store, run_date),
                            _snapshot_rows(store, snapshots[-2] if len(snapshots) >= 2 else None),
                            _snapshot_rows(store, snapshots[-1] if snapshots else None))
    return reference, changes.limit(items, changes.PAGE_ITEMS)[0]


# ---------------------------------------------------------------- payloads
def overview_payload(store: ReadOnlyStore, reports: Path, cfg=None) -> dict:
    daily = store.latest_analysis("daily")  # the newest AI analysis: the day-level text (#177)
    latest = latest_run(store)
    run_date = latest["run_date"] if latest else None
    issue_row = store.issues(1)
    issue = None
    if issue_row:
        iss = issue_row[0]
        run = store.issue_suggestion_run(iss["issue_key"])
        # The issue's own analysis. On a shared date without one there is none (#93, #179): no other issue's headline.
        analysis = store.issue_analysis(run, iss["issue_key"]) if run else None
        issue = {"issue_key": iss["issue_key"], "issue_date": iss["issue_date"],
                 "run_date": run if analysis else None,
                 "headline": (analysis or {}).get("data", {}).get("headline")}
    unpriced = store.unpriced_snapshot_dates()
    daily_chart_run = store.latest_chart_run("daily")
    attention = []
    if latest:
        # Per-holding calls come from the latest run's own analysis only, never from an older day (#177).
        same_run = store.analysis(run_date, "daily")
        chart = _chart_map(store, run_date, "daily")
        calls = {c["key"]: c for c in (same_run or {}).get("data", {}).get("position_calls", [])}
        for s in store.suggestions(run_date, "daily"):
            shown = picked(calls.get(s["key"]), s)
            if shown["action"] in OPEN_ACTIONS:
                live = _live(s)
                view = shown_stop(live)
                attention.append({"key": s["key"], "name": _display_name(s["name"]), "action": shown["action"],
                                  "confidence": shown["confidence"], "source": shown["source"],
                                  "caption": _shown_caption((chart.get(s["key"]) or {}).get("caption"), live),
                                  "price": live.get("price"), "stop": view["stop"],
                                  "dist_to_stop_pct": view["dist_to_stop_pct"], "stop_broken": view["stop_broken"],
                                  "breach_weeks_ago": breach_age(live)})
    history = [{"date": r["date"], "total_eur": _published_total(r["total_eur"], r["date"] in unpriced)}
               for r in store.snapshots()]
    total = history[-1]["total_eur"] if history else None
    previous = history[-2] if len(history) >= 2 else None
    regime = [{"key": r["key"], "label": r["label"], "now": r["now"], "newsletter": r["newsletter"],
               "diverges": r["diverges"]}
              for r in _regime_rows(store, daily_chart_run, "daily")]
    if latest:
        as_of = latest["run_at"] or latest["run_date"]
    else:
        as_of = issue_row[0]["ingested_at"] if issue_row else None
    changes_since, change_items = changes_since_last_brief(store, run_date)
    return {
        "as_of": as_of,
        "latest_run": latest,
        "daily": {"run_date": daily["run_date"], "headline": daily["data"].get("headline", ""),
                  "summary": daily["data"].get("summary", ""),
                  "market_view": _analysis_out(daily["data"])["market_view"]} if daily else None,
        "issue": issue,
        "total_eur": total,
        "value_history": history,
        "regime": regime,
        "attention": attention,
        "questions_for_user": (daily["data"].get("questions_for_user", []) if daily else []),
        # Added for the overview page (#75). Existing keys above keep their meaning.
        "incomplete": bool(history) and total is None,
        "previous_total": previous,
        "change": _change(total, previous) if history else None,
        "needs_action": {"count": len(attention),
                         "by_action": {a: sum(1 for r in attention if r["action"] == a) for a in OPEN_ACTIONS}},
        "regime_summary": {"positive": sum(1 for r in regime if r["now"] == 1), "total": len(regime),
                           "differing": sum(1 for r in regime if r["diverges"])},
        "value_history_summary": _history_summary(history),
        # Added for "since the last brief" (#204).
        "changes": change_items,
        "changes_since": changes_since,
        # Added for the performance block (#206).
        "performance": performance_payload(store, cfg, history),
    }


BENCHMARK_LABEL = "S&P 500"


def performance_payload(store: ReadOnlyStore, cfg, history: list[dict]) -> dict | None:
    """The portfolio against the S&P 500, both indexed to 100 (performance.py), from stored data only: no fetch,
    nothing written. None without two snapshots of a known total. The series are the pipeline's own:
    '<provider>:<sp500 symbol>' and '<provider>:EUR<cur>=X'."""
    snapshots = [(r["date"], r["total_eur"]) for r in history]   # the published totals: an unpriced day is unknown
    if sum(1 for _, v in snapshots if v is not None) < 2:
        return None
    provider = getattr(cfg, "provider", None) or "yahoo"
    symbols = getattr(cfg, "symbols", None) or {}
    transactions = store.transactions()
    pattern = symbols.get("fx_pattern", "EUR{cur}=X")
    currencies = {("GBP" if t["currency"] in ("GBp", "GBX") else t["currency"].upper())
                  for t in transactions if t.get("currency") and t["currency"].upper() != "EUR"}
    rates = {c: store.prices(f"{provider}:{pattern.format(cur=c)}") for c in currencies}
    result = performance.compute(snapshots, transactions,
                                 store.prices(f"{provider}:{symbols.get('sp500', '^GSPC')}"), rates)
    return None if result is None else {**result, "benchmark_label": BENCHMARK_LABEL}


def _change(total: float | None, previous: dict | None) -> dict | None:
    """The change in value since the previous snapshot. None when either total is unknown (a gap, never zero)."""
    if total is None or previous is None or previous["total_eur"] is None:
        return None
    amount = total - previous["total_eur"]
    base = previous["total_eur"]
    return {"since": previous["date"], "amount_eur": round(amount, 2),
            "pct": round(amount / base * 100, 2) if base else None}


def _history_summary(history: list[dict]) -> dict | None:
    """First and last stored date, how many values are known, the change between the first and last known
    value, and the low point among the known values. None without snapshots."""
    if not history:
        return None
    known = [h for h in history if h["total_eur"] is not None]
    low = min(known, key=lambda h: h["total_eur"]) if known else None
    change = None
    if len(known) >= 2:
        first, last = known[0], known[-1]
        delta = _change(last["total_eur"], first)
        change = {"from": first["date"], "to": last["date"], "amount_eur": delta["amount_eur"], "pct": delta["pct"]}
    return {"first_date": history[0]["date"], "last_date": history[-1]["date"], "known": len(known),
            "low": low, "change": change}


def runs_payload(store: ReadOnlyStore, reports: Path, scope: str | None, limit: int) -> dict:
    """Newest first (#101): by run date, then by time. An issue's sort time is its date's stored analysis time, even
    on a shared date where the returned time is null; equal times go by issue date, then issue key, newest first."""
    rows = []  # (sort key, run entry); the sort key is never returned
    if scope in (None, "daily"):
        for a in store.analysis_runs("daily"):
            run = {"scope": "daily", "run_date": a["run_date"], "issue_key": None, "model": a["model"],
                   "created_at": a["created_at"], "headline": a["data"].get("headline", ""),
                   "has_chart_inputs": store.has_chart_inputs(a["run_date"], "daily"),
                   "files": _daily_files(reports, a["run_date"])}
            rows.append(((a["run_date"], a["created_at"] or "", "", ""), run))
    if scope in (None, "issue"):
        for iss in store.issues(500):
            run_date = store.issue_suggestion_run(iss["issue_key"])
            if not run_date:
                continue
            a = store.issue_analysis(run_date, iss["issue_key"])
            day_time = store.issue_analysis_time_on(run_date)  # the newest issue analysis of the date (#179)
            if a is None and day_time is None:
                continue
            # Without its own analysis on a shared date: listed with no headline, model or time (#93, #179). Its sort
            # time is then the date's newest issue analysis time.
            run = {"scope": "issue", "run_date": run_date, "issue_key": iss["issue_key"],
                   "model": a["model"] if a else None, "created_at": a["created_at"] if a else None,
                   "headline": a["data"].get("headline", "") if a else "",
                   "has_chart_inputs": store.has_chart_inputs(run_date, f"issue:{iss['issue_key']}"),
                   "files": _issue_files(reports, iss["issue_key"])}
            sort_time = (a["created_at"] if a else day_time) or ""
            rows.append(((run_date, sort_time, iss["issue_date"] or "", iss["issue_key"]), run))
    rows.sort(key=lambda row: row[0], reverse=True)
    return {"runs": [run for _, run in rows][:limit]}


def daily_payload(store: ReadOnlyStore, reports: Path, run_date: str) -> dict | None:
    a = store.analysis(run_date, "daily")
    if a is None:
        return None
    chart = _chart_map(store, run_date, "daily")
    sugg = _sugg_map(store, run_date, "daily")
    calls_by_key = {c["key"]: c for c in a["data"].get("position_calls", [])}
    order = [it["key"] for it in chart_data.load(store, run_date, "daily")["brief_actions"]]
    if not order:
        order = [c["key"] for c in a["data"].get("position_calls", [])]
    calls = [_call(k, calls_by_key.get(k), sugg.get(k), chart.get(k)) for k in order]
    return {
        "run_date": run_date, "created_at": a["created_at"], "model": a["model"],
        "analysis": _analysis_out(a["data"]),
        "calls": calls,
        "regime": _regime_rows(store, run_date, "daily"),
        "files": _daily_files(reports, run_date),
    }


# Stored newsletter recommendation -> label, as the report maps it (weekly.py REC_TAG).
NEWSLETTER_REC_LABEL = {"K": "BUY", "H": "HOLD", "V": "SELL"}


def _rules_only_keys(sugg: dict[str, dict]) -> dict[str, list[str]]:
    """The three tables of an issue that shows the rules values (issue #87), from its own stored suggestions:
    held securities; not held with a newsletter recommendation; not held without one (every stored candidate)."""
    out: dict[str, list[str]] = {"position_calls": [], "newsletter_picks": [], "new_ideas": []}
    for key, s in sugg.items():
        detail = s.get("detail") or {}
        if detail.get("in_portfolio"):
            out["position_calls"].append(key)
        elif detail.get("newsletter_rec"):
            out["newsletter_picks"].append(key)
        else:
            out["new_ideas"].append(key)
    return out


def _issue_charts(store: ReadOnlyStore, run: str | None, scope: str) -> dict:
    """The stored chart data of one issue, as the weekly report's charts take it (issue #66). `run` is the issue
    scope's latest chart run. Nothing is recalculated. gesamt: [{date, score: [pos, neg] | null}];
    zins: [{date, published, computed}]; scatter: the stored stock-list data {universe, highlights, top_n, kuv_max}
    or null. Missing data: [] and null."""
    if not run:
        return {"gesamt": [], "zins": [], "scatter": None}
    loaded = chart_data.load(store, run, scope)
    return {
        "gesamt": [{"date": r.get("date"), "score": r.get("score")} for r in loaded["gesamt_rows"]],
        "zins": [{"date": d, "published": p, "computed": c} for d, p, c in loaded["zins_rows"]],
        "scatter": loaded["scatter"] or None,
    }


def issue_chart_cards(charts: dict) -> list[dict]:
    """The issue page's charts that have enough data, with the report's thresholds (svgcharts): two issues with a
    score for the Gesamtsystem, two issues with a value for the Zinsstruktur, twenty stocks for the list.
    A chart below its threshold is left out."""
    cards = []
    votes = [r for r in charts.get("gesamt") or [] if r.get("score")]
    if len(votes) >= 2:
        cards.append({"kind": "gesamt", "title": i18n._("Gesamtsystem per issue"), "data": votes})
    zins = charts.get("zins") or []
    published = [r for r in zins if r.get("published") is not None]
    computed = [r for r in zins if r.get("computed") is not None]
    if len(published) >= 2 or len(computed) >= 2:
        cards.append({"kind": "zins", "title": i18n._("Zinsstruktur: printed in the newsletter vs. computed"),
                      "data": zins})
    scatter = charts.get("scatter")
    if scatter and len([u for u in scatter.get("universe") or [] if u.get("rs") and u.get("kuv")]) >= 20:
        cards.append({"kind": "scatter", "title": i18n._("Stock list: relative strength vs. KUV"), "data": scatter})
    return cards


def issue_payload(store: ReadOnlyStore, reports: Path, issue_key: str) -> dict | None:
    iss = store.issue(issue_key)
    if iss is None:
        return None
    run = store.issue_suggestion_run(issue_key)
    scope = f"issue:{issue_key}"
    # On a shared date an issue without its own analysis shows the rules values and no AI text (#87, #179).
    rules_only = bool(run) and len(store.issue_scopes_on(run)) > 1 and store.analysis(run, scope) is None
    a = store.issue_analysis(run, issue_key) if run and not rules_only else None
    chart = _chart_map(store, run, scope)
    sugg = _sugg_map(store, run, scope)
    data = a["data"] if a else {}
    # (key, analysis call or None) per table. None means the table shows the rules value of the issue's suggestion.
    if rules_only:
        sections = {name: [(k, None) for k in keys] for name, keys in _rules_only_keys(sugg).items()}
    else:
        sections = {name: [(c["key"], c) for c in data.get(name, [])]
                    for name in ("position_calls", "newsletter_picks", "new_ideas")}

    def calls(section: str) -> list[dict]:
        return [_call(k, c, sugg.get(k), chart.get(k)) for k, c in sections[section]]

    picks = []
    for k, c in sections["newsletter_picks"]:
        out = _call(k, c, sugg.get(k), chart.get(k))
        out["verdict"] = (c or {}).get("verdict")
        # The newsletter's own recommendation, stored with the issue run's suggestion (no new analysis).
        stored = ((sugg.get(k) or {}).get("detail") or {}).get("newsletter_rec")
        out["newsletter_rec"] = NEWSLETTER_REC_LABEL.get(stored)
        picks.append(out)
    return {
        "issue_key": iss["issue_key"], "issue_date": iss["issue_date"],
        "run_date": run if (a or rules_only) else None,
        "created_at": a["created_at"] if a else None, "model": a["model"] if a else None,
        "analysis": _analysis_out(data) if a else None,
        "rules_only": rules_only,
        "position_calls": calls("position_calls"),
        "newsletter_picks": picks,
        "new_ideas": calls("new_ideas"),
        "regime": _regime_rows(store, run, scope),
        "charts": _issue_charts(store, store.latest_chart_run(scope), scope),
        "files": _issue_files(reports, issue_key),
    }


ASSET_CLASSES = ("stock", "fund", "bond", "cash")
EXPOSURE_BUCKETS = ("high_risk", "stocks", "diversified", "safe", "unclassified")
# A holding's key is its bare ISIN when it has one, else its symbol; cash rows are CASH:<currency> (portfolio.holdings).
ISIN_KEY = re.compile(r"[A-Z]{2}[A-Z0-9]{9}[0-9]")


def _isin_of_key(key: str) -> str | None:
    return key if ISIN_KEY.fullmatch(key) else None


def _has_unpriced(raw_rows: list[dict]) -> bool:
    """A stored row with no EUR value: a holding without a price, or cash without an exchange rate."""
    return any(r.get("value_eur") is None for r in raw_rows)


def _published_total(stored: float | None, unpriced: bool) -> float | None:
    """The total to show. A snapshot with an unpriced row has no complete total, whatever the stored
    number says (portfolio.valuation leaves a foreign cash balance without a rate out of it)."""
    return None if unpriced else stored


def _known_total(snap: dict, raw_rows: list[dict]) -> float | None:
    """The total that weights and shares use. When every row has a value, it is the stored total.
    Otherwise (a holding or cash without a value) it is the sum of the priced rows, as the report
    computes it. None when nothing is priced."""
    return concentration.known_total(raw_rows, snap["total_eur"])  # the rule the brief uses too (#209)


def _incomplete_note(raw_rows: list[dict]) -> str | None:
    unpriced = [_display_name(r.get("name")) or r["key"] for r in raw_rows if r.get("value_eur") is None]
    if not unpriced:
        return None
    return ("Incomplete: no price for " + ", ".join(unpriced)
            + ". The total and the shares cover the priced holdings only.")


def _concentration(raw_rows: list[dict], total: float | None, cfg) -> dict | None:
    """The concentration notice (#209): the holdings above the configured share, or None when the check is off."""
    limit = concentration.limit_from(cfg.rules)
    if not limit:
        return None
    plain = [{"key": r["key"], "name": r.get("name"), "asset": r.get("asset") or ("cash" if r.get("cash") else None),
              "cash": r.get("cash"), "value_eur": r.get("value_eur"), "exposure_eur": r.get("exposure_eur"),
              "split": r["key"] in cfg.fund_allocations} for r in raw_rows]
    above = concentration.holdings_above(plain, total, limit)
    items = [{**x, "name": _display_name(x["name"])} for x in above]
    return {"limit_pct": limit, "items": items}


def positions_payload(store: ReadOnlyStore, cfg, asset: str | None = None) -> dict:
    """Holdings of the latest snapshot, joined with the latest daily calls and live stops.
    Weights and strategy shares use the known total (see _known_total); the asset filter only narrows the rows."""
    # A bucket without a configured target is null (no target), not 0; a target of exactly 0 stays 0.0.
    targets = {b: (float(cfg.strategy_targets[b]) if b in cfg.strategy_targets else None) for b in EXPOSURE_BUCKETS}
    snap = store.latest_snapshot()
    if not snap:
        return {"as_of": None, "total_eur": None, "known_total_eur": None, "calls_run_date": None, "rows": [],
                "rules_only": False,
                "notes": ["No portfolio snapshot yet."], "counts": _positions_counts([]),
                "summary": _positions_summary([]),
                "concentration": _concentration([], None, cfg),
                "strategy": {"actual_pct": {b: None for b in EXPOSURE_BUCKETS}, "target_pct": targets}}
    detail = store.snapshot_detail(snap["date"])
    raw_rows = detail.get("rows", [])
    total = _known_total(snap, raw_rows)
    # The calls, stops and distances come from the latest daily run, and its calls only from its own analysis (#177).
    latest = latest_run(store)
    run = latest["run_date"] if latest else None
    same_run = store.analysis(run, "daily") if run else None
    calls = {c["key"]: c for c in (same_run or {}).get("data", {}).get("position_calls", [])}
    sugg = _sugg_map(store, run, "daily")

    exposure = {b: 0.0 for b in EXPOSURE_BUCKETS}
    every = []  # the whole portfolio: the summary and the counts never follow the asset filter
    for r in raw_rows:
        value = r.get("value_eur")
        kind = r.get("asset") or ("cash" if r.get("cash") else None)
        if r.get("cash"):
            exposure["safe"] += value or 0.0
        else:
            for bucket, amount in (r.get("exposure_eur") or {}).items():
                if bucket in exposure:
                    exposure[bucket] += amount or 0.0
        key = r["key"]
        sug = sugg.get(key) or {}
        view = shown_stop(_live(sug))
        shown = picked(calls.get(key), sug)
        every.append({
            "key": key, "name": _display_name(r.get("name")), "isin": _isin_of_key(key),
            "symbol": r.get("symbol"), "asset": kind, "quantity": r.get("quantity"), "price": r.get("price"),
            "currency": r.get("currency"), "value_eur": value,
            "weight_pct": value / total * 100 if value is not None and total else None,
            "pnl_pct": r.get("pnl_pct"),
            "action": shown["action"],
            "confidence": shown["confidence"],
            "source": shown["source"],
            "stop": view["stop"],
            "dist_to_stop_pct": view["dist_to_stop_pct"],
            "stop_broken": view["stop_broken"],
            "breach_weeks_ago": breach_age(_live(sug)),
        })
    rows = [x for x in every if asset not in ASSET_CLASSES or x["asset"] == asset]
    rows.sort(key=lambda x: x["value_eur"] or 0.0, reverse=True)
    notes = []
    if run and run != snap["date"]:
        notes.append(f"Snapshot {snap['date']}; calls from the daily brief of {run}.")
    elif run:
        notes.append(f"Calls from the daily brief of {run}.")
    if not raw_rows:
        notes.append("This snapshot has no position rows stored.")
    incomplete = _incomplete_note(raw_rows)
    if incomplete:
        notes.insert(0, incomplete)
    actual = {b: (exposure[b] / total * 100 if total else None) for b in EXPOSURE_BUCKETS}
    # Same rule as the report (portfolio.valuation): the funds' stock share counts at diversified_weight
    # in the stocks bucket. `diversified` itself stays the full share.
    weight = float(cfg.diversified_weight)
    actual["stocks"] = (exposure["stocks"] + weight * exposure["diversified"]) / total * 100 if total else None
    return {
        "as_of": snap["date"], "total_eur": _published_total(snap["total_eur"], _has_unpriced(raw_rows)),
        "known_total_eur": total, "calls_run_date": run, "rules_only": bool(latest and latest["rules_only"]),
        "rows": rows, "notes": notes, "counts": _positions_counts(every), "summary": _positions_summary(every),
        "concentration": _concentration(raw_rows, total, cfg),
        "strategy": {"actual_pct": actual, "target_pct": targets},
    }


def _positions_counts(every: list[dict]) -> dict:
    """Rows of the whole snapshot per asset class, for the filter links (all = every row, cash included)."""
    return {"all": len(every), **{c: sum(1 for r in every if r["asset"] == c) for c in ASSET_CLASSES}}


def _positions_summary(every: list[dict]) -> dict:
    """The figures of the Positions page, over the whole portfolio: the largest weight and the nearest stop
    (each with its security), and the open calls per action. Nothing here is null-filled: a missing value is None."""
    heaviest = max((r for r in every if r["weight_pct"] is not None), key=lambda r: r["weight_pct"], default=None)
    # A broken low (#173) is not a stop to be near: those rows are left out of the nearest stop.
    nearest = min((r for r in every if r["dist_to_stop_pct"] is not None and not r["stop_broken"]),
                  key=lambda r: r["dist_to_stop_pct"], default=None)
    return {
        "positions": len(every),
        "largest_weight": ({"key": heaviest["key"], "name": heaviest["name"], "weight_pct": heaviest["weight_pct"]}
                           if heaviest else None),
        "nearest_stop": ({"key": nearest["key"], "name": nearest["name"],
                          "dist_to_stop_pct": nearest["dist_to_stop_pct"]} if nearest else None),
        "stops_all_broken": nearest is None and any(r["stop_broken"] for r in every),
        "calls_open": {a: sum(1 for r in every if r["action"] == a) for a in OPEN_ACTIONS},
    }


def _find_call(data: dict, key: str) -> dict | None:
    for section in ("position_calls", "new_ideas", "newsletter_picks"):
        for c in data.get(section) or []:
            if c.get("key") == key:
                return c
    return None


def _run_data(store: ReadOnlyStore, run_date: str, scope: str) -> dict:
    """The stored analysis data a run of this scope shows: an issue's own analysis, else the rules values (#179)."""
    if scope.startswith("issue:"):
        a = store.issue_analysis(run_date, scope.split(":", 1)[1])
    else:
        a = store.analysis(run_date, scope)
    return (a or {}).get("data") or {}


def _history(store: ReadOnlyStore, key: str, rows: list[dict]) -> list[dict]:
    """Every run of one security, newest first: the call the shared rule (picked) gives for that run, and the
    rules value of that run. label is "rules only" for a run with no AI call. The rules fields are new;
    action and confidence now follow the same rule as every other page (issue #71)."""
    out = []
    for h in rows:
        shown = picked(_find_call(_run_data(store, h["run_date"], h["scope"]), key),
                       {"action": h["action"], "confidence": h["confidence"]})
        out.append({"run_date": h["run_date"], "scope": h["scope"], "action": shown["action"],
                    "confidence": shown["confidence"], "source": shown["source"],
                    "rules_action": h["action"], "rules_confidence": h["confidence"],
                    "label": "" if shown["source"] == "ai" else "rules only"})
    return out


def security_payload(store: ReadOnlyStore, key: str) -> dict | None:
    """One security: its latest call and chart, the rule reasons and universe numbers that went into it,
    and its history across runs. None when the key is unknown."""
    latest = store.latest_suggestion_for(key)
    history = store.suggestion_history(key)
    if not latest and not history:
        return None
    run, scope = latest["run_date"], latest["scope"]
    data = _run_data(store, run, scope)
    chart = _chart_map(store, run, scope).get(key)
    detail = latest["detail"]
    universe = detail.get("universe")
    call = _call(key, _find_call(data, key), latest, chart)
    call["stop"] = shown_stop(_live(latest))["stop"]  # the security card shows the stop price (#76); other calls do not
    return {
        "key": key,
        "run": {"run_date": run, "scope": scope},
        "call": call,
        "history": _history(store, key, history),
        "rule_reasons": [{"text": r.get("text", "")} for r in detail.get("reasons") or []],
        "universe": ({k: universe.get(k) for k in ("rs", "kuv", "kbv", "list")}
                     if isinstance(universe, dict) else None),
        "stock": newsletter_stock(store, call["isin"], call["name"]),  # the latest issue's stock, if certain (#95)
    }


WHATIF_ROW_CLASS = {"stock": "stocks", "bond": "bonds", "cash": "cash", "fund": "funds"}
WHATIF_TOTAL_TOLERANCE = 0.05  # percentage points that stocks + bonds + cash may differ from 100


def whatif_payload(store: ReadOnlyStore, stocks: float, bonds: float, cash: float) -> dict:
    """Display only: the shares that the given stocks/bonds/cash targets would replace, against the latest
    snapshot's actual shares. Nothing is stored. Funds are shown as they are; they are not a target."""
    if not all(math.isfinite(v) for v in (stocks, bonds, cash)):  # nan and inf: not numbers (#181)
        raise ApiError("bad_request", "stocks, bonds and cash must be numbers.")
    if min(stocks, bonds, cash) < 0:
        raise ApiError("bad_request", "Targets cannot be negative.")
    if abs(stocks + bonds + cash - 100) > WHATIF_TOTAL_TOLERANCE:
        raise ApiError("bad_request", "stocks, bonds and cash must add up to 100.")
    snap = store.latest_snapshot()
    values = {"stocks": 0.0, "bonds": 0.0, "cash": 0.0, "funds": 0.0}
    raw_rows = store.snapshot_detail(snap["date"]).get("rows", []) if snap else []
    total = _known_total(snap, raw_rows) if snap else None
    for r in raw_rows:
        cls = WHATIF_ROW_CLASS.get(r.get("asset") or ("cash" if r.get("cash") else ""))
        if cls and r.get("value_eur"):
            values[cls] += r["value_eur"]
    actual = {c: (values[c] / total * 100 if total else None) for c in values}
    target = {"stocks": float(stocks), "bonds": float(bonds), "cash": float(cash)}
    delta = {c: (target[c] - actual[c] if actual[c] is not None else None) for c in target}
    notes = ["Funds are part of the current shares but not of the target."]
    incomplete = _incomplete_note(raw_rows)
    if incomplete:
        notes.insert(0, incomplete)
    return {"as_of": snap["date"] if snap else None, "target_pct": target, "actual_pct": actual,
            "delta_pct": delta, "notes": notes}


def archive_payload(reports: Path, issue_dates: dict[str, str], limit: int | None,
                    daily_dates: set[str]) -> dict:
    """Every report on disk, newest first across both kinds (#180). A daily brief is dated by its file name, a
    newsletter report by the printed date of its issue; without one, by the newest change time of its files.
    On one date the newsletter report comes first, then the higher issue key. `limit` cuts after the sort
    (None: every report). One report, with all its formats, is one item. A daily item has `page`: true when a daily
    analysis is stored for its date (`daily_dates`), so /daily/<date> exists; a rules-only day has none (#224)."""
    groups: dict[tuple[str, str], dict] = {}
    changed: dict[tuple[str, str], float] = {}
    if reports.is_dir():
        for p in reports.iterdir():
            m = REPORT_NAME.match(p.name)
            if not m or not p.is_file():
                continue
            ident, kind = p.name.split("_", 1)[0], m.group(2)
            if kind == "daily-brief":
                key = ("daily", ident)
                entry = {"scope": "daily", "run_date": ident, "issue_key": None,
                         "title": f"Daily brief {ident}", "page": ident in daily_dates}
            else:
                key = ("issue", ident)
                entry = {"scope": "issue", "run_date": None, "issue_key": ident,
                         "title": f"Newsletter report {ident}"}
            groups.setdefault(key, entry)
            groups[key].setdefault("files", [])
            stat = p.stat()
            changed[key] = max(changed.get(key, 0.0), stat.st_mtime)
            groups[key]["files"].append({"kind": p.suffix[1:], "name": p.name,
                                         "url": f"/api/reports/{p.name}", "bytes": stat.st_size})
    ranked = []
    for key, g in groups.items():
        g["files"].sort(key=lambda f: FILE_KINDS.index(f["kind"]))
        if g["scope"] == "daily":
            sort_key = (g["run_date"], 0, g["run_date"])
        else:
            day = issue_dates.get(g["issue_key"]) or datetime.fromtimestamp(changed[key]).date().isoformat()
            sort_key = (day, 1, g["issue_key"])  # on one day the newsletter report sorts above the brief
        ranked.append((sort_key, g))
    ranked.sort(key=lambda r: r[0], reverse=True)
    items = [g for _, g in ranked]
    return {"items": items if limit is None else items[:limit]}


# ---------------------------------------------------------------- routes
@router.get("/healthz")
def healthz(request: Request):
    return {"ok": True, "db": database_ok(request.app.state.cfg.db_path), "version": __version__}


@router.get("/api/session")
def session(request: Request):
    return {"authenticated": request.app.state.sessions.valid(request.cookies.get(auth.COOKIE))}


class LoginIn(BaseModel):
    password: str


@router.post("/api/login")
def login(body: LoginIn, request: Request):
    ip = request.client.host if request.client else "unknown"
    token = do_login(request.app.state, ip, body.password)
    response = JSONResponse({"ok": True})
    auth.set_session_cookie(response, token, secure=request.app.state.cookie_secure)
    return response


@router.post("/api/logout")
def logout(request: Request):
    request.app.state.sessions.revoke(request.cookies.get(auth.COOKIE))
    response = Response(status_code=204)
    response.delete_cookie(auth.COOKIE, path="/")
    return response


@router.get("/api/overview", dependencies=[Depends(require_session)])
def overview(request: Request, store: ReadOnlyStore = Depends(get_store), reports: Path = Depends(reports_dir)):
    return overview_payload(store, reports, request.app.state.cfg)


@router.get("/api/runs", dependencies=[Depends(require_session)])
def runs(scope: str | None = None, limit: int = 50, store: ReadOnlyStore = Depends(get_store),
         reports: Path = Depends(reports_dir)):
    if scope not in (None, "daily", "issue"):
        raise ApiError("bad_request", "scope must be daily or issue.")
    return runs_payload(store, reports, scope, _limit(limit))


@router.get("/api/daily/{run_date}", dependencies=[Depends(require_session)])
def daily(run_date: str, store: ReadOnlyStore = Depends(get_store), reports: Path = Depends(reports_dir)):
    payload = daily_payload(store, reports, run_date)
    if payload is None:
        raise ApiError("not_found", "No daily run for that date.")
    return payload


@router.get("/api/issues/{issue_key}", dependencies=[Depends(require_session)])
def issue(issue_key: str, store: ReadOnlyStore = Depends(get_store), reports: Path = Depends(reports_dir)):
    payload = issue_payload(store, reports, issue_key)
    if payload is None:
        raise ApiError("not_found", "Unknown issue.")
    return payload


@router.get("/api/positions", dependencies=[Depends(require_session)])
def positions(request: Request, asset: str | None = None, store: ReadOnlyStore = Depends(get_store)):
    if asset is not None and asset not in ASSET_CLASSES:
        raise ApiError("bad_request", "asset must be one of stock, fund, bond, cash.")
    return positions_payload(store, request.app.state.cfg, asset)


@router.get("/api/securities/{key}", dependencies=[Depends(require_session)])
def security(key: str, store: ReadOnlyStore = Depends(get_store)):
    payload = security_payload(store, key)
    if payload is None:
        raise ApiError("not_found", "No such security.")
    return payload


@router.get("/api/stocks", dependencies=[Depends(require_session)])
def stocks(q: str | None = None, list_name: str | None = Query(None, alias="list"),
           store: ReadOnlyStore = Depends(get_store)):
    return stocks_payload(store, q, list_name)


@router.get("/api/recommendations", dependencies=[Depends(require_session)])
def recommendations(request: Request, q: str | None = None, list_name: str | None = Query(None, alias="list"),
                    source: str = "all", store: ReadOnlyStore = Depends(get_store)):
    if source not in RECOMMENDATION_SOURCES:
        raise ApiError("bad_request", "source must be one of all, agent, screen.")
    return recommendations_payload(store, request.app.state.cfg, q, list_name, source)


@router.get("/api/stocks/{key}", dependencies=[Depends(require_session)])
def stock(key: str, request: Request, store: ReadOnlyStore = Depends(get_store)):
    payload = stock_payload(store, key, request.app.state.cfg)
    if payload is None:
        raise ApiError("not_found", "No such stock in the latest issue.")
    return payload


@router.get("/api/strategy/whatif", dependencies=[Depends(require_session)])
def strategy_whatif(stocks: float, bonds: float, cash: float, store: ReadOnlyStore = Depends(get_store)):
    return whatif_payload(store, stocks, bonds, cash)


@router.get("/api/archive", dependencies=[Depends(require_session)])
def archive(limit: int = 50, store: ReadOnlyStore = Depends(get_store), reports: Path = Depends(reports_dir)):
    return archive_payload(reports, store.issue_dates(), _limit(limit), store.daily_analysis_dates())


@router.get("/api/reports/{name}", dependencies=[Depends(require_session)])
def report(name: str, request: Request, reports: Path = Depends(reports_dir)):
    if not REPORT_NAME.match(name):
        raise ApiError("not_found", "No such report.")
    path = reports / name
    if not path.is_file():
        raise ApiError("not_found", "No such report.")
    kind = name.rsplit(".", 1)[1]
    if kind == "html":
        body = REMOTE_LINK.sub("", path.read_text(encoding="utf-8"))
        body = served_text(body, program_folders(request.app.state.cfg))  # #233: server paths and file: pictures
        return Response(body, media_type=CONTENT_TYPES[kind], headers={"Content-Security-Policy": REPORT_HTML_CSP})
    if kind == "md":
        text = path.read_text(encoding="utf-8")
        body = served_text(text, program_folders(request.app.state.cfg))
        if body != text:  # a report with no such paths is still served as the file (#233)
            return Response(body, media_type=CONTENT_TYPES[kind])
    headers = {"Content-Disposition": f'inline; filename="{name}"'} if kind == "pdf" else None
    return FileResponse(path, media_type=CONTENT_TYPES[kind], headers=headers)


def _limit(limit: int) -> int:
    return max(1, min(int(limit), 500))
