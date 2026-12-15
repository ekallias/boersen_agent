"""One set of display formats for the HTML pages of the web view (issue #74).

Follows the report language setting (report.language, read per request): English as in the examples below, and
German (1.234,56 EUR, 35,9 %, 10.12.2026, Donnerstag, 10. Dezember 2026) when the setting is de. Stored times show
as stored (no time-zone change). A missing value shows a muted en dash; zero shows as zero. The JSON API and the
report, brief, PDF and e-mail do not use this module (they keep i18n.num).

    money          1,234.56 EUR          money_rounded   1,235 EUR (figure strips only)
    pct            35.9 %                signed_pct      +1.2 %, −0.3 %, 0.0 % (zero has no sign)
    number         1,234.56              date_short      10 Dec 2026
    date_time      10 Dec 2026, 11:23    date_long       Thursday, 10 December 2026
    label          High risk (from high_risk)    signal  Positive, Negative, Neutral
"""
from __future__ import annotations

import math
import re
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal, localcontext

from markupsafe import Markup

from .. import i18n

MINUS = "−"        # true minus sign, not a hyphen
THIN_SPACE = " "   # thin space between the number and %
MISSING_HTML = Markup('<span class="muted">–</span>')   # en dash, muted

MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
          "November", "December")
WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
MONTHS_DE = ("Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August", "September", "Oktober",
             "November", "Dezember")
WEEKDAYS_DE = ("Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag")
SIGNALS = {1: "Positive", -1: "Negative", 0: "Neutral"}
ISO_DATE = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")


def _absent(value) -> bool:
    if value is None:
        return True
    if isinstance(value, str):
        return value.strip() == ""
    if isinstance(value, float):
        return not math.isfinite(value)
    return False


def _quantized(value, nd: int) -> Decimal:
    """The value rounded half-up to nd decimals (1.005 gives 1.01 as a person expects, not a binary artefact)."""
    with localcontext() as ctx:
        ctx.prec = 80
        return Decimal(repr(float(value))).quantize(Decimal(1).scaleb(-nd), rounding=ROUND_HALF_UP)


def _text(d: Decimal, nd: int) -> str:
    if d == 0:
        d = abs(d)  # no minus sign on zero, also not on -0.00 after rounding
    body = f"{abs(d):,.{nd}f}"
    if i18n.is_de():  # German: 1.234,56 (the comma is the decimal mark, the dot groups thousands)
        body = body.replace(",", "\x00").replace(".", ",").replace("\x00", ".")
    return MINUS + body if d < 0 else body


def _thin() -> str:
    """The gap before % : a thin space in English, a plain space in German (as in the reports)."""
    return " " if i18n.is_de() else THIN_SPACE


# ---------------------------------------------------------------- numbers, money, percent
def number(value, nd: int = 2):
    """1234.5 -> 1,234.50 (nd=2). Thousands separated by commas; a negative value gets a true minus."""
    if _absent(value):
        return MISSING_HTML
    return _text(_quantized(value, nd), nd)


def money(value):
    """1234.5 -> 1,234.50 EUR."""
    if _absent(value):
        return MISSING_HTML
    return f"{_text(_quantized(value, 2), 2)} EUR"


def money_rounded(value):
    """1234.5 -> 1,235 EUR. For figure strips only; tables and text use money."""
    if _absent(value):
        return MISSING_HTML
    return f"{_text(_quantized(value, 0), 0)} EUR"


def pct(value, nd: int = 1):
    """35.85 -> 35.9 %. The % sign follows a thin space."""
    if _absent(value):
        return MISSING_HTML
    return f"{_text(_quantized(value, nd), nd)}{_thin()}%"


def signed_pct(value, nd: int = 1):
    """A change: +1.2 %, −0.3 %. Zero has no sign: 0.0 %."""
    if _absent(value):
        return MISSING_HTML
    d = _quantized(value, nd)
    return f"{'+' if d > 0 else ''}{_text(d, nd)}{_thin()}%"


def signed_money_rounded(value):
    """A change in value, whole euros: +150 EUR, −12 EUR. Zero has no sign: 0 EUR. Figure strips only."""
    if _absent(value):
        return MISSING_HTML
    d = _quantized(value, 0)
    return f"{'+' if d > 0 else ''}{_text(d, 0)} EUR"


# Distance to the stop, in percent above the stop. Under "near" the row is red and says Near; from "near" up to
# and including "caution" it is amber; above "caution" it is plain. One place for the Overview and Positions.
STOP_DISTANCE_PCT = {"near": 5.0, "caution": 10.0}


def stop_zone(value):
    """3.2 -> "near", 7.5 -> "caution", 12.0 -> None, missing -> None (no tone without a distance)."""
    if _absent(value):
        return None
    d = float(value)
    if d < STOP_DISTANCE_PCT["near"]:
        return "near"
    if d <= STOP_DISTANCE_PCT["caution"]:
        return "caution"
    return None


def breach_state(value):
    """The distance from a broken low as the attention row words it (#197): "below" when it shows as negative,
    "above" when it shows as positive, "at" when it rounds to 0.0, None when unknown. Rounded as `pct` rounds."""
    if _absent(value):
        return None
    d = _quantized(value, 1)
    return "below" if d < 0 else "above" if d > 0 else "at"


def signed_pts(value, nd: int = 1):
    """A difference between two percentages (a weight change): +20.0 pts, −3.0 pts. Zero has no sign."""
    if _absent(value):
        return MISSING_HTML
    d = _quantized(value, nd)
    return f"{'+' if d > 0 else ''}{_text(d, nd)} {i18n._('pts')}"


