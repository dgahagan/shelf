"""The series number: a numeric key plus the text the user typed (#206).

`items.series_position` (REAL) is the number every reader computes with: gap
finding, the Hardcover position fallback, series progress. `items.series_label`
(TEXT) holds what the user typed — `3.10`, `44a`, `3.6-8` — and only when that
differs from the number's own rendering, so `3` stores no label.

The invariant: a label is shown only while its leading number still equals
`series_position`. A writer that never sees the label (Hardcover, Audnexus,
ABS, Komga, Google Books, the reading-import parsers) may overwrite the number
freely; the old label then stops matching and the display falls back to the
number. No writer needs a clear-the-label step, so none can forget one.

Ordering is natural, segment by segment: 3.9 < 3.10, 44 < 44a < 44b, and
1 < 1.5 < 2. Accepted cost (Dan, 2026-11-28): 2.25 sorts after 2.5.

An omnibus holds several volumes: the label `8, 15, 19` or `1-3` names them all
(#354). `volumes` is the one reader of such a list. The book still sorts and
shows as one, at its first number.
"""

from __future__ import annotations

import math
import re
import struct
from functools import lru_cache
from typing import Any

LABEL_MAX = 32
#: A longer range is more likely two years or two other numbers than an omnibus.
RANGE_MAX = 100

_LEADING = re.compile(r"^(-?\d+(?:\.\d+)?)(.*)$", re.DOTALL)
_RUNS = re.compile(r"\d+|\D+")
_NUMBER = re.compile(r"[0-9]+(?:\.[0-9]+)?")
_RANGE = re.compile(r"([0-9]+)\s*[-–]\s*([0-9]+)")
_TIGHT_COMMA = re.compile(r",(?!\s)")
_SEPARATOR = re.compile(r"\s*[,;&+]\s*")


def render(position: float) -> str:
    """The number as the templates always showed it: 3.0 -> "3", 2.25 -> "2.25"."""
    p = float(position)
    return str(int(p)) if p.is_integer() else str(p)


def parse(text: str | None) -> tuple[float | None, str | None]:
    """User text -> (position, label). Raises ValueError on anything without a
    leading number, a non-finite number, or a label over LABEL_MAX."""
    raw = (text or "").strip()
    if not raw:
        return None, None
    match = _LEADING.match(raw)
    if not match:
        raise ValueError(f"series number {raw!r} does not start with a number")
    position = float(match.group(1))
    if not math.isfinite(position):
        raise ValueError(f"series number {raw!r} is not finite")
    if len(raw) > LABEL_MAX:
        raise ValueError(f"series number {raw!r} is longer than {LABEL_MAX} characters")
    label = None if raw == render(position) else raw
    return position, label


def _number(position: Any) -> float | None:
    """The stored position as a number. An old row can hold text in the REAL
    column; that counts as no number instead of breaking the page, also when
    `float()` would read it ("inf", non-ASCII digits)."""
    return float(position) if isinstance(position, (int, float)) else None


def display(position: float | None, label: str | None) -> str | None:
    """What to show: the label while it still matches the number, else the number."""
    position = _number(position)
    if position is None:
        return None
    if label:
        try:
            matches = parse(label)[0] == position
        except ValueError:
            matches = False
        if matches:
            return label
    return render(position)


def _listed(text: str) -> list[tuple[float, str | None]]:
    """The volumes a label lists, each as `parse` reads it, or [] when the text
    is not clearly a list. `3,5` is 3.5 in much of Europe, so a comma without a
    space separates only when all separators are such commas and there are three
    parts or more. A range runs up between two whole numbers."""
    if _TIGHT_COMMA.search(text):
        parts = text.split(",")
        if len(parts) < 3:
            return []
    else:
        parts = _SEPARATOR.split(text)
    found: list[tuple[float, str | None]] = []
    for part in parts:
        if _NUMBER.fullmatch(part):
            found.append(parse(part))
        elif (ends := _RANGE.fullmatch(part)) and 0 < int(ends[2]) - int(ends[1]) < RANGE_MAX:
            found.extend((float(n), None) for n in range(int(ends[1]), int(ends[2]) + 1))
        else:
            return []
    return found


def places(position: float | None, label: str | None) -> list[tuple[tuple, float]]:
    """(sort key, number) of every volume the book holds, its own number first.
    One pair for a book that is no omnibus, none for a book without a number."""
    position = _number(position)
    if position is None:
        return []
    listed = _listed(label.strip()) if label and display(position, label) == label else []
    if len(listed) < 2:
        return [(sort_key(position, label), position)]
    return list(dict.fromkeys((sort_key(n, text), n) for n, text in listed))


def volumes(position: float | None, label: str | None) -> list[float]:
    """The numbers a book holds: `8, 15, 19` -> 8, 15 and 19, `1-3` -> 1, 2 and 3.
    Every other text (`44a`, `3,5`, `3.6-8`), and a label that no longer matches
    the number, holds the one number. Both arguments are required: a SELECT that
    forgets `series_label` must fail and not count an omnibus as one volume."""
    return list(dict.fromkeys(n for _, n in places(position, label)))


def _token(run: str) -> tuple:
    return (0, int(run)) if run.isdecimal() else (1, run.casefold())


def sort_key(position: float | None, label: str | None) -> tuple:
    """Natural order over the displayed text; None last, negatives first by value."""
    position = _number(position)
    if position is None:
        return (True,)
    text = display(position, label) or ""
    if position < 0:
        return (False, position, ())
    return (False, 0, tuple(_token(r) for r in _RUNS.findall(text)))


def _token_text(token: tuple) -> str:
    kind, value = token
    if kind:
        # "!" closes the run and is below every hex digit, so "a" sorts before
        # "ab" whatever follows it. Hex, because a label can hold any character,
        # also one below the mark.
        return f"1{value.encode('utf-8').hex()}!"
    digits = str(value)
    return f"0{len(digits):03d}{digits}"


# Pure, so it needs no reset (G13). Browse calls it once for each row.
@lru_cache(maxsize=4096)
def sort_text(position: float | None, label: str | None) -> str:
    """`sort_key` as a text whose binary order is the same, for SQL ORDER BY."""
    key = sort_key(position, label)
    if key[0]:
        return "2"
    if key[1] < 0:
        # Inverted IEEE-754 bits: hex order is then the order of negative values.
        bits = struct.unpack(">Q", struct.pack(">d", key[1]))[0]
        return f"0{bits ^ 0xFFFFFFFFFFFFFFFF:016x}"
    return "1" + "".join(_token_text(t) for t in key[2])


def _get(row: Any, key: str) -> Any:
    try:
        return row[key]
    except (KeyError, IndexError):
        return None


def for_row(row: Any) -> str:
    """The Jinja filter: a dict or sqlite3.Row -> display text, "" when unset.
    A row from a SELECT without `series_label` degrades to the number."""
    return display(_get(row, "series_position"), _get(row, "series_label")) or ""
