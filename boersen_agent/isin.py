"""ISIN checks (#154): the shape (12 characters) and the check digit (the last one)."""
from __future__ import annotations

import re

ISIN_SHAPE = re.compile(r"^[A-Z]{2}[A-Z0-9]{9}[0-9]$")


def looks_like_isin(text: str) -> bool:
    """Right shape only: 2 letters, 9 letters or digits, a digit. The check digit is not tested."""
    return bool(ISIN_SHAPE.match(text.strip().upper()))


def is_valid_isin(text: str) -> bool:
    """Right shape and a correct check digit (Luhn over the letters expanded to two digits)."""
    isin = text.strip().upper()
    if not looks_like_isin(isin):
        return False
    digits = "".join(str(int(c, 36)) for c in isin[:-1])
    total = 0
    for i, ch in enumerate(reversed(digits)):
        d = int(ch)
        if i % 2 == 0:
            d *= 2
            d = d // 10 + d % 10
        total += d
    return (10 - total % 10) % 10 == int(isin[-1])
