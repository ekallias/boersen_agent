"""Portfolio: initial CSV import, recorded trades, holdings and EUR valuation.

The agent cannot see your broker. It tracks what you import and every trade you record with
`portfolio trade`. Cash rows (symbol CASH) are optional; if present, trades in that currency
adjust them.

Two CSV layouts are accepted:
  generic:  isin,symbol,name,quantity,avg_price,currency,buy_date[,asset]
            - isin or symbol per row; symbol in your market-data provider's format
            - CASH rows: symbol=CASH, quantity=amount, avg_price=1, currency=EUR
  broker:   German "Bestandsaufstellung" export, semicolon-separated:
            Bezeichnung;WKN;ISIN;Währung;Einstandskurs;Bestand (German number format, no buy dates)
Number rules (quantity and avg_price, both layouts):
  broker:   a dot is a thousands separator in groups of three: 1.200 = 1200, 1.200.000, 1.200,50 = 1200.5;
            a comma is the decimal separator; 12.5 and 0.500 are refused; 1,200 = 1.2 (no dot, as before)
  generic:  1200, 12.5, 12,5, 41.50, 1.2000 and 1.200,50 are read as written; 1.200, 1,200 and 12.345 are
            refused as ambiguous (write 1200, or 1.2 for the decimal)
  both:     a comma before a dot (1,200.50) is refused. A refused value stops the import before anything is written.
Rows (#221): every row must have as many fields as the header (a short row is refused too); currency must be three
letters, isin must have the ISIN shape (no checksum) and buy_date must be a real YYYY-MM-DD date when given.
Asset classes: stock | fund | bond | cash (detected from ISIN/name unless given). Bonds are quoted in
percent of nominal (quantity = nominal) and counted as cash-like, as the newsletter does with its
Bund position.
"""
from __future__ import annotations

import csv
import re
from dataclasses import dataclass
from datetime import date, timedelta
from fractions import Fraction
from pathlib import Path

REQUIRED = {"quantity", "currency"}


@dataclass
class Holding:
    key: str
    isin: str | None
    symbol: str | None
    name: str
    quantity: float
    avg_price: float
    currency: str
    first_date: str
    realized: float = 0.0
    asset: str = "stock"

    @property
    def is_cash(self) -> bool:
        return self.asset == "cash" or (self.symbol or "").upper() == "CASH"

    @property
    def cash_like(self) -> bool:
        return self.is_cash or self.asset == "bond"


def classify(name: str, isin: str | None, symbol: str | None) -> str:
    if (symbol or "").upper() == "CASH":
        return "cash"
    n = (name or "").upper()
    if re.search(r"\bANLEIHE\b|\bBOND\b|\bBUND\b|^\d+([,.]\d+)?\s*%", n):
        return "bond"
    if (isin or "")[:2] in ("LU", "IE") or re.search(r"FUNDS?\b|\bETF\b|UCITS|INH\.?-?ANT|FONDS|\bSWAP\b", n):
        return "fund"
    return "stock"


class NumberError(ValueError):
    """A number that is refused on purpose (not just unparsable); `hint` says how to write it."""

    def __init__(self, reason: str, hint: str):
        super().__init__(reason)
        self.hint = hint


# Broker layout: a dot is a thousands separator in groups of three (1.200, 1.200.000, 1.200,50).
BROKER_DOT = re.compile(r"[+-]?[1-9]\d{0,2}(?:\.\d{3})+(?:,\d+)?")
# Generic layout: one separator and exactly three digits after 1 to 3 digits (1.200, 1,200, 12.345).
AMBIGUOUS = re.compile(r"[+-]?[1-9]\d{0,2}[.,]\d{3}")


