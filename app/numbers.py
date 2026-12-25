"""Numbers a person or a client sends as text.

`whole` and `amount` answer `None` for anything they do not accept, and never
raise. The caller handles a blank value first and keeps its own message.
Python's own `int()` and `isdigit()` are not enough: `"²".isdigit()` is true
and `int("²")` raises, `int()` refuses more than 4,300 digits with an error,
and SQLite cannot bind a number wider than 64 bits.
"""

import math
import re

from app.row_ids import SQLITE_INT_MAX, SQLITE_INT_MIN

_WHOLE = re.compile(r"-?[0-9]+")

#: The longest number SQLite holds, with its sign, has 20 characters.
_MAX_CHARS = 20


def whole(raw: str, low: int = SQLITE_INT_MIN, high: int = SQLITE_INT_MAX) -> int | None:
    """`raw` as a whole number from `low` to `high`, or None."""
    raw = raw.strip()
    if len(raw) > _MAX_CHARS or not _WHOLE.fullmatch(raw):
        return None
    value = int(raw)
    return value if low <= value <= high else None


def amount(raw: str) -> float | None:
    """`raw` as a finite number, zero or more, or None.

    A minus sign is refused even on zero: `float` rounds "-1e-500" to -0.0.
    """
    if not raw.isascii() or "_" in raw:
        return None
    try:
        value = float(raw)
    except ValueError:
        return None
    return value if math.isfinite(value) and math.copysign(1, value) > 0 else None
