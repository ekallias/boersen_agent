"""HTML pages of the web view (desktop first; English or German by the report language setting). They render the
same payloads as the JSON API."""
from __future__ import annotations

import hashlib
import math
import sqlite3
from datetime import date, datetime
from functools import lru_cache
from html import escape
from pathlib import Path
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates
from markupsafe import Markup

from .. import changes_text, i18n, pricechart, trading_days
from . import api, auth, formats, market_strip, performance_view, recommendations, stocks, strategy_bars
from .store_ro import PriceFlags, ReadOnlyStore

router = APIRouter()
STATIC_DIR = Path(__file__).parent / "static"
templates = Jinja2Templates(directory=str(Path(__file__).parent / "templates"))
formats.install(templates.env)  # {{ value | money }}, | date_short, | pct, ... (issue #74)
templates.env.filters["reason"] = i18n.reason  # a stored rule reason, in the report language (German: REASONS_DE)
templates.env.filters["price_reason"] = i18n.price_reason  # the price-data flag text (#155)
templates.env.globals["_"] = i18n._  # {{ _("Overview") }}: the German text when the setting is de
templates.env.globals["action_name"] = i18n.action  # SELL -> VERKAUFEN; the code itself stays in the data
templates.env.globals["html_lang"] = lambda: i18n.LANG  # <html lang="de"> for the page
BERLIN = ZoneInfo("Europe/Berlin")


def _authed(request: Request) -> bool:
    return request.app.state.sessions.valid(request.cookies.get(auth.COOKIE))


def _today() -> date:
    return datetime.now(BERLIN).date()


def _stale_notice(store: ReadOnlyStore, today: date | None = None) -> dict | None:
    """The stale-data notice (#81) from the latest daily run (#177: a rules-only run counts too): how many calendar
    days old it is and when it ran. None when there is no daily run or it is not yet older than one trading day."""
    run = api.latest_run(store)
    if not run:
        return None
    run_day = date.fromisoformat(str(run["run_date"])[:10])
    days = trading_days.stale_days(run_day, today or _today())
    if days is None:
        return None
    return {"days": days, "run_at": run["run_at"] or run["run_date"]}


def _failed_run_notice(store: ReadOnlyStore) -> dict | None:
    """The 'Latest run failed' notice (#83): set only when the newest recorded run or finish attempt did not finish.
    It clears with the next success. `shown_on` is the date of the results on the page (the latest daily
    run, #177), None when there is none. Never shows error text."""
    run = store.latest_run()
    if run is None or run["ok"]:
        return None
    latest = api.latest_run(store)  # the results on the page come from the latest daily run (#177)
    return {"run_on": run["started_at"], "shown_on": latest["run_date"] if latest else None}


def _page(request: Request, name: str, title: str, status_code: int = 200, **ctx) -> HTMLResponse:
    from . import notice_pages  # the pop-up notices (#269) of every signed-in page; imported here to avoid a cycle
    query = request.url.query
    # #302: a page answered to a POST has a POST-only address; "Got it" would then redirect to a 405 without
    # JavaScript. Such pages send the person to "/" instead; GET pages keep their own address and query.
    here = request.url.path + (f"?{query}" if query else "") if request.method == "GET" else "/"
    return templates.TemplateResponse(
        request, name, {"title": title, "authenticated": True, "notice_region": notice_pages.region(request),
                        "notice_next": here, **ctx},
        status_code=status_code)


def _store(request: Request):
    store = ReadOnlyStore.open(request.app.state.cfg.db_path)
    try:
        yield store
    finally:
        store.close()


def _reports(request: Request) -> Path:
    return Path(request.app.state.cfg.reports_dir)


def _prices(request: Request, store: ReadOnlyStore) -> PriceFlags:
    """The price-data flags of this request (#155): read-only, from the stored data, with today's Market.start."""
    cfg = request.app.state.cfg
    return PriceFlags(store, cfg.provider, cfg.history_years, _today())


# The sign-in page's wording (#80). The JSON API keeps its own messages (api.do_login).
LOGIN_WRONG_PASSWORD = "That password did not work. Try again."


