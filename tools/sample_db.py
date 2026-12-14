"""Builds a made-up sample data folder for the web view and the CLI (issue #229).

    python tools/sample_db.py            # writes data/sample/ inside this repository
    python tools/sample_db.py FOLDER     # writes FOLDER instead (the tests use a temporary folder)

The folder gets agent.db (written through the app's own Store), sample.toml (settings that point only at this
folder), csv/ (price files for the offline provider) and reports/ (placeholder report files). Every name, ISIN,
symbol, price and amount is made up. The build needs no network and reads no config.toml or secret.

A folder that holds an agent.db this script did not build is refused: the message goes to stderr, the exit code is 1,
and nothing is changed. Building again in a folder this script built replaces that sample.
"""
from __future__ import annotations

import argparse
import random
import sys
from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from boersen_agent import chart_data, config, portfolio  # noqa: E402
from boersen_agent.marketdata import CSVProvider  # noqa: E402
from boersen_agent.store import Store  # noqa: E402
from boersen_agent.web import auth  # noqa: E402
from boersen_agent.web.app import create_app  # noqa: E402
from tests import web_support as ws  # noqa: E402
from tests.browser_support import LONG_ISIN, LONG_NAME, STOCK_ISIN  # noqa: E402

SAMPLE_DIR = REPO / "data" / "sample"
MARKER = ".sample_db"  # written by this script into every folder it builds; its absence marks a foreign agent.db
WALK_START = date(2025, 1, 1)  # fixed, so the same build day always gives the same prices
LONG_PRICE = 52.0  # the stock without a symbol has no price history, so its snapshot price is set here

FUND_ISIN = "LU0000000002"
RS_ISIN = "DE0000000007"  # in the RS list only (no newsletter Dispo entry)
ERROR_ISIN = "DE0000000009"  # has a symbol but no price file: the provider error
BSP = "BSP.DE"
BSP_FUND = "BSPFND.DE"
RS_SYMBOL = "TWL.DE"
ERROR_SYMBOL = "FEH.DE"
RS_NAME = "Musterrang AG"
ERROR_NAME = "Fehlerwert Chemie AG"
# Symbol -> base price of the stored price series. ERROR_SYMBOL has none, on purpose.
PRICED = {BSP: 40.0, BSP_FUND: 50.0, RS_SYMBOL: 30.0}
# The market strip's rows (brief.market_items defaults) with made-up base prices.
MARKET = {"^GSPC": 5000.0, "^GDAXI": 18000.0, "^IXIC": 17000.0, "BZ=F": 70.0, "EURUSD=X": 1.10, "^TNX": 4.2}

# Recorded trades: date, kind, ISIN, symbol, name, quantity, price, asset. The cash row comes first (see _trades).
TRADES = [
    ("2026-01-12", "buy", STOCK_ISIN, BSP, "Beispiel AG", 10, 40.50, "stock"),
    ("2026-01-20", "buy", FUND_ISIN, BSP_FUND, "Testfonds", 4, 50.00, "fund"),
    ("2026-02-16", "buy", STOCK_ISIN, BSP, "Beispiel AG", 10, 44.00, "stock"),
    ("2026-03-02", "buy", LONG_ISIN, None, LONG_NAME, 3, 48.00, "stock"),
    ("2026-03-20", "sell", STOCK_ISIN, BSP, "Beispiel AG", 5, 46.00, "stock"),
]

SAMPLE_TOML = """\
# Sample settings written by tools/sample_db.py: made-up data in this folder only.
# Use it with every command: python -m boersen_agent --config <this file> ...
[paths]
data_dir = "."
reports_dir = "reports"

[paperless]
# Names of variables that are never set, so Paperless stays off even when PAPERLESS_URL is set in the shell.
url_env = "BOERSEN_SAMPLE_NO_PAPERLESS_URL"
token_env = "BOERSEN_SAMPLE_NO_PAPERLESS_TOKEN"

[market]
provider = "csv"
auto_lookup = false
history_years = 1

[ai]
enabled = false
"""


class SampleError(RuntimeError):
    """The folder cannot take a sample; nothing was changed."""


def walk(symbol: str, base: float) -> list[tuple[str, float]]:
    """Made-up daily closes from WALK_START to the build day: weekdays, plus the build day itself."""
    rng = random.Random(f"boersen-sample:{symbol}")
    end, out, price, d = date.today(), [], base, WALK_START
    while d <= end:
        if d.weekday() < 5 or d == end:
            price = round(price * (1 + rng.gauss(0.0003, 0.012)), 2)
            out.append((d.isoformat(), price))
        d += timedelta(days=1)
    return out