def parse_number(v, broker: bool = False) -> float:
    """Read a CSV number. Broker layout: German numbers, a dot is only a thousands separator.
    Generic layout: `1.2` or `1,2` for decimals, and ambiguous `1.200` / `1,200` is refused."""
    s = str(v).strip().replace("\u00a0", "").replace(" ", "")
    if re.search(r",.*\.", s):         # 1,200.50 mixes both separators in the wrong order
        raise NumberError("has a comma before a dot",
                          "Write it as 1.200,50." if broker else "Write it as 1200.50.")
    if broker:
        if "." in s:
            if not BROKER_DOT.fullmatch(s):
                raise NumberError("must use a dot only as a thousands separator, in groups of three",
                                  "Write 12,5 for a decimal, or 12500 for a whole number.")
            s = s.replace(".", "")     # 1.200,50 -> 1200,50
        return float(s.replace(",", "."))
    if AMBIGUOUS.fullmatch(s):  # the hint is built from the refused value (#221)
        raise NumberError("is ambiguous",
                          f"Write {s.replace('.', '').replace(',', '')} for the large number, "
                          f"or {s}0 for the decimal.")
    if "," in s:                       # German format: 1.200,50
        s = s.replace(".", "").replace(",", ".")
    return float(s)


def _f(v: str | None, field: str, line: int, broker: bool = False) -> float:
    try:
        return parse_number(v, broker)
    except NumberError as e:
        raise ValueError(f"line {line}: {field} {e}, got {v!r}. {e.hint}") from None
    except (TypeError, ValueError):
        raise ValueError(f"line {line}: {field} must be a number, got {v!r}") from None


BROKER_COLS = {"bezeichnung": "name", "wkn": "wkn", "isin": "isin", "währung": "currency",
               "einstandskurs": "avg_price", "bestand": "quantity"}


CURRENCY_SHAPE = re.compile(r"[A-Za-z]{3}")
ISIN_SHAPE = re.compile(r"[A-Za-z]{2}[A-Za-z0-9]{9}[0-9]")  # format only, no checksum (#221)


def _is_iso_date(text: str) -> bool:
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        return False
    try:
        date.fromisoformat(text)
    except ValueError:
        return False
    return True


def _check_shape(r: dict, line: int, word: str) -> None:
    """Refuses a currency, ISIN or buy date whose shape is wrong (#221). A blank cell stays allowed."""
    hint = f"A column may be shifted by an unquoted {word}; put a field that contains a {word} in quotes."
    cur = r.get("currency", "")
    if cur and not CURRENCY_SHAPE.fullmatch(cur):
        raise ValueError(f"line {line}: currency must be a three-letter code, got {cur!r}. {hint}")
    isin = r.get("isin", "")
    if isin and not ISIN_SHAPE.fullmatch(isin):
        raise ValueError(f"line {line}: isin must be two letters, nine letters or digits, then one digit, "
                         f"got {isin!r}. {hint}")
    bd = r.get("buy_date", "")
    if bd and not _is_iso_date(bd):
        raise ValueError(f"line {line}: buy_date must be a real date written YYYY-MM-DD, got {bd!r}. {hint}")


def _read_rows(path: Path) -> tuple[list[tuple[int, dict]], bool]:
    """Returns (line, row) pairs, header is line 1, and whether the file is the broker layout. A row whose field
    count differs from the header, or whose currency, ISIN or buy date has the wrong shape, is refused here,
    before anything is written (#221)."""
    text = Path(path).read_text(encoding="utf-8-sig")
    first = text.splitlines()[0] if text else ""
    delim = ";" if first.count(";") > first.count(",") else ","
    word = "semicolon" if delim == ";" else "comma"
    reader = csv.reader(text.splitlines(), delimiter=delim)
    header = next(reader, [])
    fields = [f.strip().lower() for f in header]
    broker = {"bezeichnung", "bestand"} <= set(fields)
    if not broker:
        missing = REQUIRED - set(fields)
        if missing:
            raise ValueError(f"CSV is missing columns: {', '.join(sorted(missing))}")
    rows = []
    for record in reader:
        line = reader.line_num
        if not record or (len(record) == 1 and not record[0].strip()):  # blank line
            continue
        if len(record) != len(fields):
            raise ValueError(f"line {line}: expected {len(fields)} columns, found {len(record)}. "
                             f"Put a field that contains a {word} in quotes.")
        r = {f: v.strip() for f, v in zip(fields, record)}
        if broker:
            r = {BROKER_COLS.get(k, k): v for k, v in r.items()}
        _check_shape(r, line, word)
        rows.append((line, r))
    return rows, broker