# ---------------------------------------------------------------- dates and times
def _as_datetime(value) -> datetime | None:
    if isinstance(value, datetime):
        return value
    if isinstance(value, date):
        return datetime(value.year, value.month, value.day)
    try:
        return datetime.fromisoformat(str(value).strip())  # keeps the stored wall-clock time
    except ValueError:
        return None


def _date_only(value) -> bool:
    """A plain date (a date object or a 'YYYY-MM-DD' string): it has no time to show."""
    if isinstance(value, datetime):
        return False
    if isinstance(value, date):
        return True
    return isinstance(value, str) and len(value.strip()) <= 10


def date_short(value):
    """2026-12-10 -> 10 Dec 2026 (German: 10.12.2026)."""
    if _absent(value):
        return MISSING_HTML
    parsed = _as_datetime(value)
    if parsed is None:
        return str(value)
    if i18n.is_de():
        return f"{parsed.day:02d}.{parsed.month:02d}.{parsed.year}"
    return f"{parsed.day} {MONTHS[parsed.month - 1][:3]} {parsed.year}"


def date_time(value):
    """2026-12-10T11:23:00+01:00 -> 10 Dec 2026, 11:23 (German: 10.12.2026, 11:23; the stored time, as stored)."""
    if _absent(value):
        return MISSING_HTML
    if _date_only(value):
        return date_short(value)
    parsed = _as_datetime(value)
    if parsed is None:
        return str(value)
    return f"{date_short(parsed)}, {parsed:%H:%M}"


def date_long(value):
    """2026-12-10 -> Thursday, 10 December 2026 (German: Donnerstag, 10. Dezember 2026)."""
    if _absent(value):
        return MISSING_HTML
    parsed = _as_datetime(value)
    if parsed is None:
        return str(value)
    if i18n.is_de():
        return f"{WEEKDAYS_DE[parsed.weekday()]}, {parsed.day}. {MONTHS_DE[parsed.month - 1]} {parsed.year}"
    return f"{WEEKDAYS[parsed.weekday()]}, {parsed.day} {MONTHS[parsed.month - 1]} {parsed.year}"


def dates_in_text(value):
    """Generated text that carries ISO dates (a note, a rule reason): each 2026-12-10 becomes 10 Dec 2026.
    Free text written by a run (AI rationale, headlines, questions, captions) is not passed through here."""
    if _absent(value):
        return MISSING_HTML
    return ISO_DATE.sub(_short_match, str(value))


def _short_match(m) -> str:
    return date_short(f"{m.group(1)}-{m.group(2)}-{m.group(3)}")


# ---------------------------------------------------------------- labels and codes
def label(value):
    """high_risk -> High risk; stock -> Stock. Only the first letter is capitalised."""
    if _absent(value):
        return MISSING_HTML
    text = str(value).replace("_", " ").strip()
    text = text[:1].upper() + text[1:]
    return i18n._(text)


ASSET_CLASS_DE = {"stock": "Aktie", "fund": "Fonds", "bond": "Anleihe", "cash": "Cash"}


def asset_class(value):
    """An asset class of a holding: stock -> Stock (Aktie in German; the global 'Stock' word is Wertpapier)."""
    if _absent(value):
        return MISSING_HTML
    if i18n.is_de() and str(value) in ASSET_CLASS_DE:
        return ASSET_CLASS_DE[str(value)]
    return label(value)


def action_word(value):
    """A rule or AI call code (SELL, REDUCE ...) as the page shows it: VERKAUFEN, REDUZIEREN in German."""
    if _absent(value):
        return MISSING_HTML
    return i18n.action(str(value))


def scope_label(value):
    """A run scope as stored: daily or issue:<key>. German: Tagesbrief, Ausgabe <key>; English stays as stored."""
    if _absent(value):
        return MISSING_HTML
    text = str(value)
    if not i18n.is_de():
        return text
    if text == "daily":
        return i18n._("Daily brief")
    if text.startswith("issue:"):
        return f"{i18n._('Issue')} {text[len('issue:'):]}"
    return text


def note(value):
    """A generated note of the Positions page (English in the JSON API): its German text in the German view."""
    if _absent(value):
        return MISSING_HTML
    return i18n.note(str(value))


def signal(value):
    """The market signal of a regime row: +1 Positive, -1 Negative, 0 Neutral, None missing."""
    if value is None:
        return MISSING_HTML
    code = int(value)
    return i18n._(SIGNALS[code]) if code in SIGNALS else str(value)


def plain(value):
    """Text as stored; a missing or empty value shows the muted dash."""
    if _absent(value):
        return MISSING_HTML
    return str(value)


FILTERS = {
    "number": number, "money": money, "money_rounded": money_rounded, "pct": pct, "signed_pct": signed_pct, "signed_pts": signed_pts,
    "signed_money_rounded": signed_money_rounded, "stop_zone": stop_zone, "breach_state": breach_state,
    "date_short": date_short, "date_time": date_time, "date_long": date_long, "dates_in_text": dates_in_text,
    "label": label, "signal": signal, "plain": plain, "asset_class": asset_class, "action_word": action_word,
    "scope_label": scope_label, "note": note,
}


def install(env) -> None:
    """Register every format as a Jinja filter, so templates write {{ value | money }}."""
    env.filters.update(FILTERS)