def _write_csv(csv_dir: Path, symbol: str, points: list[tuple[str, float]]) -> None:
    csv_dir.mkdir(parents=True, exist_ok=True)
    path = CSVProvider(csv_dir)._file(symbol)  # the file name the offline provider reads
    path.write_text("date,close\n" + "".join(f"{d},{c}\n" for d, c in points), encoding="utf-8")


def _prices(store: Store, csv_dir: Path, fetched: str) -> dict[str, list[tuple[str, float]]]:
    series = {sym: walk(sym, base) for sym, base in PRICED.items()}
    for sym, points in series.items():
        store.save_prices(f"csv:{sym}", points, fetched)
        _write_csv(csv_dir, sym, points)
    for sym, base in MARKET.items():
        _write_csv(csv_dir, sym, walk(sym, base))
    return series


def _symbols(store: Store) -> None:
    for isin, symbol, name in [(STOCK_ISIN, BSP, "Beispiel AG"), (FUND_ISIN, BSP_FUND, "Testfonds"),
                               (RS_ISIN, RS_SYMBOL, RS_NAME), (ERROR_ISIN, ERROR_SYMBOL, ERROR_NAME)]:
        store.set_symbol(isin, symbol, name, "EUR", "sample", True)


def _trades(store: Store) -> None:
    store.add_transaction(date="2026-01-02", kind="cash", quantity=1500, price=1.0, currency="EUR", asset="cash")
    for when, kind, isin, symbol, name, qty, price, asset in TRADES:
        store.add_transaction(date=when, kind=kind, isin=isin, symbol=symbol, name=name, quantity=qty,
                              price=price, currency="EUR", asset=asset)


def _snapshot(store: Store, series: dict[str, list[tuple[str, float]]]) -> None:
    """The daily snapshot's rows, valued at the daily date from the holdings and the made-up closes."""
    closes = {sym: dict(points) for sym, points in series.items()}
    rows, total, equity = [], 0.0, 0.0
    for h in portfolio.holdings(store):
        if h.is_cash:
            value = round(h.quantity, 2)
            rows.append({"key": h.key, "name": h.name, "cash": True, "asset": "cash", "quantity": h.quantity,
                         "currency": h.currency, "value_eur": value})
            total += value
            continue
        price = closes[h.symbol][ws.DAILY_DATE] if h.symbol in closes else LONG_PRICE
        value = round(h.quantity * price, 2)
        exposure = {"high_risk": 0.0, "stocks": 0.0, "diversified": 0.0, "safe": 0.0, "unclassified": 0.0}
        exposure["stocks" if h.asset == "stock" else "diversified"] = value
        rows.append({"key": h.key, "name": h.name, "cash": False, "asset": h.asset, "symbol": h.symbol,
                     "quantity": h.quantity, "price": price, "currency": h.currency, "value_eur": value,
                     "pnl_pct": round((price / h.avg_price - 1) * 100, 1), "exposure_eur": exposure})
        total += value
        equity += value
    total = round(total, 2)
    store.save_snapshot(ws.DAILY_DATE, total, {"rows": rows, "equity_share": round(equity / total, 2)})


def _suggestion(key, name, action, confidence, isin, symbol, **extra) -> dict:
    return {"key": key, "name": name, "action": action, "confidence": confidence, "isin": isin, "symbol": symbol,
            **extra}


def _daily(store: Store, series: dict[str, list[tuple[str, float]]]) -> None:
    daily = {
        "headline": "Beispiel-Tagesbericht", "summary": "Alle Namen und Zahlen dieser Vorschau sind erfunden.",
        "market_view": {"stance": "neutral", "confidence": 50, "reasoning": "Erfundener Beispieltext."},
        "risks": ["Beispielrisiko: Kurse können stark schwanken."],
        "questions_for_user": ["Beispielfrage: Soll die Position bleiben?"],
        "position_calls": [
            {"key": STOCK_ISIN, "name": "Beispiel AG", "action": "HOLD", "confidence": 65,
             "rationale": "Beispieltext.", "rule_action": "HOLD", "rule_agreement": "agrees", "override_reason": ""},
            {"key": LONG_ISIN, "name": LONG_NAME, "action": "WATCH", "confidence": 50,
             "rationale": "Beispieltext.", "rule_action": "WATCH", "rule_agreement": "agrees", "override_reason": ""},
        ],
    }
    store.save_analysis(ws.DAILY_DATE, "daily", SimpleNamespace(model="sample", data=daily, usage={}),
                        f"{ws.DAILY_DATE}T08:00:00+01:00")
    store.save_suggestions(ws.DAILY_DATE, "daily", [
        _suggestion(STOCK_ISIN, "Beispiel AG", "HOLD", 65, STOCK_ISIN, BSP),
        _suggestion(LONG_ISIN, LONG_NAME, "WATCH", 50, LONG_ISIN, None),
        _suggestion(FUND_ISIN, "Testfonds", "HOLD", 60, FUND_ISIN, BSP_FUND),
    ])
    store.record_run("run", f"{ws.DAILY_DATE}T08:00:00+01:00", f"{ws.DAILY_DATE}T08:05:00+01:00", True)
    pts = [(d, c) for d, c in series[BSP] if d <= ws.DAILY_DATE][-60:]
    chart = {"key": STOCK_ISIN, "name": "Beispiel AG", "closes": [c for _, c in pts],
             "stops": [round(c * 0.9, 2) for _, c in pts], "dates": [d for d, _ in pts], "today": pts[-1][1],
             "caption": "Beispielchart mit erfundenen Kursen"}
    store.save_chart_inputs(ws.DAILY_DATE, "daily", [{"kind": "brief_action", "key": STOCK_ISIN, "data": chart}])