def import_csv(store, path: Path, today: date, replace: bool = False) -> int:
    existing = [t for t in store.transactions() if t["kind"] in ("initial", "cash")]
    if existing and not replace:
        raise ValueError("portfolio already imported; use --replace to start over (drops all transactions)")
    rows = []
    raw_rows, broker = _read_rows(path)
    for i, r in raw_rows:
        isin = r.get("isin") or None
        symbol = r.get("symbol") or None
        if not isin and not symbol:
            raise ValueError(f"line {i}: needs an isin or a symbol")
        name = r.get("name") or symbol or isin
        asset = (r.get("asset") or classify(name, isin, symbol)).lower()
        cash = asset == "cash"
        note = "import" + ("" if r.get("buy_date") else "; buy date unknown") + (f"; WKN {r['wkn']}" if r.get("wkn") else "")
        rows.append(dict(
            date=r.get("buy_date") or today.isoformat(), kind="cash" if cash else "initial", isin=isin,
            symbol=symbol, name=name, quantity=_f(r.get("quantity"), "quantity", i, broker),
            price=1.0 if cash else _f(r.get("avg_price"), "avg_price", i, broker),
            currency=(r.get("currency") or "EUR").upper(), fee=0.0, note=note, asset=asset))
    if replace:
        store.db.execute("DELETE FROM transactions")
        store.db.execute("DELETE FROM splits")  # split entries go with the trades they were recorded on (#168)
        store.db.commit()
    for t in rows:
        store.add_transaction(**t)
        if t["isin"] and t["symbol"] and t["kind"] == "initial":
            store.set_symbol(t["isin"], t["symbol"], t["name"], t["currency"], "user", True)
    return len(rows)


def record_trade(store, kind: str, quantity: float, price: float, currency: str, today: date, *,
                 isin=None, symbol=None, name=None, fee=0.0, when: str | None = None,
                 set_price_symbol: bool = True) -> None:
    # set_price_symbol=False: the web form for a security already held keeps its stored price symbol (#69).
    if kind not in ("buy", "sell"):
        raise ValueError("kind must be buy or sell")
    if not isin and not symbol:
        raise ValueError("give --isin or --symbol")
    if quantity <= 0 or price < 0:
        raise ValueError("quantity must be > 0 and price >= 0")
    trade = dict(date=when or today.isoformat(), kind=kind, isin=isin, symbol=symbol, name=name,
                 quantity=quantity, price=price, currency=currency.upper(), fee=fee, note=None)
    known = {x.key: x for x in holdings(store)}.get(isin or symbol)
    trade["asset"] = known.asset if known else classify(name or "", isin, symbol)
    if kind == "sell":
        if not known or known.quantity + 1e-9 < quantity:
            raise ValueError(f"cannot sell {quantity}: holding is {known.quantity if known else 0}")
        # the holding on the sale's date, with splits (#168): a sale before a split is checked on the old share count
        before = sale_problems(store.transactions(), store.splits())
        new = [p for p in sale_problems(store.transactions() + [dict(trade, id=0)], store.splits()) if p not in before]
        if new:
            raise ValueError(f"The {new[0]}.")
    store.add_transaction(**trade)
    if isin and symbol and set_price_symbol:
        store.set_symbol(isin, symbol, name, currency.upper(), "user", True)


def holdings(store) -> list[Holding]:
    return holdings_from(store.transactions(), store.splits())


def holdings_from(rows, splits=()) -> list[Holding]:
    """Holdings from transaction rows in date order, with recorded splits applied (#168). The same arithmetic
    `holdings` uses; the web trade forms preview edits with it."""
    return _ledger(rows, splits)[0]


def sale_problems(rows, splits=()) -> list[str]:
    """Sales that the holding on their date does not cover, with splits applied (#168). Empty when all are covered."""
    return _ledger(rows, splits)[1]


