"""The daily brief as a one-page HTML page (layout from the Börsen-Agent brief template).

`daily_data()` turns the report context into the brief's data; `render()` lays it out as the print-layout HTML page.
The daily brief is HTML only; `write_pdf()` (headless Chrome, or WeasyPrint if installed) serves the weekly
newsletter report (`weekly.py`). Fixed labels come from
i18n, so the brief follows the configured report language.
"""
from __future__ import annotations

import base64
import html
import shutil
import subprocess
from pathlib import Path

from . import badges, changes, changes_text, chart_data, concentration, i18n, pricechart
from .config import DEFAULT_MARKET_ITEMS
from .i18n import _, action, date_long, date_short, num, reason
from .names import nice_name
from .stop_view import breach_weeks, recovery_shown, shown_stop, stop_caption

# --- design tokens -----------------------------------------------------------------
PAPER, INK, MUTED, RULE, TRACK = "#F6F4EE", "#14171C", "#5B616B", "#CFCABB", "#E4E0D5"
BODY = "#2A2F37"
RECOVERY_BG, RECOVERY_FG = "#DCEBE2", "#14502F"  # the green "back at the level" pill (#174)
NAVY, RED, AMBER, GREEN = "#1F3A5F", "#B3261E", "#B97A00", "#1E6B4A"
STOP_GREY = "#8A8F98"
PAGE_W, PAGE_H = 1000, 2025
SECTION_GAP, CHANGES_GAP = 26, 20  # the gap between sections; the tighter one on a page that carries the changes line (#204)
CONCENTRATION_GAP = 16  # #209: with the concentration line too, the gap tightens so the brief still fits one page
PAD_X = 56
BODY_W = PAGE_W - 2 * PAD_X  # the width inside the page's side padding


def fixed_cols(first: float, second: float, gap: float) -> str:
    """Two columns of the widths that `minmax(0, <first>fr) minmax(0, <second>fr)` gives with this gap, written as
    fixed lengths (#216): WeasyPrint lays out rows of flexible columns taller than their tallest column."""
    room = BODY_W - gap
    return f"{room * first / (first + second):.2f}px {room * second / (first + second):.2f}px"


SUMMARY_COLS = fixed_cols(1.35, 1, 40)
WATCH_COLS = fixed_cols(1.55, 1, 40)
ACTION_MID = BODY_W - 120 - 230 - 2 * 24  # the action row's middle column

SERIF = "'Fraunces', Georgia, serif"
SANS = "'Inter', system-ui, sans-serif"
# The two families the brief sets in (#178): the repo's own font files, written into the page as data: URIs,
# so no page or PDF render fetches a font from another server. The same files serve the web view.
FONT_DIR = Path(__file__).resolve().parent / "web" / "static" / "fonts"
FONT_FACES = (("Fraunces", "fraunces-500-600.woff2", "500 600"), ("Inter", "inter-400-600.woff2", "400 600"))

TONES = {"ink": INK, "green": GREEN, "red": RED}
from .report import MAX_DAILY_ACTIONS as MAX_ACTIONS  # noqa: E402 - one source for the cap
CHART_WEEKS = 53  # about one year of weekly closes


def esc(value: object) -> str:
    return html.escape(str(value), quote=True)


def fmt_minus(text: str) -> str:
    """Use a true minus sign for display."""
    return text.replace(" -", " −").replace("(-", "(−")


# --- sparkline ---------------------------------------------------------------------
def sparkline(closes, stops, today=None, colour=NAVY, w=230, h=54, pad=5, label="", dates=None, averages=None):
    """Inline SVG price chart (see pricechart.price_svg): scale, high and low lines, optional averages."""
    return pricechart.price_svg(closes, stops, dates=dates, today=today, colour=colour, w=w, h=h, label=label,
                                averages=averages)


# --- building blocks ---------------------------------------------------------------
def kpi(k: dict, first: bool, last: bool) -> str:
    pad = "padding-right: 20px" if first else ("padding-left: 20px" if last else "padding: 0 20px")
    border = "" if last else f"border-right: 1px solid {RULE};"
    return (
        f'<div style="{pad}; {border} display: flex; flex-direction: column; gap: 4px">'
        f'<div style="font-size: 11px; font-weight: 600; letter-spacing: 0.12em; text-transform: uppercase; color: {MUTED}">{esc(k["label"])}</div>'
        f'<div style="font-family: {SERIF}; font-size: 26px; font-weight: 500; line-height: 1.1; color: {TONES.get(k.get("tone", "ink"), INK)}">{esc(k["value"])}</div>'
        f'<div style="font-size: 12px; color: {MUTED}">{esc(k["sub"])}</div>'
        f"</div>"
    )


