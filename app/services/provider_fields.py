"""Read one field of a provider's answer: the value when it has the type the
field should have, otherwise nothing.

The rule for a book from Open Library, Google Books or Hardcover: a title is
required, and any other field of the wrong type is left out. One null or odd
field must not lose the book it belongs to.

None of these raise, whatever the value is. A value is never converted: a
string is not a one-entry list, and "320" is not a number. The one change made
to a text: lone surrogates, which cannot be stored or sent, are dropped.
"""

import math

from app.row_ids import fits_sqlite_int
from app.services.bib_normalize import drop_surrogates


def text(value) -> str | None:
    """A string that is not blank, without lone surrogates, otherwise as it came."""
    if not isinstance(value, str):
        return None
    value = drop_surrogates(value)
    return value if value.strip() else None


def whole(value) -> int | None:
    """A whole number that SQLite can store. `True` is not one."""
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value if fits_sqlite_int(value) else None


def number(value) -> int | float | None:
    """A finite number in the same range, for a series position (a REAL)."""
    if isinstance(value, float):
        return value if math.isfinite(value) and fits_sqlite_int(value) else None
    return whole(value)


def record(value) -> dict:
    """The object itself, or an empty one, so `.get` is always safe."""
    return value if isinstance(value, dict) else {}


def objects(value) -> list[dict]:
    """Every object in a list."""
    return [v for v in value if isinstance(v, dict)] if isinstance(value, list) else []


def texts(value) -> list[str]:
    """Every `text` in a list. A bare string gives none."""
    return [t for v in value if (t := text(v)) is not None] if isinstance(value, list) else []


def first_text(value) -> str | None:
    """The first `text` in a list."""
    return next(iter(texts(value)), None)


def first_whole(value) -> int | None:
    """The first `whole` in a list."""
    if not isinstance(value, list):
        return None
    return next((v for v in value if whole(v) is not None), None)
