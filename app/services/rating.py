"""A reader's personal rating: 1-10 half-stars, `7` meaning 3½ stars.

The value lives in `user_item_state.rating` (one of
`household.PERSONAL_ITEM_COLUMNS`), so each reader rates for themselves and
the share page reads NULL. NULL means unrated. Half-star integers are exact;
the conversion to and from stars happens only at the edges — display
(`stars_text`) and importers that carry stars (`from_stars`).

Pure functions, no I/O. `InvalidRating` is defined here rather than in
`item_write`, because `item_write.validate_item_fields` calls `validate` and
re-exports the class beside `InvalidReadingStatus`; the reverse import would
be a cycle.
"""

import math
import re
from typing import Any

from app.services.write_targets import ItemValueError

MIN, MAX = 1, 10

_DIGITS = re.compile(r"^\d{1,2}$", re.ASCII)
_DECIMAL = re.compile(r"^\d+(\.\d+)?$", re.ASCII)


class InvalidRating(ItemValueError):
    code = "invalid_rating"
    field = "rating"


def validate(value: Any) -> int | None:
    """`value` as a half-star count in [MIN, MAX], None to clear, or raise.

    None and a blank string clear. An `int` (never a `bool`, G182) or a
    string of one or two ASCII digits is range-checked. Everything else —
    a float, even `7.0`; `"7.5"`; `True` — raises `InvalidRating`.
    """
    if value is None:
        return None
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        if _DIGITS.match(text):
            value = int(text)
    if type(value) is int and MIN <= value <= MAX:
        return value
    # Unmarked, like InvalidReadingStatus's message.
    raise InvalidRating(f"Invalid rating: {value!r}", value=value)


def from_stars(value: Any) -> int | None:
    """A star rating out of 5, as an importer holds it, to half-stars.

    Accepts a plain decimal only (G131): `"4 stars"` and `"1e1"` are not
    ratings. Zero or less is unrated, and more than 5 is malformed; both
    return None. Rounds half up to the nearest half-star (`4.25` -> 9).
    Never raises: an importer drops a bad rating rather than the record.
    """
    if value is None or isinstance(value, bool):
        return None
    text = str(value).strip()
    if not _DECIMAL.match(text):
        return None
    stars = float(text)
    if stars <= 0 or stars > 5:
        return None
    return max(MIN, min(MAX, math.floor(stars * 2 + 0.5)))


def to_stars(half_stars: int | None) -> float | None:
    """Half-stars to a star rating out of 5, as Hardcover holds it.

    The inverse of `from_stars` over 1-10: `7` -> 3.5. None stays None.
    Never raises on a number; callers pass a validated half-star count.
    """
    if half_stars is None:
        return None
    return half_stars / 2


def stars_text(value: int | None) -> str:
    """Half-stars as display text: `7` -> "3½", `10` -> "5", `1` -> "½"."""
    if value is None:
        return ""
    whole, half = divmod(value, 2)
    if not half:
        return str(whole)
    return f"{whole}½" if whole else "½"


def form_change(value: str | None, original: str | None) -> tuple[bool, str | None]:
    """Whether the edit form's `rating` field should be written, and the value.

    The form renders `original_rating` with the value it showed. An absent
    field, or one equal to `original` (after strip), is dropped, so a stale
    form cannot overwrite a rating set since it was rendered — the same rule
    as `original_visibility`. Validation stays in the funnel.
    """
    if value is None:
        return False, None
    if value.strip() == (original or "").strip():
        return False, None
    return True, value