def market_strip(mk: dict) -> str:
    """Tinted band with the day's key market quotes (one cell per item)."""
    cells = []
    for i, it in enumerate(mk["items"]):
        colour = {"up": GREEN, "down": RED}.get(it.get("dir"), MUTED)
        edge = "padding: 0 0 0 10px; border-left: 1px solid #CFCABB;" if i else "padding: 0 10px 0 0;"
        cells.append(
            f'<div style="{edge} min-width: 0; display: flex; flex-direction: column; gap: 1px">'
            f'<div style="font-size: 10px; font-weight: 600; letter-spacing: 0.1em; text-transform: uppercase; color: {MUTED}">{esc(it["label"])}</div>'
            f'<div style="font-family: {SERIF}; font-size: 19px; font-weight: 500; line-height: 1.15">{esc(it["value"])}</div>'
            f'<div style="font-size: 12px; font-weight: 600; color: {colour}">{esc(it["chg"])}</div>'
            f"</div>"
        )
    return (
        f'<div style="background: #ECE8DB; padding: 10px 14px 12px; display: flex; flex-direction: column; gap: 8px">'
        f'<div style="display: flex; justify-content: space-between; align-items: baseline">'
        f'<div style="font-size: 11px; font-weight: 600; letter-spacing: 0.14em; text-transform: uppercase">{esc(mk["title"])}</div>'
        f'<div style="font-size: 10.5px; color: {MUTED}">{esc(mk["note"])}</div></div>'
        f'<div style="display: grid; grid-template-columns: repeat({len(mk["items"])}, minmax(0, 1fr))">{"".join(cells)}</div>'
        f"</div>"
    )


def chip(c: dict) -> str:
    positive = c["sign"] == "+"
    bg, fg = ("#DCEBE2", "#14502F") if positive else ("#F4DAD7", "#8C1A13")
    sign = "+" if positive else "−"
    return (f'<div style="padding: 5px 12px; border-radius: 999px; background: {bg}; color: {fg}; '
            f'font-size: 12.5px; font-weight: 600">{sign} {esc(c["text"])}</div>')


def plain_pct(v: float) -> str:
    """A percentage with as many decimals as it has: 7.4 → 7.4% (German 7,4 %), 12 → 12%, 0 → 0% (#186)."""
    text = f"{v:g}"
    return text.replace(".", ",") + " %" if i18n.LANG == "de" else text + "%"


def alloc_text(actual, target) -> str:
    """The right-hand text of an allocation row: the share (a dash when unknown, #185), then the target (#186)."""
    right = num(actual, 1, "%") if actual is not None else "–"
    if target is not None:
        right += f" · {_('target')} {plain_pct(target)}"
    return right


def stop_distance(value) -> tuple[float | None, str]:
    """The distance above the stop and its caption; an unknown distance (None) shows as a dash, not as 0."""
    if value is None:
        return None, "–"
    pct = float(value)
    return pct, f"{'+' if pct >= 0 else '−'}{plain_pct(abs(pct))}"


def recovery_text(live: dict) -> str | None:
    """The provisional-recovery pill (#174): the breach is still active and the open week is back at or above
    the broken level. The rule still says SELL; only a completed weekly close at or above the level ends it."""
    if not recovery_shown(live):
        return None
    level = num(live["breach_level"], 2)
    return _("↺ Back at or above {level} (provisional) · signal ends on a weekly close at or above {level}").format(
        level=level)


# --- action-row bar and pills (#196) ----------------------------------------------
ZERO_AT = 60.0        # the zero mark, in percent from the left of the track
PCT_SCALE = 2.0       # percent of the track width per percentage point
MIN_FILL = 2.0        # smallest fill of a non-zero distance, in percent of the track
BREACH_BG, BREACH_FG = "#F4DAD7", "#8C1A13"  # the red "9-month low broken" pill
PILL_STYLE = "padding: 3px 9px; border-radius: 999px; font-size: 11.5px; font-weight: 600"


def bar_plan(a: dict) -> dict:
    """Where the action row's bar fills (#196). `start` and `length` are percents of the track width; `colour` is the
    fill and `tone` the colour of the shown value. An unknown distance has no fill; so has a distance of zero."""
    is_sell = a["action"].upper() == "SELL"
    broken = bool(a.get("stop_broken"))
    pct, _shown = stop_distance(a.get("above_stop_pct"))
    if pct is None:
        return {"start": ZERO_AT, "length": 0.0, "colour": None, "tone": MUTED, "pct": None}
    if broken:
        colour = tone = RED if pct < 0 else GREEN
    elif is_sell:
        colour = tone = RED
    elif pct < 15:
        colour, tone = AMBER, "#8A5700"
    else:
        colour, tone = NAVY, INK
    if pct == 0:
        length = 0.0
    else:
        room = ZERO_AT if pct < 0 else 100 - ZERO_AT
        length = min(max(abs(pct) * PCT_SCALE, MIN_FILL), room)
    return {"start": ZERO_AT - length if pct < 0 else ZERO_AT, "length": length, "colour": colour, "tone": tone,
            "pct": pct}