# Chart words used by static/charts.js: the page passes them as window.BA_I18N (keyed by the English text), so the
# script shows the report language; an English page maps every word to itself.
CHART_TEXT = (
    "Chart unavailable.", "Close", "Stop", "Today", "10 W avg", "39 W avg", "Date", "Observation", "Price", "Issue",
    "positive votes", "Positive votes", "positive:negative", "positive above", "Issue date", "Zinsstruktur value",
    "warning below 0", "KUV (price / sales, log)", "relative strength (price ÷ 15-month median × 100)", "stock list",
    "newsletter", "computed", "top ", " by RS",
)


def js_strings() -> dict[str, str]:
    return {text: i18n._(text) for text in CHART_TEXT}


templates.env.globals["js_strings"] = js_strings


def _missing(request: Request, what: str) -> HTMLResponse:
    """The 404 page: 'No <what> here.' in the report language."""
    message = i18n._("No {what} here.").format(what=i18n._(what))
    return _page(request, "missing.html", i18n._("Not found"), 404, message=message)


@router.get("/login", response_class=HTMLResponse)
def login_form(request: Request):
    signed_out = request.query_params.get("signed_out") == "1"
    return templates.TemplateResponse(request, "login.html", {"title": i18n._("Sign in"), "authenticated": False,
                                                              "error": None, "invalid": False,
                                                              "signed_out": signed_out})


@router.post("/login", response_class=HTMLResponse)
def login_submit(request: Request, password: str = Form(...)):
    ip = request.client.host if request.client else "unknown"
    try:
        token = api.do_login(request.app.state, ip, password)
    except api.ApiError as e:
        wrong = e.code == "unauthorized"
        return templates.TemplateResponse(request, "login.html",
                                          {"title": i18n._("Sign in"), "authenticated": False,
                                           "error": i18n._(LOGIN_WRONG_PASSWORD) if wrong else i18n._(e.message),
                                           "invalid": wrong, "signed_out": False},
                                          status_code=e.status)
    response = RedirectResponse("/", status_code=303)
    auth.set_session_cookie(response, token, secure=request.app.state.cookie_secure)
    return response


@router.post("/logout")
def logout_submit(request: Request):
    request.app.state.sessions.revoke(request.cookies.get(auth.COOKIE))
    response = RedirectResponse("/login?signed_out=1", status_code=303)
    response.delete_cookie(auth.COOKIE, path="/")
    return response


@router.get("/", response_class=HTMLResponse)
def overview_page(request: Request, store: ReadOnlyStore = Depends(_store)):
    if not _authed(request):
        return RedirectResponse("/login", status_code=303)
    payload = api.overview_payload(store, _reports(request), request.app.state.cfg)
    data = _overview_view(payload)
    data["changes_view"] = _changes_view(payload, store)
    if payload["latest_run"] is not None:  # the strip needs a daily run; without one nothing is fetched (#146)
        data["market_strip"] = _market_strip(request)
    return _page(request, "overview.html", i18n._("Overview"), o=data, stale=_stale_notice(store),
                 failed=_failed_run_notice(store), prices=_prices(request, store))


def _market_strip(request: Request) -> dict:
    """The Overview's market strip: closes fetched from the provider, reused for 15 minutes in this process and
    never stored on disk or in the database (#146, #190)."""
    cfg = request.app.state.cfg
    now = datetime.now(BERLIN)
    cache = request.app.state.market_cache
    read_gens = cache.generations()  # taken before the rows are read: a Settings save after this is a change (#252)
    return market_strip.overview_strip(cfg.market_items, market_strip.provider_closes(cfg),
                                       cfg.report_language, now, cache, read_gens)


# Chart geometry of the value history (viewBox units). Left margin holds the value labels.
_CHART_W, _CHART_H = 640, 200
_CHART_L, _CHART_R, _CHART_T, _CHART_B = 84, 16, 14, 30