def _issue(store: Store, series: dict[str, list[tuple[str, float]]]) -> None:
    """The newsletter issue: Dispo stocks (K, H, V), the RS list (one of them only in RS), and sectors."""
    dispo = [
        {"isin": STOCK_ISIN, "name": "Beispiel AG", "list": "Dispo", "sector": "Chemie", "rec_date": "2026-04-17",
         "rec_price": 40.5, "price_today": 45.0, "kgv": 12.3, "stop_9m": 38.0, "rec": "K"},
        {"isin": LONG_ISIN, "name": LONG_NAME, "list": "Dispo", "sector": "Schifffahrt", "rec_date": "2026-04-24",
         "rec_price": 48.0, "price_today": 50.0, "kgv": 9.1, "stop_9m": 44.0, "rec": "H"},
        {"isin": ERROR_ISIN, "name": ERROR_NAME, "list": "Dispo", "sector": "Chemie", "rec_date": "2026-05-08",
         "rec_price": 21.0, "price_today": 19.5, "kgv": 15.0, "stop_9m": 18.0, "rec": "V"},
    ]
    universe = [
        {"list": "700er-Liste", "list_rank": 1, "name": "Beispiel AG", "rs": 88.0, "ht": "H", "kuv": 1.2, "kbv": 2.1},
        {"list": "700er-Liste", "list_rank": 2, "name": RS_NAME, "rs": 74.0, "ht": "H", "kuv": 1.0, "kbv": 1.6},
        {"list": "700er-Liste", "list_rank": 3, "name": LONG_NAME, "rs": 61.0, "ht": "", "kuv": 0.9, "kbv": 1.1},
    ]
    sectors = [{"name": "Chemie", "rs": 70.0, "kuv": 1.1, "kbv": 1.9},
               {"name": "Schifffahrt", "rs": 55.0, "kuv": 0.8, "kbv": 1.0}]
    store.save_issue(SimpleNamespace(key=ws.ISSUE_KEY, date=ws.ISSUE_KEY_DATE, dashboard={}, depot={}, warnings=[],
                                     sectors=sectors, calls={}, dispo=dispo, universe=universe),
                     None, f"{ws.ISSUE_RUN}T08:00:00+02:00")
    picks = [
        {"key": STOCK_ISIN, "name": "Beispiel AG", "action": "HOLD", "confidence": 60, "verdict": "confirmed",
         "rationale": "Beispieltext."},
        {"key": LONG_ISIN, "name": LONG_NAME, "action": "BUY", "confidence": 45, "verdict": "questionable",
         "rationale": "Beispieltext ohne Empfehlung."},
        {"key": ERROR_ISIN, "name": ERROR_NAME, "action": "SELL", "confidence": 60, "verdict": "confirmed",
         "rationale": "Beispieltext."},
    ]
    new_ideas = [{"key": RS_ISIN, "name": RS_NAME, "action": "WATCH", "confidence": 55,
                  "rationale": "Beispielidee aus der RS-Liste."}]
    data = {"headline": "Beispielausgabe", "summary": "Erfundene Ausgabe für die Vorschau.",
            "newsletter_summary": ["Beispielpunkt eins", "Beispielpunkt zwei"],
            "market_view": {"stance": "cautious", "confidence": 40, "reasoning": "Beispieltext."},
            "position_calls": [], "new_ideas": new_ideas, "newsletter_picks": picks}
    recs = {d["isin"]: d["rec"] for d in dispo}
    items = [_suggestion(p["key"], p["name"], p["action"], p["confidence"], p["key"], None,
                         **({"newsletter_rec": recs[p["key"]]} if p["key"] in recs else {})) for p in picks]
    items += [_suggestion(i["key"], i["name"], i["action"], i["confidence"], i["key"], None) for i in new_ideas]
    store.save_issue_run(ws.ISSUE_RUN, f"issue:{ws.ISSUE_KEY}",
                         SimpleNamespace(model="sample", data=data, usage={}), f"{ws.ISSUE_RUN}T09:00:00+02:00", items)
    pts = series[BSP][-60:]
    stock = {"key": STOCK_ISIN, "name": "Beispiel AG", "closes": [c for _, c in pts],
             "stops": [round(c * 0.9, 2) for _, c in pts], "dates": [d for d, _ in pts], "today": pts[-1][1],
             "caption": "Beispielchart mit erfundenen Kursen"}
    universe_chart = [{"list": "700er-Liste", "list_rank": i + 1, "name": f"Probeaktie {i + 1:02d}",
                       "rs": 120.0 - i * 2.5, "ht": "H", "kuv": round(0.5 + i * 0.05, 2), "kbv": 1.5}
                      for i in range(12)]
    figs = {
        "gesamt_rows": [{"date": "2026-05-02", "score": [2, 1]}, {"date": "2026-05-16", "score": [1, 2]},
                        {"date": ws.ISSUE_KEY_DATE, "score": [3, 0]}],
        "zins_rows": [("2026-05-02", 0.30, 0.42), ("2026-05-16", 0.12, 0.25), (ws.ISSUE_KEY_DATE, -0.05, 0.02)],
        "scatter": {"universe": universe_chart,
                    "highlights": {"newsletter buy (K)": [universe_chart[0]], "your holdings": [universe_chart[1]],
                                   "new candidates": [universe_chart[2]]},
                    "top_n": 10, "kuv_max": 2.0},
        "stock_series": [stock],
    }
    chart_data.save(store, ws.ISSUE_RUN, f"issue:{ws.ISSUE_KEY}", figs)