def breach_text(a: dict) -> str | None:
    """The red pill of a broken row (#196), or None: shown only for a broken row without the recovery pill, with a
    known broken level, breach age and run date."""
    if not a.get("stop_broken") or a.get("recovery_text"):
        return None
    if a.get("breach_level") is None or a.get("breach_weeks_ago") is None or not a.get("run_date"):
        return None
    first, last = breach_weeks(a["run_date"], a["breach_weeks_ago"])
    return _("✕ 9-month low {level} broken · week {w1} · signal until week {w2}").format(
        level=num(a["breach_level"], 2), w1=first, w2=last)


def pill_html(text: str, bg: str, fg: str) -> str:
    return (f'<div style="align-self: flex-start; {PILL_STYLE}; background: {bg}; color: {fg}">{esc(text)}</div>')


def bar_html(plan: dict) -> str:
    """The PDF bar: an 8 px track with a 2 px dark zero mark (12 px high) at 60% and the fill beside it."""
    fill = ""
    if plan["length"] > 0:
        fill = (f'<div style="position: absolute; left: {plan["start"]:.2f}%; width: {plan["length"]:.2f}%; '
                f'top: 0; height: 8px; background: {plan["colour"]}"></div>')
    return (f'<div style="position: relative; height: 8px; margin: 6px 0">'
            f'<div style="position: absolute; left: 0; right: 0; top: 0; height: 8px; background: {TRACK}; '
            f'border-radius: 4px; overflow: hidden">{fill}</div>'
            f'<div style="position: absolute; left: {ZERO_AT:g}%; margin-left: -1px; top: -2px; width: 2px; '
            f'height: 12px; background: {INK}"></div></div>')


def action_row(a: dict, labels: dict) -> str:
    is_sell = a["action"].upper() == "SELL"
    broken = bool(a.get("stop_broken"))  # a broken 9-month low (#173)
    pct, shown = stop_distance(a.get("above_stop_pct"))
    if is_sell:
        fill = RED
    elif pct is not None and pct < 15 and not broken:
        fill = AMBER
    else:
        fill = NAVY
    plan = bar_plan(a)
    tone = plan["tone"]
    if a.get("closes"):
        label = (f'{labels["weekly_closes"]} {a["name"]}, {num(a["closes"][-1], 2)}, '
                 f'{labels["stop"]} {num(a["stops"][-1], 2)}')
        spark = sparkline(a["closes"], a["stops"], a.get("today"), colour=fill, label=label, dates=a.get("dates"))
    else:
        spark = f'<div style="font-size: 12px; color: {MUTED}">{esc(labels["no_history"])}</div>'
    return (
        f'<div style="display: grid; grid-template-columns: 120px {ACTION_MID:g}px 230px; gap: 24px; break-inside: avoid; '
        f'padding: 16px 0; border-bottom: 1px solid {RULE}; align-items: start">'
        f'<div style="display: flex; flex-direction: column; gap: 6px">'
        f'<div style="display: inline-flex; align-self: flex-start; {badges.inline_style(a["action"])}; '
        f'font-size: 12px; font-weight: 600; letter-spacing: 0.1em">{esc(action(a["action"]).upper())}</div>'
        f'<div style="font-size: 12px; color: {MUTED}">{esc(labels["confidence"])} <span style="font-weight: 600; color: {INK}">{esc(a["confidence"])}</span></div>'
        f"</div>"
        f'<div style="display: flex; flex-direction: column; gap: 3px">'
        f'<div style="font-weight: 600; font-size: 15px">{esc(a["name"])}</div>'
        f'<div style="font-size: 12px; color: {MUTED}">{esc(fmt_minus(a["sub"]))}</div>'
        + (f'<div style="color: {RED}; font-size: 12px; font-weight: 600">⚠ {esc(a["override"])}</div>' if a.get("override") else "")
        + f'<div style="color: {BODY}">{esc(a["text"])}</div>'
        + (pill_html(a["recovery_text"], RECOVERY_BG, RECOVERY_FG) if a.get("recovery_text") else "")
        + (pill_html(breach_text(a), BREACH_BG, BREACH_FG) if breach_text(a) else "")
        + f"</div>"
        f'<div style="display: flex; flex-direction: column; gap: 6px">'
        f"{spark}"
        f'<div style="display: flex; justify-content: space-between; font-size: 12px">'
        f'<span style="color: {MUTED}">{esc(labels["from_broken_low"] if broken else labels["above_stop"])}</span><span style="font-weight: 600; color: {tone}">{shown}</span></div>'
        f'{bar_html(plan)}'
        f'<div style="font-size: 12px; color: {MUTED}">{esc(a["caption"])}</div>'
        f"</div>"
        f"</div>")