def _ledger(rows, splits=()) -> tuple[list[Holding], list[str]]:
    """Walks trades and splits in date order. A split comes before the trades of its own date (that day is already on
    the new share count), so it applies to earlier trades only. Returns the holdings and the sale problems."""
    events = list(rows) + [dict(s, kind="split") for s in splits]
    events.sort(key=lambda e: (e["date"], 0 if e["kind"] == "split" else 1))
    pos: dict[str, Holding] = {}
    cash: dict[str, Holding] = {}
    problems: list[str] = []
    for t in events:
        cur = t.get("currency")
        if t["kind"] == "split":
            factor = t["ratio_new"] / t["ratio_old"]
            for h in pos.values():
                if h.asset not in ("bond", "cash") and same_security(h.key, h.isin, h.symbol, t):
                    h.quantity *= factor
                    h.avg_price /= factor
            continue
        if t["kind"] == "cash":
            c = cash.setdefault(cur, Holding(f"CASH:{cur}", None, "CASH", f"Cash {cur}", 0, 1, cur, t["date"],
                                             asset="cash"))
            c.quantity += t["quantity"]
            continue
        key = t["isin"] or t["symbol"]
        h = pos.get(key)
        if h is None:
            h = pos[key] = Holding(key, t["isin"], t["symbol"], t["name"] or key, 0, 0, cur, t["date"],
                                   asset=t.get("asset") or "stock")
        h.symbol = h.symbol or t["symbol"]
        h.isin = h.isin or t["isin"]
        q, p, fee = t["quantity"], t["price"], t["fee"] or 0
        unit = 0.01 if h.asset == "bond" else 1.0   # bonds: price in % of nominal
        if t["kind"] in ("initial", "buy"):
            # The fee is money in the trade's currency; a bond's total is in percent of nominal (#189).
            total = h.avg_price * h.quantity + q * p + fee / unit
            h.quantity += q
            h.avg_price = total / h.quantity if h.quantity else 0
            if t["kind"] == "buy" and cur in cash:
                cash[cur].quantity -= q * p * unit + fee
        elif t["kind"] == "sell":
            if q > h.quantity + 1e-9:
                problems.append(f"sale of {q:g} {h.name} on {t['date']} is more than the holding on that date "
                                f"({h.quantity:g})")
            h.realized += (p - h.avg_price) * q * unit - fee
            h.quantity -= q
            if cur in cash:
                cash[cur].quantity += q * p * unit - fee
    out = [h for h in pos.values() if h.quantity > 1e-9]
    return sorted(out, key=lambda h: h.name.lower()) + list(cash.values()), problems


def same_security(key, isin, symbol, split) -> bool:
    """A split names its security by ISIN, symbol or both. It matches a holding (or trade) whose ISIN or symbol,
    or whose key (ISIN, else symbol), is one of those."""
    if split.get("isin") and split["isin"] in (isin, key):
        return True
    return bool(split.get("symbol")) and split["symbol"] in (symbol, key)


# ------------------------------------------------------------------ stock splits (#168)
SPLIT_WINDOW_DAYS = 7  # a recorded split this close to a suspected one ends its warning


def parse_ratio(text: str | None) -> tuple[float, float]:
    """'10:1' -> (10.0, 1.0): ten new shares for each old one. Whole numbers, different, above 0."""
    m = re.fullmatch(r"\s*(\d+)\s*:\s*(\d+)\s*", text or "")
    if not m:
        raise ValueError("ratio must be two whole numbers new:old, e.g. 10:1 or 1:10")
    new, old = int(m.group(1)), int(m.group(2))
    if new <= 0 or old <= 0 or new == old:
        raise ValueError("ratio needs two different whole numbers above 0, e.g. 10:1 or 1:10")
    return float(new), float(old)


def ratio_text(factor: float) -> str:
    """Share-count factor (new per old) as text: 10 -> '10:1', 0.1 -> '1:10', 1.5 -> '3:2'. A value within 1% of a
    whole number reads as that number; anything else reads as the nearest simple fraction (#168)."""
    if factor >= 1:
        whole = round(factor)
        if whole >= 2 and abs(factor - whole) / whole <= 0.01:
            return f"{whole}:1"
    else:
        whole = round(1 / factor)
        if whole >= 2 and abs(1 / factor - whole) / whole <= 0.01:
            return f"1:{whole}"
    frac = Fraction(factor).limit_denominator(20)
    return f"{frac.numerator}:{frac.denominator}"