def _changes_view(o: dict, store: ReadOnlyStore) -> list[dict]:
    """The lines of the "since the last brief" block (#204): name, what changed, and the security page when the key
    has one (a held security of the latest run; a regime row has none). The words come from changes_text."""
    if not o["changes"]:
        return []
    pages_of = {s["key"] for s in store.suggestions(o["latest_run"]["run_date"], "daily")}
    out = []
    for item in o["changes"]:
        name, rest = changes_text.parts(item, formats.signed_money_rounded)
        out.append({"kind": item["kind"], "name": name, "rest": rest,
                    "key": item["key"] if item["kind"] != "safety" and item["key"] in pages_of else None})
    return out


def _overview_view(o: dict) -> dict:
    """The overview payload with what only the page needs: attention in the order of the brief (SELL, REDUCE,
    REVIEW, BUY, then the higher confidence first) and the history chart drawn as SVG. Data is not changed."""
    order = {action: i for i, action in enumerate(api.OPEN_ACTIONS)}
    attention = sorted(o["attention"], key=lambda a: (order.get(a["action"], len(order)), -(a["confidence"] or 0)))
    perf = o.get("performance")
    return {**o, "attention": attention, "history_svg": _history_svg(o["value_history"]),
            "performance_view": None if perf is None else {
                "svg": performance_view.chart(perf), "summary": performance_view.summary(perf),
                "baseline": performance_view.baseline_label(perf), "note": performance_view.note_text(perf)}}