def news_line_filled(text) -> bool:
    """A market-news line (explanation or watch-for) is printed only when it has text; empty or spaces-only text
    is left out, with no empty element or gap (#192). Shared by the daily brief, the e-mail and the weekly report."""
    return bool(text and str(text).strip())


def watch_item(w: dict, last: bool) -> str:
    border = "" if last else f"border-bottom: 1px solid {RULE};"
    text = (f'<div style="color: {BODY}; font-size: 13px">{esc(w["text"])}</div>'
            if news_line_filled(w["text"]) else "")
    nxt = (f'<div style="font-size: 13px; color: {NAVY}; font-weight: 500">→ {esc(w["next"])}</div>'
           if news_line_filled(w["next"]) else "")
    return (f'<div style="padding: 10px 0; {border} display: flex; flex-direction: column; gap: 3px">'
            f'<div style="font-weight: 600">{esc(w["title"])}</div>'
            f"{text}{nxt}"
            f"</div>")


def alloc_row(r: dict) -> str:
    # No share (nothing priced, #185): a dash and an empty bar; the target text and tick stay.
    actual, target = r.get("actual"), r.get("target")
    known = actual is not None
    right = alloc_text(actual, target)
    bar_colour = STOP_GREY if target is None else NAVY
    fill = (f'<div style="width: {min(float(actual), 100):.1f}%; height: 10px; background: {bar_colour}; '
            f'border-radius: 5px 0 0 5px"></div>' if known and actual > 0 else "")
    tick = (f'<div style="position: absolute; left: {target:g}%; top: -3px; width: 2px; height: 16px; '
            f'background: {INK}"></div>' if target is not None else "")
    return (f'<div style="display: flex; flex-direction: column; gap: 5px">'
            f'<div style="display: flex; justify-content: space-between; font-size: 13px">'
            f'<span style="font-weight: 600">{esc(r["label"])}</span><span style="color: {MUTED}">{esc(right)}</span></div>'
            f'<div style="position: relative; height: 10px; background: {TRACK}; border-radius: 5px">{fill}{tick}</div>'
            f"</div>")


def h2(text: str, extra: str = "") -> str:
    return (f'<h2 style="margin: 0; font-family: {SERIF}; font-weight: 500; font-size: 26px; line-height: 1.15{extra}">'
            f"{esc(text)}</h2>")


# --- page --------------------------------------------------------------------------
def font_faces() -> str:
    """@font-face rules for the two families, each font's bytes inline as a data: URI (#178)."""
    rules = []
    for family, name, weight in FONT_FACES:
        data = base64.b64encode((FONT_DIR / name).read_bytes()).decode("ascii")
        rules.append(f"@font-face {{ font-family: '{family}'; font-style: normal; font-weight: {weight}; "
                     f"src: url(data:font/woff2;base64,{data}) format('woff2') }}")
    return "\n".join(rules)


def changes_line(d: dict, margin: str | None = None) -> str:
    """The "Since the last brief: ..." line of the page (#204); nothing without items."""
    text = changes_text.brief_line(d.get("changes") or [])
    gap = CHANGES_GAP
    top = margin if margin is not None else f"-{gap - 6}px"
    return (f'<div class="changes" style="font-size: 12px; line-height: 1.3; color: {BODY}; margin-top: {top}">{esc(text)}</div>'
            if text else "")


def concentration_text(d: dict) -> str:
    """The concentration line (#209): the largest holding above the limit, and how many more. Empty without one."""
    c = d.get("concentration")
    if not c:
        return ""
    weight = i18n.num(c["weight_pct"], 1, " %")
    limit = i18n.num(c["limit_pct"], 0 if float(c["limit_pct"]).is_integer() else 1, " %")
    text = f"{_('Concentration')}: " + _("{name} is {weight} of the portfolio (limit {limit})").format(
        name=c["name"], weight=weight, limit=limit)
    if c.get("more"):
        text += " · " + _("+ {n} more").format(n=c["more"])
    return text


def gap_between_sections(d: dict) -> int:
    """The gap between the page's sections: tighter with the changes line (#204), tighter still with the
    concentration line (#209). Without either the page keeps its gap."""
    if concentration_text(d):
        return CONCENTRATION_GAP
    return CHANGES_GAP if changes_line(d) else SECTION_GAP


def header_lines(d: dict) -> str:
    """The "since the last brief" line and, when a holding is above the limit, the concentration line under it (#209).
    Without the concentration line this is the changes line alone, as before."""
    conc = concentration_text(d)
    if not conc:
        return changes_line(d)
    return (f'<div class="header-lines" style="margin-top: -{CONCENTRATION_GAP - 6}px; display: flex; flex-direction: column; gap: 2px">'
            f'{changes_line(d, margin="0")}'
            f'<div class="concentration" style="font-size: 12px; line-height: 1.3; color: {BODY}">{esc(conc)}</div></div>')


