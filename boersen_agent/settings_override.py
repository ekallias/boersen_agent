"""The settings the web view may change (#68, #99), kept in web-settings.toml in the data folder.

The file overrides the same settings in config.toml. config.toml itself is never written. Only these keys are
read or written here; an unknown key, or a value that does not check out, makes loading fail and names the file
and the key (never the value of an [ai] key). Without the file, the configuration is exactly what config.toml says.

File layout (TOML, same section names as config.toml):

    [report]
    language = "de"
    conclusion_page = 5          # or "off"

    [brief]
    market_items = [ { label = "DAX", symbol = "^GDAXI", kind = "index" }, ]

    [email]
    daily_format = "html"        # still read so old files load; it has no effect (the daily brief is always HTML)

    [ai]
    model_daily = "claude-sonnet-5-5"   # model for the daily brief
    model_issue = "claude-opus-5-5"     # model for the weekly report

    [strategy.targets]                  # the target split in percent; the three add up to 100 (#170)
    high_risk = 10.0
    stocks = 40.0
    safe = 50.0

    [rules]                             # the nine buy and sell rules of RULES below (#170)
    rs_top_n = 150
    near_stop_pct = 4.0
"""
from __future__ import annotations

import os
import tempfile
import tomllib
from pathlib import Path
from typing import Any

from . import config as _config  # module import: config.py imports this module too
from . import i18n

FILE_NAME = "web-settings.toml"
# The buy and sell rules the web view may change (#170): key -> (label on the page, whole number?, lowest, highest).
# Whole-number rules take integers from `lowest` to `highest`; the others a number above 0 up to `highest`.
RULES = {
    "nine_month_weeks": ("Stop: weeks of the low (9-month rule)", True, 4, 104),
    "rs_months": ("Relative strength: months of the median", True, 1, 36),
    "rs_top_n": ("Buy only from the strongest N (RS rank)", True, 1, 1000),
    "candidate_top_n": ("New ideas: top RS stocks to look at", True, 1, 200),
    "max_new_candidates": ("New ideas: at most", True, 1, 50),
    "kuv_normal_max": ("Price/sales (KUV) up to", False, 0, 50),
    "kbv_fair_max": ("Price/book (KBV) up to (financials)", False, 0, 50),
    "near_stop_pct": ("Warn when within this % of the stop", False, 0, 50),
    "no_new_high_weeks": ("Review after weeks without a new high", True, 1, 260),
}
RULE_KEYS = tuple(f"rules.{name}" for name in RULES)
SPLIT_KEY = "strategy.targets"
TARGET_NAMES = ("high_risk", "stocks", "safe")  # the same names and order as config.DEFAULT_STRATEGY_TARGETS
TARGET_LABELS = {"high_risk": "High risk", "stocks": "Stocks", "safe": "Safe"}
KEYS = ("report.language", "brief.market_items", "email.daily_format", "report.conclusion_page",
        "ai.model_daily", "ai.model_issue", SPLIT_KEY, *RULE_KEYS)
SHOWN_KEYS = ("report.language", "brief.market_items", "report.conclusion_page", "ai.model_daily", "ai.model_issue",
              SPLIT_KEY, *RULE_KEYS)
MODEL_KEYS = ("ai.model_daily", "ai.model_issue")
MODEL_LABELS = {"ai.model_daily": "Model for the daily brief", "ai.model_issue": "Model for the weekly report"}
MAX_MODEL = 100
SECTIONS = ("report", "brief", "email", "ai", "strategy", "rules")
SPLIT_SUM_TOLERANCE = 0.01  # as in config.load
LANGUAGES = ("en", "de")
DAILY_FORMATS = ("pdf", "html")
MAX_MARKET_ITEMS = 6
MAX_LABEL = 40
MAX_SYMBOL = 30
OFF = "off"  # stored form of "conclusion_page = off"


def _t(text: str, **values) -> str:
    """The message in the report language (i18n), with its values filled in. English stays as written here."""
    text = i18n._(text)
    return text.format(**values) if values else text


class SettingsError(ValueError):
    """A value or a key that does not check out. `label` is the field as the web form names it.
    Both are already in the report language when the error is raised (the web view's language, per request)."""

    def __init__(self, key: str, reason: str, label: str | None = None):
        self.key = key
        self.reason = reason
        self.label = label or key
        super().__init__(f"{key}: {reason}")


def path_for(data_dir: str | Path) -> Path:
    return Path(data_dir) / FILE_NAME


def effective(key: str, stored: Any):
    """The value the rest of the agent uses: conclusion_page "off" means None, as in config.toml."""
    if key == "report.conclusion_page":
        return None if stored == OFF else stored
    return stored


