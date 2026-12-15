"""The daily brief as a responsive HTML e-mail (phone and desktop).

Same data and wording as the daily brief (brief.daily_data), but laid out for mail clients: one 600 px
column of tables with inline styles, no flex/grid/SVG (Gmail and Outlook drop those), system fonts,
and a small media query that stacks the KPI and market cells on narrow screens. Price charts are not
included; the numbers and the stop-distance bars are.
"""
from __future__ import annotations

from . import badges, brief, changes_text
from .brief import (
    BODY, GREEN, INK, MUTED, NAVY, PAPER, RECOVERY_BG, RECOVERY_FG, RED, RULE, TRACK, esc, fmt_minus,
)
from . import i18n
from .i18n import _, action
from .report import ACTION_ORDER

AMBER = brief.AMBER
MAX_W = 600
SERIF = "Georgia, 'Times New Roman', serif"
SANS = "Arial, Helvetica, sans-serif"
BAND = "#ECE8DB"


def _pill(text: str, bg: str, fg: str) -> str:
    return (f'<div style="margin: 0 0 10px"><span style="display: inline-block; {brief.PILL_STYLE}; '
            f'background: {bg}; color: {fg}">{esc(text)}</span></div>')


def _zero_bar(plan: dict) -> str:
    """The action row's bar (#196) from table cells: an 8 px track, a 2 px dark zero mark (12 px high) at 60% and the
    fill on the side of the sign. Cells and widths only: no flex, grid, positioning or shadow."""
    zero, start, length = brief.ZERO_AT, plan["start"], plan["length"]
    if length <= 0:
        segments = [("track", zero), ("tick", None), ("track", 100 - zero)]
    elif start < zero:  # a distance below the level: the fill ends at the mark
        segments = [("track", start), ("fill", length), ("tick", None), ("track", 100 - zero)]
    else:
        segments = [("track", zero), ("tick", None), ("fill", length), ("track", 100 - zero - length)]
    cells = []
    for kind, pct in segments:
        if kind == "tick":
            cells.append(f'<td valign="middle" style="width:2px; height:12px; background:{INK}; '
                         f'font-size:0; line-height:0">&nbsp;</td>')
            continue
        if pct <= 0:
            continue
        colour = plan["colour"] if kind == "fill" else TRACK
        band = f'<div style="height:8px; font-size:0; line-height:0; background:{colour}">&nbsp;</div>'
        cells.append(f'<td width="{pct:g}%" valign="middle" style="width:{pct:g}%; height:12px; font-size:0; '
                     f'line-height:0">{band}</td>')
    return (f'<table role="presentation" class="zero-bar" width="100%" cellpadding="0" cellspacing="0" border="0" '
            f'style="height:12px"><tr>{"".join(cells)}</tr></table>')


def _bar_with_tick(share, target, fill: str) -> str:
    """Allocation bar for the e-mail (#187): a fill to the share and a dark 2 px tick at the target.

    Mail-safe cells only. The tick is a full-height cell (16 px) between the 8 px bands, so it reaches
    4 px above and below the bar. The last cell has no width and takes the rest, so the bar stays one
    column wide. Target 0 or 100 puts the tick at the left or right end.
    """
    s = 0.0 if share is None else max(0.0, min(float(share), 100.0))
    if target is None:
        segments = [("fill", s), ("track", None)]
    else:
        t = max(0.0, min(float(target), 100.0))
        if t <= s:
            segments = [("fill", t), ("tick", None), ("fill", s - t), ("track", None)]
        else:
            segments = [("fill", s), ("track", t - s), ("tick", None), ("track", None)]
    cells = []
    for kind, pct in segments:
        if kind == "tick":
            cells.append(f'<td valign="middle" style="width:2px; height:16px; background:{INK}; '
                         f'font-size:0; line-height:0">&nbsp;</td>')
            continue
        if pct is not None and pct <= 0:
            continue
        colour = fill if kind == "fill" else TRACK
        band = f'<div style="height:8px; font-size:0; line-height:0; background:{colour}">&nbsp;</div>'
        if kind == "fill":
            cells.append(f'<td width="{pct:g}%" valign="middle" style="width:{pct:g}%; height:16px; '
                         f'font-size:0; line-height:0">{band}</td>')
        elif pct is None:
            cells.append(f'<td valign="middle" style="height:16px; font-size:0; line-height:0">{band}</td>')
        else:
            cells.append(f'<td valign="middle" style="width:{pct:g}%; height:16px; font-size:0; line-height:0">'
                         f'{band}</td>')
    return (f'<table role="presentation" class="bar" width="100%" cellpadding="0" cellspacing="0" border="0" '
            f'style="height:16px"><tr>{"".join(cells)}</tr></table>')


