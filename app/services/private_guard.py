"""Keep an API token off private items, at the point where a row is written.

A token may not learn what a private item is, and the scan handler reaches
items by more routes than its barcode. So the refusal does not rest on finding
the item first: inside `refusing_private_writes()`, every connection carries
TEMP triggers that roll back any write to a private item's rows, or to a table
that hangs off one. Reads are the caller's to filter, with `is_private`.

Two items can hold one code, and one of them can be private. A token must then
act on the other, as if the private one were not there: each read that finds an
item by its code passes its rows through `prefer_shared`.
"""

from contextlib import contextmanager
from contextvars import ContextVar

#: None outside a token's write. Inside one, a list that gets a mark for every
#: refused write, so a handler that catches the error cannot hide it.
_refused: ContextVar[list | None] = ContextVar("private_writes_refused", default=None)

# The scan log records that a scan happened; it changes nothing about the item.
_UNGUARDED = frozenset({"scan_log"})


@contextmanager
def refusing_private_writes():
    refused: list = []
    token = _refused.set(refused)
    try:
        yield refused
    finally:
        _refused.reset(token)


def prefer_shared(rows) -> list:
    """`rows` without the private ones, if that leaves any; else all of them.

    Only while a token's write is in scope. A private item alone still comes
    back, so the scan answers "Already in the library" and files no second one.
    Each row needs its `visibility`. The order is kept.
    """
    rows = list(rows)
    if _refused.get() is None:
        return rows
    return [row for row in rows if row["visibility"] != "private"] or rows


def passes_over(row) -> bool:
    """Whether `row` is private and a token's write is in scope, so that any
    other item with the same code comes first."""
    return _refused.get() is not None and row["visibility"] == "private"


def install(conn) -> None:
    """Add the triggers to `conn` while a token's write is in scope."""
    refused = _refused.get()
    if refused is None:
        return

    def mark():
        refused.append(True)

    conn.create_function("shelf_private_refused", 0, mark)
    refuse = "BEGIN SELECT shelf_private_refused(); SELECT RAISE(ROLLBACK, 'private item'); END"

    def private(ref):
        return f"(SELECT visibility FROM items WHERE id = {ref}) = 'private'"

    for op in ("UPDATE", "DELETE"):
        conn.execute(
            f"CREATE TEMP TRIGGER IF NOT EXISTS private_items_{op} BEFORE {op} ON main.items "
            f"WHEN OLD.visibility = 'private' {refuse}")
    # Every table with an `item_id`, so a table added later is covered too.
    tables = [row[0] for row in conn.execute(
        "SELECT m.name FROM sqlite_master m JOIN pragma_table_info(m.name) c "
        "WHERE m.type = 'table' AND c.name = 'item_id'")]
    for table in tables:
        if table in _UNGUARDED:
            continue
        for op, rows in (("INSERT", ("NEW",)), ("UPDATE", ("OLD", "NEW")), ("DELETE", ("OLD",))):
            when = " OR ".join(private(f"{row}.item_id") for row in rows)
            conn.execute(
                f'CREATE TEMP TRIGGER IF NOT EXISTS private_{table}_{op} BEFORE {op} ON main."{table}" '
                f"WHEN {when} {refuse}")


def is_private(item_id: int) -> bool:
    """Whether this item of the current library is private, in Trash or not."""
    from app.database import get_db

    with get_db() as db:
        # Physical: a trashed private item is still private, and no view shows it.
        return db.execute(
            "SELECT 1 FROM items WHERE id = ? AND visibility = 'private' "
            "AND household_id = (SELECT household_id FROM temp._scope)", (item_id,)
        ).fetchone() is not None
