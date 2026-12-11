"""HTML pages of the web view (desktop first, English). They render the same payloads as the JSON API."""
from __future__ import annotations

import hashlib
from functools import lru_cache
from pathlib import Path

from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates

from . import api, auth, formats
from .store_ro import ReadOnlyStore

router = APIRouter()
STATIC_DIR = Path(__file__).parent / "static"
templates = Jinja2Templates(directory=str(Path(__file__).parent / "templates"))
formats.install(templates.env)  # {{ value | money }}, | date_short, | pct, ... (issue #74)


def _authed(request: Request) -> bool:
    return request.app.state.sessions.valid(request.cookies.get(auth.COOKIE))


def _page(request: Request, name: str, title: str, status_code: int = 200, **ctx) -> HTMLResponse:
    return templates.TemplateResponse(request, name, {"title": title, "authenticated": True, **ctx},
                                      status_code=status_code)


def _store(request: Request):
    store = ReadOnlyStore.open(request.app.state.cfg.db_path)
    try:
        yield store
    finally:
        store.close()


def _reports(request: Request) -> Path:
    return Path(request.app.state.cfg.reports_dir)


@router.get("/login", response_class=HTMLResponse)
def login_form(request: Request):
    return templates.TemplateResponse(request, "login.html", {"title": "Sign in", "authenticated": False,
                                                              "error": None})


@router.post("/login", response_class=HTMLResponse)
def login_submit(request: Request, password: str = Form(...)):
    ip = request.client.host if request.client else "unknown"
    try:
        token = api.do_login(request.app.state, ip, password)
    except api.ApiError as e:
        return templates.TemplateResponse(request, "login.html",
                                          {"title": "Sign in", "authenticated": False, "error": e.message},
                                          status_code=e.status)
    response = RedirectResponse("/", status_code=303)
    auth.set_session_cookie(response, token, secure=request.app.state.cookie_secure)
    return response


@router.post("/logout")
def logout_submit():
    response = RedirectResponse("/login", status_code=303)
    response.delete_cookie(auth.COOKIE, path="/")
    return response


@router.get("/", response_class=HTMLResponse)
def overview_page(request: Request, store: ReadOnlyStore = Depends(_store)):
    if not _authed(request):
        return RedirectResponse("/login", status_code=303)
    data = api.overview_payload(store, _reports(request))
    return _page(request, "overview.html", "Overview", o=data)


@router.get("/daily/{run_date}", response_class=HTMLResponse)
def daily_page(run_date: str, request: Request, store: ReadOnlyStore = Depends(_store)):
    if not _authed(request):
        return RedirectResponse("/login", status_code=303)
    data = api.daily_payload(store, _reports(request), run_date)
    if data is None:
        return _page(request, "missing.html", "Not found", 404, what="daily brief for that date")
    return _page(request, "daily.html", f"Daily brief {formats.date_short(run_date)}", d=data)


@router.get("/issues/{issue_key}", response_class=HTMLResponse)
def issue_page(issue_key: str, request: Request, store: ReadOnlyStore = Depends(_store)):
    if not _authed(request):
        return RedirectResponse("/login", status_code=303)
    data = api.issue_payload(store, _reports(request), issue_key)
    if data is None:
        return _page(request, "missing.html", "Not found", 404, what="newsletter issue")
    return _page(request, "issue.html", f"Issue {issue_key}", i=data)


@router.get("/archive", response_class=HTMLResponse)
def archive_page(request: Request):
    if not _authed(request):
        return RedirectResponse("/login", status_code=303)
    data = api.archive_payload(_reports(request), 500)
    return _page(request, "archive.html", "Archive", a=data)


@lru_cache(maxsize=1)
def _plotly_js() -> bytes:
    """Plotly ships inside the installed plotly package; serving it avoids any CDN request."""
    from plotly.offline import get_plotlyjs
    return get_plotlyjs().encode("utf-8")


STATIC_TYPES = {"plotly.min.js": "application/javascript", "charts.js": "application/javascript",
                "app.css": "text/css"}


def app_css_version() -> str:
    """A short hash of app.css: a changed stylesheet gets a new URL, so browsers do not keep the old copy."""
    return hashlib.sha256((STATIC_DIR / "app.css").read_bytes()).hexdigest()[:12]


templates.env.globals["app_css_version"] = app_css_version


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


@router.get("/positions", response_class=HTMLResponse)
def positions_page(request: Request, asset: str | None = None, store: ReadOnlyStore = Depends(_store)):
    if not _authed(request):
        return RedirectResponse("/login", status_code=303)
    chosen = asset if asset in api.ASSET_CLASSES else None
    data = api.positions_payload(store, request.app.state.cfg, chosen)
    ctx = {"p": data, "asset": chosen, "classes": api.ASSET_CLASSES, "whatif": None, "whatif_error": None,
           "diversified_weight": request.app.state.cfg.diversified_weight,
           "inputs": {"stocks": request.query_params.get("stocks", ""), "bonds": request.query_params.get("bonds", ""),
                      "cash": request.query_params.get("cash", "")}}
    raw = [ctx["inputs"][k] for k in ("stocks", "bonds", "cash")]
    if any(raw):
        try:
            ctx["whatif"] = api.whatif_payload(store, *[float(v) for v in raw])
        except (ValueError, api.ApiError) as e:
            ctx["whatif_error"] = e.message if isinstance(e, api.ApiError) else "Enter numbers for all three."
    return _page(request, "positions.html", "Positions", **ctx)


@router.get("/securities/{key}", response_class=HTMLResponse)
def security_page(key: str, request: Request, store: ReadOnlyStore = Depends(_store)):
    if not _authed(request):
        return RedirectResponse("/login", status_code=303)
    data = api.security_payload(store, key)
    if data is None:
        return _page(request, "missing.html", "Not found", 404, what="security")
    return _page(request, "security.html", data["call"]["name"], s=data)


@router.get("/stocks", response_class=HTMLResponse)
def stocks_page(request: Request, q: str | None = None, list_name: str | None = Query(None, alias="list"),
                store: ReadOnlyStore = Depends(_store)):
    if not _authed(request):
        return RedirectResponse("/login", status_code=303)
    data = api.stocks_payload(store, q, list_name)
    return _page(request, "stocks.html", "Stocks", s=data)


@router.get("/stocks/{key}", response_class=HTMLResponse)
def stock_page(key: str, request: Request, store: ReadOnlyStore = Depends(_store)):
    if not _authed(request):
        return RedirectResponse("/login", status_code=303)
    data = api.stock_payload(store, key)
    if data is None:
        return _page(request, "missing.html", "Not found", 404, what="stock in the latest issue")
    return _page(request, "stock.html", data["name"], s=data)
