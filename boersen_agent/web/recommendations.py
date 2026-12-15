"""Buy recommendations across the whole stock list (#285): read-only, newsletter rows and stored calls only.

Two lists for the latest ingested issue:
- agent: the BUY and ADD calls stored by the latest issue run (scope `issue:<key>`), with confidence and reasons.
- screen: every other stock of the issue's stock view that passes the same stock-list criteria the pipeline uses for
  its new candidates (Agent.context), applied to all rows with no cap on the number of picks. It has no live price and
  no stop check; `basis` says why a stock is listed (`newsletter_k`: Dispo says Kaufen; `criteria`: the RS, trend and
  valuation criteria).
The criteria use only the rules candidate_top_n, kuv_normal_max and kbv_fair_max of the effective config.
Nothing is written and no provider is called.
"""
from __future__ import annotations

import math
from datetime import date, datetime, timedelta
from urllib.parse import urlencode

from .. import i18n
from ..names import nice_name
from ..newsletter import name_key
from . import formats
from .stocks import BERLIN, RS_PRICE_MAX_AGE_DAYS, _entries, _issue, fold
from .store_ro import PriceFlags, ReadOnlyStore

SOURCES = ("all", "agent", "screen")
BUY_ACTIONS = ("BUY", "ADD")
SCREEN_BASIS = "newsletter_only"  # the screen list: newsletter rows only, no live price, no stop check
BASIS_K, BASIS_CRITERIA = "newsletter_k", "criteria"


def _ranks(store: ReadOnlyStore, issue_key: str) -> dict[tuple, int]:
    """Global RS rank of each RS row (all lists together, RS descending), as suggest.UniverseIndex ranks them. Keyed by
    the row's content; a row repeated word for word keeps its best rank."""
    rows = store.universe_rows(issue_key)
    ranked = sorted((r for r in rows if r.get("rs") is not None), key=lambda r: -r["rs"])
    out: dict[tuple, int] = {}
    for i, r in enumerate(ranked, 1):
        out.setdefault(_row_id(r), i)
    return out


def _row_id(r: dict) -> tuple:
    return (r["list"], r["list_rank"], r["name"], r["rs"], r["ht"], r["kuv"], r["kbv"])


def _matches(entries: list[dict], call: dict, isin: str | None) -> list[dict]:
    """The stock entries a stored call is for. The first rule that finds any wins: the same key or ISIN, then the
    exact name (fold), then the pipeline's name key. One entry means the call's stock; more means ambiguous."""
    key = call["key"]
    by_key = [e for e in entries if e["key"] == key or (isin and (e["key"] == isin or e["isin"] == isin))
              or (e["isin"] and e["isin"] == key)]
    if by_key:
        return by_key
    by_name = [e for e in entries if fold(e["name"]) == fold(call["name"])]
    if by_name:
        return by_name
    nk = name_key(call["name"]) if call["name"] else ""
    return [e for e in entries if nk and name_key(e["name"]) == nk]


def _held(store: ReadOnlyStore) -> tuple[set[str], set[str]]:
    """The keys and folded names of the stocks held in the latest daily run (stored in_portfolio true)."""
    run = store.latest_suggestion_run("daily")
    keys, names = set(), set()
    for s in (store.suggestions(run, "daily") if run else []):
        if (s["detail"] or {}).get("in_portfolio"):
            keys.add(s["key"])
            names.add(fold(s["name"]))
    return keys, names


def _is_held(held: tuple[set[str], set[str]], e: dict) -> bool:
    keys, names = held
    return e["key"] in keys or bool(e["isin"] and e["isin"] in keys) or fold(e["name"]) in names


def _common(e: dict) -> dict:
    return {
        "key": e["key"], "name": nice_name(e["name"]), "isin": e["isin"],
        "sector": i18n._(e["sector"]) if e["sector"] else None,
        "lists": [i18n._(x) for x in e["lists"]],
    }


def _numbers(u: dict | None, ranks: dict) -> dict:
    return {"rs": u["rs"] if u else None, "global_rank": ranks.get(_row_id(u)) if u else None,
            "ht": (u["ht"] or None) if u else None, "kuv": u["kuv"] if u else None, "kbv": u["kbv"] if u else None}