TODO_CODES = ("SELL", "REDUCE", "REVIEW", "BUY", "ADD")  # HOLD and WATCH are not counted as "to do" (#198)
BUTTON_BG = NAVY


def _todo_counts(d: dict) -> str:
    """"1 sell, 2 review": the counted actions the e-mail shows, in report order; "" when there are none."""
    counts = {}
    for a in d.get("actions", []):
        if a["action"] in TODO_CODES:
            counts[a["action"]] = counts.get(a["action"], 0) + 1
    return ", ".join(f"{counts[c]} {action(c).lower()}" for c in sorted(counts, key=ACTION_ORDER.get))


def subject(d: dict, day: str) -> str:
    """The e-mail subject (#198): "Tagesbrief 11.12.: 1 verkaufen, 2 prüfen" or "Daily brief 2026-12-11: 1 sell"."""
    counts = _todo_counts(d) or _("Nothing needs action today")
    if i18n.is_de():
        year, month, date = day.split("-")[:3]
        return f"Tagesbrief {date}.{month}.: {counts}"
    return f"Daily brief {day}: {counts}"


def todo_line(d: dict) -> str:
    """The "Heute zu tun" line: the label and the counts, or the nothing sentence."""
    counts = _todo_counts(d)
    return f"{_('To do today')}: {counts}" if counts else _("Nothing needs action today")


def _preheader(d: dict) -> str:
    """The hidden first line of the body that inbox lists show after the subject: the headline, else the todo line."""
    text = str(d.get("headline") or "").strip() or todo_line(d)
    return (f'<div style="display: none; max-height: 0; overflow: hidden; mso-hide: all; font-size: 1px; '
            f'line-height: 1px; color: {PAPER}; opacity: 0">{esc(text)}</div>')


def _todo_box(d: dict, web_url: str | None, run_date: str | None) -> str:
    """One line under the title block, and the "open in browser" button when the web view has an address."""
    button = ""
    if web_url and web_url.strip() and run_date:
        href = f"{web_url.strip().rstrip('/')}/daily/{run_date}"
        button = (f'<table role="presentation" class="web-button" cellpadding="0" cellspacing="0" border="0" '
                  f'style="margin-top: 10px"><tr>'
                  f'<td align="center" bgcolor="{BUTTON_BG}" style="background: {BUTTON_BG}; border-radius: 4px">'
                  f'<a href="{esc(href)}" style="display: inline-block; padding: 15px 22px; font-family: {SANS}; '
                  f'font-size: 15px; line-height: 16px; font-weight: 700; color: #FFFFFF; text-decoration: none">'
                  f'{esc(_("Open in browser"))}</a></td></tr></table>')
    since = changes_text.brief_line(d.get("changes") or [])
    since_html = (f'<div class="changes" style="margin-top: 8px; font-size: 13px; color: {BODY}">{esc(since)}</div>'
                  if since else "")
    return (f'<tr><td class="pad" style="padding: 12px 20px 0">'
            f'<div class="todo" style="padding: 10px 14px; background: {BAND}; font-size: 15px; font-weight: 700; '
            f'color: {INK}">{esc(todo_line(d))}</div>{since_html}{button}</td></tr>\n')