def render(d: dict) -> str:
    m = d["meta"]
    labels = d["labels"]
    fonts = font_faces()
    kpis = "".join(kpi(k, i == 0, i == len(d["kpis"]) - 1) for i, k in enumerate(d["kpis"]))
    chips = "".join(chip(c) for c in d["summary"]["chips"])
    rows = "".join(action_row(a, labels) for a in d["actions"])
    watch = "".join(watch_item(w, i == len(d["watch"]) - 1) for i, w in enumerate(d["watch"]))
    alloc = d["allocation"]
    alloc_rows = "".join(alloc_row(r) for r in alloc["rows"])
    market = market_strip(d["market"]) if d.get("market") else ""
    return f"""<!doctype html>
<html lang="{esc(d.get("lang", "en"))}">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width={PAGE_W}">
<title>{esc(m["eyebrow"])} · {esc(m["date"])}</title>
<style>
{fonts}
@page {{ size: {PAGE_W}px {PAGE_H}px; margin: 0 }}
html, body {{ margin: 0; background: {PAPER}; -webkit-print-color-adjust: exact; print-color-adjust: exact }}
</style>
</head>
<body>
<div style="width: {PAGE_W}px; min-height: {PAGE_H}px; box-sizing: border-box; padding: 48px 56px 40px; background: {PAPER}; color: {INK}; font-family: {SANS}; font-size: 14px; line-height: 1.45; display: flex; flex-direction: column; gap: {gap_between_sections(d)}px; font-variant-numeric: tabular-nums">

<div style="display: flex; justify-content: space-between; align-items: flex-end; padding-bottom: 12px; border-bottom: 2px solid {INK}">
<div style="display: flex; flex-direction: column; gap: 6px">
<div style="font-size: 11px; font-weight: 600; letter-spacing: 0.14em; text-transform: uppercase; color: {MUTED}">{esc(m["eyebrow"])}</div>
<h1 style="margin: 0; font-family: {SERIF}; font-weight: 500; font-size: 34px; line-height: 1.05; letter-spacing: -0.01em">{esc(m["date"])}</h1>
</div>
<div style="text-align: right; display: flex; flex-direction: column; gap: 2px">
<div style="font-family: {SERIF}; font-size: 20px; font-weight: 500">{esc(m["time"])}</div>
<div style="font-size: 12px; color: {MUTED}">{esc(m["issue"][0])}</div>
<div style="font-size: 12px; color: {MUTED}">{esc(m["issue"][1])}</div>
</div>
</div>

{header_lines(d)}

{market}

<div style="display: grid; grid-template-columns: repeat({len(d["kpis"])}, minmax(0, 1fr)); border-bottom: 1px solid {RULE}; padding-bottom: 14px">{kpis}</div>

<div style="display: grid; grid-template-columns: {SUMMARY_COLS}; gap: 40px; align-items: start">
<div style="display: flex; flex-direction: column; gap: 8px">
{h2(d["summary"]["title"])}
<p style="margin: 0; font-size: 14.5px; color: {BODY}">{esc(d["summary"]["text"])}</p>
</div>
<div style="display: flex; flex-wrap: wrap; gap: 8px; align-content: flex-start; padding-top: 4px">{chips}</div>
</div>

<div style="display: flex; flex-direction: column">
<div style="display: flex; justify-content: space-between; align-items: baseline; padding-bottom: 10px; border-bottom: 2px solid {INK}">
{h2(labels["action_items"])}
<div style="font-size: 12px; color: {MUTED}">{esc(d["actions_header"])}</div>
</div>
{rows}
</div>

<div style="display: grid; grid-template-columns: {WATCH_COLS}; gap: 40px; align-items: start">
<div style="display: flex; flex-direction: column">
{h2(labels["watch"], "; margin-bottom: 10px; padding-bottom: 10px; border-bottom: 2px solid " + INK)}
{watch}
</div>
<div style="display: flex; flex-direction: column">
{h2(labels["allocation"], "; margin-bottom: 14px; padding-bottom: 10px; border-bottom: 2px solid " + INK)}
<div style="display: flex; flex-direction: column; gap: 16px">{alloc_rows}</div>
<div style="margin-top: 14px; font-size: 11.5px; color: {MUTED}; display: flex; flex-direction: column; gap: 6px">
<div><span style="display: inline-block; width: 2px; height: 10px; background: {INK}; margin-right: 6px; vertical-align: -1px"></span>{esc(alloc["legend"])}</div>
<div>{esc(alloc["note"])}</div>
{f'<div style="color: {INK}">{esc(d["unpriced"])}</div>' if d.get("unpriced") else ""}
</div>
</div>
</div>

<div style="flex: 1 1 auto; display: flex; flex-direction: column; justify-content: flex-end">
<div style="padding-top: 14px; border-top: 1px solid {RULE}; font-size: 11px; line-height: 1.5; color: {MUTED}">{esc(d["footer"])}</div>
</div>

</div>
</body>
</html>
"""


