"""Command line: python -m boersen_agent [--config config.toml] COMMAND ..."""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

from . import backfill
from . import config as C
from .agent import Agent
from .analyst import complete_calls
from .isin import is_valid_isin, looks_like_isin
from .marketdata import Market, make_provider
from .newsletter import name_key
from .paperless import PaperlessClient
from .portfolio import (holdings, import_csv, open_findings, plan_dismiss, plan_remove_split, plan_split,
                        ratio_text, record_split, record_trade)
from .rebuild import rebuild_issue_charts
from .store import Store


def _lot_line(x: dict) -> str:
    tag = " (imported)" if x["imported"] else ""
    return f"  {x['date']}  {x['kind']:<7} {x['quantity']:g} @ {x['price']:.2f}{tag}"


def _state_text(s: dict) -> str:
    return f"{s['quantity']:g} @ avg {s['avg_price']:.2f}"


def _split_preview(plan: dict, title: str) -> list[str]:
    s = plan["split"]
    who = s.get("name") or s.get("symbol") or s.get("isin")
    lines = [f"{title}: {who}, {s['ratio_new']:g}:{s['ratio_old']:g} on {s['date']}"]
    if plan["affected"]:
        lines.append(f"Trades before {s['date']} (stored as they are; the holding is adjusted from the split on):")
        lines += [_lot_line(x) for x in plan["affected"]]
    else:
        lines.append(f"No trades before {s['date']} for this security.")
    lines.append(f"Holding: {_state_text(plan['before'])}  ->  {_state_text(plan['after'])}")
    return lines


def _split_command(store, args, today) -> list[str]:
    """`portfolio split`: a dry run unless --apply. Refusals raise ValueError (the message is shown as the error)."""
    if args.remove is not None and args.dismiss:
        raise ValueError("--remove and --dismiss cannot be used together")
    if args.remove is not None:
        plan = plan_remove_split(store, args.remove)
        lines = _split_preview(plan, f"Remove split #{args.remove}")
        if not args.apply:
            return lines + ["Dry run: add --apply to remove this split."]
        store.remove_split(args.remove)
        return lines + ["Removed."]
    if args.dismiss:
        found = plan_dismiss(store, isin=args.isin, symbol=args.symbol, when=args.date or "")["findings"]
        lines = [f"Suspected split of {f.get('name') or f['symbol']} on {f['date']}, about {ratio_text(f['ratio'])}"
                 for f in found]
        if not args.apply:
            return lines + ["Dry run: add --apply to hide this suspected split."]
        for f in found:
            store.dismiss_split_finding(f["id"], today.isoformat())
        return lines + ["Hidden. Nothing else changed."]
    plan = plan_split(store, isin=args.isin, symbol=args.symbol, ratio=args.ratio or "", when=args.date or "",
                      today=today)
    lines = _split_preview(plan, "Split")
    if not args.apply:
        return lines + ["Dry run: add --apply to record this split."]
    sid = record_split(store, isin=args.isin, symbol=args.symbol, ratio=args.ratio, when=args.date, today=today)
    return lines + [f"Recorded as split #{sid}."]


def _print_splits(store) -> None:
    splits = store.splits()
    if splits:
        print("Recorded splits:")
        for s in splits:
            print(f"  #{s['id']}  {s['date']}  {s['ratio_new']:g}:{s['ratio_old']:g}  {s['name'] or s['symbol']}")
    shown = open_findings(store.split_findings(), splits)
    if shown:
        print("Suspected unrecorded splits (record with `portfolio split`, or hide with `portfolio split --dismiss`):")
        for f in shown:
            isin = f"  ISIN {f['isin']}" if f.get("isin") else ""
            print(f"  {f['date']}  about {ratio_text(f['ratio'])}  {f.get('name') or f['symbol']}"
                  f"  (symbol {f['symbol']}{isin})")


def build(args):
    cfg = C.load(args.config)
    store = Store(cfg.db_path)
    market = Market(store, make_provider(cfg), cfg.history_years,
                    live=getattr(args, "live", False), refresh=getattr(args, "refresh", False))
    pl = None
    if cfg.paperless_url and cfg.paperless_token:
        pl = PaperlessClient(cfg.paperless_url, cfg.paperless_token)
    return cfg, store, Agent(cfg, store, market, pl, datetime.now())


RECORDED_COMMANDS = ("run", "finish")  # their attempts go into the runs table, for the web view's notice (#83)