def _security(isin: str | None, symbol: str | None) -> dict:
    if not isin and not symbol:
        raise ValueError("give --isin or --symbol")
    return {"isin": isin or None, "symbol": symbol or None}


def _same_identity(a: dict, b: dict) -> bool:
    return bool((a.get("isin") and a["isin"] == b.get("isin")) or (a.get("symbol") and a["symbol"] == b.get("symbol")))


def _find(holdings_list: list[Holding], sec: dict) -> Holding | None:
    return next((h for h in holdings_list if same_security(h.key, h.isin, h.symbol, sec)), None)


def _day(text: str) -> date:
    """A real date written YYYY-MM-DD. Other forms (20260202, 2026-W06-1) are refused (#168)."""
    message = "date must be a real date written YYYY-MM-DD, e.g. 2026-02-02"
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", text or ""):
        raise ValueError(message)
    try:
        return date.fromisoformat(text)
    except ValueError:
        raise ValueError(message) from None


def _complete_identity(store, sec: dict) -> dict:
    """Fills the missing ISIN or symbol from the symbol map, so `--symbol` finds a holding stored by ISIN (#168)."""
    out = dict(sec)
    if out["isin"] and not out["symbol"]:
        r = store.db.execute("SELECT symbol FROM symbols WHERE isin=? ORDER BY verified DESC LIMIT 1",
                             (out["isin"],)).fetchone()
        out["symbol"] = r[0] if r else None
    elif out["symbol"] and not out["isin"]:
        r = store.db.execute("SELECT isin FROM symbols WHERE symbol=? ORDER BY verified DESC LIMIT 1",
                             (out["symbol"],)).fetchone()
        out["isin"] = r[0] if r else None
    return out


def _lots(rows, sec: dict) -> list[dict]:
    return [{"id": t["id"], "date": t["date"], "kind": t["kind"], "quantity": t["quantity"], "price": t["price"],
             "imported": "import" in (t.get("note") or "")}
            for t in rows if t["kind"] in ("initial", "buy", "sell")
            and same_security(t["isin"] or t["symbol"], t["isin"], t["symbol"], sec)]


def _state(h: Holding | None) -> dict:
    return {"quantity": h.quantity if h else 0.0, "avg_price": h.avg_price if h else 0.0}


def plan_split(store, *, isin: str | None = None, symbol: str | None = None, ratio: str, when: str,
               today: date) -> dict:
    """Check a split and preview it. Writes nothing. Raises ValueError with the reason when it is refused (#168)."""
    sec = _security(isin, symbol)
    new, old = parse_ratio(ratio)
    day = _day(when)
    if day > today:
        raise ValueError("the split date is in the future")
    if (sec["symbol"] or "").upper() == "CASH" or (sec["isin"] or "").upper().startswith("CASH:"):
        raise ValueError("cash and bonds cannot be split")
    rows, splits = store.transactions(), store.splits()
    earlier = holdings_from([t for t in rows if t["date"] < when], [s for s in splits if s["date"] < when])
    held = _find(earlier, _complete_identity(store, sec))
    if held is None:
        raise ValueError(f"not held on {(day - timedelta(days=1)).isoformat()}: a split needs a holding the day before")
    if held.is_cash or held.asset == "bond":
        raise ValueError("cash and bonds cannot be split")
    # The held position's own ISIN and symbol, so the same split typed either way is one security (#168).
    sec = {"isin": held.isin or sec["isin"], "symbol": held.symbol or sec["symbol"]}
    if any(s["date"] == when and _same_identity(s, sec) for s in splits):
        raise ValueError(f"a split of this security on {when} is already recorded")
    entry = {"isin": sec["isin"], "symbol": sec["symbol"], "name": held.name, "ratio_new": new, "ratio_old": old,
             "date": when}
    after_splits = splits + [entry]
    before_problems = sale_problems(rows, splits)
    after_problems = sale_problems(rows, after_splits)
    if len(after_problems) > len(before_problems):
        raise ValueError("this split would leave a recorded sale above the holding: " + after_problems[-1])
    return {"split": entry, "factor": new / old, "affected": _lots(rows, sec),
            "before": _state(_find(holdings_from(rows, splits), sec)),
            "after": _state(_find(holdings_from(rows, after_splits), sec))}