# --- PDF ---------------------------------------------------------------------------
def write_pdf(html_path: Path, pdf_path: Path) -> str:
    for exe in ("google-chrome", "chromium", "chromium-browser", "chrome"):
        found = shutil.which(exe)
        if found:
            subprocess.run([found, "--headless", "--no-sandbox", "--disable-gpu", "--no-pdf-header-footer",
                            f"--print-to-pdf={pdf_path.resolve()}", html_path.resolve().as_uri()],
                           check=True, capture_output=True, timeout=120)
            return exe
    try:
        from weasyprint import HTML  # type: ignore
    except ImportError as e:
        raise RuntimeError("no PDF backend: install Chrome/Chromium or weasyprint") from e
    HTML(filename=str(html_path)).write_pdf(str(pdf_path))
    return "weasyprint"


# --- data --------------------------------------------------------------------------
def _labels() -> dict:
    return {
        "confidence": _("Confidence"),
        "above_stop": _("Above stop"),
        "from_broken_low": _("From broken low"),
        "action_items": _("Action items"),
        "watch": _("What to watch today"),
        "allocation": _("Allocation"),
        "stop": _("stop"),
        "weekly_closes": _("Weekly closes for"),
        "no_history": _("No price history available"),
    }


def _series(closes_full: list[float], stop_weeks: int) -> tuple[list[float], list[float]]:
    """The last CHART_WEEKS closes and their rolling stop (lowest close of the previous stop_weeks)."""
    n = len(closes_full)
    start = max(0, n - CHART_WEEKS)
    stops = []
    for j in range(start, n):
        window = closes_full[max(0, j - stop_weeks):j]
        stops.append(min(window) if window else None)
    first = next((s for s in stops if s is not None), None)
    if first is None:
        return [], []
    stops = [s if s is not None else first for s in stops]
    return closes_full[start:], stops


def _chart_dates(dates_full: list[str], n_closes: int) -> list[str] | None:
    """The dates matching the closes that `_series` returns, or None if they do not line up."""
    dates = [str(d) for d in dates_full[max(0, len(dates_full) - CHART_WEEKS):]]
    return dates if len(dates) == n_closes else None


def _chips(ms) -> list[dict]:
    chips = []
    for key in ("zinsstruktur", "index_trend", "anleihezinsen", "oel", "crb", "dollar", "saison", "short_term"):
        c = ms.components.get(key)
        if c is None or not c.state:  # None = unknown, 0 = neutral: no chip
            continue
        chips.append({"sign": "+" if c.state > 0 else "-", "text": _(c.label)})
    g = ms.gesamt_score
    if g:
        chips.insert(0, {"sign": "+" if g[0] > g[1] else "-", "text": f"Gesamtsystem {g[0]}:{g[1]}"})
    return chips[:7]


def market_quotes(quote, now, market_items: list[dict] | None = None) -> dict | None:
    """The market strip: price and day change for each configured item (config [[brief.market_items]]).
    quote(symbol) -> Quote | None."""
    items = []
    for row in market_items or DEFAULT_MARKET_ITEMS:
        label, symbol, kind = row["label"], row["symbol"], row["kind"]
        try:
            q = quote(symbol)
        except Exception:  # noqa: BLE001 - a missing quote shows as a dash, it must not stop the brief
            q = None
        if q is None or not q.price:
            items.append({"label": label, "value": "–", "chg": "–", "dir": None})
            continue
        price = q.price
        if kind == "index":
            value = num(price, 0)
        elif kind == "fx":
            value = num(price, 4)
        elif kind == "yield":
            value = num(price, 2, "%")
        else:
            value = num(price, 2) + " $"
        change = (price / q.previous_close - 1) * 100 if q.previous_close else None
        if change is None:
            chg, direction = "–", None
        else:
            direction = "up" if change >= 0 else "down"
            chg = ("+" if change >= 0 else "−") + num(abs(change), 2, "%")
        items.append({"label": label, "value": value, "chg": chg, "dir": direction})
    return {"title": _("Markets today"),
            "note": f"{now:%d.%m.%Y %H:%M}", "items": items}


def _held_calls(suggestions, calls_by_key: dict) -> dict:
    """key -> {name, action, confidence} of the held securities with the shown values (the AI call, else the rules
    value: the same rule as web.api.picked)."""
    out = {}
    for s in suggestions:
        if not s["in_portfolio"]:
            continue
        call = calls_by_key.get(s["key"])
        action_code = (call.get("action") or s["action"]) if call else s["action"]
        confidence = call.get("confidence", s["confidence"]) if call else s["confidence"]
        out[s["key"]] = {"name": nice_name(s["name"]), "action": action_code, "confidence": confidence}
    return out