def _agent_item(call: dict, entry: dict | None, ranks: dict) -> dict:
    detail = call["detail"] or {}
    live = detail.get("live") or {}
    uni = detail.get("universe") or {}
    if entry is not None:
        d = entry["dispo"]
        item = _common(entry)
        nums = _numbers(entry["rs"], ranks)
        stop = d["stop_9m"] if d else None
        raw_lists = entry["lists"]
    else:
        item = {"key": None, "name": nice_name(call["name"]), "isin": detail.get("isin"), "sector": None,
                "lists": [i18n._(uni["list"])] if uni.get("list") else []}
        nums = {"rs": uni.get("rs"), "global_rank": uni.get("global_rank"), "ht": uni.get("ht") or None,
                "kuv": uni.get("kuv"), "kbv": uni.get("kbv")}
        stop = None
        raw_lists = [uni["list"]] if uni.get("list") else []
    if live.get("stop") is not None:
        stop = live["stop"]
    item.update(call_key=call["key"], action=call["action"], confidence=call["confidence"],
                held=bool(detail.get("in_portfolio")), newsletter_rec=detail.get("newsletter_rec") or None, **nums,
                stop=stop, price=live.get("price"), dist_to_stop_pct=live.get("dist_to_stop_pct"),
                verification=detail.get("verification") or None,
                reasons=[{"text": r.get("text", ""), "marker": r.get("marker", ""), "pts": r.get("pts", 0)}
                         for r in detail.get("reasons") or []])
    item["_name"], item["_lists"] = call["name"], raw_lists
    return item


def _screen_basis(e: dict, ranks: dict, cfg) -> str | None:
    d, u = e["dispo"], e["rs"]
    if d is not None and d["rec"] == "K":
        return BASIS_K
    if u is None or u["rs"] is None:
        return None
    rank = ranks.get(_row_id(u))
    if rank is None or rank > cfg.rule("candidate_top_n") or u["ht"] != "H":
        return None
    kuv_ok = u["kuv"] is not None and u["kuv"] <= cfg.rule("kuv_normal_max")
    kbv_ok = u["kuv"] is None and u["kbv"] is not None and u["kbv"] <= cfg.rule("kbv_fair_max")
    return BASIS_CRITERIA if kuv_ok or kbv_ok else None


def recommendations_payload(store: ReadOnlyStore, cfg, q: str | None = None, list_name: str | None = None,
                            source: str = "all", today: date | None = None) -> dict:
    """The agent and screen recommendation lists of the latest issue (see the module text), filtered by part of the
    name or ISIN (q), by a newsletter list and by source (all, agent, screen). `today` defaults to the Berlin date."""
    if source not in SOURCES:
        raise ValueError(f"source must be one of {', '.join(SOURCES)}")
    today = today or datetime.now(BERLIN).date()
    iss = _issue(store)
    entries = _entries(store, iss["issue_key"]) if iss else []
    run = store.issue_suggestion_run(iss["issue_key"]) if iss else None
    calls = [c for c in (store.suggestions(run, f"issue:{iss['issue_key']}") if run else [])
             if c["action"] in BUY_ACTIONS]
    ranks = _ranks(store, iss["issue_key"]) if iss else {}
    held = _held(store) if iss else (set(), set())

    agent, claimed = [], set()
    for c in calls:
        found = _matches(entries, c, (c["detail"] or {}).get("isin"))
        claimed.update(e["key"] for e in found)
        agent.append(_agent_item(c, found[0] if len(found) == 1 else None, ranks))
    agent.sort(key=lambda i: (-(i["confidence"] or 0), fold(i["_name"]), i["call_key"]))

    screen = []
    for e in entries:
        if e["key"] in claimed:
            continue
        basis = _screen_basis(e, ranks, cfg)
        if basis is None:
            continue
        item = _common(e)
        item.update(basis=basis, held=_is_held(held, e), **_numbers(e["rs"], ranks),
                    stop=e["dispo"]["stop_9m"] if e["dispo"] else None)
        item["_name"], item["_lists"] = e["name"], e["lists"]
        screen.append(item)
    screen.sort(key=lambda i: (i["basis"] != BASIS_K, i["global_rank"] if i["global_rank"] is not None else 10 ** 9,
                               fold(i["_name"]), i["key"]))

    needle = fold(q)

    def keep(item: dict, lists: list[str]) -> bool:
        if list_name and list_name not in lists:
            return False
        return not needle or needle in fold(item["_name"]) or needle in (item["isin"] or "").casefold()

    agent_out = [i for i in agent if keep(i, i["_lists"])]
    screen_out = [i for i in screen if keep(i, i["_lists"])]
    if source == "agent":
        screen_out = []
    if source == "screen":
        agent_out = []
    for i in agent_out + screen_out:
        del i["_name"], i["_lists"]
    all_lists = sorted({x for e in entries for x in e["lists"]})
    return {
        "issue": None if iss is None else {
            "key": iss["issue_key"], "date": iss["issue_date"],
            "age_days": (today - date.fromisoformat(iss["issue_date"])).days},
        "run_date": run,
        "basis": SCREEN_BASIS,
        "q": q or "", "list": list_name or None, "source": source,
        "list_options": [{"value": x, "label": i18n._(x)} for x in all_lists],
        "counts": {"agent": len(agent_out), "screen": len(screen_out)},
        "agent": agent_out, "screen": screen_out,
    }


