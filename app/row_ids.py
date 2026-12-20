"""The bounded path-id type (#281).

SQLite stores an INTEGER as a signed 64-bit value. A path id outside that
range can name no row, and binding it raises `OverflowError` at bind time,
which surfaced as a 500. `RowId` bounds the parameter, so FastAPI refuses such
an id before the handler runs, and `app.main`'s `RequestValidationError`
handler answers that refusal with a 404, as for an unknown id.

`tests/test_row_ids.py` holds the pins for the type and its 404 answer, and its
census test (`test_every_int_path_parameter_is_a_row_id`) fails for any route
with an `int` path parameter not annotated `RowId`.
"""

from typing import Annotated

from fastapi import Path

SQLITE_INT_MIN = -(2 ** 63)
SQLITE_INT_MAX = 2 ** 63 - 1

RowId = Annotated[int, Path(ge=SQLITE_INT_MIN, le=SQLITE_INT_MAX)]


def fits_sqlite_int(n: int) -> bool:
    """Whether `n` fits SQLite's signed 64-bit INTEGER."""
    return SQLITE_INT_MIN <= n <= SQLITE_INT_MAX


def id_list(raw, limit: int) -> list[int] | None:
    """`raw` as a list of row ids, or None when it is not one.

    A body-supplied list gets the strictness a path id gets from `RowId`: at
    most `limit` long, every member an `int` (a JSON `true` is not item 1,
    G182) above zero and inside SQLite's range. An empty list is a list; the
    caller decides what it means.
    """
    if not isinstance(raw, list) or len(raw) > limit:
        return None
    for i in raw:
        if not (isinstance(i, int) and not isinstance(i, bool)
                and 0 < i and fits_sqlite_int(i)):
            return None
    return raw
