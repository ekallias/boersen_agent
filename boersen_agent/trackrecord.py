"""Track record of the calls (#207): how often a daily call was right 4 and 12 weeks later, AI against the rules.

Pure module: no database, no fetch, no clock. The web view reads the stored rows and closes and passes them in.

Rules, as the spec states them:
- Only daily runs count. A call counts when its action differs from the previous daily action of the same security
  in the same figure (or it is the first). A repeated action counts once.
- Direction: BUY and ADD are right when the price is higher at the horizon, SELL and REDUCE when it is lower. An
  equal price is a miss. HOLD, WATCH and REVIEW are not scored.
- Horizons: 28 and 84 calendar days after the run date. The start price is the latest close on or before the run
  date, at most 4 days old. The end price is the first close on or after the target date, at most 4 days late.
  A missing start or end price is "open": it is shown, not in the rate.
- A call whose window (run date to target plus 4 days) holds a recorded split is "excluded", not scored.
- The AI figure uses the analyst's action in AI runs only (days with an AI analysis). The rules figure uses the rule
  action in AI runs and the stored action on rules-only days.
- Deviation: among scored AI calls whose AI action differs from the rule action, which side was right.
- A rate needs MIN_SAMPLE scored calls to be judged; below that, small_sample is True.
"""
from __future__ import annotations

from bisect import bisect_left, bisect_right
from datetime import date, timedelta

HORIZONS = (28, 84)
UP = ("BUY", "ADD")
DOWN = ("SELL", "REDUCE")
SCORED = UP + DOWN
START_MAX_AGE_DAYS = 4
END_MAX_LAG_DAYS = 4
MIN_SAMPLE = 10


def _rate(hits: int, scored: int) -> float | None:
    return round(hits / scored, 4) if scored else None


def _outcome(action: str, closes: "_Closes", splits: list[str], run_day: date, horizon: int) -> str | None:
    """'hit', 'miss', 'open', 'excluded', or None when the action is not scored."""
    if action not in SCORED:
        return None
    target = run_day + timedelta(days=horizon)
    run_iso, target_iso = run_day.isoformat(), target.isoformat()
    window_end = (target + timedelta(days=END_MAX_LAG_DAYS)).isoformat()
    if any(run_iso <= s <= window_end for s in splits):
        return "excluded"
    start = closes.start(run_day)
    end = closes.end(target)
    if start is None or end is None:
        return "open"
    right = end > start if action in UP else end < start
    return "hit" if right else "miss"


class _Closes:
    """One security's closes, sorted by date, with the start and end lookups of the rules above."""

    def __init__(self, rows: list[tuple[str, float]]):
        rows = sorted(r for r in rows if r[1] is not None)
        self.dates = [d for d, _ in rows]
        self.values = [c for _, c in rows]

    def start(self, run_day: date) -> float | None:
        i = bisect_right(self.dates, run_day.isoformat()) - 1
        if i < 0:
            return None
        if (run_day - date.fromisoformat(self.dates[i])).days > START_MAX_AGE_DAYS:
            return None
        return self.values[i]

    def end(self, target: date) -> float | None:
        i = bisect_left(self.dates, target.isoformat())
        if i >= len(self.dates):
            return None
        if (date.fromisoformat(self.dates[i]) - target).days > END_MAX_LAG_DAYS:
            return None
        return self.values[i]


def _empty_summary() -> dict:
    return {"hits": 0, "scored": 0, "rate": None, "small_sample": True, "open": 0, "excluded": 0}


def _summarise(tally: dict) -> dict:
    scored = tally["hits"] + tally["misses"]
    return {"hits": tally["hits"], "scored": scored, "rate": _rate(tally["hits"], scored),
            "small_sample": scored < MIN_SAMPLE, "open": tally["open"], "excluded": tally["excluded"]}


def _new_tally() -> dict:
    return {"hits": 0, "misses": 0, "open": 0, "excluded": 0}