def _populate(root: Path, fetched: str) -> None:
    store = Store(root / "agent.db")
    try:
        series = _prices(store, root / "csv", fetched)
        _symbols(store)
        store.price_status_set(f"nosymbol:{LONG_ISIN}", "no symbol set", fetched)
        store.price_status_set(f"csv:{ERROR_SYMBOL}", f"provider error: csv: no file for {ERROR_SYMBOL}", fetched)
        _trades(store)
        _snapshot(store, series)
        _daily(store, series)
        _issue(store, series)
    finally:
        store.close()
    reports = root / "reports"
    reports.mkdir(exist_ok=True)
    placeholder = b"%PDF-1.4 placeholder: not a real report\n"
    (reports / f"{ws.DAILY_DATE}_daily-brief.pdf").write_bytes(placeholder)
    (reports / f"{ws.DAILY_DATE}_daily-brief.md").write_text("# Placeholder\n", encoding="utf-8")
    (reports / f"{ws.ISSUE_KEY}_newsletter-report.pdf").write_bytes(placeholder)


def build(folder: Path) -> Path:
    """Builds the sample in folder and returns the path of its sample.toml. Raises SampleError before changing
    anything when the folder holds an agent.db this script did not build."""
    root = folder.expanduser().resolve()
    db = root / "agent.db"
    if db.exists():
        if not (root / MARKER).exists():
            raise SampleError(f"{db} was not built by tools/sample_db.py; nothing was changed. "
                              "Choose another folder.")
        for name in ("agent.db", "agent.db-wal", "agent.db-shm", "agent.db-journal"):
            (root / name).unlink(missing_ok=True)  # the sample this script built before
    root.mkdir(parents=True, exist_ok=True)
    (root / MARKER).write_text("Made by tools/sample_db.py. Made-up data only.\n", encoding="utf-8")
    _populate(root, date.today().isoformat())
    (root / "sample.toml").write_text(SAMPLE_TOML, encoding="utf-8")
    return root / "sample.toml"


def open_app(folder: Path):
    """The web view of a built sample, signed in with the throwaway test password (tests and screenshots)."""
    cfg = config.load(Path(folder) / "sample.toml")
    return create_app(cfg, password_hash=auth.hash_password(ws.PASSWORD, n=2 ** 10), secret=ws.TEST_SECRET)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("folder", nargs="?", default=str(SAMPLE_DIR),
                    help="folder to write (default: data/sample in this repository)")
    args = ap.parse_args(argv)
    try:
        toml = build(Path(args.folder))
    except SampleError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    print(f"Sample written. Use it with: python -m boersen_agent --config {toml} <command>")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