def record_split(store, *, ratio: str, when: str, today: date, isin: str | None = None,
                 symbol: str | None = None) -> int:
    """Store one split entry. Trades stay as they were; the holdings are adjusted from the split date on."""
    plan = plan_split(store, isin=isin, symbol=symbol, ratio=ratio, when=when, today=today)
    e = plan["split"]
    return store.add_split(isin=e["isin"], symbol=e["symbol"], name=e["name"], ratio_new=e["ratio_new"],
                           ratio_old=e["ratio_old"], date=e["date"], recorded=today.isoformat())


def plan_remove_split(store, split_id: int) -> dict:
    s = store.split(split_id)
    if s is None:
        raise ValueError(f"no split with id {split_id}")
    rows, splits = store.transactions(), store.splits()
    rest = [x for x in splits if x["id"] != split_id]
    if len(sale_problems(rows, rest)) > len(sale_problems(rows, splits)):
        raise ValueError("removing this split would leave a recorded sale above the holding")
    sec = {"isin": s["isin"], "symbol": s["symbol"]}
    return {"split": s, "affected": _lots(rows, sec),
            "before": _state(_find(holdings_from(rows, splits), sec)),
            "after": _state(_find(holdings_from(rows, rest), sec))}


def plan_dismiss(store, *, isin: str | None, symbol: str | None, when: str) -> dict:
    sec = _security(isin, symbol)
    _day(when)
    matches = [f for f in store.split_findings()
               if f["date"] == when and not f["dismissed"] and _same_identity(f, sec)]
    if not matches:
        raise ValueError(f"no open suspected split for this security on {when}")
    return {"finding": matches[0], "findings": matches}


def open_findings(findings: list[dict], splits: list[dict]) -> list[dict]:
    """Suspected splits still shown: not dismissed, and no recorded split for the security within SPLIT_WINDOW_DAYS."""
    out = []
    for f in findings:
        if f.get("dismissed"):
            continue
        day = date.fromisoformat(f["date"])
        if any(_same_identity(f, s) and abs((date.fromisoformat(s["date"]) - day).days) <= SPLIT_WINDOW_DAYS
               for s in splits):
            continue
        out.append(f)
    return out


def fx_to_eur(market, cfg, currency: str | None) -> float | None:
    """Units of `currency` per 1 EUR (1.0 for EUR). GBp/GBX quotes are in pence."""
    if not currency or currency.upper() == "EUR":
        return 1.0
    cur, scale = currency, 1.0
    if currency in ("GBp", "GBX"):
        cur, scale = "GBP", 100.0
    sym = cfg.symbols.get("fx_pattern", "EUR{cur}=X").format(cur=cur.upper())
    q = market.quote(sym)
    return q.price * scale if q else None


def stock_share(rows: list[dict], diversified_weight: float) -> float | None:
    """The actual stock share in percent from stored valuation rows, as `valuation` computes it."""
    total = sum(r["value_eur"] for r in rows if r.get("value_eur") is not None)
    stocks = sum((r.get("exposure_eur") or {}).get("stocks", 0.0)
                 + diversified_weight * (r.get("exposure_eur") or {}).get("diversified", 0.0) for r in rows)
    return stocks / total * 100 if total else None