# ---------------------------------------------------------------- the Recommendations page (#284)
STRONG_MIN, MODERATE_MIN = 70, 50  # confidence words: Strong 70 and up, Moderate 50 to 69, Low below 50 (one place)
SHOWS = ("all", "not-held", "new", "strong")
SORTS = ("confidence", "rs", "name")
PAGE_SIZE = 25  # rows per page; the lead entries of page 1 are part of these
LEAD_COUNT = 3
CHANGE_DAYS = 28  # the 4-week change compares the newest close with the last close on or before 28 days earlier
METER_STEPS = 10
TAG_NEW, TAG_HELD, TAG_RULES_ONLY = "New", "In portfolio", "Rules only"
TAG_CRITERIA, TAG_NEWSLETTER = "Criteria only", "Newsletter buy"
REASON_RULES_ONLY = "Rules only today: no written reason."


def strength(confidence) -> str | None:
    """Strong, Moderate or Low for a stored confidence; None for no confidence (a criteria row)."""
    if confidence is None:
        return None
    return "Strong" if confidence >= STRONG_MIN else "Moderate" if confidence >= MODERATE_MIN else "Low"


def meter_steps(confidence) -> int:
    """Lit steps of the 10-step meter: confidence / 10, rounded half up (5 gives 1, 95 gives 10)."""
    return max(0, min(METER_STEPS, math.floor(confidence / 10 + 0.5)))


def _previous_calls(store: ReadOnlyStore, issue_key: str, issue_date: str) -> tuple[list[dict] | None, str | None]:
    """The BUY and ADD calls stored for the issue before this one (the next older issue date), and its date.
    (None, None) when there is no older issue; (None, date) when it has no stored run."""
    older = [i for i in store.issues() if i["issue_date"] < issue_date and i["issue_key"] != issue_key]
    if not older:
        return None, None
    prev = older[0]
    run = store.issue_suggestion_run(prev["issue_key"])
    if not run:
        return None, prev["issue_date"]
    calls = store.suggestions(run, f"issue:{prev['issue_key']}")
    return [c for c in calls if c["action"] in BUY_ACTIONS], prev["issue_date"]


def _rationales(store: ReadOnlyStore, run_date: str | None, issue_key: str) -> tuple[bool, dict[str, str]]:
    """(has analysis, rationale by call key) of the latest issue run: new_ideas and newsletter_picks."""
    analysis = store.issue_analysis(run_date, issue_key) if run_date else None
    out: dict[str, str] = {}
    for part in ("newsletter_picks", "new_ideas"):
        for c in ((analysis or {}).get("data") or {}).get(part) or []:
            if c.get("key") and (c.get("rationale") or "").strip():
                out.setdefault(c["key"], c["rationale"].strip())
    return analysis is not None, out


def _four_week_change(closes: list[tuple[str, float]], today: date) -> float | None:
    """Percent change of the newest stored close against the last close on or before 28 days earlier. None with no
    closes, a newest close older than RS_PRICE_MAX_AGE_DAYS, no close that far back, or a zero reference."""
    if not closes:
        return None
    day, close = closes[-1]
    newest = date.fromisoformat(day)
    if newest < today - timedelta(days=RS_PRICE_MAX_AGE_DAYS):
        return None
    cut = (newest - timedelta(days=CHANGE_DAYS)).isoformat()
    ref = next((c for d, c in reversed(closes) if d <= cut), None)
    if not ref:
        return None
    return (close / ref - 1) * 100


def _stop_distance(close: float | None, stop) -> float | None:
    if close is None or not stop:
        return None
    return (close - stop) / stop * 100