def _history_svg(points: list[dict]) -> Markup | None:
    """An inline SVG line of the known totals, oldest left. An unknown total breaks the line (a gap, never zero).
    None with fewer than two known values: the page then says so in text."""
    n = len(points)
    known = [p["total_eur"] for p in points if p["total_eur"] is not None]
    if n < 2 or len(known) < 2:
        return None
    lo_v, hi_v = min(known), max(known)
    span = (hi_v - lo_v) or abs(hi_v) or 1.0
    pad = span * 0.08
    lo, hi = lo_v - pad, hi_v + pad
    plot_w = _CHART_W - _CHART_L - _CHART_R
    plot_h = _CHART_H - _CHART_T - _CHART_B

    # Horizontal place by calendar day (#193): the axis runs from the oldest to the newest stored snapshot, so the
    # distance between two points is their number of days apart. A point with an unknown total still counts here.
    days = [date.fromisoformat(p["date"]).toordinal() for p in points]
    first_day, day_span = min(days), (max(days) - min(days)) or 1

    def x(i: int) -> float:
        return _CHART_L + (days[i] - first_day) * plot_w / day_span

    def y(v: float) -> float:
        return _CHART_T + (hi - v) / (hi - lo) * plot_h

    def x_day(day: float) -> float:
        return _CHART_L + (day - first_day) * plot_w / day_span

    right = _CHART_W - _CHART_R

    # Solid pieces and dashed bridges (#200). Two neighbouring known totals with a Monday-to-Friday date between
    # them that has no snapshot are joined by a dashed bridge; a weekend-only gap stays solid. An unknown total
    # still breaks the line: it is never bridged.
    pieces: list[tuple[list[str], bool]] = []   # (path commands, touches a bridge)
    bridges: list[str] = []
    current: list[str] = []
    touches = False
    hover: list[str] = []
    prev = None   # index of the previous point when its total is known
    for i, p in enumerate(points):
        v = p["total_eur"]
        if v is None:
            if current:
                pieces.append((current, touches))
            current, touches, prev = [], False, None
            continue
        if prev is not None and any(date.fromordinal(d).weekday() < 5 for d in range(days[prev] + 1, days[i])):
            pieces.append((current, True))
            bridges.append(f'<path class="line bridge" d="M{x(prev):.1f} {y(points[prev]["total_eur"]):.1f} '
                           f'L{x(i):.1f} {y(v):.1f}"/>')
            current, touches = [], True
        current.append(f"{'M' if not current else 'L'}{x(i):.1f} {y(v):.1f}")
        prev = i
    if current:
        pieces.append((current, touches))
    segments = [" ".join(c) for c, bridged in pieces if len(c) > 1 or not bridged]

    # Hover and focus (#200): every known point owns the strip of the plot nearest to it (halfway to the next known
    # point on each side), a crosshair and a tooltip. Plain SVG and CSS: :hover and :focus show them. The strips do
    # not overlap, so one tooltip shows at a time; a point with an unknown total has none.
    known_idx = [i for i, p in enumerate(points) if p["total_eur"] is not None]
    plot_top, plot_bottom = _CHART_T, _CHART_H - _CHART_B
    for k, i in enumerate(known_idx):
        px, v = x(i), points[i]["total_eur"]
        left = _CHART_L if k == 0 else (x(known_idx[k - 1]) + px) / 2
        edge = right if k == len(known_idx) - 1 else (px + x(known_idx[k + 1])) / 2
        text = f"{formats.date_short(points[i]['date'])} · {formats.money(v)}"
        tip_w = len(text) * 6.8 + 16
        tip_x = min(max(px - tip_w / 2, _CHART_L), right - tip_w)
        tip_y = plot_top + 2 if y(v) > plot_top + plot_h / 2 else plot_bottom - 26
        hover.append(
            f'<g class="pt" tabindex="0"><rect class="hit" x="{left:.1f}" y="{plot_top}" width="{edge - left:.1f}" '
            f'height="{plot_h}"/><line class="cross" x1="{px:.1f}" y1="{plot_top}" x2="{px:.1f}" y2="{plot_bottom}"/>'
            f'<circle cx="{px:.1f}" cy="{y(v):.1f}" r="3"/><g class="tip">'
            f'<rect x="{tip_x:.1f}" y="{tip_y}" width="{tip_w:.1f}" height="24" rx="3"/>'
            f'<text x="{tip_x + 8:.1f}" y="{tip_y + 16}">{escape(text)}</text></g></g>')

    # Date labels (#200): up to five, both ends included, evenly spaced on whole days.
    count = min(5, day_span + 1) if max(days) > min(days) else 2
    offsets = sorted({int(j * day_span / (count - 1) + 0.5) for j in range(count)})
    labels = []
    for off in offsets:
        anchor = "start" if off == 0 else ("end" if off == day_span else "middle")
        lx = _CHART_L if off == 0 else (right if off == day_span else f"{x_day(first_day + off):.1f}")
        labels.append(f'<text class="tick" x="{lx}" y="{_CHART_H - 8}" text-anchor="{anchor}">'
                      f'{escape(formats.date_short(date.fromordinal(first_day + off).isoformat()))}</text>')

    # Shaded weekends (#200): each Saturday and Sunday in the axis, half a day either side, cut at the plot edges;
    # left out when one day is narrower than 1.5 viewBox units (an axis longer than 360 days).
    bands: list[str] = []
    if plot_w / day_span >= 1.5:
        d = first_day
        while d <= first_day + day_span:
            if date.fromordinal(d).weekday() >= 5:
                end = d
                while end + 1 <= first_day + day_span and date.fromordinal(end + 1).weekday() >= 5:
                    end += 1
                x0, x1 = max(x_day(d - 0.5), _CHART_L), min(x_day(end + 0.5), right)
                bands.append(f'<rect class="weekend" x="{x0:.1f}" y="{plot_top}" width="{x1 - x0:.1f}" '
                             f'height="{plot_h}" aria-hidden="true"/>')
                d = end + 1
            else:
                d += 1
    first, last = points[0]["date"], points[-1]["date"]
    parts = [
        f'<svg class="history" viewBox="0 0 {_CHART_W} {_CHART_H}" role="img" aria-label="'
        + escape(i18n._("Line chart of the stored portfolio values, {from} to {to}").format(
            **{"from": formats.date_short(first), "to": formats.date_short(last)})) + '">',
        *bands,
        f'<line class="axis" x1="{_CHART_L}" y1="{y(hi_v):.1f}" x2="{right}" y2="{y(hi_v):.1f}"/>',
        f'<line class="axis" x1="{_CHART_L}" y1="{y(lo_v):.1f}" x2="{right}" y2="{y(lo_v):.1f}"/>',
        f'<text class="tick" x="{_CHART_L - 8}" y="{y(hi_v) + 4:.1f}" text-anchor="end">'
        f'{escape(formats.money_rounded(hi_v))}</text>',
        f'<text class="tick" x="{_CHART_L - 8}" y="{y(lo_v) + 4:.1f}" text-anchor="end">'
        f'{escape(formats.money_rounded(lo_v))}</text>',
        *labels,
    ]
    parts += [f'<path class="line" d="{d}"/>' for d in segments]
    parts += bridges
    parts += hover
    parts.append("</svg>")
    return Markup("".join(parts))


