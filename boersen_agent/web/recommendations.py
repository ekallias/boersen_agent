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

from datetime import date, datetime

from .. import i18n
from ..names import nice_name
from ..newsletter import name_key
from .stocks import BERLIN, _entries, _issue, fold
from .store_ro import ReadOnlyStore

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
