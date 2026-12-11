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
    daily_format = "html"        # or "pdf"

    [ai]
    model_daily = "claude-sonnet-5-5"   # model for the daily brief
    model_issue = "claude-opus-5-5"     # model for the weekly report
"""
from __future__ import annotations

import os
import tempfile
import tomllib
from pathlib import Path
from typing import Any

from . import config as _config  # module import: config.py imports this module too

FILE_NAME = "web-settings.toml"
KEYS = ("report.language", "brief.market_items", "email.daily_format", "report.conclusion_page",
        "ai.model_daily", "ai.model_issue")
MODEL_KEYS = ("ai.model_daily", "ai.model_issue")
MODEL_LABELS = {"ai.model_daily": "Model for the daily brief", "ai.model_issue": "Model for the weekly report"}
MAX_MODEL = 100
SECTIONS = ("report", "brief", "email", "ai")
LANGUAGES = ("en", "de")
DAILY_FORMATS = ("pdf", "html")
MAX_MARKET_ITEMS = 6
MAX_LABEL = 40
MAX_SYMBOL = 30
OFF = "off"  # stored form of "conclusion_page = off"


class SettingsError(ValueError):
    """A value or a key that does not check out. `label` is the field as the web form names it."""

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
    raise SettingsError(key, "unknown setting")


def _model(key: str, value: Any) -> str:
    """A stored model name: non-empty text, at most 100 characters, no control characters. It need not be in
    the web view's list, so a later edit of config.toml cannot stop a run. The value is never echoed."""
    text = value.strip() if isinstance(value, str) else ""
    if not text or len(text) > MAX_MODEL or _has_control(text):
        raise SettingsError(key, f"must be a model name of 1 to {MAX_MODEL} characters", MODEL_LABELS[key])
    return text


def _shown(value: Any) -> str:
    text = repr(value)
    return text if len(text) <= 40 else text[:37] + "..."


def _choice(key: str, value: Any, choices: tuple, label: str) -> str:
    text = value.strip().lower() if isinstance(value, str) else None
    if text not in choices:
        raise SettingsError(key, f"must be {' or '.join(choices)}, not {_shown(value)}", label)
    return text


def _conclusion_page(key: str, value: Any):
    label = "Conclusion page"
    if isinstance(value, bool):
        raise SettingsError(key, "must be a page number from 1, or \"off\"", label)
    if isinstance(value, int) and value >= 1:
        return value
    if isinstance(value, str):
        text = value.strip().lower()
        if text == OFF:
            return OFF
        if text.isascii() and text.isdigit() and int(text) >= 1:
            return int(text)
    raise SettingsError(key, f"must be a whole page number from 1, or \"off\", not {_shown(value)}", label)


def _market_items(key: str, rows: Any, *, skip_blank: bool) -> list[dict]:
    if not isinstance(rows, list):
        raise SettingsError(key, "must be a list of items with label, symbol and kind", "Market items")
    items: list[dict] = []
    for n, row in enumerate(rows, 1):
        where = f"Market item {n}"
        if not isinstance(row, dict):
            raise SettingsError(key, f"item {n} must have label, symbol and kind", where)
        unknown = set(row) - {"label", "symbol", "kind"}
        if unknown:
            raise SettingsError(key, f"item {n} has unknown keys {sorted(unknown)}", where)
        parts = {p: "" if row.get(p) is None else str(row.get(p)).strip() for p in ("label", "symbol", "kind")}
        # A browser always submits a kind (the select's first option by default), so a row is blank
        # when its label and symbol are empty, whatever its kind says.
        if skip_blank and not parts["label"] and not parts["symbol"]:
            continue
        if not parts["label"] or len(parts["label"]) > MAX_LABEL or _has_control(parts["label"]):
            raise SettingsError(key, f"item {n}: label must be 1 to {MAX_LABEL} characters", f"{where} label")
        if (not parts["symbol"] or len(parts["symbol"]) > MAX_SYMBOL or _has_control(parts["symbol"])
                or any(ch.isspace() for ch in parts["symbol"])):
            raise SettingsError(key, f"item {n}: symbol must be 1 to {MAX_SYMBOL} characters, no spaces",
                                f"{where} symbol")
        if parts["kind"] not in _config.MARKET_KINDS:
            raise SettingsError(key, f"item {n}: kind must be one of {', '.join(sorted(_config.MARKET_KINDS))}",
                                f"{where} kind")
        items.append(parts)
    if not 1 <= len(items) <= MAX_MARKET_ITEMS:
        raise SettingsError(key, f"needs 1 to {MAX_MARKET_ITEMS} items, not {len(items)}", "Market items")
    return items


def _has_control(text: str) -> bool:
    return any(ord(ch) < 32 or ord(ch) == 127 for ch in text)


def read(path: Path) -> dict[str, Any]:
    """The stored values in the file, checked. Errors name the file (by name) and the key."""
    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as e:
        raise SettingsError(FILE_NAME, f"is not valid TOML ({e})") from e
    out: dict[str, Any] = {}
    for section, table in raw.items():
        if section not in SECTIONS:
            raise SettingsError(f"{section}", f"unknown key in {FILE_NAME}: [{section}]")
        if not isinstance(table, dict):
            raise SettingsError(section, f"[{section}] must be a table")
        for name, value in table.items():
            key = f"{section}.{name}"
            if key not in KEYS:
                raise SettingsError(key, f"unknown key in {FILE_NAME}")
            try:
                out[key] = normalise(key, value)
            except SettingsError as e:
                raise SettingsError(key, f"invalid value in {FILE_NAME}: {e.reason}") from e
    return out


def render(values: dict[str, Any]) -> str:
    lines = ["# Written by the web view (Settings). It overrides these settings in config.toml,",
             "# which is not changed. Reset a setting in the web view to go back to config.toml.", ""]
    for section in SECTIONS:
        pairs = [(key.split(".", 1)[1], values[key]) for key in KEYS if key in values and key.startswith(section + ".")]
        if not pairs:
            continue
        lines.append(f"[{section}]")
        for name, value in pairs:
            if name == "market_items":
                rows = ",\n".join(f"  {{ label = {_toml_str(i['label'])}, symbol = {_toml_str(i['symbol'])}, "
                                  f"kind = {_toml_str(i['kind'])} }}" for i in value)
                lines.append(f"market_items = [\n{rows},\n]")
            elif isinstance(value, int):
                lines.append(f"{name} = {value}")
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
