"""What a security's stop shows once its 9-month low has been broken (#173).

The stored live values keep the rolling 39-week low, which includes the breach close itself, so after a weekly
close breaks the low the stored `stop` drops to the new low. A security is **broken** when a weekly close broke
the low (`stop_breach_confirmed`), the broken level is known (`breach_level`) and there is a live price. Then the
pages and reports show the broken level as the stop and the distance from it. Pure functions: nothing is stored.
"""
from __future__ import annotations

from collections.abc import Mapping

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
