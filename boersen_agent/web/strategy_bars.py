"""Strategy bars on the Positions page (#77): one row per bucket, a bar of the actual share and an amber tick at
the target. The status is a sentence a screen reader can read ("On target", "3.5 pts over target").

Only presentation: the shares and targets come from api.positions_payload and are not changed here. All bars share
one scale from 0 to the larger of SCALE_FLOOR_PCT and the highest actual or target value, so no bar overflows.
"""
from boersen_agent import i18n
from boersen_agent.web import formats
from boersen_agent.web.formats import label

TOLERANCE_PTS = 1.0     # "On target" when the actual share is within this many percentage points of the target
SCALE_FLOOR_PCT = 60.0  # every bar's scale starts at 0 and reaches at least this far


def scale_max(actual: dict, target: dict) -> float:
    """The top of the shared scale: 60 % or the highest share or target shown, whichever is larger."""
    values = [float(v) for v in list(actual.values()) + list(target.values()) if v is not None]
    return max([SCALE_FLOOR_PCT] + values)


def status(actual, target) -> str:
    """The status in words. A bucket without a target says so; a missing share cannot be compared."""
    if target is None:
        return i18n._("No target")
    if actual is None:
        return "–"
    diff = round(float(actual) - float(target), 6)
    if abs(diff) <= TOLERANCE_PTS:
        return i18n._("On target")
    pts = i18n._("{n} pts").format(n=formats.number(abs(diff), 1))
    return i18n._("{pts} over target").format(pts=pts) if diff > 0 else i18n._("{pts} under target").format(pts=pts)


def position(value, top: float):
    """Where a value sits on the shared scale, in percent of the bar's width. None for a missing value."""
    if value is None:
        return None
    return round(min(max(float(value), 0.0), top) / top * 100, 2)


def rows(strategy: dict) -> list[dict]:
    """One row per bucket, in the order of the payload (the exposure buckets)."""
    actual, target = strategy["actual_pct"], strategy["target_pct"]
    top = scale_max(actual, target)
    out = []
    for bucket, share in actual.items():
        goal = target.get(bucket)
        out.append({
            "bucket": bucket, "label": label(bucket), "actual": share, "target": goal,
            "status": status(share, goal), "fill": position(share, top), "tick": position(goal, top),
        })
    return out