def normalise(key: str, value: Any, *, skip_blank: bool = False):
    """The stored form of one setting. Raises SettingsError with a reason naming the field."""
    if key == "report.language":
        return _choice(key, value, LANGUAGES, "Report language")
    if key == "email.daily_format":
        return _choice(key, value, DAILY_FORMATS, "Daily brief e-mail format")
    if key == "report.conclusion_page":
        return _conclusion_page(key, value)
    if key == "brief.market_items":
        return _market_items(key, value, skip_blank=skip_blank)
    if key in MODEL_KEYS:
        return _model(key, value)
    if key == SPLIT_KEY:
        return _split(key, value)
    if key in RULE_KEYS:
        return _rule(key, value)
    raise SettingsError(key, _t("unknown setting"))


def _is_number(value: Any) -> bool:
    """A real number: int or float, never a bool, never NaN or infinity."""
    return isinstance(value, (int, float)) and not isinstance(value, bool) and value == value \
        and value not in (float("inf"), float("-inf"))


def _split(key: str, value: Any) -> dict[str, float]:
    """The target split as floats: exactly high_risk, stocks and safe, each 0 or more, adding up to 100."""
    label = _t("Target split")
    if not isinstance(value, dict):
        raise SettingsError(key, _t("must be a table with high_risk, stocks and safe"), label)
    unknown = sorted(set(value) - set(TARGET_NAMES))
    if unknown:
        raise SettingsError(key, _t("unknown target {names}", names=", ".join(unknown)), label)
    out: dict[str, float] = {}
    for name in TARGET_NAMES:
        if name not in value:
            raise SettingsError(key, _t("{name} is missing", name=_t(TARGET_LABELS[name])), label)
        if not _is_number(value[name]) or value[name] < 0:
            raise SettingsError(key, _t("{name} must be a number, 0 or more", name=_t(TARGET_LABELS[name])), label)
        out[name] = float(value[name])
    total = sum(out.values())
    if abs(total - 100) > SPLIT_SUM_TOLERANCE:
        raise SettingsError(key, _t("the three must add up to 100 (they add up to {total})", total=f"{total:g}"), label)
    return out


def _rule(key: str, value: Any):
    """One buy or sell rule, checked against the allowed range of RULES (a guard rail against a nonsense value)."""
    name = key.split(".", 1)[1]
    label, whole, low, high = RULES[name]
    label = _t(label)
    if whole:
        if not isinstance(value, int) or isinstance(value, bool) or not low <= value <= high:
            raise SettingsError(key, _t("must be a whole number from {low} to {high}, not {value}", low=low, high=high,
                                        value=_shown(value)), label)
        return value
    if not _is_number(value) or not 0 < value <= high:
        raise SettingsError(key, _t("must be a number above 0, up to {high}, not {value}", high=high,
                                    value=_shown(value)), label)
    return float(value)


def number_from_text(key: str, text: Any, label: str):
    """A form field as a number (a decimal comma is fine). Empty or not a number is an error naming the field.
    Whole-number rules take digits only. Range checks are left to normalise."""
    raw = text.strip() if isinstance(text, str) else ""
    if not raw:
        raise SettingsError(key, _t("must not be empty"), label)
    name = key.split(".", 1)[1] if key.startswith("rules.") else None
    if name is not None and RULES[name][1]:
        if not (raw.isascii() and raw.isdigit()):
            raise SettingsError(key, _t("must be a whole number, not {value}", value=_shown(raw)), label)
        return int(raw)
    try:
        number = float(raw.replace(",", "."))
    except ValueError:
        raise SettingsError(key, _t("must be a number, not {value}", value=_shown(raw)), label) from None
    if not _is_number(number):
        raise SettingsError(key, _t("must be a number, not {value}", value=_shown(raw)), label)
    return number


def _model(key: str, value: Any) -> str:
    """A stored model name: non-empty text, at most 100 characters, no control characters. It need not be in
    the web view's list, so a later edit of config.toml cannot stop a run. The value is never echoed."""
    text = value.strip() if isinstance(value, str) else ""
    if not text or len(text) > MAX_MODEL or _has_control(text):
        raise SettingsError(key, _t("must be a model name of 1 to {max} characters", max=MAX_MODEL),
                            _t(MODEL_LABELS[key]))
    return text


def _shown(value: Any) -> str:
    text = repr(value)
    return text if len(text) <= 40 else text[:37] + "..."


def _choice(key: str, value: Any, choices: tuple, label: str) -> str:
    text = value.strip().lower() if isinstance(value, str) else None
    if text not in choices:
        raise SettingsError(key, _t("must be {choices}, not {value}", choices=" or ".join(choices),
                                    value=_shown(value)), _t(label))
    return text


def _conclusion_page(key: str, value: Any):
    label = _t("Conclusion page")
    if isinstance(value, bool):
        raise SettingsError(key, _t('must be a page number from 1, or "off"'), label)
    if isinstance(value, int) and value >= 1:
        return value
    if isinstance(value, str):
        text = value.strip().lower()
        if text == OFF:
            return OFF
        if text.isascii() and text.isdigit() and int(text) >= 1:
            return int(text)
    raise SettingsError(key, _t('must be a whole page number from 1, or "off", not {value}', value=_shown(value)),
                        label)