@router.get("/daily/{run_date}", response_class=HTMLResponse)
def daily_page(run_date: str, request: Request, store: ReadOnlyStore = Depends(_store)):
    if not _authed(request):
        return RedirectResponse("/login", status_code=303)
    data = api.daily_payload(store, _reports(request), run_date)
    if data is None:
        return _missing(request, "daily brief for that date")
    return _page(request, "daily.html", f"{i18n._('Daily brief')} {formats.date_short(run_date)}", d=data,
                 linkable=store.security_keys(), prices=_prices(request, store))


@router.get("/issues/{issue_key}", response_class=HTMLResponse)
def issue_page(issue_key: str, request: Request, store: ReadOnlyStore = Depends(_store)):
    if not _authed(request):
        return RedirectResponse("/login", status_code=303)
    data = api.issue_payload(store, _reports(request), issue_key)
    if data is None:
        return _missing(request, "newsletter issue")
    return _page(request, "issue.html", f"{i18n._('Issue')} {issue_key}", i=data,
                 cards=api.issue_chart_cards(data["charts"]),
                 linkable=store.security_keys(), prices=_prices(request, store))


@router.get("/archive", response_class=HTMLResponse)
def archive_page(request: Request, store: ReadOnlyStore = Depends(_store)):
    if not _authed(request):
        return RedirectResponse("/login", status_code=303)
    # Every report on disk, in the API's order (#180): no limit on the page.
    data = api.archive_payload(_reports(request), store.issue_dates(), None, store.daily_analysis_dates())
    return _page(request, "archive.html", i18n._("Archive"), a=data)


@lru_cache(maxsize=1)
def _plotly_js() -> bytes:
    """Plotly ships inside the installed plotly package; serving it avoids any CDN request."""
    from plotly.offline import get_plotlyjs
    return get_plotlyjs().encode("utf-8")


STATIC_TYPES = {"plotly.min.js": "application/javascript", "charts.js": "application/javascript",
                "app.css": "text/css", "trade_form.js": "application/javascript"}


def app_css_version() -> str:
    """A short hash of app.css: a changed stylesheet gets a new URL, so browsers do not keep the old copy."""
    return hashlib.sha256((STATIC_DIR / "app.css").read_bytes()).hexdigest()[:12]


templates.env.globals["app_css_version"] = app_css_version


def notices_js() -> str:
    """static/notices.js, written into the page of a signed-in user who has notices (#269): the script is small, and
    a page with no notices carries no script at all."""
    return (STATIC_DIR / "notices.js").read_text(encoding="utf-8")


templates.env.globals["notices_js"] = notices_js


@router.get("/static/{name}")
def static_file(name: str):
    if name not in STATIC_TYPES:
        raise HTTPException(status_code=404)
    body = _plotly_js() if name == "plotly.min.js" else (STATIC_DIR / name).read_bytes()
    return Response(body, media_type=STATIC_TYPES[name],
                    headers={"Cache-Control": "public, max-age=86400"})


# The web fonts are the ones the daily brief uses (see static/fonts/FONTS.md); served here, never from a CDN.
FONT_FILES = {"fraunces-500-600.woff2", "inter-400-600.woff2"}


@router.get("/static/fonts/{name}")
def font_file(name: str):
    if name not in FONT_FILES:
        raise HTTPException(status_code=404)
    return Response((STATIC_DIR / "fonts" / name).read_bytes(), media_type="font/woff2",
                    headers={"Cache-Control": "public, max-age=604800"})


# The segmented filter on the Positions page (#76): one link per asset class, with its count over the whole portfolio.
POSITION_FILTERS = (("stock", "Stocks"), ("fund", "Funds"), ("bond", "Bonds"), ("cash", "Cash"))  # English keys