def _position_calls(data: dict | None) -> dict:
    return {c["key"]: c for c in (data or {}).get("position_calls") or [] if isinstance(c, dict) and c.get("key")}


def changes_since_last_brief(store, ctx, analysis, day: str) -> list[dict]:
    """What changed against the earlier daily run (changes.py), for the run being written now. The current side comes
    from the run itself (its analysis and chart inputs are stored only after the brief); the earlier run and the
    snapshots come from the store. The Overview page reads the same facts from the stored run."""
    reference = store.previous_daily_run(day)
    earlier = store.suggestion_details(reference, "daily") if reference else []
    if not earlier:
        return []
    before = _held_calls(earlier, _position_calls((store.analysis(reference, "daily") or {}).get("data")))
    now = _held_calls([{**s.as_dict()} for s in ctx.suggestions],
                      _position_calls(analysis.data if analysis else None))
    snaps = store.snapshots()
    items = changes.compute(before, now,
                            _regime_states(chart_data.load(store, reference, "daily")["regime"]),
                            _regime_states(chart_data.regime_rows(ctx.market)),
                            _snapshot_rows(store, snaps[-2] if len(snaps) >= 2 else None),
                            _snapshot_rows(store, snaps[-1] if snaps else None))
    return changes.limit(items, changes.PAGE_ITEMS)[0]  # the same cut as the Overview, so "+ n more" agrees


def _regime_states(rows: list[dict]) -> list[dict]:
    return [{"key": r["key"], "label": _(r["label"]), "now": r["now"]} for r in rows]


def _snapshot_rows(store, snapshot: tuple | None) -> list[dict] | None:
    """The position rows of one snapshot (date, total); None without one, or when its total is unknown."""
    if snapshot is None or snapshot[1] is None:
        return None
    return store.snapshot_rows(snapshot[0])