def _market_items(key: str, rows: Any, *, skip_blank: bool) -> list[dict]:
    if not isinstance(rows, list):
        raise SettingsError(key, _t("must be a list of items with label, symbol and kind"), _t("Market items"))
    items: list[dict] = []
    for n, row in enumerate(rows, 1):
        where = _t("Market item {n}", n=n)
        if not isinstance(row, dict):
            raise SettingsError(key, _t("item {n} must have label, symbol and kind", n=n), where)
        unknown = set(row) - {"label", "symbol", "kind"}
        if unknown:
            raise SettingsError(key, _t("item {n} has unknown keys {keys}", n=n, keys=sorted(unknown)), where)
        parts = {p: "" if row.get(p) is None else str(row.get(p)).strip() for p in ("label", "symbol", "kind")}
        # A browser always submits a kind (the select's first option by default), so a row is blank
        # when its label and symbol are empty, whatever its kind says.
        if skip_blank and not parts["label"] and not parts["symbol"]:
            continue
        if not parts["label"] or len(parts["label"]) > MAX_LABEL or _has_control(parts["label"]):
            raise SettingsError(key, _t("item {n}: label must be 1 to {max} characters", n=n, max=MAX_LABEL),
                                _t("Market item {n} label", n=n))
        if (not parts["symbol"] or len(parts["symbol"]) > MAX_SYMBOL or _has_control(parts["symbol"])
                or any(ch.isspace() for ch in parts["symbol"])):
            raise SettingsError(key, _t("item {n}: symbol must be 1 to {max} characters, no spaces", n=n,
                                        max=MAX_SYMBOL), _t("Market item {n} symbol", n=n))
        if parts["kind"] not in _config.MARKET_KINDS:
            raise SettingsError(key, _t("item {n}: kind must be one of {kinds}", n=n,
                                        kinds=", ".join(sorted(_config.MARKET_KINDS))), _t("Market item {n} kind", n=n))
        items.append(parts)
    if not 1 <= len(items) <= MAX_MARKET_ITEMS:
        raise SettingsError(key, _t("needs 1 to {max} items, not {count}", max=MAX_MARKET_ITEMS, count=len(items)),
                            _t("Market items"))
    return items


def _has_control(text: str) -> bool:
    return any(ord(ch) < 32 or ord(ch) == 127 for ch in text)


def read(path: Path) -> dict[str, Any]:
    """The stored values in the file, checked. Errors name the file (by name) and the key."""
    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as e:
        raise SettingsError(FILE_NAME, _t("is not valid TOML ({error})", error=e)) from e
    out: dict[str, Any] = {}
    for section, table in raw.items():
        if section not in SECTIONS:
            raise SettingsError(f"{section}", _t("unknown key in {file}: [{section}]", file=FILE_NAME,
                                                  section=section))
        if not isinstance(table, dict):
            raise SettingsError(section, _t("[{section}] must be a table", section=section))
        for name, value in table.items():
            key = f"{section}.{name}"
            if key not in KEYS:
                raise SettingsError(key, _t("unknown key in {file}", file=FILE_NAME))
            try:
                out[key] = normalise(key, value)
            except SettingsError as e:
                raise SettingsError(key, _t("invalid value in {file}: {reason}", file=FILE_NAME,
                                            reason=e.reason)) from e
    return out


def render(values: dict[str, Any]) -> str:
    lines = ["# Written by the web view (Settings). It overrides these settings in config.toml,",
             "# which is not changed. Reset a setting in the web view to go back to config.toml.", ""]
    for section in SECTIONS:
        pairs = [(key.split(".", 1)[1], values[key]) for key in KEYS if key in values and key.startswith(section + ".")]
        if not pairs:
            continue
        if section == "strategy":  # the split is a table of its own: [strategy.targets]
            lines.append("[strategy.targets]")
            lines.extend(f"{n} = {float(values[SPLIT_KEY][n])!r}" for n in TARGET_NAMES)
            lines.append("")
            continue
        lines.append(f"[{section}]")
        for name, value in pairs:
            if name == "market_items":
                rows = ",\n".join(f"  {{ label = {_toml_str(i['label'])}, symbol = {_toml_str(i['symbol'])}, "
                                  f"kind = {_toml_str(i['kind'])} }}" for i in value)
                lines.append(f"market_items = [\n{rows},\n]")
            elif isinstance(value, int):
                lines.append(f"{name} = {value}")
            elif isinstance(value, float):
                lines.append(f"{name} = {value!r}")
            else:
                lines.append(f"{name} = {_toml_str(value)}")
        lines.append("")
    return "\n".join(lines)


def _toml_str(text: str) -> str:
    """A TOML basic string. JSON escapes are valid TOML escapes, so json.dumps does the quoting."""
    import json
    return json.dumps(text, ensure_ascii=False)


def save(path: Path, values: dict[str, Any]) -> None:
    """Replaces the file in one step (write to a temporary file in the same folder, then rename).
    No values: the file is removed, which is the same as having no file."""
    if not values:
        path.unlink(missing_ok=True)
        return
    text = render(values)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except FileNotFoundError:
            pass
        raise
