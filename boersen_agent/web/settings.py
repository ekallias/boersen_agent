"""The Settings page (#68, #99, #170): the one write besides sign-in. It changes four settings (report language, market
strip, daily e-mail format, conclusion page), the AI model of the daily brief and of the weekly report, the target
split of the portfolio and nine buy and sell rules.
The choices are saved to web-settings.toml in the data folder. config.toml is never written, and nothing is run:
a change applies from the next daily or weekly run, and saving makes no AI call.
"""
from __future__ import annotations

import logging

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from .. import config, i18n, settings_override as so
from . import auth, pages

log = logging.getLogger(__name__)
router = APIRouter()
ROWS = 6  # the market strip has up to six rows in the form
CSRF_MESSAGE = "This form is out of date or was not sent from this page. Reload the page and try again."
NOTICES = {
    "saved": "Saved. The new values apply from the next daily or weekly run. Reports already made do not change.",
    "reset": "Reset to the config.toml value. It applies from the next daily or weekly run; "
             "reports already made do not change.",
    "split_saved": "Saved. The target split applies from the next daily or weekly run and changes the strategy rows "
                   "of the brief and the reports. Reports already made do not change. Saving starts no run.",
    "rules_saved": "Saved. The rules apply from the next daily or weekly run and change which stocks are suggested "
                   "to buy or sell. Reports already made do not change. Saving starts no run and makes no AI call.",
    "models_saved": "Saved. The model applies from the next daily or weekly run. It changes AI cost and the "
                    "analysis text. Saving starts no run and makes no AI call.",
}
SPLIT_FIELDS = {name: f"target_{name}" for name in so.TARGET_NAMES}  # form field of each target
KEPT_KEYS = (*so.MODEL_KEYS, so.SPLIT_KEY, *so.RULE_KEYS)  # stored by the other forms: the first form keeps them
MODEL_FIELDS = {"ai.model_daily": "model_daily", "ai.model_issue": "model_issue"}
LANGUAGE_NAMES = {"en": "English", "de": "Deutsch"}  # the names stay in their own language, in both UIs
LABELS = {"report.language": "Report language", "brief.market_items": "Market strip (daily brief)",
          "report.conclusion_page": "Conclusion page",
          so.SPLIT_KEY: "Target split", **so.MODEL_LABELS,
          **{f"rules.{name}": row[0] for name, row in so.RULES.items()}}


def _shown(key: str, value) -> str:
    """A stored or effective value as the page shows it."""
    if key == "report.language":
        return LANGUAGE_NAMES.get(value, str(value))
    if key == "report.conclusion_page":
        return i18n._("off") if value is None else i18n._("page {n}").format(n=value)
    if key in so.MODEL_KEYS:
        return str(value)
    if key == so.SPLIT_KEY:
        return " · ".join(f"{i18n._(so.TARGET_LABELS[n])} {value[n]:g} %" for n in so.TARGET_NAMES)
    if key in so.RULE_KEYS:
        return f"{value:g}"
    return "; ".join(f"{i['label']} ({i['symbol']}, {i['kind']})" for i in value)


def _current(cfg) -> dict:
    """The effective values, for the form when nothing was submitted."""
    return {
        "report.language": cfg.report_language,
        "report.conclusion_page": "off" if cfg.conclusion_page is None else str(cfg.conclusion_page),
        "brief.market_items": cfg.market_items,
    }


def _config_value(cfg, base: dict, key: str):
    """The config.toml value as a run would use it: a model without its own entry falls back to [ai] model."""
    if key in so.MODEL_KEYS:
        return base[key] or cfg.ai_model
    return base[key]


def _model_options(cfg, key: str) -> list[str]:
    """The models the drop-down offers (#99): those named in config.toml, those in config.example.toml, and the
    one in effect now. Without duplicates, sorted."""
    base = config.base_settings(cfg)
    names = {cfg.ai_model, *(base[k] for k in so.MODEL_KEYS), *config.EXAMPLE_AI_MODELS, current_effective(cfg, key)}
    return sorted(name for name in names if name)