def daily_data(ctx, analysis, now, items, closes_for, targets: dict, shown_total: int, stop_weeks: int,
               language: str = "en", market: dict | None = None, dates_for=None,
               changes: list[dict] | None = None, concentration_limit: float = 0.0,
               fund_split_keys=frozenset()) -> dict:
    """Build the brief's data from the report context.

    items: the (suggestion, call, action) tuples to show (already limited to MAX_ACTIONS).
    closes_for(symbol) -> list of completed weekly closes (oldest first), or None.
    dates_for(symbol) -> the dates of those closes, or None (stored with the chart inputs).
    changes: the "since the last brief" items (changes_since_last_brief, #204); none by default.
    concentration_limit: the max_position_weight_pct rule (0 = off); fund_split_keys: funds with a split (#209).
    """
    port, ms = ctx.portfolio, ctx.market
    total = port["total_eur"] if port["total_eur"] is not None else port["known_total_eur"]
    safe = ms.safety_effective
    regime = _("positive" if safe == 1 else "negative" if safe == -1 else "unknown")
    kpis = [
        {"label": _("Portfolio"), "value": f"{num(total, 0)} €" if total else "–",
         "sub": _("all positions priced") if port["total_eur"] is not None else _("incomplete"), "tone": "ink"},
        # None when nothing is priced (no share to show, #185); a priced portfolio of cash only is a real 0.
        {"label": _("Equity share"),
         "value": f"{num(port['equity_share'], 0, '%')}" if port["equity_share"] is not None else "–",
         "sub": _("stocks + known fund exposure"), "tone": "ink"},
        {"label": _("Market regime"), "value": regime.capitalize(), "sub": "Sicherheitssystem",
         "tone": "green" if safe == 1 else "red" if safe == -1 else "ink"},
        {"label": _("Actions"), "value": str(len(items)),
         "sub": (_("top {n} of {total}").format(n=len(items), total=shown_total) if shown_total > len(items)
                 else _("position actions")),
         "tone": "red" if items else "green"},
    ]
    actions = []
    for s, call, code in items:
        live = s.live or {}
        full = closes_for(s.symbol) if s.symbol else None
        closes, stops = _series(full, stop_weeks) if full else ([], [])
        dates_full = dates_for(s.symbol) if dates_for and closes else None
        dates = _chart_dates(dates_full, len(closes)) if dates_full else None
        price = live.get("price")
        view = shown_stop(live)
        dist = view["dist_to_stop_pct"]
        sub = " · ".join(x for x in (s.symbol, s.isin) if x)
        override = None
        if call:
            text = call["rationale"]
            confidence = call["confidence"]
            if call.get("overrides_9m_sell") or call.get("overrides_stated_rule"):
                # guardrail: a call that differs from a stated newsletter rule is always flagged
                rule_label = action(call.get("rule_action") or s.action)
                override = f"{_('differs from the rule')} ({rule_label}): {call.get('override_reason') or ''}"
        else:
            text = reason(s.reasons[0]["text"]) if s.reasons else ""
            confidence = s.confidence
        caption = stop_caption(live) or _("No live price")
        actions.append({
            "action": code, "confidence": confidence, "name": nice_name(s.name), "sub": sub,
            "text": text, "override": override, "above_stop_pct": round(dist, 1) if dist is not None else None,
            "stop_broken": view["stop_broken"], "recovery_text": recovery_text(live),
            "breach_level": live.get("breach_level"), "breach_weeks_ago": live.get("breach_weeks_ago"),
            "run_date": now.isoformat(),
            "caption": caption, "today": price if closes else None,
            "closes": closes, "stops": stops, "dates": dates, "averages": pricechart.window_averages(full, CHART_WEEKS) if full else None, "key": s.key,
        })

    headline_text = ""  # the e-mail preheader (#198); empty without an AI analysis
    if analysis:
        headline = analysis.data["headline"]
        headline_text = str(headline)
        summary = analysis.data["summary"]
        summary_title = _("Market picture")
        summary_text = f"{headline} {summary}"
        watch = [{"title": it["headline"], "text": it["why_it_matters"], "next": it["watch_for"]}
                 for it in analysis.data.get("market_news", [])[:4]]
    else:
        summary_title = _("Rule results only")
        summary_text = _("AI analysis unavailable. The tables show the rule engine's results only.")
        watch = []
    if not watch:
        watch = [{"title": _("No market news in this run"), "text": "", "next": ""}]

    # A share is None only when nothing is priced (#185): shown as a dash, not as 0.
    rows = [{"label": _("High risk"), "actual": port["strategy"]["actual_pct"].get("high_risk"),
             "target": targets.get("high_risk")},
            {"label": _("Stocks"), "actual": port["strategy"]["actual_pct"].get("stocks"),
             "target": targets.get("stocks")},
            {"label": _("Diversified (funds)"), "actual": port["strategy"]["actual_pct"].get("diversified"),
             "target": None},
            {"label": _("Safe"), "actual": port["strategy"]["actual_pct"].get("safe"),
             "target": targets.get("safe")},
            {"label": _("Unclassified"), "actual": port["strategy"].get("unclassified_pct"), "target": None}]
    unknown = port.get("unknown_allocation", [])
    note = (_("Fund composition unavailable for: ") + ", ".join(nice_name(n) for n in unknown)) if unknown else ""
    above = concentration.holdings_above(
        [{"key": r["key"], "name": r["name"], "asset": r.get("asset") or ("cash" if r.get("cash") else None),
          "cash": r.get("cash"), "value_eur": r.get("value_eur"), "exposure_eur": r.get("exposure_eur"),
          "split": r["key"] in fund_split_keys} for r in port["rows"]],
        concentration.known_total(port["rows"], port["total_eur"]), concentration_limit)
    top = above[0] if above else None
    concentrated = ({"name": nice_name(top["name"]), "weight_pct": top["weight_pct"], "limit_pct": top["limit_pct"],
                     "more": len(above) - 1} if top else None)
    iss = ctx.issue
    issue_line = (f"Börsensignale {iss['issue_key']}", f"{_('issue of')} {date_short(iss['issue_date'])}") if iss else \
        (_("no newsletter yet"), "")
    footer = _("Rule results come from the Börsensignale methods as implemented by the scripts; calls and "
               "confidence come from the AI analyst reading those facts. Confidence = strength of evidence, not a "
               "probability of gain. Decision support for your own account, not investment advice. Prices typically "
               "delayed ~15 min.")
    return {
        "lang": language,
        "run_date": now.date().isoformat(),
        "headline": headline_text,
        "changes": list(changes or []),
        "concentration": concentrated,
        "labels": _labels(),
        "meta": {"eyebrow": _("Börsen-Agent · Daily brief"), "date": date_long(now), "time": f"{now:%H:%M}",
                 "issue": list(issue_line)},
        "kpis": kpis,
        "market": market,
        "summary": {"title": summary_title, "text": summary_text, "chips": _chips(ms)},
        "actions_header": _("Weekly closes, last 12 months · dashed line = rolling 9-month stop"),
        "actions": actions,
        "watch": watch,
        "allocation": {"rows": rows, "legend": _("Strategy target · {n} positions in total").format(
            n=len(port["rows"]) - sum(1 for r in port["rows"] if r.get("cash"))), "note": note},
        "unpriced": (_("No price for: ") + ", ".join(nice_name(n) for n in port["missing"])) if port["missing"] else "",
        "footer": footer,
    }


def render_pdf(data: dict, html_path: Path, pdf_path: Path) -> str:
    html_path.parent.mkdir(parents=True, exist_ok=True)
    html_path.write_text(render(data), encoding="utf-8")
    return write_pdf(html_path, pdf_path)