def _criteria_sentence(item: dict, cfg) -> str:
    rank = item["global_rank"]
    if item["basis"] == BASIS_K:
        text = i18n._("The newsletter rates it Kaufen.")
        return f"{text} {i18n._('RS rank {n}.').format(n=rank)}" if rank is not None else text
    bits = [i18n._("RS rank {n}").format(n=rank)] if rank is not None else []
    bits.append(i18n._("trend H"))
    if item["kuv"] is not None:
        bits.append(i18n._("KUV {value}, under the limit of {limit}").format(
            value=formats.number(item["kuv"]), limit=formats.number(cfg.rule("kuv_normal_max"))))
    elif item["kbv"] is not None:
        bits.append(i18n._("KBV {value}, under the limit of {limit}").format(
            value=formats.number(item["kbv"]), limit=formats.number(cfg.rule("kbv_fair_max"))))
    return i18n._("Meets the candidate rules: {facts}.").format(facts=", ".join(bits))


def recommendations_view(store: ReadOnlyStore, cfg, show: str | None = None, sort: str | None = None,
                         sector: str | None = None, page: str | None = None, today: date | None = None) -> dict:
    """What the Recommendations page shows (#284), read-only: the rows of recommendations_payload with no filter,
    then the segment (show), sector filter, sort and paging, the figures, the New flag, the reasons, and the 4-week
    change and stop distance of the rows on the current page only. Raises sqlite3.Error when the data is unreadable."""
    today = today or datetime.now(BERLIN).date()
    show = show if show in SHOWS else "all"
    sort = sort if sort in SORTS else "confidence"
    sector = sector or None
    payload = recommendations_payload(store, cfg, today=today)
    issue = payload["issue"]
    view = {"payload": payload, "issue": issue, "run_date": payload["run_date"], "show": show, "sort": sort,
            "sector": sector, "state": "no_issue" if issue is None else "ok"}
    if issue is None:
        return view

    run_date = payload["run_date"]
    has_analysis, rationales = _rationales(store, run_date, issue["key"])
    prev_calls, prev_date = _previous_calls(store, issue["key"], issue["date"])
    prev_keys = {c["key"] for c in prev_calls or []}
    prev_names = {fold(nice_name(c["name"])) for c in prev_calls or []}
    held_rows = 0

    rows: list[dict] = []
    for item in payload["agent"] + payload["screen"]:
        agent = "call_key" in item
        is_new = bool(agent and prev_calls is not None and item["call_key"] not in prev_keys
                      and fold(item["name"]) not in prev_names)
        rationale = rationales.get(item["call_key"]) if agent else None
        tags = []
        if is_new:
            tags.append({"text": TAG_NEW, "new": True})
        if item["held"]:
            tags.append({"text": TAG_HELD, "new": False})
        if agent and not rationale:
            tags.append({"text": TAG_RULES_ONLY, "new": False})
        if not agent:
            tags.append({"text": TAG_CRITERIA if item["basis"] == BASIS_CRITERIA else TAG_NEWSLETTER, "new": False})
        if agent:
            if rationale:
                reason = {"text": rationale, "muted": False, "note": None, "stored": None}
            else:
                first = next((r["text"] for r in item["reasons"] if r["text"]), None)
                reason = {"text": None, "muted": True, "note": REASON_RULES_ONLY, "stored": first}
        else:
            reason = {"text": _criteria_sentence(item, cfg), "muted": False, "note": None, "stored": None}
        conf = item["confidence"] if agent else None
        rows.append({
            "kind": "agent" if agent else "criteria", "key": item["key"], "name": item["name"], "isin": item["isin"],
            "sector": item["sector"], "href": f"/stocks/{item['key']}" if item["key"] else None,
            "action": "ADD" if item["held"] else "BUY", "held": item["held"], "new": is_new, "tags": tags,
            "reason": reason, "strong": conf is not None and conf >= STRONG_MIN,
            "confidence": None if conf is None else {"n": conf, "word": strength(conf), "steps": meter_steps(conf)},
            "global_rank": item["global_rank"], "price": item.get("price"), "stop": item["stop"],
            "dist": item.get("dist_to_stop_pct") if agent else None, "chg": None, "chg_dir": None,
            "series_isin": item["key"] or item["isin"]})
        held_rows += bool(item["held"])

    sectors = sorted({r["sector"] for r in rows if r["sector"]}, key=fold)
    counts = {"all": len(rows), "not-held": sum(not r["held"] for r in rows), "new": sum(r["new"] for r in rows),
              "strong": sum(r["strong"] for r in rows)}
    in_sector = [r for r in rows if sector is None or r["sector"] == sector]
    shown = [r for r in in_sector if {"all": True, "not-held": not r["held"], "new": r["new"],
                                      "strong": r["strong"]}[show]]
    if sort == "confidence":  # agent rows by confidence, then the criteria rows in the payload order (stable)
        agent_rows = sorted((r for r in shown if r["kind"] == "agent"),
                            key=lambda r: (-(r["confidence"]["n"] if r["confidence"] else 0), fold(r["name"])))
        shown = agent_rows + [r for r in shown if r["kind"] != "agent"]
    elif sort == "rs":
        shown = sorted(shown, key=lambda r: (r["global_rank"] is None, r["global_rank"] or 0, fold(r["name"])))
    else:
        shown = sorted(shown, key=lambda r: (fold(r["name"]), r["key"] or ""))

    total = len(shown)
    last = max(1, math.ceil(total / PAGE_SIZE))
    try:
        wanted = int(page) if page is not None else 1
    except ValueError:
        wanted = 1
    number = min(max(wanted, 1), last)
    start = (number - 1) * PAGE_SIZE
    page_rows = shown[start:start + PAGE_SIZE]
    for i, r in enumerate(page_rows):
        r["rank"] = start + i + 1

    # 4-week change and the criteria rows' stop distance: stored closes of the rows on this page only
    flags = PriceFlags(store, cfg.provider, cfg.history_years, today)
    for r in page_rows:
        closes = store.price_closes(flags.series(r["name"], r["series_isin"]))
        fresh = bool(closes) and date.fromisoformat(closes[-1][0]) >= today - timedelta(days=RS_PRICE_MAX_AGE_DAYS)
        chg = _four_week_change(closes, today)
        if chg is not None:
            r["chg"] = chg
            r["chg_dir"] = "up" if round(chg, 1) > 0 else "down" if round(chg, 1) < 0 else None
        if r["kind"] == "criteria":
            r["dist"] = _stop_distance(closes[-1][1] if fresh else None, r["stop"])
    lead_on = number == 1 and sort == "confidence" and show == "all" and sector is None
    lead = []
    if lead_on:
        for r in page_rows[:LEAD_COUNT]:
            if r["kind"] != "agent":
                break
            lead.append(r)

    def link(**over) -> str:
        p = {"show": None if show == "all" else show, "sort": None if sort == "confidence" else sort,
             "sector": sector, "page": None}
        p.update(over)
        return "/recommendations" + ("?" + urlencode({k: v for k, v in p.items() if v}) if any(p.values()) else "")

    window, before = [], 0
    for n in sorted({1, last} | {n for n in range(number - 2, number + 3) if 1 <= n <= last}):
        if n - before > 1:
            window.append(None)
        window.append({"number": n, "href": link(page=n if n > 1 else None), "current": n == number})
        before = n
    paging = {"page": number, "last": last, "start": start, "end": min(start + PAGE_SIZE, total), "total": total,
              "prev": link(page=number - 1 if number > 2 else None) if number > 1 else None,
              "next": link(page=number + 1) if number < last else None, "window": window}
    labels = {"all": "All", "not-held": "Not held", "new": "New", "strong": "Strong"}
    view.update({
        "rows": page_rows, "lead": lead, "list_rows": page_rows[len(lead):], "paging": paging, "total_rows": len(rows),
        "figures": {"ideas": len(rows), "strong": counts["strong"], "new": None if prev_calls is None else counts["new"],
                    "held": held_rows, "since": prev_date if prev_calls is not None else None},
        "segments": [{"value": v, "label": labels[v], "count": counts[v], "selected": v == show,
                      "href": link(show=None if v == "all" else v)} for v in SHOWS],
        "sector_options": sectors, "stocks_total": _universe_size(store, issue["key"]), "analysis": has_analysis,
        "has_run": bool(run_date), "run_at": _run_at(store, run_date, issue["key"]) if run_date else None,
        "clear_href": "/recommendations", "empty": not rows, "filtered_empty": bool(rows) and not shown,
    })
    return view


def _universe_size(store: ReadOnlyStore, issue_key: str) -> int:
    return len(_entries(store, issue_key))


def _run_at(store: ReadOnlyStore, run_date: str, issue_key: str) -> str:
    """The time of the stored run: the analysis time, else the start of the successful run of that date, else the date."""
    analysis = store.issue_analysis(run_date, issue_key)
    return (analysis or {}).get("created_at") or store.successful_run_started_on(run_date) or run_date
