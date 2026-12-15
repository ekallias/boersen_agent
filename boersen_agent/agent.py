"""Orchestration: newsletter ingestion, evaluation, reports."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

from . import attachments, backfill, brief, brief_email, chart_data, charts, concentration, mailer, pdfreport, pricechart, report, splits, weekly
from . import rules as R
from .i18n import _
from .names import nice_name
from .stop_view import stop_caption
from .analyst import AnalystError, analyse, build_facts
from .marketdata import DataError
from .newsletter import Issue, issue_age_days, name_key, parse_pdf
from .portfolio import holdings, valuation
from .signals import compute_market, zins_at_dates
from .suggest import UniverseIndex, evaluate, held_weeks_since, live_metrics, sector_kuv
from .symbols import isin_row, name_row, same_share_class

LOOKUP_BUDGET = 25

# The file names `prepare` writes into the hand-off folder, and the issue files of any issue key (#188).
HANDOFF_FILES = frozenset({"manifest.json", "prompt.md", "schema.json", "daily_facts.json", "daily_analysis.json"})
HANDOFF_ISSUE_FILE = re.compile(r"issue-.+_(facts\.json|analysis\.json|newsletter\.txt)")


@dataclass
class Context:
    issue: dict | None
    dashboard: dict | None
    market: object
    suggestions: list
    portfolio: dict
    previous: dict
    notes: list[str]
    issue_rows: dict


class Agent:
    def __init__(self, cfg, store, market, paperless=None, now: datetime | None = None, ai_client=None):
        self.cfg, self.store, self.market, self.paperless = cfg, store, market, paperless
        self.ai_client = ai_client
        from . import i18n
        i18n.set_lang(cfg.report_language)
        self.now = now or datetime.now()
        self.today = self.now.date()
        self._lookups = 0
        self._lookup_limit = LOOKUP_BUDGET
        self._misses: set[str] = set()  # queries the provider had no match for, this run (#154 review)
        self.notes: list[str] = []

    # ------------------------------------------------------------------ ingestion
    def _correspondent_id(self) -> int:
        for c in self.paperless.list_correspondents():
            if c["name"].strip().lower() == self.cfg.correspondent.strip().lower():
                return c["id"]
        raise RuntimeError(f"Paperless correspondent {self.cfg.correspondent!r} not found")

    def ingest(self) -> list[str]:
        """Pull newsletters from Paperless that were not seen before. Returns new issue keys."""
        if self.paperless is None:
            raise RuntimeError("Paperless is not configured (PAPERLESS_URL / PAPERLESS_TOKEN)")
        cid = self._correspondent_id()
        folder = self.cfg.data_dir / "newsletters"
        folder.mkdir(parents=True, exist_ok=True)
        new = []
        for doc in self.paperless.iter_documents(correspondent__id=cid, ordering="created"):
            if self.store.has_doc(doc["id"]):
                continue
            pdf = folder / f"{doc['created'][:10]}_{doc['id']}.pdf"
            if not pdf.exists():
                self.paperless.download_document(doc["id"], pdf)
            key = self.ingest_file(pdf, doc_id=doc["id"])
            if key:
                new.append(key)
        return new

    def ingest_file(self, pdf: Path, doc_id: int | None = None) -> str | None:
        try:
            issue: Issue = parse_pdf(Path(pdf))
        except Exception as e:  # noqa: BLE001 - keep going with the other documents
            if doc_id is not None:
                self.store.mark_doc(doc_id, None, f"parse failed: {e}")
            self.notes.append(f"could not parse {Path(pdf).name}: {e}")
            return None
        if self.store.has_issue(issue.key):
            if doc_id is not None:
                self.store.mark_doc(doc_id, issue.key, "duplicate upload")
            return None
        self.store.save_issue(issue, doc_id, self.now.isoformat(timespec="seconds"))
        if doc_id is not None:
            self.store.mark_doc(doc_id, issue.key, "ingested")
        return issue.key

    # ------------------------------------------------------------------ symbols
    def allow_lookups(self, extra: int) -> None:
        """Raise this run's search allowance by `extra` searches (used by the history backfill, #154 review)."""
        self._lookup_limit = max(self._lookup_limit, self._lookups + extra)

    def _lookup(self, query: str, enabled: bool = True):
        if not enabled or not self.cfg.auto_lookup or self._lookups >= self._lookup_limit:
            return None
        if query in self._misses:  # already searched this run without a hit: do not search again
            return None
        self._lookups += 1
        try:
            hits = self.market.provider.search(query)
        except DataError as e:
            self.market.errors.append(f"symbol lookup failed for {query}: {e}")
            return None
        if not hits:
            self._misses.add(query)
            return None
        return hits[0]

    def symbol_for(self, isin: str | None, name: str | None, lookup: bool = True) -> tuple[str | None, bool]:
        """The stored symbol; with lookup=True a provider search may fill it in (#154: a dry run uses False)."""
        # The stored rows are read by the shared mapping (symbols.py, #155); the web view uses the same rules.
        if isin:
            row = isin_row(self.store.db, isin)
            if row:
                return row["symbol"], bool(row["verified"])
            hit = self._lookup(isin, lookup)
            if hit:
                self.store.set_symbol(isin, hit.symbol, name or hit.name, hit.currency, "lookup", False)
                return hit.symbol, False
        if name:
            k = name_key(name)
            row = name_row(self.store.db, name)
            # A row cached for the other share class (old rows keep the plain key) is never used
            # and never overwritten; the stored name tells the class.
            same_class = same_share_class(row, name)
            if same_class:
                return row["symbol"], bool(row["verified"])
            if not isin:
                hit = self._lookup(name, lookup)
                if hit:
                    if row is None:
                        self.store.set_name_symbol(k, name, hit.symbol, "lookup", False)
                    return hit.symbol, False
        return None, False

    # ------------------------------------------------------------------ evaluation
    def _live(self, symbol: str | None):
        if not symbol:
            return None
        daily = self.market.daily_with_quote(symbol)
        q = self.market.quote(symbol)
        return live_metrics(daily, self.now, self.cfg.rule("nine_month_weeks"), self.cfg.rule("rs_months"),
                            q.previous_close if q else None)

    def context(self, issue_key: str | None = None, with_candidates: bool = True,
                newsletter_scope: bool = True) -> Context:
        iss = (self.store.latest_issue() if issue_key is None else
               next((dict(r) for r in self.store.db.execute("SELECT * FROM issues WHERE issue_key=?",
                                                              (issue_key,))), None))
        dash = json.loads(iss["dashboard"]) if iss else None
        rows = {t: self.store.rows(t, iss["issue_key"]) if iss else [] for t in ("dispo", "universe", "sectors", "calls")}
        uidx = UniverseIndex(rows["universe"])
        age = issue_age_days(iss["issue_date"], self.today) if iss else None
        mstate = compute_market(self.market, self.cfg, dash, self.now, iss["issue_date"] if iss else None)

        hold = holdings(self.store)
        fund_allocations = {}
        for h in hold:
            if h.asset != "fund":
                continue
            symbol, _ = self._resolve_holding(h)
            # the split from config.toml ([fund_allocations]) wins over the data provider
            allocation = self.cfg.fund_allocations.get(h.key.upper()) or (
                self.market.asset_allocation(symbol) if symbol else None)
            if allocation:
                fund_allocations[h.key] = allocation
            else:
                source = self.market.provider.name
                self.notes.append(f"fund allocation unavailable for {h.name} ({source}); exposure remains unclassified")
        port = valuation(hold, self.market, self.cfg, lambda h: self._resolve_holding(h), fund_allocations)
        dispo_by_isin = {d["isin"]: d for d in rows["dispo"]}
        sug, seen = [], set()

        def add(key, name, isin, in_port, dispo, held_weeks=None, candidate=False, uni=None, match=0.0,
                fund=False, symbol=None):
            if key in seen:
                return
            seen.add(key)
            sym, ver = (symbol, True) if symbol else self.symbol_for(isin, name)
            if uni is None and not fund:
                uni, match = uidx.match(name)
            sk = sector_kuv(dispo.get("sector") if dispo else None, rows["sectors"])
            live = self._live(sym)
            s = evaluate(key=key, name=name, isin=isin, symbol=sym, symbol_verified=ver, in_portfolio=in_port,
                         dispo=dispo, uni=uni, uni_match=match,
                         list_size=uidx.list_sizes.get(uni["list"]) if uni else None, sect_kuv=sk,
                         live=live, market=mstate, cfg=self.cfg, newsletter_age=age,
                         held_weeks=held_weeks, candidate=candidate)
            if fund:
                s.reasons.append({"text": "fund/ETF: only the price rules apply (no newsletter stock data)",
                                  "marker": "", "pts": 0})
            sug.append(s)

        for h in hold:
            if h.cash_like:
                continue
            d = dispo_by_isin.get(h.isin) if h.isin else None
            if d is None and rows["dispo"] and h.asset == "stock":
                d = next((x for x in rows["dispo"] if name_key(x["name"]) == name_key(h.name)), None)
            add(h.isin or h.symbol, h.name, h.isin, True, d, held_weeks_since(h.first_date, self.today),
                fund=h.asset == "fund", symbol=h.symbol)
        if newsletter_scope:
            for d in rows["dispo"]:
                add(d["isin"], d["name"], d["isin"], False, d)
        if with_candidates and uidx.rows:
            dispo_keys = {name_key(d["name"]) for d in rows["dispo"]}
            picks = 0
            for r in uidx.rows[: self.cfg.rule("candidate_top_n")]:
                if picks >= self.cfg.rule("max_new_candidates"):
                    break
                if r["ht"] != "H" or name_key(r["name"]) in dispo_keys or name_key(r["name"]) in seen:
                    continue
                kuv_ok = r["kuv"] is not None and r["kuv"] <= self.cfg.rule("kuv_normal_max")
                kbv_ok = r["kuv"] is None and r["kbv"] is not None and r["kbv"] <= self.cfg.rule("kbv_fair_max")
                if not (kuv_ok or kbv_ok):
                    continue
                picks += 1
                add("name:" + name_key(r["name"]), r["name"], None, False, None, candidate=True, uni=r, match=1.0)

        prev = self.store.previous_suggestions("daily", self.today.isoformat())
        return Context(iss, dash, mstate, sug, port, prev, self.notes + self.market.errors + self.market.notes, rows)

    def _resolve_holding(self, h, lookup: bool = True):
        if h.symbol:
            return h.symbol, True
        return self.symbol_for(h.isin, h.name, lookup)

    # ------------------------------------------------------------------ AI
    def _analyse(self, ctx, scope: str, changes=None, pdf: Path | None = None):
        if not self.cfg.ai_enabled:
            return None, "disabled in config ([ai] enabled = false)"
        if self.cfg.ai_mode == "handoff":
            return None, "hand-off mode: run `prepare`, write the analysis, then `finish`"
        prev = self.store.last_analysis(before=None)
        facts = build_facts(ctx, scope, self.now, changes, prev)
        effort = self.cfg.ai_effort_issue if scope == "issue" else self.cfg.ai_effort_daily
        try:
            model = (self.cfg.ai_model_issue if scope == "issue" else self.cfg.ai_model_daily) or self.cfg.ai_model
            a = analyse(facts, model=model, effort=effort, pdf=pdf, client=self.ai_client,
                        max_tokens=self.cfg.ai_max_tokens, base_url=self.cfg.ai_base_url,
                        server_fallbacks=self.cfg.ai_server_fallbacks)
        except AnalystError as e:
            return None, str(e)
        if scope != "issue":  # an issue's analysis is stored with its suggestions in biweekly() (issue #87)
            self.store.save_analysis(self.today.isoformat(), scope, a, self.now.isoformat(timespec="seconds"))
        return a, None

    # ------------------------------------------------------------------ charts
    def _charts(self, ctx, name: str, issue_scope: bool) -> dict:
        folder = self.cfg.reports_dir / ".charts"
        folder.mkdir(parents=True, exist_ok=True)
        out: dict = {}

        def go(key, fn, *args):
            try:
                out[key] = fn(*args, folder / f"{name}_{key}.png")
            except Exception as e:  # noqa: BLE001 - a broken chart must not stop the report
                self.notes.append(f"chart {key} failed: {e}")

        go("allocation", charts.allocation, ctx.portfolio["rows"])
        held = [s for s in ctx.suggestions if s.in_portfolio and s.live]
        try:
            out["stop_distance"] = charts.stop_distance(
                [{"name": s.name, "dist": s.live.get("dist_to_stop_pct"),
                  "breach": s.live.get("stop_breach_confirmed")} for s in held],
                folder / f"{name}_stop_distance.png", self.cfg.rule("near_stop_pct"))
        except Exception as e:  # noqa: BLE001 - a broken chart must not stop the report
            self.notes.append(f"position charts failed: {e}")
        go("value_history", charts.value_history, self.store.snapshots())
        if issue_scope:
            data = self._issue_chart_data(ctx)
            out.update(data)  # raw data for the SVG charts in the report
            go("gesamt_history", charts.gesamt_history, data["gesamt_rows"])
            go("zins_history", charts.zins_history, data["zins_rows"])
            scatter = data["scatter"]
            go("rs_kuv", charts.rs_kuv, scatter["universe"], scatter["highlights"], scatter["top_n"],
               scatter["kuv_max"])
        return {k: v for k, v in out.items() if v}

    def _issue_chart_data(self, ctx, ingested_until: str | None = None) -> dict:
        """The history and scatter data of an issue report's charts. `ingested_until` leaves out issues that
        were ingested after that time (for rebuilding an older run)."""
        hist = [dict(r) for r in self.store.db.execute(
            "SELECT issue_date, dashboard FROM issues WHERE ? IS NULL OR ingested_at <= ? OR issue_key = ?"
            " ORDER BY issue_date", (ingested_until, ingested_until, (ctx.issue or {}).get("issue_key")))]
        gesamt_rows = [{"date": h["issue_date"], "score": json.loads(h["dashboard"]).get("gesamt", {}).get("score")}
                       for h in hist]
        comp = zins_at_dates(self.market, self.cfg, [h["issue_date"] for h in hist])
        zins_rows = [(h["issue_date"], json.loads(h["dashboard"]).get("zinsstruktur_value"), comp.get(h["issue_date"]))
                     for h in hist]
        groups = {"newsletter buy (K)": [s.universe for s in ctx.suggestions if s.newsletter_rec == "K" and s.universe],
                  "your holdings": [s.universe for s in ctx.suggestions if s.in_portfolio and s.universe],
                  "new candidates": [s.universe for s in ctx.suggestions if s.newsletter_rec is None
                                     and not s.in_portfolio and s.universe]}
        scatter = {"universe": ctx.issue_rows["universe"], "highlights": groups,
                   "top_n": self.cfg.rule("rs_top_n"), "kuv_max": self.cfg.rule("kuv_normal_max")}
        return {"gesamt_rows": gesamt_rows, "zins_rows": zins_rows, "scatter": scatter}

    CHARTED_ACTIONS = ("SELL", "REDUCE", "REVIEW", "BUY")

    def _idea_series(self, ctx, analysis) -> list[dict]:
        """The new ideas of the AI analysis, with their weekly closes where a market symbol exists."""
        if not analysis:
            return []
        calls = analysis.calls_by_key()
        strategy = self.ctx_strategy(ctx)
        out = []
        for s in ctx.suggestions:
            call = (analysis.data.get("new_ideas") and next(
                (c for c in analysis.data["new_ideas"] if c["key"] == s.key), None))
            if not call:
                continue
            closes, stops, dates, avg = [], [], None, None
            if s.symbol:
                try:
                    done = R.weekly(self.market.daily_with_quote(s.symbol), self.now)[0]
                    closes, stops = brief._series([c for _d, c in done], self.cfg.rule("nine_month_weeks"))
                    dates = brief._chart_dates([d for d, _c in done], len(closes)) if closes else None
                    avg = pricechart.window_averages([c for _d, c in done], brief.CHART_WEEKS) if closes else None
                except Exception as e:  # noqa: BLE001 - a missing chart must not stop the report
                    self.notes.append(f"no price chart for {s.name}: {e}")
            uni = s.universe or {}
            live = s.live or {}
            out.append({"name": nice_name(s.name), "action": call["action"], "closes": closes, "stops": stops,
                        "dates": dates, "averages": avg, "today": live.get("price"), "caption": "", "key": s.key, "isin": s.isin,
                        "rule_action": s.action, "rule_confidence": s.confidence,
                        "rs": uni.get("rs"), "kuv": uni.get("kuv"), "kbv": uni.get("kbv"),
                        "newsletter_rec": s.newsletter_rec, "in_fund": False,
                        "stock_share": strategy.get("stocks"), "stock_target": strategy.get("stocks_target")})
        return out

    def ctx_strategy(self, ctx) -> dict:
        """Actual stock share and the target, for the strategy fit in the buy sections."""
        actual = (ctx.portfolio.get("strategy") or {}).get("actual_pct") or {}
        return {"stocks": actual.get("stocks"), "stocks_target": self.cfg.strategy_targets.get("stocks")}

    def _stock_series(self, ctx, analysis) -> list[dict]:
        """Weekly closes and rolling stop for every stock labelled SELL, REDUCE, REVIEW or BUY (AI call or rule)."""
        calls = analysis.calls_by_key() if analysis else {}
        order = {a: i for i, a in enumerate(self.CHARTED_ACTIONS)}
        chosen = []
        for s in ctx.suggestions:
            ai_action = (calls.get(s.key) or {}).get("action")
            if s.action in order or ai_action in order:
                best = min([order[a] for a in (s.action, ai_action) if a in order])
                chosen.append((best, s, ai_action or s.action))
        out = []
        for _rank, s, code in sorted(chosen, key=lambda t: (t[0], -t[1].confidence)):
            if not s.symbol:
                self.notes.append(f"no price chart for {s.name}: no market symbol")
                continue
            try:
                done = R.weekly(self.market.daily_with_quote(s.symbol), self.now)[0]
            except Exception as e:  # noqa: BLE001 - one bad symbol must not stop the report
                self.notes.append(f"no price chart for {s.name}: {e}")
                continue
            closes, stops = brief._series([c for _d, c in done], self.cfg.rule("nine_month_weeks"))
            if not closes:
                continue
            dates = brief._chart_dates([d for d, _c in done], len(closes))
            live = s.live or {}
            price = live.get("price")
            caption = stop_caption(live)  # a broken 9-month low is the caption's stop (#173, #219)
            uni = s.universe or {}
            strategy = self.ctx_strategy(ctx)
            out.append({"name": nice_name(s.name), "action": code, "closes": closes, "stops": stops,
                        "dates": dates, "averages": pricechart.window_averages([c for _d, c in done], brief.CHART_WEEKS),
                        "today": price, "caption": caption, "key": s.key, "isin": s.isin,
                        "rule_action": s.action, "rule_confidence": s.confidence,
                        "rs": uni.get("rs"), "kuv": uni.get("kuv"), "kbv": uni.get("kbv"),
                        "newsletter_rec": s.newsletter_rec, "in_fund": s.newsletter_rec in ("K", "H"),
                        "stock_share": strategy.get("stocks"), "stock_target": strategy.get("stocks_target")})
        return out

    def _stock_charts(self, ctx, name: str, analysis) -> list[Path]:
        """Price charts (weekly closes, 9-month stop) for every stock whose AI call or rule label is
        SELL, REDUCE, REVIEW or BUY, in pages of six."""
        calls = analysis.calls_by_key() if analysis else {}
        order = {a: i for i, a in enumerate(self.CHARTED_ACTIONS)}
        chosen = []
        for s in ctx.suggestions:
            ai_action = (calls.get(s.key) or {}).get("action")
            if s.action in order or ai_action in order:
                best = min([order[a] for a in (s.action, ai_action) if a in order])
                chosen.append((best, s))
        panels = []
        for _rank, s in sorted(chosen, key=lambda t: (t[0], -t[1].confidence)):
            if not s.symbol:
                self.notes.append(f"no price chart for {s.name}: no market symbol")
                continue
            try:
                weekly = R.weekly(self.market.daily_with_quote(s.symbol), self.now)[0]
            except Exception as e:  # noqa: BLE001 - one bad symbol must not stop the report
                self.notes.append(f"no price chart for {s.name}: {e}")
                continue
            panels.append({"name": s.name, "weekly": weekly})
        folder = self.cfg.reports_dir / ".charts"
        folder.mkdir(parents=True, exist_ok=True)
        paths = []
        for i in range(0, len(panels), 4):
            try:
                p = charts.price_vs_stop(panels[i:i + 4], folder / f"{name}_stocks_{i // 4 + 1}.png",
                                         self.cfg.rule("nine_month_weeks"))
            except Exception as e:  # noqa: BLE001
                self.notes.append(f"stock charts failed: {e}")
                p = None
            if p:
                paths.append(p)
        return paths

    # ------------------------------------------------------------------ outputs
    def _publish(self, pdf: Path, title: str) -> None:
        if self.cfg.upload_reports and self.paperless is not None:
            try:
                self.paperless.upload_document(pdf, title=title, tags=self.cfg.report_tags or None)
            except Exception as e:  # noqa: BLE001
                self.notes.append(f"upload to Paperless failed: {e}")
        if self.cfg.email_enabled:
            try:
                mailer.send_report(self.cfg, pdf, title)
            except Exception as e:  # noqa: BLE001
                self.notes.append(f"e-mail failed: {e}")

    def _conclusion(self, key: str) -> dict | None:
        """The closing commentary of the issue's newsletter page, shown at the bottom of page 1."""
        src = self._issue_pdf_path(key)
        if not (self.cfg.conclusion_page and src):
            return None
        try:
            block = attachments.conclusion_block(src, self.cfg.conclusion_page)
        except Exception as e:  # noqa: BLE001 - the report is still complete without it
            self.notes.append(f"newsletter conclusion not shown: {e}")
            return None
        block["issue"] = key
        return block

    def _issue_pdf_path(self, issue_key: str) -> Path | None:
        r = self.store.db.execute("SELECT doc_id FROM issues WHERE issue_key=?", (issue_key,)).fetchone()
        folder = self.cfg.data_dir / "newsletters"
        if r and r[0]:
            hits = sorted(folder.glob(f"*_{r[0]}.pdf"))
            if hits:
                return hits[0]
            if self.paperless is not None:
                folder.mkdir(parents=True, exist_ok=True)
                dest = folder / f"issue-{issue_key}_{r[0]}.pdf"
                try:
                    return self.paperless.download_document(r[0], dest)
                except Exception as e:  # noqa: BLE001
                    self.notes.append(f"could not download the issue PDF from Paperless: {e}")
        return None

    def _save_chart_inputs(self, run_date: str, scope: str, ctx, figs: dict | None = None,
                           brief_actions: list | None = None) -> None:
        """Store this run's chart inputs so the web view can redraw its charts. A failure is noted, not raised,
        so that it cannot stop the report."""
        try:
            chart_data.save(self.store, run_date, scope, figs or {}, chart_data.regime_rows(ctx.market),
                            brief_actions)
        except Exception as e:  # noqa: BLE001 - chart storage must not stop the report
            self.notes.append(f"chart inputs not saved for {scope}: {e}")

    def biweekly(self, issue_key: str | None = None, pdf: Path | None = None, precomputed=None,
                 after_render=None) -> Path:
        """after_render (hand-off finish, #172) gets the store write once the PDF exists, and runs it: a failed write
        then stops this report, and the caller sees the error. Without it the write happens before the report, as it
        always did (#87), so the run and API paths keep their order."""
        ctx = self.context(issue_key, with_candidates=True, newsletter_scope=True)
        if not ctx.issue:
            raise RuntimeError("no newsletter ingested yet")
        key = ctx.issue["issue_key"]
        prev_issue = self.store.latest_issue(before=ctx.issue["issue_date"])
        prev_rows = self.store.rows("dispo", prev_issue["issue_key"]) if prev_issue else []
        changes = report.dispo_changes(prev_rows, ctx.issue_rows["dispo"]) if prev_issue else []
        analysis, err = precomputed or self._analyse(ctx, "issue", changes, pdf or self._issue_pdf_path(key))
        figs = self._charts(ctx, key, True)
        figs["stock_series"] = self._stock_series(ctx, analysis)
        figs["idea_series"] = self._idea_series(ctx, analysis)
        self._save_chart_inputs(self.today.isoformat(), "issue:" + key, ctx, figs=figs)
        ctx.notes = list(dict.fromkeys(ctx.notes + self.notes))

        def store_run() -> None:
            # Suggestions and the analysis go in one transaction (issue #87).
            self.store.save_issue_run(self.today.isoformat(), "issue:" + key, analysis,
                                      self.now.isoformat(timespec="seconds"), [s.as_dict() for s in ctx.suggestions])

        if after_render is None:
            store_run()
        self.cfg.reports_dir.mkdir(parents=True, exist_ok=True)
        if self.cfg.keep_markdown:
            (self.cfg.reports_dir / f"{key}_newsletter-report.md").write_text(
                report.biweekly(ctx, prev_issue, prev_rows, self.cfg, self.now, analysis, err), encoding="utf-8")
        figs["conclusion"] = self._conclusion(key)
        out = weekly.render_issue(ctx, analysis, err, self.now, changes, figs, ctx.notes, pdfreport.DISCLAIMER,
                                  self.cfg.reports_dir / f"{key}_newsletter-report.pdf")
        if after_render is not None:
            after_render(store_run)  # after the PDF, before the upload, so a failed upload keeps the analysis (#172)
        self._publish(out, f"Börsen-Agent Bericht Ausgabe {key}")
        return out

    def _scan_splits(self) -> None:
        """Stores suspected unrecorded splits (#168). Part of the daily job: the timer runs `run`, and `finish` also
        comes through daily(), so both store the findings."""
        try:
            splits.scan(self.store, self.cfg.provider, self.today)
        except Exception as e:  # noqa: BLE001 - the warning is optional; the daily job goes on
            self.notes.append(f"suspected splits not checked: {type(e).__name__}: {e}")

    def daily(self, precomputed=None, after_render=None) -> Path:
        """after_render (hand-off finish, #172) is called with the analysis write once the brief is written, before the
        upload. Without it the analysis is not stored here."""
        backfill.refresh_daily(self)  # every stock on the backfill list, once per day, before anything else prices (#154)
        self._scan_splits()  # from the prices just refreshed (#168)
        ctx = self.context(with_candidates=False, newsletter_scope=False)
        backfill.write_no_data(self)  # the no-data list, after this run's price tries (#154)
        day = self.today.isoformat()
        self.store.save_snapshot(day, ctx.portfolio["total_eur"],
                                 {"rows": ctx.portfolio["rows"], "equity_share": ctx.portfolio["equity_share"]})
        analysis, err = precomputed or self._analyse(ctx, "daily")
        ctx.notes = list(dict.fromkeys(ctx.notes + self.notes))
        self.store.save_suggestions(day, "daily", [s.as_dict() for s in ctx.suggestions])
        self.cfg.reports_dir.mkdir(parents=True, exist_ok=True)
        if self.cfg.keep_markdown:
            (self.cfg.reports_dir / f"{day}_daily-brief.md").write_text(
                report.daily(ctx, self.cfg, self.now, analysis, err), encoding="utf-8")
        items = report.daily_action_items(ctx, analysis)

        weekly_done: dict[str, list | None] = {}

        def weekly_for(symbol: str):
            if symbol not in weekly_done:
                try:
                    weekly_done[symbol] = R.weekly(self.market.daily_with_quote(symbol), self.now)[0]
                except Exception as e:  # noqa: BLE001 - a missing history must not stop the brief
                    self.notes.append(f"no price history for {symbol}: {e}")
                    weekly_done[symbol] = None
            return weekly_done[symbol]

        def closes_for(symbol: str) -> list[float] | None:
            done = weekly_for(symbol)
            return [c for _d, c in done] if done else None

        def dates_for(symbol: str) -> list[str] | None:
            done = weekly_for(symbol)
            return [d for d, _c in done] if done else None

        data = brief.daily_data(ctx, analysis, self.now, items[:brief.MAX_ACTIONS], closes_for,
                                self.cfg.strategy_targets, len(items), self.cfg.rule("nine_month_weeks"),
                                self.cfg.report_language,
                                market=brief.market_quotes(self.market.quote, self.now, self.cfg.market_items),
                                dates_for=dates_for,
                                changes=brief.changes_since_last_brief(self.store, ctx, analysis, day),
                                concentration_limit=concentration.limit_from(self.cfg.rules),
                                fund_split_keys=set(self.cfg.fund_allocations))
        self._save_chart_inputs(day, "daily", ctx, brief_actions=data["actions"])
        out = self.cfg.reports_dir / f"{day}_daily-brief.html"  # the daily brief is HTML only: no PDF, no upload (#264)
        out.write_text(brief.render(data), encoding="utf-8")
        if after_render is not None and analysis is not None:
            after_render(lambda: self.store.save_analysis(day, "daily", analysis,
                                                          self.now.isoformat(timespec="seconds")))
        if self.cfg.email_enabled:
            mail_html = out.with_name(f"{day}_daily-brief-email.html")
            mail_html.write_text(brief_email.render_email(data, web_url=self.cfg.web_public_url, run_date=day),
                                 encoding="utf-8")
            try:
                mailer.send_html(self.cfg, mail_html.read_text(encoding="utf-8"),
                                 brief_email.subject(data, day))
            except Exception as e:  # noqa: BLE001
                self.notes.append(f"e-mail failed: {e}")
        return out

    # ------------------------------------------------------------------ hand-off mode
    def prepare(self, out: Path, issue_key: str | None = None) -> dict:
        """Ingest new issues and write, per report, the fact pack, prompt and schema for an outside analyst
        (e.g. the Claude session that runs this command). Returns the task list."""
        from .analyst import SCHEMA, system_prompt
        out.mkdir(parents=True, exist_ok=True)
        # Only the hand-off's own file names are removed (#188): folders and every other file stay as they are.
        # A symbolic link with one of these names is removed; the file it points to is not touched.
        for old in out.iterdir():
            if old.is_dir() and not old.is_symlink():
                continue
            if old.name in HANDOFF_FILES or HANDOFF_ISSUE_FILE.fullmatch(old.name):
                old.unlink()
        new = self.ingest() if self.paperless is not None else []
        (out / "prompt.md").write_text(system_prompt(), encoding="utf-8")
        (out / "schema.json").write_text(json.dumps(SCHEMA, indent=1), encoding="utf-8")
        prev = self.store.last_analysis()
        tasks = []
        if new or issue_key:
            key = issue_key or new[-1]
            ctx = self.context(key, with_candidates=True, newsletter_scope=True)
            prev_issue = self.store.latest_issue(before=ctx.issue["issue_date"])
            changes = (report.dispo_changes(self.store.rows("dispo", prev_issue["issue_key"]), ctx.issue_rows["dispo"])
                       if prev_issue else [])
            facts = build_facts(ctx, "issue", self.now, changes, prev)
            pdf = self._issue_pdf_path(key)
            txt = None
            if pdf:
                try:
                    from .newsletter import page_count, page_text
                    n = page_count(pdf)
                    pages = [page_text(pdf, p, layout=p >= 6) for p in range(1, min(n, 8) + 1)]
                    txt = out / f"issue-{key}_newsletter.txt"
                    txt.write_text("\n\f".join(pages), encoding="utf-8")   # pages 1-8: text, dashboard, Dispo-Liste
                except Exception as e:  # noqa: BLE001
                    self.notes.append(f"could not extract the newsletter text: {e}")
            tasks.append({"scope": "issue", "issue": key, "facts": str(out / f"issue-{key}_facts.json"),
                          "newsletter_pdf": str(pdf) if pdf else None,
                          "newsletter_text": str(txt) if txt else None,
                          "output": str(out / f"issue-{key}_analysis.json")})
            Path(tasks[-1]["facts"]).write_text(json.dumps(facts, ensure_ascii=False, indent=1, default=str), "utf-8")
        ctx = self.context(with_candidates=False, newsletter_scope=False)
        facts = build_facts(ctx, "daily", self.now, None, prev)
        tasks.append({"scope": "daily", "facts": str(out / "daily_facts.json"), "newsletter_pdf": None,
                      "output": str(out / "daily_analysis.json")})
        Path(tasks[-1]["facts"]).write_text(json.dumps(facts, ensure_ascii=False, indent=1, default=str), "utf-8")
        manifest = {"prompt": str(out / "prompt.md"), "schema": str(out / "schema.json"), "tasks": tasks,
                    "notes": list(dict.fromkeys(self.notes + self.market.errors + self.market.notes))}
        (out / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=1), "utf-8")
        return manifest

    def finish(self, out: Path, model: str = "claude-code-session") -> dict:
        """Check the analysis written for each of `prepare`'s tasks, then render and publish its report.
        An analysis that fails the checks gives the rules-only report, and the reason is in `problems` (#172).
        An analysis is stored only after its PDF is written. A task that fails for another reason is listed in
        `failed` and does not stop the other tasks; the command then exits non-zero."""
        from .analyst import complete_calls
        manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
        reports, problems, failed, done = [], [], [], {}
        store_failed: list[Exception] = []  # the store error of the task being run, if its write failed
        store_errors: list[Exception] = []  # kept until the other tasks have run, then raised (#172)

        def store_guard(write) -> None:
            """Runs a store write for a report that has its PDF. A failed write is recorded and re-raised, so the
            task stops here and the other tasks still run."""
            try:
                write()
            except Exception as e:
                store_failed.append(e)
                raise

        for t in manifest["tasks"]:
            scope = t["scope"]
            store_failed.clear()
            try:
                facts = json.loads(Path(t["facts"]).read_text(encoding="utf-8"))
                analysis, problem = self._handoff_analysis(t, facts, model)
                if problem:
                    problems.append(f"{scope}: {problem}")
                if scope == "issue":
                    path = self.biweekly(t["issue"], precomputed=(analysis, problem), after_render=store_guard)
                else:
                    path = self.daily(precomputed=(analysis, problem), after_render=store_guard)
            except Exception as e:  # noqa: BLE001 - one task's failure must not stop the other tasks (#172)
                failed.append(scope)
                if store_failed:  # the report's PDF was written; only its store write failed (#87)
                    store_errors.append(store_failed[0])
                    problems.append(f"{scope}: analysis not stored: {type(e).__name__}: {e}")
                else:
                    problems.append(f"{scope}: report not written: {type(e).__name__}: {e}")
                continue
            reports.append(str(path))
            if analysis is not None:
                done[scope] = analysis.data
        if store_errors:  # raised after the other tasks ran, so the run still stops with an error
            raise store_errors[0]
        last = done.get("daily") or done.get("issue") or {}
        return {"reports": reports, "problems": problems, "failed": failed, "headline": last.get("headline"),
                "alerts": [f"{c['key']}: {c['action']} ({c['confidence']})" for c in complete_calls(last)
                           if c["action"] in ("SELL", "REDUCE", "WATCH")]}

    def _handoff_analysis(self, t: dict, facts: dict, model: str):
        """The analysis written for one task, checked (#172): (Analysis, None) when the report can use it, else
        (None, the reason, which says the report is rules-only)."""
        from .analyst import Analysis, check, validate
        outp = Path(t["output"])
        if not outp.exists():
            return None, "no analysis file was written"
        try:
            raw = json.loads(outp.read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            return None, f"analysis file invalid: {e}"
        if isinstance(raw, dict):  # a null section counts as absent, so the report never gets None for a list (#172)
            raw = {k: v for k, v in raw.items() if v is not None}
        problems = check(raw)
        if problems:
            return None, "analysis not used, the report is rules-only: " + "; ".join(problems)
        try:
            data, warn = validate(raw, facts)
        except Exception as e:  # noqa: BLE001 - a gap in the checks gives the rules-only report, not a stopped run
            return None, f"analysis not used, the report is rules-only: {type(e).__name__}: {e}"
        for k in ("newsletter_picks", "new_ideas", "risks", "questions_for_user"):
            data.setdefault(k, [])
        data.setdefault("notes_for_next_run", "")
        return Analysis(data, model, {}, warn), None

    def run(self) -> list[Path]:
        out = []
        if self.paperless is not None:
            new = self.ingest()
            if new:
                backfill.auto_backfill(self)  # full history for new newsletter stocks, before the report (#154)
                out.append(self.biweekly(new[-1]))
        out.append(self.daily())  # includes the suspected-split scan (#168)
        return out


def today_str(d: date | None = None) -> str:
    return (d or date.today()).isoformat()
