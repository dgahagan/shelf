"""The bounded number types for path, form and query parameters (#281).

SQLite stores an INTEGER as a signed 64-bit value. A path id outside that
range can name no row, and binding it raises `OverflowError` at bind time,
which surfaced as a 500. `RowId` bounds the parameter, so FastAPI refuses such
an id before the handler runs, and `app.main`'s `RequestValidationError`
handler answers that refusal with a 404, as for an unknown id.

`tests/test_row_ids.py` holds the pins for the type and its 404 answer, and its
census test (`test_every_int_path_parameter_is_a_row_id`) fails for any route
with an `int` path parameter not annotated `RowId`.

Form and query numbers have the same limit, and a second census. Out of range
is FastAPI's 422, before the handler runs. Which type to use depends on how
the parameter is written:

- `x: FormInt`, `x: FormInt = 14`, and `QueryInt` the same way. Never
  `x: FormInt = Form(14)`.
- `x: StoredInt | None = Form(None)` and `x: list[StoredInt] = Form(...)`.
  Only inside a union or a list: in `x: StoredInt = Form(1)` FastAPI drops
  the limits without an error.
- `FiniteFloat`, which refuses infinity and NaN, inside a union the same way.
- A parameter with a limit of its own spells out both ends:
  `page: Annotated[int, Query(ge=SQLITE_INT_MIN, le=MAX_PAGE)] = 1`.
"""

from typing import Annotated

from annotated_types import Ge, Le
from fastapi import Form, Path, Query
from pydantic import AllowInfNan

SQLITE_INT_MIN = -(2 ** 63)
SQLITE_INT_MAX = 2 ** 63 - 1

RowId = Annotated[int, Path(ge=SQLITE_INT_MIN, le=SQLITE_INT_MAX)]
FormInt = Annotated[int, Form(ge=SQLITE_INT_MIN, le=SQLITE_INT_MAX)]
QueryInt = Annotated[int, Query(ge=SQLITE_INT_MIN, le=SQLITE_INT_MAX)]
StoredInt = Annotated[int, Ge(SQLITE_INT_MIN), Le(SQLITE_INT_MAX)]
FiniteFloat = Annotated[float, AllowInfNan(False)]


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