def _ai_note(cfg) -> str | None:
    if not cfg.ai_enabled:
        return i18n._("AI is off ([ai] enabled = false in config.toml), so the model choice has no effect.")
    if cfg.ai_mode == "handoff":
        return i18n._("Hand-off mode: the model choice has no effect; the analysis is written in the Claude session.")
    return None


def _stored(path) -> dict:
    return so.read(path) if path.exists() else {}


def _split_rows(cfg, base: dict, form: dict | None) -> list[dict]:
    """The three split fields: the submitted text after an error, else the effective value."""
    return [{"field": SPLIT_FIELDS[n], "label": i18n._(so.TARGET_LABELS[n]),
             "value": f"{cfg.strategy_targets[n]:g}" if form is None else form.get(SPLIT_FIELDS[n], ""),
             "base": f"{base[so.SPLIT_KEY][n]:g}"} for n in so.TARGET_NAMES]


def _rule_rows(cfg, base: dict, form: dict | None) -> list[dict]:
    rows = []
    for name, (label, whole, low, high) in so.RULES.items():
        key = f"rules.{name}"
        hint = (i18n._("whole number from {low} to {high}") if whole
                else i18n._("number above 0, up to {high}")).format(low=low, high=high)
        rows.append({"field": name, "label": i18n._(label), "hint": hint,
                     "value": f"{cfg.rules[name]:g}" if form is None else form.get(name, ""),
                     "base": f"{base[key]:g}", "source": cfg.settings_source.get(key, "config.toml")})
    return rows


