"""Reading a publication year out of a value that may hold a full date.

Shelf stores a year and nothing finer. Audiobookshelf sends dates, and an
archive exported by an older version holds them. An unusable value is no value
(None), never an error: whether None clears, keeps or refuses is the caller's
decision.

Pure functions, no I/O.
"""

import re
from typing import Any

MIN, MAX = 1, 9999

# `\s` is the same set of characters as `str.isspace()`. Digits are ASCII only,
# because the migration that converts stored dates tests them with SQL's
# `GLOB '[0-9]'` and the two must agree.
_LEADING_YEAR = re.compile(r"\s*([0-9]{4})(?![0-9])")
_SHORT_NUMBER = re.compile(r"[0-9]{1,4}")


def leading_year(text: str) -> int | None:
    """The year `text` starts with, or None: "2016-12-13" -> 2016.

    Four digits after optional whitespace, not followed by a fifth, and not
    "0000".
    """
    match = _LEADING_YEAR.match(text)
    return (int(match.group(1)) or None) if match else None


def parse(value: Any) -> int | None:
    """The year a provider's value names, or None.

    A whole number from 1 to 9999, as a number or as text, is that year. Other
    text is read by `leading_year`. Never raises.
    """
    if isinstance(value, bool):
        return None
    if isinstance(value, str):
        # Four digits at most before int(), which refuses a very long string.
        digits = value.strip()
        if not _SHORT_NUMBER.fullmatch(digits):
            return leading_year(value)
        value = int(digits)
    elif isinstance(value, float):
        if not value.is_integer():  # also False for infinity and NaN
            return None
        value = int(value)
    elif not isinstance(value, int):
        return None
    return value if MIN <= value <= MAX else None
