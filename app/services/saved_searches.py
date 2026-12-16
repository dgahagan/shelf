"""Saved searches: the one reader and writer of `saved_searches`.

A saved search is a name for one Browse query. It belongs to one reader in
one library. `query` is a querystring this module builds from the filter
registry, never text the client sent, so opening one is the plain link
`/browse?<query>`.
`tests/test_item_write.py::TestSingleWritePath::test_only_saved_searches_writes_saved_searches`
pins the one writer.

Every read goes through `saved_searches_live`, which shows the connection's
scope user their own rows in the scope library. That is also what makes the
name check exact: the unique key covers the same user and library, so the
view hides no row that could collide. Every write repeats both predicates, so
an id from another reader or library is `GONE`, as a deleted one is.

Every function takes the caller's `db` and opens no connection of its own
(G112), and none logs (G3). `save`, `rename` and `delete` read before they
write: the caller has run `BEGIN IMMEDIATE` first (G18).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from app import browse_filters, household, live_user
from app.services.browse_query import SORT_OPTIONS

MAX_NAME = 60
#: Per reader and library.
MAX_PER_LIBRARY = 50
#: Characters of the stored querystring, so after percent-encoding.
MAX_QUERY = 2000

SAVED = "saved"
DELETED = "deleted"
NAME_EMPTY = "name_empty"
NAME_TOO_LONG = "name_too_long"
NOTHING_TO_SAVE = "nothing_to_save"
QUERY_TOO_LONG = "query_too_long"
NAME_TAKEN = "name_taken"
FULL = "full"
GONE = "gone"

_PANEL_SQL = "SELECT id, name, query FROM saved_searches_live ORDER BY name, id"


@dataclass(frozen=True)
class Result:
    """What a write did. `outcome` is one of the constants above.

    `id` is the row the answer is about: the saved one, or the one a refused
    rename leaves as it was. None for a refused save, a delete and `GONE`.
    """

    outcome: str
    id: int | None = None


def panel(db) -> dict:
    """The scope user's searches here, by name, and the library they are in."""
    return {
        "household_id": household.scope_id(db),
        "rows": [dict(row) for row in db.execute(_PANEL_SQL)],
    }


def canonical_query(values: Mapping[str, str]) -> str | None:
    """The querystring to store for `values`, the registry's filter values.

    None when there is nothing to save: no filter, and the default sort. The
    sort is always written, the default included, because Browse applies the
    device's last sort to an address that names none.
    """
    sort = values.get("sort")
    if sort not in SORT_OPTIONS:
        sort = "newest"
    query = browse_filters.querystring({**values, "sort": sort})
    if query and sort == "newest":
        query += "&sort=newest"
    return query or None


def clean_name(text: str) -> str:
    """`text` trimmed, with each run of whitespace as one space."""
    return " ".join(text.split())


def _name_refusal(name: str) -> str | None:
    if not name:
        return NAME_EMPTY
    if len(name) > MAX_NAME:
        return NAME_TOO_LONG
    return None


def _id_named(db, name: str) -> int | None:
    """The id of the search with this name. The column compares without case."""
    row = db.execute(
        "SELECT id FROM saved_searches_live WHERE name = ?", (name,)
    ).fetchone()
    return row["id"] if row else None


def save(db, name: str, values: Mapping[str, str]) -> Result:
    """Save `values` under `name`. It never replaces a search.

    The caller has refused a conflicting type selection
    (`browse_filters.type_selection_error`).
    """
    live_user.require_live_user(db, household.scope_user(db))
    name = clean_name(name)
    refusal = _name_refusal(name)
    if refusal:
        return Result(refusal)
    query = canonical_query(values)
    if query is None:
        return Result(NOTHING_TO_SAVE)
    if len(query) > MAX_QUERY:
        return Result(QUERY_TOO_LONG)
    if _id_named(db, name) is not None:
        return Result(NAME_TAKEN)
    count = db.execute("SELECT COUNT(*) FROM saved_searches_live").fetchone()[0]
    if count >= MAX_PER_LIBRARY:
        return Result(FULL)
    search_id = db.execute(
        "INSERT INTO saved_searches (household_id, user_id, name, query) "
        f"VALUES ({household.SCOPE_SQL}, {household.SCOPE_USER_SQL}, ?, ?) RETURNING id",
        (name, query),
    ).fetchone()[0]
    return Result(SAVED, search_id)


def _exists(db, search_id: int) -> bool:
    return db.execute(
        "SELECT 1 FROM saved_searches_live WHERE id = ?", (search_id,)
    ).fetchone() is not None


def rename(db, search_id: int, name: str) -> Result:
    """Give the search another name. A change of case alone is allowed."""
    if not _exists(db, search_id):
        return Result(GONE)
    name = clean_name(name)
    refusal = _name_refusal(name)
    if refusal:
        return Result(refusal, search_id)
    if _id_named(db, name) not in (None, search_id):
        return Result(NAME_TAKEN, search_id)
    db.execute(
        "UPDATE saved_searches SET name = ? WHERE id = ? "
        f"AND household_id = {household.SCOPE_SQL} AND user_id = {household.SCOPE_USER_SQL}",
        (name, search_id),
    )
    return Result(SAVED, search_id)


def delete(db, search_id: int) -> Result:
    if not _exists(db, search_id):
        return Result(GONE)
    db.execute(
        "DELETE FROM saved_searches WHERE id = ? "
        f"AND household_id = {household.SCOPE_SQL} AND user_id = {household.SCOPE_USER_SQL}",
        (search_id,),
    )
    return Result(DELETED)
