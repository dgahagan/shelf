"""The piece count of a jigsaw puzzle: what may be stored, how a product name
says it, and the ranges Browse filters by.

Pure: no database and no write. `item_write` calls `parse_pieces` for every
write, so the limits are the same on each path.
"""

import re

from app.i18n import N_

#: The largest puzzles sold have about 60,000 pieces.
MAX_PIECES = 100_000

#: Browse's ranges: value -> (lowest, highest) pieces, both inclusive; None is
#: open-ended. In the order the dropdown shows them.
PIECE_BUCKETS: dict[str, tuple[int | None, int | None]] = {
    "small": (None, 499),
    "medium": (500, 999),
    "large": (1000, 1999),
    "huge": (2000, None),
}

# Each label names its range's own bounds.
PIECE_LABELS = {
    "small": N_("Under 500 pieces"),
    "medium": N_("500–999 pieces"),
    "large": N_("1,000–1,999 pieces"),
    "huge": N_("2,000 or more pieces"),
}

_WHOLE = re.compile(r"[0-9]{1,6}")

# "1000 Piece", "1,000-piece", "300 Large Pieces", "1.000 Teile", "1000-teiliges". A number after "2 x"
# counts one puzzle of a set, so it is no answer (`from_title`).
_IN_TITLE = re.compile(
    r"(?<![\w.,])([0-9]{1,3}(?:[.,][0-9]{3})+|[0-9]{1,6})[\s-]*"
    r"(?:(?:large|big|xl|xxl)\s+)?(?:pieces?|pcs?|teile|teilig\w*|tlg|pièces|piezas|pezzi|pz|stukjes|stuks)\b", re.IGNORECASE)
_OF_A_SET = re.compile(r"[0-9]\s*[x×]\s*$", re.IGNORECASE)


def parse_pieces(value) -> int | None:
    """A piece count as it is stored, or None for a blank one. Raises
    `ValueError` for anything that is not a whole number from 1 to `MAX_PIECES`."""
    if isinstance(value, str):
        value = value.strip()
        if value and not _WHOLE.fullmatch(value):
            raise ValueError(value)
        value = int(value) if value else None
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= MAX_PIECES:
        raise ValueError(value)
    return value


def from_title(title: str | None) -> int | None:
    """The piece count a retail product name states, or None when it states
    none, or more than one."""
    found = set()
    for match in _IN_TITLE.finditer(title or ""):
        if _OF_A_SET.search(title[:match.start()]):
            return None
        found.add(int(re.sub(r"[.,]", "", match.group(1))))
    if len(found) != 1:
        return None
    count = found.pop()
    return count if 1 <= count <= MAX_PIECES else None