def _record_run(store: Store, command: str, started: datetime, ok: bool) -> None:
    """Write the run record. Never raises: a failed write must neither fail a good run nor hide the error of a
    failed one, so only a generic warning is printed (never the error text or any path)."""
    try:
        store.record_run(command, started.isoformat(timespec="seconds"),
                         datetime.now().isoformat(timespec="seconds"), ok)
    except Exception:
        print("warning: could not record this run in the database", file=sys.stderr)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="boersen_agent", description=__doc__)
    ap.add_argument("--live", action="store_true", help="use live quotes instead of the last daily close")
    ap.add_argument("--refresh", action="store_true", help="download market data again even if already tried today")
    ap.add_argument("--config", default="config.toml" if Path("config.toml").exists() else None,
                    help="config file (default: ./config.toml if present)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("run", help="daily job: ingest new newsletters (+ report), then the daily brief")
    p.add_argument("--json", action="store_true", help="print a JSON summary (for n8n and other automation)")
    sub.add_parser("daily", help="write the daily brief only")
    p = sub.add_parser("prepare", help="hand-off mode: ingest, then write fact packs for an outside analyst")
    p.add_argument("--out", default=None, help="hand-off folder (default: <data_dir>/handoff)")
    p.add_argument("--issue", default=None, help="also prepare the report for this (already ingested) issue, e.g. 2026-22")
    p = sub.add_parser("finish", help="hand-off mode: validate the written analyses, render and publish the PDFs")
    p.add_argument("--out", default=None, help="hand-off folder (default: <data_dir>/handoff)")
    p.add_argument("--model", default="claude-code-session", help="name of the model that wrote the analyses")
    sub.add_parser("ingest", help="pull new newsletters from Paperless; report on the newest new one")
    p = sub.add_parser("ingest-file", help="parse a local newsletter PDF (no Paperless)")
    p.add_argument("pdf")
    p = sub.add_parser("report", help="(re)write the newsletter report for an issue")
    p.add_argument("issue", nargs="?", help="issue key like 2026-22 (default: latest)")

    p = sub.add_parser("rebuild-charts", help="store the web view's chart data for an issue run that has none "
                                              "(from the database only: no downloads, no analysis)")
    p.add_argument("issue", nargs="?", help="issue key like 2026-22 (default: latest)")
    p.add_argument("--force", action="store_true", help="replace stored chart data (needs the issue key, never drops a chart; "
                                                      "back up the database first)")

    pp = sub.add_parser("portfolio", help="portfolio commands")
    ps = pp.add_subparsers(dest="pcmd", required=True)
    p = ps.add_parser("import", help="initial import from CSV")
    p.add_argument("csv")
    p.add_argument("--replace", action="store_true", help="drop all recorded transactions first")
    for kind in ("buy", "sell"):
        p = ps.add_parser(kind, help=f"record a {kind}")
        p.add_argument("--isin")
        p.add_argument("--symbol")
        p.add_argument("--name")
        p.add_argument("--qty", type=float, required=True)
        p.add_argument("--price", type=float, required=True)
        p.add_argument("--currency", default="EUR")
        p.add_argument("--fee", type=float, default=0.0)
        p.add_argument("--date", help="YYYY-MM-DD (default today)")
    ps.add_parser("show", help="list holdings")
    p = ps.add_parser("split", help="record a stock split (#168): a dry run unless --apply; "
                                    "--remove ID removes one, --dismiss hides a suspected one")
    p.add_argument("--isin")
    p.add_argument("--symbol")
    p.add_argument("--ratio", help="new:old, e.g. 10:1 for ten new shares per old one, 1:10 for a reverse split")
    p.add_argument("--date", help="first trading day on the new share count, YYYY-MM-DD")
    p.add_argument("--remove", type=int, metavar="ID", help="remove a recorded split (ids: portfolio show)")
    p.add_argument("--dismiss", action="store_true", help="hide the suspected unrecorded split on --date")
    p.add_argument("--apply", action="store_true", help="write (back up data/agent.db first)")

    sp = sub.add_parser("symbols", help="ISIN/name -> market symbol mapping")
    ss = sp.add_subparsers(dest="scmd", required=True)
    p = ss.add_parser("set", help="set or confirm a mapping")
    p.add_argument("isin")
    p.add_argument("symbol")
    p.add_argument("--name")
    ss.add_parser("list", help="show mappings, unverified first")

    p = sub.add_parser("history", help="full price history for the backfill list, and the no-data list (#154)")
    hs = p.add_subparsers(dest="hcmd", required=True)
    p = hs.add_parser("backfill", help="fetch the full history (from the start of history_years) for every stock on "
                                       "the list; a dry run unless --apply")
    p.add_argument("--apply", action="store_true", help="fetch and write (back up data/agent.db first)")
    hs.add_parser("missing", help="print the no-data list; also rewrites no-price-data.md and records the list "
                                  "in data/agent.db (writes the database)")
    p = hs.add_parser("drop", help="take a stock off the backfill list and off the no-data list "
                                   "(writes data/agent.db)")
    p.add_argument("id", help="ISIN, or the name when the row has no ISIN")
    p = hs.add_parser("accept", help="accept that a stock has no data: it is never retried "
                                     "(writes data/agent.db)")
    p.add_argument("id", help="ISIN, or the name when the row has no ISIN")
    p = hs.add_parser("refetch", help="re-fetch the full history of one stock or fund after a split (#162); "
                                      "give an ISIN or name, or --all for every stored price series "
                                      "(writes data/agent.db only with --apply; without it, a dry run)")
    p.add_argument("id", nargs="?", help="ISIN, or the name when the row has no ISIN")
    p.add_argument("--all", action="store_true", help="every stored provider price series (not interest rates)")
    p.add_argument("--apply", action="store_true", help="fetch and write (back up data/agent.db first)")

    wp = sub.add_parser("watchlist", help="stocks added by hand to the backfill list (#154)")
    wsub = wp.add_subparsers(dest="wcmd", required=True)
    p = wsub.add_parser("add", help="add a stock with its market symbol")
    p.add_argument("isin")
    p.add_argument("symbol")
    p.add_argument("--name")

    p = sub.add_parser("backup", help="copy agent.db (read-only, SQLite backup) and the reports folder into a "
                                      "new dated folder; nothing is overwritten")
    p.add_argument("--dest", required=True, help="destination folder; a new YYYY-MM-DD_HHMMSS subfolder is created")

    args = ap.parse_args(argv)
    if args.cmd == "backup":  # before build(): building opens the store, which must not happen for a backup
        from .backup import run_backup
        try:
            backup_cfg = C.load(args.config)
        except (OSError, ValueError) as e:
            print(f"error: cannot read the config: {e}", file=sys.stderr)
            return 1
        return run_backup(backup_cfg, Path(args.dest), datetime.now())
    started = datetime.now()
    try:
        cfg, store, agent = build(args)
    except (OSError, ValueError) as e:  # a bad config value (e.g. a mistyped ISIN) is an error line, not a traceback
        print(f"error: {e}", file=sys.stderr)
        return 1
    ok = False
    try:
        if args.cmd == "run":
            paths = agent.run()
            if args.json:
                last = store.last_analysis() or {}
                print(json.dumps({
                    "reports": [str(p) for p in paths],
                    "issue_report": next((str(p) for p in paths if "newsletter-report" in p.name), None),
                    "daily_brief": next((str(p) for p in paths if "daily-brief" in p.name), None),
                    "headline": last.get("headline"),
                    "alerts": [f"{c['key']}: {c['action']} ({c['confidence']})" for c in complete_calls(last)
                               if c["action"] in ("SELL", "REDUCE", "WATCH")],
                    "notes": agent.notes + agent.market.notes,
                }, ensure_ascii=False))
            else:
                for path in paths:
                    print(path)
        elif args.cmd == "daily":
            print(agent.daily())
        elif args.cmd in ("prepare", "finish"):
            folder = Path(args.out) if args.out else cfg.data_dir / "handoff"
            res = agent.prepare(folder, args.issue) if args.cmd == "prepare" else agent.finish(folder, args.model)
            print(json.dumps(res, ensure_ascii=False, indent=1))
            if res.get("failed"):  # a report was not written (#172): non-zero exit, and the run is recorded as failed
                print(f"error: report not written for: {', '.join(res['failed'])}", file=sys.stderr)
                return 1
        elif args.cmd == "ingest":
            new = agent.ingest()
            print("new issues:", ", ".join(new) or "none")
            if new:
                print(agent.biweekly(new[-1]))
        elif args.cmd == "ingest-file":
            key = agent.ingest_file(Path(args.pdf))
            print(f"ingested {key}" if key else "already known or not parseable")
            for n in agent.notes:
                print("note:", n)
        elif args.cmd == "report":
            print(agent.biweekly(args.issue))
        elif args.cmd == "rebuild-charts":
            print(json.dumps(rebuild_issue_charts(cfg, store, market_provider=agent.market.provider,
                                                  issue_key=args.issue, force=args.force),
                             ensure_ascii=False, indent=1))
        elif args.cmd == "portfolio":
            if args.pcmd == "import":
                n = import_csv(store, Path(args.csv), agent.today, args.replace)
                print(f"imported {n} rows")
            elif args.pcmd in ("buy", "sell"):
                record_trade(store, args.pcmd, args.qty, args.price, args.currency, agent.today,
                             isin=args.isin, symbol=args.symbol, name=args.name, fee=args.fee, when=args.date)
                print("recorded")
            elif args.pcmd == "split":
                for line in _split_command(store, args, agent.today):
                    print(line)
            else:
                for h in holdings(store):
                    print(f"{h.name:<32} {h.quantity:>12.2f} @ {h.avg_price:>10.2f} {h.currency}  "
                          f"{h.symbol or ''} {h.isin or ''}")
                _print_splits(store)
        elif args.cmd == "history":
            if args.hcmd == "backfill":
                if args.apply:
                    res = backfill.apply(agent)
                    c = res["counts"]
                    print(f"backfill: fetched {c.get('fetched', 0)}, already complete {c.get('complete', 0)}, "
                          f"no data {c.get('no data', 0)}, errors {c.get('error', 0)}, "
                          f"no symbol {c.get('no symbol', 0)}, accepted {c.get('accepted', 0)}")
                    print(f"no-data list: {res['path']}")
                else:
                    c = backfill.dry_run(agent)
                    print(f"dry run: would fetch {c.get('would fetch', 0)}, already complete {c.get('complete', 0)}, "
                          f"accepted {c.get('accepted', 0)}, no symbol {c.get('no symbol', 0)}. "
                          "Nothing fetched or written; add --apply to fetch.")
            elif args.hcmd == "missing":
                print(backfill.write_no_data(agent).read_text(encoding="utf-8"))
            elif args.hcmd == "drop":
                print(f"dropped {backfill.drop(agent, args.id)}")
            elif args.hcmd == "accept":
                print(f"accepted {backfill.accept(agent, args.id)}")
            elif args.hcmd == "refetch":
                if args.all == bool(args.id):
                    raise SystemExit("history refetch: give one ISIN or name, or --all (not both)")
                if args.all:
                    res = backfill.refetch_all(agent, args.apply)
                    if res["dry_run"]:
                        print(f"dry run: would re-fetch {len(res['would_fetch'])} series: "
                              f"{', '.join(res['would_fetch']) or 'none'}. accepted (not fetched): "
                              f"{len(res['accepted'])}. Nothing fetched or written; add --apply to fetch.")
                    else:
                        c = res["counts"]
                        print(f"refetch: fetched {c.get('fetched', 0)}, kept as before {c.get('kept', 0)}, "
                              f"no stored prices {c.get('no stored prices', 0)}, accepted {len(res['accepted'])}")
                        for symbol, reason in res["kept"].items():
                            print(f"kept as before {symbol}: {reason or 'no reason recorded'}")
                else:
                    name, outcome = backfill.refetch(agent, args.id, args.apply)
                    print(f"refetch {name}: {outcome}")
                for note in agent.market.notes:
                    print(note)
        elif args.cmd == "watchlist":
            backfill.watchlist_add(store, args.isin, args.symbol, args.name, agent.today)
            print("saved")
        elif args.cmd == "symbols":
            if args.scmd == "set":
                if looks_like_isin(args.isin) and not is_valid_isin(args.isin):  # a mistyped ISIN is not a name (#154)
                    raise ValueError(f"not a valid ISIN (check the 12 characters): {args.isin!r}")
                if backfill.is_isin(args.isin):
                    store.set_symbol(args.isin, args.symbol, args.name, None, "user", True)
                else:  # no ISIN (the newsletter's universe table has none): the name is the key (#154)
                    store.set_name_symbol(name_key(args.isin), args.isin, args.symbol, "user", True)
                print("saved")
            else:
                for r in store.db.execute("SELECT * FROM symbols ORDER BY verified, isin"):
                    print(f"{'ok ' if r['verified'] else '?? '} {r['isin']}  {r['symbol']:<14} {r['name'] or ''} ({r['source']})")
                for r in store.db.execute("SELECT * FROM name_symbols ORDER BY verified, name"):
                    print(f"{'ok ' if r['verified'] else '?? '} {r['name']:<28} {r['symbol']} ({r['source']})")
        ok = True
    except (ValueError, RuntimeError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    finally:
        if args.cmd in RECORDED_COMMANDS:
            _record_run(store, args.cmd, started, ok)
        store.close()
    return 0