def valuation(hold: list[Holding], market, cfg, resolve, fund_allocations: dict | None = None) -> dict:
    """resolve(holding) -> (symbol, verified). Per-position values and totals in EUR. Bonds without a
    quote are valued at cost (flagged). Fund equity exposure uses provider data; unavailable fund mix
    is unclassified rather than assumed to be equity."""
    fund_allocations = fund_allocations or {}
    high_risk_isins = {str(i).upper() for i in getattr(cfg, "high_risk_isins", [])}
    targets = getattr(cfg, "strategy_targets", {"high_risk": 10.0, "stocks": 40.0, "safe": 50.0})
    w_div = float(getattr(cfg, "diversified_weight", 0.5))
    rows, total, equity = [], 0.0, 0.0
    exposure = {"high_risk": 0.0, "stocks": 0.0, "diversified": 0.0, "safe": 0.0, "unclassified": 0.0}
    missing, at_cost = [], []
    for h in hold:
        if h.is_cash:
            fx = fx_to_eur(market, cfg, h.currency)
            eur = h.quantity / fx if fx else None
            rows.append({"key": h.key, "name": h.name, "cash": True, "asset": "cash", "value_eur": eur,
                         "currency": h.currency})
            if eur is not None:
                total += eur
                exposure["safe"] += eur
            else:  # foreign cash without an exchange rate is unpriced, like a security without a quote (#58)
                missing.append(h.name)
            continue
        unit = 0.01 if h.asset == "bond" else 1.0
        sym, _ = resolve(h)
        q = market.quote(sym) if sym else None
        price = q.price if q else None
        cur = (q.currency if q and q.currency else h.currency)
        if price is None and h.asset == "bond":
            price, cur = h.avg_price, h.currency
            at_cost.append(h.name)
        fx = fx_to_eur(market, cfg, cur)
        eur = price * h.quantity * unit / fx if price is not None and fx else None
        if eur is None:
            missing.append(h.name)
        else:
            total += eur
            row_exposure = {"high_risk": 0.0, "stocks": 0.0, "diversified": 0.0, "safe": 0.0, "unclassified": 0.0}
            if h.isin and h.isin.upper() in high_risk_isins:
                row_exposure["high_risk"] = eur
            elif h.asset == "stock":
                row_exposure["stocks"] = eur
            elif h.asset == "bond":
                row_exposure["safe"] = eur
            elif h.asset == "fund":
                allocation = fund_allocations.get(h.key)
                if allocation:
                    row_exposure["diversified"] = eur * allocation.get("stock", 0.0)
                    row_exposure["safe"] = eur * (allocation.get("bond", 0.0) + allocation.get("cash", 0.0))
                    row_exposure["unclassified"] = eur * allocation.get("other", 0.0)
                else:
                    row_exposure["unclassified"] = eur
            else:
                row_exposure["unclassified"] = eur
            for bucket, value in row_exposure.items():
                exposure[bucket] += value
            equity += row_exposure["high_risk"] + row_exposure["stocks"] + row_exposure["diversified"]
        fx_cost = fx_to_eur(market, cfg, h.currency)
        cost_eur = h.avg_price * h.quantity * unit / fx_cost if fx_cost else None
        rows.append({"key": h.key, "name": h.name, "cash": False, "asset": h.asset, "symbol": sym,
                     "quantity": h.quantity, "price": price, "currency": cur, "value_eur": eur,
                     "cost_eur": cost_eur, "pnl_pct": (eur / cost_eur - 1) * 100 if eur and cost_eur else None,
                     "exposure_eur": row_exposure if eur is not None else None})
    unknown_allocation = [r["name"] for r in rows if r.get("asset") == "fund" and r.get("exposure_eur")
                          and r["exposure_eur"]["unclassified"] == r["value_eur"]
                          and r["key"] not in fund_allocations]
    def pct(value):
        return value / total * 100 if total else None
    # Funds' stock share counts at w_div in the stock quota; the raw figures are kept alongside it.
    actual_pct = {"high_risk": pct(exposure["high_risk"]),
                  "stocks": pct(exposure["stocks"] + w_div * exposure["diversified"]),
                  "safe": pct(exposure["safe"]),
                  "stocks_direct": pct(exposure["stocks"]),
                  "diversified": pct(exposure["diversified"])}
    strategy = {
        "targets_pct": dict(targets),
        "diversified_weight": w_div,
        "actual_pct": actual_pct,
        "drift_pct": {key: actual_pct[key] - target for key, target in targets.items()
                      if actual_pct.get(key) is not None},
        "unclassified_pct": exposure["unclassified"] / total * 100 if total else None,
        "unclassified_eur": exposure["unclassified"],
        "complete": exposure["unclassified"] < 0.01 and not missing,
    }
    return {"rows": rows, "total_eur": total if not missing else None, "known_total_eur": total,
            "stocks_eur": equity, "equity_share": equity / total * 100 if total else None,
            "asset_exposure_eur": exposure, "strategy": strategy,
            "unknown_allocation": unknown_allocation, "missing": missing, "at_cost": at_cost}
