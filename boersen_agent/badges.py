"""One badge palette for every place that shows an action badge (#196): the daily brief, its e-mail, the weekly
report and the web view (`web/static/app.css` `.badge.<ACTION>`, compared with this mapping in a test).

Each action maps to (background, text colour, edge colour or None). The edge is a real border. WATCH is amber like
REVIEW, ADD is green like BUY, HOLD is a neutral grey outline. The action word on the badge is the cue, not the
colour alone.
"""
from __future__ import annotations

from typing import NamedTuple


class Badge(NamedTuple):
    bg: str
    fg: str
    edge: str | None = None


_AMBER = Badge("#F1DFB8", "#5E3C00")
_GREEN = Badge("#DCEBE2", "#14502F")

PALETTE: dict[str, Badge] = {
    "SELL": Badge("#B3261E", "#FFFFFF"),
    "REDUCE": Badge("#FFFFFF", "#8C3A00", "#C2662D"),
    "REVIEW": _AMBER,
    "WATCH": _AMBER,
    "BUY": _GREEN,
    "ADD": _GREEN,
    "HOLD": Badge("#FFFFFF", "#4A4F57", "#CFCABB"),
}
EDGE_WIDTH = 1.5  # px, the outline of REDUCE and HOLD


def badge_for(code: str | None) -> Badge:
    """The palette entry of an action code (any case); an unknown code gets the neutral HOLD look."""
    return PALETTE.get((code or "").upper(), PALETTE["HOLD"])


def inline_style(code: str | None, pad_v: float = 4, pad_h: float = 10) -> str:
    """The colours, the edge and the padding of a badge as inline CSS. An outlined badge takes the edge out of its
    padding, so every badge has the same size."""
    b = badge_for(code)
    if b.edge:
        return (f"padding: {pad_v - EDGE_WIDTH:g}px {pad_h - EDGE_WIDTH:g}px; background: {b.bg}; color: {b.fg}; "
                f"border: {EDGE_WIDTH:g}px solid {b.edge}")
    return f"padding: {pad_v:g}px {pad_h:g}px; background: {b.bg}; color: {b.fg}"


def _lum(hex_colour: str) -> float:
    rgb = [int(hex_colour[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    lin = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in rgb]
    return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]


def contrast(fg: str, bg: str) -> float:
    """The WCAG contrast ratio of two #RRGGBB colours."""
    hi, lo = sorted((_lum(fg), _lum(bg)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)
