"""The Overview's performance block (#206): the summary line and one server-built SVG with two lines, the portfolio
(solid) and the benchmark (dashed), both indexed to 100. No script and no network load. Numbers come from the
payload's `performance` (performance.py); nothing is computed again here except the drawing."""
from __future__ import annotations

from datetime import date
from html import escape

from markupsafe import Markup

from .. import i18n
from . import formats

W, H = 640, 220
L, R, T, B = 48, 112, 14, 30   # the right margin holds the direct line labels


def signed_points(value) -> str:
    """+1.1 / −0.4 / 0.0, as the page rounds it (the payload value is already rounded to one place)."""
    d = formats.number(value, 1)
    return f"+{d}" if value > 0 else d


def summary(perf: dict) -> str:
    """One line: Portfolio +4.2 % · S&P 500 +3.1 % · Difference +1.1 points (German: Depot, Differenz, Punkte)."""
    p = formats.signed_pct(perf["portfolio_return_pct"])
    if perf["benchmark_return_pct"] is None:
        return i18n._("Portfolio {p}").format(p=p)
    return i18n._("Portfolio {p} · {label} {b} · Difference {d} points").format(
        p=p, label=perf["benchmark_label"], b=formats.signed_pct(perf["benchmark_return_pct"]),
        d=signed_points(perf["difference_pp"]))


def baseline_label(perf: dict) -> str:
    return i18n._("100 = {date}").format(date=formats.date_short(perf["start_date"]))


def note_text(perf: dict) -> str | None:
    """Why the portfolio line stops early, or why there is no benchmark line; None when there is nothing to say."""
    note = perf["note"]
    if note and note["kind"] == "missing_rate":
        return i18n._("No stored EUR rate for {currency} on {date}, so the line ends before that date.").format(
            currency=note["currency"], date=formats.date_short(note["date"]))
    if note and note["kind"] == "no_base":
        return i18n._("The portfolio value on {date} is zero, so the line ends there.").format(
            date=formats.date_short(note["date"]))
    if perf["points"][0]["benchmark"] is None:
        return i18n._("No {label} value for the start date, so there is no benchmark line.").format(
            label=perf["benchmark_label"])
    return None


def aria_label(perf: dict) -> str:
    return i18n._("Performance against {label}, {from} to {to}: {summary}").format(
        label=perf["benchmark_label"], summary=summary(perf),
        **{"from": formats.date_short(perf["points"][0]["date"]), "to": formats.date_short(perf["points"][-1]["date"])})


def chart(perf: dict) -> Markup | None:
    """The SVG, or None with fewer than two points (the page then gives one sentence)."""
    points = perf["points"]
    if len(points) < 2:
        return None
    values = [v for p in points for v in (p["portfolio"], p["benchmark"]) if v is not None] + [100.0]
    lo_v, hi_v = min(values), max(values)
    pad = ((hi_v - lo_v) or 1.0) * 0.1
    lo, hi = lo_v - pad, hi_v + pad
    plot_w, plot_h = W - L - R, H - T - B
    days = [date.fromisoformat(p["date"]).toordinal() for p in points]
    first, span = days[0], (days[-1] - days[0]) or 1
    right = W - R

    def x(i: int) -> float:
        return L + (days[i] - first) * plot_w / span

    def y(v: float) -> float:
        return T + (hi - v) / (hi - lo) * plot_h

    def path(key: str) -> str:
        """Pieces joined by L; a null value breaks the line (no interpolation)."""
        cmds, pen = [], False
        for i, p in enumerate(points):
            v = p[key]
            if v is None:
                pen = False
                continue
            cmds.append(f"{'L' if pen else 'M'}{x(i):.1f} {y(v):.1f}")
            pen = True
        return " ".join(cmds)

    def last(key: str):
        for i in range(len(points) - 1, -1, -1):
            if points[i][key] is not None:
                return i, points[i][key]
        return None

    label_p, label_b = i18n._("Portfolio"), perf["benchmark_label"]
    parts = [f'<svg class="perf" viewBox="0 0 {W} {H}" role="img" aria-label="{escape(aria_label(perf))}">']
    for v in (hi_v, lo_v):
        parts.append(f'<line class="axis" x1="{L}" y1="{y(v):.1f}" x2="{right}" y2="{y(v):.1f}"/>')
        parts.append(f'<text class="tick" x="{L - 8}" y="{y(v) + 4:.1f}" text-anchor="end">'
                     f'{escape(formats.number(v, 1))}</text>')
    parts.append(f'<line class="base" x1="{L}" y1="{y(100.0):.1f}" x2="{right}" y2="{y(100.0):.1f}"/>')
    parts.append(f'<text class="tick base-label" x="{L + 4}" y="{y(100.0) - 4:.1f}">{escape(baseline_label(perf))}</text>')
    for off, anchor in ((0, "start"), (span, "end")):
        px = L if off == 0 else right
        parts.append(f'<text class="tick" x="{px}" y="{H - 8}" text-anchor="{anchor}">'
                     f'{escape(formats.date_short(date.fromordinal(first + off).isoformat()))}</text>')
    if perf["points"][0]["benchmark"] is not None:
        parts.append(f'<path class="line bench" d="{path("benchmark")}"/>')
    parts.append(f'<path class="line mine" d="{path("portfolio")}"/>')
    ends = []
    for key, name, cls in (("portfolio", label_p, "mine"), ("benchmark", label_b, "bench")):
        hit = last(key)
        if hit:
            ends.append([y(hit[1]), key, name, cls, hit[1]])
    if len(ends) == 2 and abs(ends[0][0] - ends[1][0]) < 14:   # two labels at nearly one height: push them apart
        upper, lower = sorted(ends, key=lambda e: e[0])
        mid = (upper[0] + lower[0]) / 2
        upper[0], lower[0] = mid - 7, mid + 7
    for ly, key, name, cls, v in ends:
        parts.append(f'<text class="endlabel {cls}" x="{right + 6}" y="{ly + 4:.1f}">'
                     f'{escape(name)} {escape(formats.number(v, 1))}</text>')
    parts.append("</svg>")
    return Markup("".join(parts))