def _counted(rows: list[dict], figure: str) -> list[dict]:
    """The rows of one figure that count as a call: the first, or one whose action differs from the previous."""
    out, previous = [], {}
    for row in sorted(rows, key=lambda r: (r["key"], r["run_date"])):
        action = row[figure]
        if action is None:
            continue
        if previous.get(row["key"]) != action:
            out.append(row)
        previous[row["key"]] = action
    return out


def compute(rows: list[dict], securities: dict[str, dict]) -> dict:
    """The track record.

    rows: one per (daily run date, security): {"run_date": "YYYY-MM-DD", "key": str, "ai": str | None,
          "rules": str}. "ai" is the analyst's action on an AI run, None on a rules-only day. "rules" is the rule
          action on an AI run, the stored action on a rules-only day.
    securities: key -> {"closes": [(date, close)], "splits": ["YYYY-MM-DD", ...]}. A key without an entry has no
          prices, so every call of it is open.

    Returns {"horizons": {"28": {...}, "84": {...}}, "first_run": ..., "last_run": ..., "calls": n}, where each
    horizon holds "ai", "rules" (summaries) and "deviation" (counts).
    """
    lookup = {key: (_Closes(s.get("closes", [])), sorted(s.get("splits", []))) for key, s in securities.items()}
    empty = (_Closes([]), [])
    for row in rows:
        row["day"] = date.fromisoformat(row["run_date"])

    ai_rows = [r for r in rows if r["ai"] is not None]
    result = {"horizons": {}, "first_run": None, "last_run": None, "calls": 0}
    if rows:
        dates = sorted(r["run_date"] for r in rows)
        result["first_run"], result["last_run"] = dates[0], dates[-1]

    counted_rules = _counted(rows, "rules")
    counted_ai = _counted(ai_rows, "ai")
    result["calls"] = len(counted_rules)

    for horizon in HORIZONS:
        def tally_of(figure_rows: list[dict], figure: str) -> dict:
            tally = _new_tally()
            for row in figure_rows:
                closes, splits = lookup.get(row["key"], empty)
                outcome = _outcome(row[figure], closes, splits, row["day"], horizon)
                if outcome == "hit":
                    tally["hits"] += 1
                elif outcome == "miss":
                    tally["misses"] += 1
                elif outcome == "open":
                    tally["open"] += 1
                elif outcome == "excluded":
                    tally["excluded"] += 1
            return tally

        deviation = {"scored": 0, "ai_right": 0, "rules_right": 0, "both_right": 0, "neither_right": 0,
                     "rules_no_call": 0, "open": 0, "excluded": 0}
        for row in counted_ai:
            if row["rules"] == row["ai"]:
                continue
            closes, splits = lookup.get(row["key"], empty)
            when = row["day"]
            ai_out = _outcome(row["ai"], closes, splits, when, horizon)
            if ai_out == "open":
                deviation["open"] += 1
                continue
            if ai_out == "excluded":
                deviation["excluded"] += 1
                continue
            if ai_out is None:
                continue
            rule_out = _outcome(row["rules"], closes, splits, when, horizon)
            ai_hit = ai_out == "hit"
            deviation["scored"] += 1
            if rule_out is None:
                deviation["rules_no_call"] += 1
            elif rule_out in ("open", "excluded"):
                deviation["open" if rule_out == "open" else "excluded"] += 1
            else:
                rules_hit = rule_out == "hit"
                key = ("both_right" if ai_hit and rules_hit else "ai_right" if ai_hit
                       else "rules_right" if rules_hit else "neither_right")
                deviation[key] += 1

        result["horizons"][str(horizon)] = {
            "horizon_days": horizon,
            "ai": _summarise(tally_of(counted_ai, "ai")),
            "rules": _summarise(tally_of(counted_rules, "rules")),
            "deviation": deviation,
        }
    return result
