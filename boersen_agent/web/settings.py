"""The Settings page (#68): the one write besides sign-in. It changes four settings (report language, market
strip, daily e-mail format, conclusion page) and saves them to web-settings.toml in the data folder.
config.toml is never written, and nothing is run: the change applies from the next daily or weekly run.
"""
from __future__ import annotations

import logging

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from .. import config, settings_override as so
from . import auth, pages

log = logging.getLogger(__name__)
router = APIRouter()
ROWS = 6  # the market strip has up to six rows in the form
CSRF_MESSAGE = "This form is out of date or was not sent from this page. Reload the page and try again."
NOTICES = {
    "saved": "Saved. The new values apply from the next daily or weekly run. Reports already made do not change.",
    "reset": "Reset to the config.toml value. It applies from the next daily or weekly run; "
             "reports already made do not change.",
}
LANGUAGE_NAMES = {"en": "English", "de": "German (Deutsch)"}
FORMAT_NAMES = {"pdf": "PDF attachment", "html": "HTML in the e-mail body"}
LABELS = {"report.language": "Report language", "brief.market_items": "Market strip (daily brief)",
          "email.daily_format": "Daily brief e-mail format", "report.conclusion_page": "Conclusion page"}


def _shown(key: str, value) -> str:
    """A stored or effective value as the page shows it."""
    if key == "report.language":
        return LANGUAGE_NAMES.get(value, str(value))
    if key == "email.daily_format":
        return FORMAT_NAMES.get(value, str(value))
    if key == "report.conclusion_page":
        return "off" if value is None else f"page {value}"
    return "; ".join(f"{i['label']} ({i['symbol']}, {i['kind']})" for i in value)


def _current(cfg) -> dict:
    """The effective values, for the form when nothing was submitted."""
    return {
        "report.language": cfg.report_language,
        "email.daily_format": cfg.email_daily_format,
        "report.conclusion_page": "off" if cfg.conclusion_page is None else str(cfg.conclusion_page),
        "brief.market_items": cfg.market_items,
    }


def _view(cfg, form: dict | None) -> dict:
    """What the template needs: the form's inputs (submitted or current) and one row per setting."""
    current = _current(cfg)
    base = config.base_settings(cfg)
    if form is None:
        inputs = current
    else:
        inputs = {"report.language": form.get("language", ""), "email.daily_format": form.get("daily_format", ""),
                  "report.conclusion_page": form.get("conclusion_page", "")}
    rows = []
    for i in range(1, ROWS + 1):
        if form is None:
            items = cfg.market_items
            item = items[i - 1] if i <= len(items) else {"label": "", "symbol": "", "kind": "index"}
        else:
            item = {"label": form.get(f"label_{i}", ""), "symbol": form.get(f"symbol_{i}", ""),
                    "kind": form.get(f"kind_{i}", "index")}
        rows.append({"n": i, **item})
    settings = []
    for key in so.KEYS:
        source = cfg.settings_source.get(key, "config.toml")
        settings.append({"key": key, "label": LABELS[key], "shown": _shown(key, current_effective(cfg, key)),
                         "source": source, "base": _shown(key, base[key]), "reset": source == "web view"})
    return {"inputs": inputs, "rows": rows, "settings": settings,
            "languages": list(LANGUAGE_NAMES.items()), "formats": list(FORMAT_NAMES.items()),
            "kinds": sorted(config.MARKET_KINDS)}


def current_effective(cfg, key: str):
    return {"report.language": cfg.report_language, "email.daily_format": cfg.email_daily_format,
            "report.conclusion_page": cfg.conclusion_page, "brief.market_items": cfg.market_items}[key]


def _settings_page(request: Request, cfg, form: dict | None = None, errors: list[str] | None = None,
                   notice: str | None = None, status: int = 200) -> HTMLResponse:
    token = request.app.state.sessions.csrf_token(request.cookies.get(auth.COOKIE))
    return pages._page(request, "settings.html", "Settings", status_code=status,
                       s=_view(cfg, form), errors=errors or [], notice=NOTICES.get(notice or ""), csrf=token)


