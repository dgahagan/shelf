"""Where a sign-in returns to: one short word in `next`, never an address.

The word is `start` for /start and `location-<id>` for /location/<id>. Both
directions live here so the two patterns cannot drift, and both results are
built from the matched digits, never from what the request sent (G138).
Whether the id exists is not looked up: the sign-in page must say the same for
every number.
"""

import re

from app import row_ids, start_page

# [0-9], not \d, which takes other scripts' digits. Always used with fullmatch:
# `$` would accept a trailing newline.
_ID = r"([1-9][0-9]{0,18})"
_LOCATION_PATH = re.compile("/location/" + _ID)
_LOCATION_WORD = re.compile("location-" + _ID)


def _location_id(pattern: re.Pattern, value: str) -> int | None:
    match = pattern.fullmatch(value)
    if match is None:
        return None
    number = int(match.group(1))
    return number if number <= row_ids.SQLITE_INT_MAX else None


def word_for(path: str) -> str | None:
    """The word for a decoded request path, or None for a bare /login."""
    if path == start_page.PATH:
        return "start"
    number = _location_id(_LOCATION_PATH, path)
    return None if number is None else f"location-{number}"


def landing(word: str) -> str | None:
    """The path a word stands for, or None for anything else."""
    if word == "start":
        return start_page.PATH
    number = _location_id(_LOCATION_WORD, word)
    return None if number is None else f"/location/{number}"
