"""Trading days for the Frankfurt exchange (Xetra) and the stale-data rule (#81).

A trading day is a Monday to Friday that is not one of the Xetra closing days: 1 January, Good Friday, Easter
Monday, 1 May, 24, 25, 26 and 31 December. Pure functions, no package: Easter is computed (Gregorian algorithm).
"""
from __future__ import annotations

from datetime import date, timedelta

# Days after the run date that must have passed before the figures count as old.
STALE_AFTER_TRADING_DAYS = 2


def easter_sunday(year: int) -> date:
    """Gregorian Easter Sunday (the anonymous Gregorian algorithm, Meeus/Jones/Butcher)."""
    a = year % 19
    b, c = divmod(year, 100)
    d, e = divmod(b, 4)
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    month, day = divmod(h + l - 7 * m + 114, 31)
    return date(year, month, day + 1)


def xetra_closing_days(year: int) -> frozenset[date]:
    """The Xetra closing days of a year that fall on any weekday."""
    easter = easter_sunday(year)
    return frozenset({
        date(year, 1, 1),
        easter - timedelta(days=2),  # Good Friday
        easter + timedelta(days=1),  # Easter Monday
        date(year, 5, 1),
        date(year, 12, 24),
        date(year, 12, 25),
        date(year, 12, 26),
        date(year, 12, 31),
    })


def is_trading_day(day: date) -> bool:
    return day.weekday() < 5 and day not in xetra_closing_days(day.year)


def trading_days_after(run_day: date, today: date) -> int:
    """Trading days after the run date, up to and including today. 0 when today is not after the run date."""
    count = 0
    day = run_day + timedelta(days=1)
    while day <= today:
        if is_trading_day(day):
            count += 1
        day += timedelta(days=1)
    return count


def stale_days(run_day: date, today: date) -> int | None:
    """Calendar days since the run when the run is older than one trading day, else None.

    Friday's run: no notice on Monday (one trading day after it), a notice from Tuesday on.
    """
    if trading_days_after(run_day, today) < STALE_AFTER_TRADING_DAYS:
        return None
    return (today - run_day).days