def _positions_filters(counts: dict, chosen: str | None) -> list[dict]:
    """All first, then the four classes; the chosen one is selected. Empty classes stay as links (muted)."""
    filters = [{"asset": None, "label": i18n._("All"), "count": counts["all"], "selected": chosen is None}]
    for asset, label in POSITION_FILTERS:
        filters.append({"asset": asset, "label": i18n._(label), "count": counts[asset], "selected": chosen == asset})
    return filters


WHATIF_FIELDS = ("stocks", "bonds", "cash")
WHATIF_NOT_A_NUMBER = "Enter numbers for all three."  # translated where shown (i18n._)
WHATIF_NEGATIVE = "Targets cannot be negative."


def whatif_check(raw: dict[str, str]) -> tuple[dict[str, float] | None, dict[str, str], str | None]:
    """Check the what-if inputs on the page. Returns (values if all valid, message per bad field, total message).
    Field messages come first; the total is checked only when every field is a number and not negative."""
    values: dict[str, float] = {}
    field_errors: dict[str, str] = {}
    for name in WHATIF_FIELDS:
        try:
            number = float(raw.get(name, ""))
        except ValueError:
            number = math.nan
        if not math.isfinite(number):
            field_errors[name] = i18n._(WHATIF_NOT_A_NUMBER)
        elif number < 0:
            field_errors[name] = i18n._(WHATIF_NEGATIVE)
        else:
            values[name] = number
    if field_errors:
        return None, field_errors, None
    total = sum(values.values())
    if abs(total - 100) > api.WHATIF_TOTAL_TOLERANCE:
        message = i18n._("Shares must add up to {total}. Now {now}.")
        return None, {}, message.format(total=formats.pct(100), now=formats.pct(total))
    return values, {}, None


@router.get("/positions", response_class=HTMLResponse)
def positions_page(request: Request, asset: str | None = None, store: ReadOnlyStore = Depends(_store)):
    if not _authed(request):
        return RedirectResponse("/login", status_code=303)
    chosen = asset if asset in api.ASSET_CLASSES else None
    data = api.positions_payload(store, request.app.state.cfg, chosen)
    raw = {k: request.query_params.get(k, "") for k in WHATIF_FIELDS}
    submitted = any(k in request.query_params for k in WHATIF_FIELDS)  # a Compare click, even with empty fields
    ctx = {"p": data, "asset": chosen, "filters": _positions_filters(data["counts"], chosen),
           "run": api.latest_run(store), "stale": _stale_notice(store), "failed": _failed_run_notice(store),
           "linkable": store.security_keys(),
           "bars": strategy_bars.rows(data["strategy"]), "whatif": None, "whatif_errors": {},
           "whatif_total_error": None, "inputs": raw,
           "diversified_weight": request.app.state.cfg.diversified_weight, "prices": _prices(request, store)}
    if submitted:
        values, ctx["whatif_errors"], ctx["whatif_total_error"] = whatif_check(raw)
        if values is not None:
            ctx["whatif"] = api.whatif_payload(store, values["stocks"], values["bonds"], values["cash"])
    return _page(request, "positions.html", i18n._("Positions"), **ctx)


@router.get("/securities/{key}", response_class=HTMLResponse)
def security_page(key: str, request: Request, store: ReadOnlyStore = Depends(_store)):
    if not _authed(request):
        return RedirectResponse("/login", status_code=303)
    data = api.security_payload(store, key)
    if data is None:
        return _missing(request, "security")
    return _page(request, "security.html", data["call"]["name"], s=data, prices=_prices(request, store))


STOCKS_PAGE_SIZE = 50


