"""What a security's stop shows once its 9-month low has been broken (#173).

The stored live values keep the rolling 39-week low, which includes the breach close itself, so after a weekly
close breaks the low the stored `stop` drops to the new low. A security is **broken** when a weekly close broke
the low (`stop_breach_confirmed`), the broken level is known (`breach_level`) and there is a live price. Then the
pages and reports show the broken level as the stop and the distance from it. Pure functions: nothing is stored.
"""
from __future__ import annotations

from collections.abc import Mapping
from datetime import date, datetime, timedelta

from .i18n import _, num


def stop_broken(live: Mapping | None) -> bool:
    """True when the security's 9-month low is broken and a live price exists to measure from."""
    if not live:
        return False
    return bool(live.get("stop_breach_confirmed")) and live.get("breach_level") is not None \
        and live.get("price") is not None


def recovery_shown(live: Mapping | None) -> bool:
    """True when the brief shows the provisional recovery pill (#174): the flag and a known broken level."""
    if not live:
        return False
    return bool(live.get("recovery_provisional")) and live.get("breach_level") is not None


def shown_stop(live: Mapping | None) -> dict:
    """The stop and distance as the pages and reports show them: {stop, dist_to_stop_pct, stop_broken}.

    Not broken: the stored values, as before. Broken: the broken low and the signed distance from it,
    (price - breach_level) / breach_level * 100, which is negative while the price stays below the low.
    """
    live = live or {}
    if not stop_broken(live):
        return {"stop": live.get("stop"), "dist_to_stop_pct": live.get("dist_to_stop_pct"), "stop_broken": False}
    level = float(live["breach_level"])
    dist = (float(live["price"]) - level) / level * 100 if level else None
    return {"stop": level, "dist_to_stop_pct": dist, "stop_broken": True}


def breach_age(live: Mapping | None) -> int | None:
    """How many completed weeks ago the 9-month low was broken (#197): 0 is the last completed week.
    None unless the security is broken (`stop_broken`) and the stored `breach_weeks_ago` is a whole number >= 0."""
    if not stop_broken(live):
        return None
    weeks = live.get("breach_weeks_ago")
    if isinstance(weeks, bool) or not isinstance(weeks, int) or weeks < 0:
        return None
    return weeks


def stop_caption(live: Mapping | None) -> str:
    """The chart caption of a security: `Price <price> · <stop word> <stop>` as a new run writes it (#173, #219).

    Broken: `low broken at <broken low>`. Not broken: `stop <stored stop>`. Empty string when the price or the stop
    is unknown; the daily brief keeps its own "No live price" text for that case.
    """
    view = shown_stop(live)
    price = (live or {}).get("price")
    if price is None or view["stop"] is None:
        return ""
    stop_word = _("low broken at") if view["stop_broken"] else _("stop")
    return f"{_('Price')} {num(price, 2)} · {stop_word} {num(view['stop'], 2)}"


def stop_event(live: Mapping | None, near_stop_pct: float) -> str | None:
    """The stop state of one security, for the web view's notices (#268). One of `recovery`, `breach`,
    `breach-provisional`, `near-stop` or None, checked in this order:

    1. a confirmed breach (the 9-month low is broken, `stop_broken`) with a provisional recovery: `recovery`;
    2. a confirmed breach alone: `breach`;
    3. a provisional breach (this week's close so far is below the low): `breach-provisional`;
    4. the distance to the stop is below `near_stop_pct` and the stop is not broken: `near-stop`.

    A security with no live values or no price has no event. Pure: no store, no page code.
    """
    if not live or live.get("price") is None:
        return None
    if stop_broken(live):
        return "recovery" if live.get("recovery_provisional") else "breach"
    if live.get("stop_breach_provisional"):
        return "breach-provisional"
    dist = live.get("dist_to_stop_pct")
    if dist is not None and dist < near_stop_pct:
        return "near-stop"
    return None


MEMORY_WEEKS = 4  # the 4-week memory of the breach rule


def breach_weeks(run: date | datetime | str, weeks_ago: int) -> tuple[int, int]:
    """The ISO weeks of a breach (#196): (week of the weekly close that broke the low, week its signal runs until).

    `run` is the run date (an ISO string, a date or a datetime); `weeks_ago` counts from the last completed week
    (0 = that week). A week is completed once it is over: any later week, the weekend, or Friday from 23:00 (the
    rule of rules.week_complete). The second week is the first plus MEMORY_WEEKS, also across a year change."""
    if isinstance(run, str):
        run = datetime.fromisoformat(run)
    day = run.date() if isinstance(run, datetime) else run
    hour = run.hour if isinstance(run, datetime) else 0
    complete = day.weekday() >= 5 or (day.weekday() == 4 and hour >= 23)
    monday = day - timedelta(days=day.weekday())
    if not complete:
        monday -= timedelta(days=7)
    first = monday - timedelta(days=7 * int(weeks_ago))
    return first.isocalendar()[1], (first + timedelta(days=7 * MEMORY_WEEKS)).isocalendar()[1]