def _h2(text: str, rule: bool = True) -> str:
    border = f"border-bottom: 2px solid {INK};" if rule else ""
    return (f'<h2 style="margin: 0 0 10px; padding-bottom: 8px; {border} font-family: {SERIF}; font-weight: 400; '
            f'font-size: 22px; line-height: 1.2; color: {INK}">{esc(text)}</h2>')


def _kpi(k: dict, share: str) -> str:
    colour = {"green": GREEN, "red": RED}.get(k.get("tone", "ink"), INK)
    return (f'<td class="col" valign="top" width="{share}" style="padding: 10px 8px 10px 0">'
            f'<div style="font-family: {SANS}; font-size: 11px; font-weight: 700; letter-spacing: 0.1em; '
            f'text-transform: uppercase; color: {MUTED}">{esc(k["label"])}</div>'
            f'<div style="font-family: {SERIF}; font-size: 24px; line-height: 1.15; color: {colour}">'
            f'{esc(k["value"])}</div>'
            f'<div style="font-size: 12px; color: {MUTED}">{esc(k["sub"])}</div></td>')


def _market(mk: dict) -> str:
    items = mk["items"]
    width = f"{100 / max(len(items), 1):.2f}%"
    cells = []
    for i, it in enumerate(items):
        colour = {"up": GREEN, "down": RED}.get(it.get("dir"), MUTED)
        edge = f"border-left: 1px solid {RULE};" if i else ""
        pad = "padding: 6px 8px;" if i else "padding: 6px 8px 6px 0;"
        cells.append(
            f'<td class="col" valign="top" width="{width}" style="{pad} {edge}">'
            f'<div style="font-size: 10px; font-weight: 700; letter-spacing: 0.08em; text-transform: uppercase; '
            f'color: {MUTED}">{esc(it["label"])}</div>'
            f'<div style="font-family: {SERIF}; font-size: 18px; line-height: 1.2">{esc(it["value"])}</div>'
            f'<div style="font-size: 12px; font-weight: 700; color: {colour}">{esc(it["chg"])}</div></td>')
    return (f'<tr><td style="background: {BAND}; padding: 12px 14px">'
            f'<div style="font-size: 11px; font-weight: 700; letter-spacing: 0.1em; text-transform: uppercase">'
            f'{esc(mk["title"])}</div>'
            f'<div style="font-size: 11px; color: {MUTED}; margin-bottom: 6px">{esc(mk["note"])}</div>'
            f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0"><tr>'
            f'{"".join(cells)}</tr></table></td></tr>')


def _chip(c: dict) -> str:
    positive = c["sign"] == "+"
    bg, fg = ("#DCEBE2", "#14502F") if positive else ("#F4DAD7", "#8C1A13")
    sign = "+" if positive else "−"
    return (f'<span style="display: inline-block; margin: 0 6px 6px 0; padding: 4px 10px; border-radius: 999px; '
            f'background: {bg}; color: {fg}; font-size: 12px; font-weight: 700">{sign} {esc(c["text"])}</span>')