def _stocks_paging(total: int, raw_page: str | None, q: str, list_name: str | None) -> dict:
    """Paging of the stocks list (#79). A page that is not a number or below 1 shows page 1; above the last
    page it shows the last. Links keep the search and the list. Gaps in the page numbers are None."""
    last = max(1, math.ceil(total / STOCKS_PAGE_SIZE))
    try:
        wanted = int(raw_page) if raw_page is not None else 1
    except ValueError:
        wanted = 1
    page = min(max(wanted, 1), last)

    def href(number: int) -> str:
        params = {}
        if q:
            params["q"] = q
        if list_name:
            params["list"] = list_name
        params["page"] = number
        return "/stocks?" + urlencode(params)

    numbers = sorted({1, last} | {n for n in range(page - 2, page + 3) if 1 <= n <= last})
    window, before = [], 0
    for number in numbers:
        if number - before > 1:
            window.append(None)
        window.append({"number": number, "href": href(number), "current": number == page})
        before = number
    start = (page - 1) * STOCKS_PAGE_SIZE
    return {"page": page, "last": last, "start": start,
            "end": min(start + STOCKS_PAGE_SIZE, total), "total": total,
            "prev": href(page - 1) if page > 1 else None,
            "next": href(page + 1) if page < last else None, "window": window}


@router.get("/stocks", response_class=HTMLResponse)
def stocks_page(request: Request, q: str | None = None, list_name: str | None = Query(None, alias="list"),
                page: str | None = None, store: ReadOnlyStore = Depends(_store)):
    if not _authed(request):
        return RedirectResponse("/login", status_code=303)
    data = api.stocks_payload(store, q, list_name)
    paging = _stocks_paging(len(data["items"]), page, data["q"], data["list"])
    shown = data["items"][paging["start"]:paging["end"]]
    return _page(request, "stocks.html", i18n._("Stocks"), s=data, shown=shown, paging=paging,
                 prices=_prices(request, store))


@router.get("/recommendations", response_class=HTMLResponse)
def recommendations_page(request: Request, show: str | None = None, sort: str | None = None,
                         sector: str | None = None, page: str | None = None,
                         store: ReadOnlyStore = Depends(_store)):
    """Buy recommendations across the whole stock list (#284). Read-only; nothing is written or fetched."""
    if not _authed(request):
        return RedirectResponse("/login", status_code=303)
    ctx = {"strong_min": recommendations.STRONG_MIN, "moderate_min": recommendations.MODERATE_MIN}
    try:
        today = _today()
        view = recommendations.recommendations_view(store, request.app.state.cfg, show, sort, sector, page, today)
        extra = {"stale": _stale_notice(store, today), "failed": _failed_run_notice(store),
                 "prices": _prices(request, store)}
    except sqlite3.Error:  # the data cannot be read: say so on the page, no traceback (the page stays 200)
        return _page(request, "recommendations.html", i18n._("Recommendations"), r=None, unreadable=True, **ctx)
    return _page(request, "recommendations.html", i18n._("Recommendations"), r=view, unreadable=False, **ctx, **extra)


@router.get("/stocks/{key}", response_class=HTMLResponse)
def stock_page(key: str, request: Request, store: ReadOnlyStore = Depends(_store)):
    if not _authed(request):
        return RedirectResponse("/login", status_code=303)
    cfg = request.app.state.cfg
    data = api.stock_payload(store, key, cfg, _today())
    if data is None:
        return _missing(request, "stock in the latest issue")
    prices = _prices(request, store)
    rs_months = cfg.rule("rs_months")
    return _page(request, "stock.html", data["name"], s=data, prices=prices,
                 history=_stock_chart(store, prices, data),
                 calc_text=stocks.calculated_rs_text(data["calculated_rs"], rs_months))


STOCK_CHART_SIZE = (720, 240)  # width and height of the stock page's price-history chart (#160)


def _stock_chart(store: ReadOnlyStore, prices: PriceFlags, s: dict) -> Markup | None:
    """The stock page's price-history chart (#160): every stored close of the stock's series, oldest first, drawn on
    the server by pricechart.price_svg. None with fewer than two closes: the page then says so in text. Read-only."""
    rows = store.price_closes(prices.series(s["name"], s["key"]))
    if len(rows) < 2:
        return None
    w, h = STOCK_CHART_SIZE
    svg = pricechart.price_svg([c for _d, c in rows], [], dates=[d for d, _c in rows], w=w, h=h, label=s["name"])
    return Markup(svg)