def _csrf_ok(request: Request, given: str | None) -> bool:
    return request.app.state.sessions.csrf_valid(request.cookies.get(auth.COOKIE), given)


def _parse(form: dict) -> tuple[dict, list[str]]:
    """The submitted values, checked. Nothing is saved unless every field checks out."""
    values: dict = {}
    errors: list[str] = []

    def take(key: str, fn) -> None:
        try:
            values[key] = fn()
        except so.SettingsError as e:
            errors.append(f"{e.label}: {e.reason}.")

    take("report.language", lambda: so.normalise("report.language", form.get("language", "")))
    take("email.daily_format", lambda: so.normalise("email.daily_format", form.get("daily_format", "")))
    take("report.conclusion_page", lambda: so.normalise("report.conclusion_page", form.get("conclusion_page", "")))
    rows = [{"label": form.get(f"label_{i}", ""), "symbol": form.get(f"symbol_{i}", ""),
             "kind": form.get(f"kind_{i}", "")} for i in range(1, ROWS + 1)]
    take("brief.market_items", lambda: so.normalise("brief.market_items", rows, skip_blank=True))
    return values, errors


@router.get("/settings", response_class=HTMLResponse)
def settings_page(request: Request, notice: str | None = None):
    if not pages._authed(request):
        return RedirectResponse("/login", status_code=303)
    return _settings_page(request, request.app.state.cfg, notice=notice)


@router.post("/settings", response_class=HTMLResponse)
async def settings_save(request: Request):
    if not pages._authed(request):
        return RedirectResponse("/login", status_code=303)
    form = await request.form()
    fields = {k: v for k, v in form.items() if isinstance(v, str)}
    cfg = request.app.state.cfg
    if not _csrf_ok(request, fields.get("csrf")):
        return _settings_page(request, cfg, errors=[CSRF_MESSAGE], status=400)
    values, errors = _parse(fields)
    if errors:
        return _settings_page(request, cfg, form=fields, errors=errors, status=400)
    base = config.base_settings(cfg)
    overrides = {key: value for key, value in values.items() if so.effective(key, value) != base[key]}
    try:
        so.save(so.path_for(cfg.data_dir), overrides)
    except OSError as e:
        log.warning("web settings file could not be written (%s); nothing was changed", type(e).__name__)
        return _settings_page(request, cfg, form=fields,
                              errors=["The settings file could not be written. Nothing was changed."], status=500)
    request.app.state.cfg = config.with_settings(cfg, overrides)
    log.info("web settings saved: %s", ", ".join(sorted(overrides)) or "none (config.toml applies)")
    return RedirectResponse("/settings?notice=saved", status_code=303)


@router.post("/settings/reset", response_class=HTMLResponse)
async def settings_reset(request: Request):
    if not pages._authed(request):
        return RedirectResponse("/login", status_code=303)
    form = await request.form()
    fields = {k: v for k, v in form.items() if isinstance(v, str)}
    cfg = request.app.state.cfg
    if not _csrf_ok(request, fields.get("csrf")):
        return _settings_page(request, cfg, errors=[CSRF_MESSAGE], status=400)
    key = fields.get("setting", "")
    if key not in so.KEYS:
        return _settings_page(request, cfg, errors=["Unknown setting: nothing was changed."], status=400)
    path = so.path_for(cfg.data_dir)
    try:
        current = so.read(path) if path.exists() else {}
        current.pop(key, None)
        so.save(path, current)
    except so.SettingsError as e:
        return _settings_page(request, cfg, errors=[f"{e.label}: {e.reason}."], status=500)
    except OSError as e:
        log.warning("web settings file could not be written (%s); nothing was changed", type(e).__name__)
        return _settings_page(request, cfg, errors=["The settings file could not be written. Nothing was changed."],
                              status=500)
    request.app.state.cfg = config.with_settings(cfg, current)
    log.info("web setting reset: %s", key)
    return RedirectResponse("/settings?notice=reset", status_code=303)