def _action(a: dict, labels: dict) -> str:
    broken = bool(a.get("stop_broken"))  # a broken 9-month low (#173)
    pct, shown = brief.stop_distance(a.get("above_stop_pct"))
    plan = brief.bar_plan(a)
    tone = plan["tone"]
    override = (f'<div style="color: {RED}; font-size: 12px; font-weight: 700; margin-top: 2px">'
                f'⚠ {esc(a["override"])}</div>' if a.get("override") else "")
    return (
        f'<tr><td style="padding: 14px 0; border-bottom: 1px solid {RULE}">'
        f'<div style="margin-bottom: 6px">'
        f'<span style="display: inline-block; {badges.inline_style(a["action"])}; '
        f'font-size: 12px; font-weight: 600; letter-spacing: 0.1em">{esc(action(a["action"]).upper())}</span>'
        f'<span style="font-size: 12px; color: {MUTED}; margin-left: 8px">{esc(labels["confidence"])} '
        f'<b style="color: {INK}">{esc(a["confidence"])}</b></span></div>'
        f'<div style="font-size: 16px; font-weight: 700">{esc(a["name"])}</div>'
        f'<div style="font-size: 12px; color: {MUTED}">{esc(fmt_minus(a["sub"]))}</div>'
        f"{override}"
        f'<div style="color: {BODY}; margin: 6px 0 10px">{esc(a["text"])}</div>'
        + (_pill(a["recovery_text"], RECOVERY_BG, RECOVERY_FG) if a.get("recovery_text") else "")
        + (_pill(brief.breach_text(a), brief.BREACH_BG, brief.BREACH_FG) if brief.breach_text(a) else "")
        + f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0"><tr>'
        f'<td style="font-size: 12px; color: {MUTED}">{esc(labels["from_broken_low"] if broken else labels["above_stop"])}</td>'
        f'<td align="right" style="font-size: 12px; font-weight: 700; color: {tone}">{shown}</td>'
        f"</tr></table>"
        f'<div style="margin: 4px 0 4px">{_zero_bar(plan)}</div>'
        f'<div style="font-size: 12px; color: {MUTED}">{esc(a["caption"])}</div>'
        f"</td></tr>")


def _watch(w: dict, last: bool) -> str:
    border = "" if last else f"border-bottom: 1px solid {RULE};"
    # An empty explanation or watch-for line is left out, as in the daily brief page (#192).
    text = (f'<div style="color: {BODY}; font-size: 14px; margin-top: 2px">{esc(w["text"])}</div>'
            if brief.news_line_filled(w["text"]) else "")
    nxt = (f'<div style="font-size: 14px; color: {NAVY}; font-weight: 700; margin-top: 4px">→ {esc(w["next"])}</div>'
           if brief.news_line_filled(w["next"]) else "")
    return (f'<div style="padding: 10px 0; {border}">'
            f'<div style="font-weight: 700">{esc(w["title"])}</div>'
            f"{text}{nxt}"
            f"</div>")


def _alloc(r: dict) -> str:
    # No share (nothing priced, #185): a dash and an empty bar; the target text stays.
    share, target = r.get("actual"), r.get("target")
    right = brief.alloc_text(share, target)
    colour = brief.STOP_GREY if target is None else NAVY
    return (f'<div style="margin-bottom: 14px">'
            f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0"><tr>'
            f'<td style="font-size: 14px; font-weight: 700">{esc(r["label"])}</td>'
            f'<td align="right" style="font-size: 13px; color: {MUTED}">{esc(right)}</td></tr></table>'
            f'<div style="margin-top: 4px">{_bar_with_tick(share, target, colour)}</div></div>')


_STYLE = f"""
<style>
body {{ margin: 0; padding: 0; background: {PAPER}; }}
@media only screen and (max-width: 480px) {{
  .wrap {{ width: 100% !important; }}
  .col {{ display: block !important; width: 100% !important; border-left: 0 !important;
          padding: 8px 0 !important; }}
  .pad {{ padding-left: 16px !important; padding-right: 16px !important; }}
  .h1 {{ font-size: 26px !important; }}
}}
</style>"""