def _view(cfg, form: dict | None, split_form: dict | None = None, rules_form: dict | None = None) -> dict:
    """What the template needs: the form's inputs (submitted or current) and one row per setting."""
    current = _current(cfg)
    base = config.base_settings(cfg)
    if form is None:
        inputs = current
    else:
        inputs = {"report.language": form.get("language", ""),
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
    for key in so.SHOWN_KEYS:
        source = cfg.settings_source.get(key, "config.toml")
        settings.append({"key": key, "label": i18n._(LABELS[key]), "shown": _shown(key, current_effective(cfg, key)),
                         "source": source, "base": _shown(key, _config_value(cfg, base, key)),
                         "reset": source == "web view"})
    models = [{"field": MODEL_FIELDS[key], "label": i18n._(LABELS[key]), "selected": current_effective(cfg, key),
               "options": _model_options(cfg, key)} for key in so.MODEL_KEYS]
    return {"inputs": inputs, "rows": rows, "settings": settings, "models": models, "ai_note": _ai_note(cfg),
            "split": _split_rows(cfg, base, split_form), "rules": _rule_rows(cfg, base, rules_form),
            "split_source": cfg.settings_source.get(so.SPLIT_KEY, "config.toml"),
            "languages": list(LANGUAGE_NAMES.items()),
            "kinds": sorted(config.MARKET_KINDS)}


def current_effective(cfg, key: str):
    if key == so.SPLIT_KEY:
        return cfg.strategy_targets
    if key in so.RULE_KEYS:
        return cfg.rules[key.split(".", 1)[1]]
    return {"report.language": cfg.report_language,
            "report.conclusion_page": cfg.conclusion_page, "brief.market_items": cfg.market_items,
            "ai.model_daily": cfg.ai_model_daily or cfg.ai_model,
            "ai.model_issue": cfg.ai_model_issue or cfg.ai_model}[key]


def _notice(name: str | None) -> str | None:
    return i18n._(NOTICES[name]) if name in NOTICES else None


def _settings_page(request: Request, cfg, form: dict | None = None, errors: list[str] | None = None,
                   notice: str | None = None, status: int = 200, split_form: dict | None = None,
                   rules_form: dict | None = None) -> HTMLResponse:
    token = request.app.state.sessions.csrf_token(request.cookies.get(auth.COOKIE))
    return pages._page(request, "settings.html", i18n._("Settings"), status_code=status,
                       s=_view(cfg, form, split_form, rules_form), errors=errors or [], notice=_notice(notice), csrf=token)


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
        return _settings_page(request, cfg, errors=[i18n._(CSRF_MESSAGE)], status=400)
    values, errors = _parse(fields)
    if errors:
        return _settings_page(request, cfg, form=fields, errors=errors, status=400)
    base = config.base_settings(cfg)
    overrides = {key: value for key, value in values.items() if so.effective(key, value) != base[key]}
    path = so.path_for(cfg.data_dir)
    try:
        # The model choices, the split and the rules are kept as they are: saving these four settings never
        # changes or drops them (#99, #170).
        overrides.update({k: v for k, v in _stored(path).items() if k in KEPT_KEYS})
        so.save(path, overrides)
    except so.SettingsError as e:
        return _settings_page(request, cfg, form=fields, errors=[f"{e.label}: {e.reason}."], status=500)
    except OSError as e:
        log.warning("web settings file could not be written (%s); nothing was changed", type(e).__name__)
        return _settings_page(request, cfg, form=fields,
                              errors=[i18n._("The settings file could not be written. Nothing was changed.")], status=500)
    request.app.state.cfg = config.with_settings(cfg, overrides)
    request.app.state.market_cache.retain(request.app.state.cfg.market_items)  # a changed row is fetched again (#190)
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
        return _settings_page(request, cfg, errors=[i18n._(CSRF_MESSAGE)], status=400)
    key = fields.get("setting", "")
    if key not in so.KEYS:
        return _settings_page(request, cfg, errors=[i18n._("Unknown setting: nothing was changed.")], status=400)
    path = so.path_for(cfg.data_dir)
    try:
        current = so.read(path) if path.exists() else {}
        current.pop(key, None)
        so.save(path, current)
    except so.SettingsError as e:
        return _settings_page(request, cfg, errors=[f"{e.label}: {e.reason}."], status=500)
    except OSError as e:
        log.warning("web settings file could not be written (%s); nothing was changed", type(e).__name__)
        return _settings_page(request, cfg, errors=[i18n._("The settings file could not be written. Nothing was changed.")],
                              status=500)
    request.app.state.cfg = config.with_settings(cfg, current)
    request.app.state.market_cache.retain(request.app.state.cfg.market_items)  # a changed row is fetched again (#190)
    log.info("web setting reset: %s", key)
    return RedirectResponse("/settings?notice=reset", status_code=303)


def _parse_split(fields: dict) -> tuple[dict | None, list[str]]:
    """The submitted split as one stored value. Each field must be a number; the three must then add up to 100."""
    errors: list[str] = []
    parsed: dict[str, float] = {}
    for name in so.TARGET_NAMES:
        label = i18n._(so.TARGET_LABELS[name])
        try:
            number = so.number_from_text(so.SPLIT_KEY, fields.get(SPLIT_FIELDS[name], ""), i18n._("Target split"))
            parsed[name] = number
        except so.SettingsError as e:
            errors.append(f"{e.label}, {label}: {e.reason}.")
    if errors:
        return None, errors
    try:
        return so.normalise(so.SPLIT_KEY, parsed), []
    except so.SettingsError as e:
        return None, [f"{e.label}: {e.reason}."]


def _parse_rules(fields: dict) -> tuple[dict, list[str]]:
    values: dict = {}
    errors: list[str] = []
    for name, row in so.RULES.items():
        key, label = f"rules.{name}", i18n._(row[0])
        try:
            values[key] = so.normalise(key, so.number_from_text(key, fields.get(name, ""), label))
        except so.SettingsError as e:
            errors.append(f"{e.label}: {e.reason}.")
    return values, errors


async def _save_group(request: Request, group: str):
    """The split form and the rules form (#170): the same steps as the first form. Checked as a whole, so one
    error saves nothing; a value equal to the config.toml value stores nothing; every other stored key is kept."""
    if not pages._authed(request):
        return RedirectResponse("/login", status_code=303)
    form = await request.form()
    fields = {k: v for k, v in form.items() if isinstance(v, str)}
    cfg = request.app.state.cfg
    shown = {"split_form": fields} if group == "split" else {"rules_form": fields}
    if not _csrf_ok(request, fields.get("csrf")):
        return _settings_page(request, cfg, errors=[i18n._(CSRF_MESSAGE)], status=400)
    if group == "split":
        value, errors = _parse_split(fields)
        values = {so.SPLIT_KEY: value} if not errors else {}
    else:
        values, errors = _parse_rules(fields)
    if errors:
        return _settings_page(request, cfg, errors=errors, status=400, **shown)
    base = config.base_settings(cfg)
    path = so.path_for(cfg.data_dir)
    try:
        stored = _stored(path)
        for key, value in values.items():
            if value == base[key]:
                stored.pop(key, None)
            else:
                stored[key] = value
        so.save(path, stored)
    except so.SettingsError as e:
        return _settings_page(request, cfg, errors=[f"{e.label}: {e.reason}."], status=500, **shown)
    except OSError as e:
        log.warning("web settings file could not be written (%s); nothing was changed", type(e).__name__)
        return _settings_page(request, cfg, errors=[i18n._("The settings file could not be written. Nothing was changed.")],
                              status=500, **shown)
    request.app.state.cfg = config.with_settings(cfg, stored)
    log.info("web %s saved: %s", group, ", ".join(sorted(values)))
    return RedirectResponse(f"/settings?notice={group}_saved", status_code=303)


@router.post("/settings/split", response_class=HTMLResponse)
async def split_save(request: Request):
    return await _save_group(request, "split")


@router.post("/settings/rules", response_class=HTMLResponse)
async def rules_save(request: Request):
    return await _save_group(request, "rules")


@router.post("/settings/models", response_class=HTMLResponse)
async def models_save(request: Request):
    """The AI model drop-downs (#99): each value must be in its list. A value equal to the config.toml value stores
    nothing. Other settings in the file are kept. Saving starts no run and makes no AI call."""
    if not pages._authed(request):
        return RedirectResponse("/login", status_code=303)
    form = await request.form()
    fields = {k: v for k, v in form.items() if isinstance(v, str)}
    cfg = request.app.state.cfg
    if not _csrf_ok(request, fields.get("csrf")):
        return _settings_page(request, cfg, errors=[i18n._(CSRF_MESSAGE)], status=400)
    chosen: dict[str, str] = {}
    errors: list[str] = []
    for key in so.MODEL_KEYS:
        value = fields.get(MODEL_FIELDS[key], "")
        if value in _model_options(cfg, key):
            chosen[key] = value
        else:
            errors.append(f"{i18n._(LABELS[key])}: {i18n._('choose one of the models in the list.')}")
    if errors:
        return _settings_page(request, cfg, errors=errors, status=400)
    path = so.path_for(cfg.data_dir)
    base = config.base_settings(cfg)
    try:
        stored = _stored(path)
        for key, value in chosen.items():
            if value == _config_value(cfg, base, key):
                stored.pop(key, None)  # the config.toml value stores nothing
            else:
                stored[key] = value
        so.save(path, stored)
    except so.SettingsError as e:
        return _settings_page(request, cfg, errors=[f"{e.label}: {e.reason}."], status=500)
    except OSError as e:
        log.warning("web settings file could not be written (%s); nothing was changed", type(e).__name__)
        return _settings_page(request, cfg, errors=[i18n._("The settings file could not be written. Nothing was changed.")],
                              status=500)
    request.app.state.cfg = config.with_settings(cfg, stored)
    log.info("web model choice saved: %s", ", ".join(sorted(chosen)))
    return RedirectResponse("/settings?notice=models_saved", status_code=303)