def render_email(d: dict, web_url: str | None = None, run_date: str | None = None) -> str:
    """The brief as an HTML e-mail document (inline styles plus a small responsive block).

    web_url: the web view's address ([web] public_url); with it the e-mail has an "Open in browser" button to
    <web_url>/daily/<run_date>. run_date defaults to the data's own run date."""
    run_date = run_date or d.get("run_date")
    m, labels = d["meta"], d["labels"]
    share = f"{100 / max(len(d['kpis']), 1):.2f}%"
    kpis = "".join(_kpi(k, share) for k in d["kpis"])
    chips = "".join(_chip(c) for c in d["summary"]["chips"])
    actions = "".join(_action(a, labels) for a in d["actions"])
    watch = "".join(_watch(w, i == len(d["watch"]) - 1) for i, w in enumerate(d["watch"]))
    alloc = d["allocation"]
    alloc_rows = "".join(_alloc(r) for r in alloc["rows"])
    market = _market(d["market"]) if d.get("market") else ""
    issue_lines = "".join(f'<div style="font-size: 12px; color: {MUTED}">{esc(line)}</div>'
                          for line in m["issue"] if line)
    return f"""<!doctype html>
<html lang="{esc(d.get("lang", "en"))}">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="x-apple-disable-message-reformatting">
<title>{esc(m["eyebrow"])} · {esc(m["date"])}</title>{_STYLE}
</head>
<body style="margin: 0; padding: 0; background: {PAPER}">
{_preheader(d)}
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="background: {PAPER}">
<tr><td align="center" style="padding: 12px 8px">
<table role="presentation" class="wrap" width="{MAX_W}" cellpadding="0" cellspacing="0" border="0"
       style="width: {MAX_W}px; max-width: 100%; background: {PAPER}; color: {INK}; font-family: {SANS}; font-size: 14px; line-height: 1.45">

<tr><td class="pad" style="padding: 16px 20px 0">
<div style="padding-bottom: 12px; border-bottom: 2px solid {INK}">
<div style="font-size: 11px; font-weight: 700; letter-spacing: 0.1em; text-transform: uppercase; color: {MUTED}">{esc(m["eyebrow"])}</div>
<h1 class="h1" style="margin: 4px 0 6px; font-family: {SERIF}; font-weight: 400; font-size: 30px; line-height: 1.15">{esc(m["date"])}</h1>
<div style="font-family: {SERIF}; font-size: 17px">{esc(m["time"])}</div>
{issue_lines}
</div>
</td></tr>

{_todo_box(d, web_url, run_date)}<tr><td class="pad" style="padding: 12px 20px 0">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0">{market}</table>
</td></tr>

<tr><td class="pad" style="padding: 14px 20px 0">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0"><tr>{kpis}</tr></table>
</td></tr>

<tr><td class="pad" style="padding: 16px 20px 0">
{_h2(d["summary"]["title"], rule=False)}
<div style="font-size: 15px; color: {BODY}; margin-bottom: 10px">{esc(d["summary"]["text"])}</div>
<div>{chips}</div>
</td></tr>

<tr><td class="pad" style="padding: 20px 20px 0">
<div style="border-bottom: 2px solid {INK}; padding-bottom: 8px; margin-bottom: 4px">
<span style="font-family: {SERIF}; font-size: 22px">{esc(labels["action_items"])}</span>
</div>
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0">{actions}</table>
</td></tr>

<tr><td class="pad" style="padding: 20px 20px 0">
{_h2(labels["watch"])}
{watch}
</td></tr>

<tr><td class="pad" style="padding: 20px 20px 0">
{_h2(labels["allocation"])}
{alloc_rows}
<div style="font-size: 12px; color: {MUTED}; margin-top: 6px"><span style="display: inline-block; width: 2px; height: 10px; background: {INK}; margin-right: 6px; vertical-align: -1px"></span>{esc(alloc["legend"])}</div>
<div style="font-size: 12px; color: {MUTED}">{esc(alloc["note"])}</div>
{f'<div style="font-size: 12px; color: {INK}">{esc(d["unpriced"])}</div>' if d.get("unpriced") else ""}
</td></tr>

<tr><td class="pad" style="padding: 20px 20px 24px">
<div style="padding-top: 12px; border-top: 1px solid {RULE}; font-size: 11px; line-height: 1.5; color: {MUTED}">{esc(d["footer"])}</div>
</td></tr>

</table>
</td></tr>
</table>
</body>
</html>
"""
