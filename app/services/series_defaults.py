"""The tags and the default location of a series, and what a book gets when it
joins one (#342).

A series can have tags. A book that **joins** the series gets them at that
moment, and from then on they are ordinary tags of the book: taking a tag off
the series changes no book, and taking one off a book changes no series.

A series can also have one **default location**, `series_meta.default_location_id`.
A book that joins, or that is bought while it is in the series, gets it only when
it has none (`give_location` has the whole rule), and nothing moves when the default changes. `routers/series.py` writes the
column, beside the other columns of that row; this module reads it, clears it for
an emptied series, and takes it from an archive.

**Joining** means that a write leaves the book in the series and it was not in
it before, by `series_names.key`. The same name again, another case, other
outer spaces or only another number is no join, and neither is a restore from
Trash. The three write funnels in `item_write` ask here, and so does the rename
of a series, which is a raw `UPDATE`.

This module owns `series_tags`. A series has no id, so the key is its name, as
in `series_meta`; every write stores it without outer spaces. The one statement
elsewhere is in `tags.delete_tag`.

Every function takes the caller's connection and runs in its transaction, so
the item and what it gets commit together (G118). Nothing here logs (G3).
"""

from app import household
from app.features import feature_enabled
from app.services import locations, series_names, tags

# How a write says who it is (`joins=` on the three funnels).
#: A sync, an import or an add. It leaves out a tag that a person removed from
#: this book. The default, so a new writer cannot bring such a tag back.
AUTO = "auto"
#: Audiobookshelf, Komga, Kavita or RomM. Like `AUTO`, and no location: what they send
#: is a file, and a location would give it a physical copy.
SYNC = "sync"
#: A person put the book in the series: it gets every tag.
BY_HAND = "by_hand"
#: Not a join, whatever changed: the record brings its own tags.
NOT_A_JOIN = "not_a_join"

# A book of these types, or one that such a server created, is a file. It gets no
# location whoever puts it in the series, because a location makes a copy.
FILE_TYPES = ("ebook", "digital_music")
FILE_SOURCES = ("audiobookshelf", "komga", "kavita", "romm")

# The stored name is trimmed already, so this is an equality on the primary
# key and not `series_names.MATCH_SQL`, whose TRIM() would skip the index. The
# parameter is `series_names.key(name)`.
_MATCH = "series_name = ? COLLATE NOCASE"
# The items of a series. Those names can carry outer spaces.
_IN_SERIES = series_names.MATCH_SQL.format(col="series_name")


def tags_of(db, name: str) -> list:
    """The tags of series `name`: rows with `id` and `name`, sorted by name."""
    return db.execute(
        "SELECT t.id, t.name FROM series_tags_live st JOIN tags_live t ON t.id = st.tag_id "
        f"WHERE st.{_MATCH} ORDER BY t.name COLLATE NOCASE",
        (series_names.key(name),),
    ).fetchall()


def add_tag(db, name: str, tag_name: str) -> None:
    """Give series `name` one tag, making the tag if it is new. No book changes.
    `tag_name` is already normalised (`tags.normalize_tag`)."""
    db.execute(
        "INSERT OR IGNORE INTO series_tags (household_id, series_name, tag_id) VALUES (?, ?, ?)",
        (household.scope_id(db), name.strip(" "), tags.get_or_create_tag(db, tag_name)),
    )


def remove_tag(db, name: str, tag_id: int) -> bool:
    """Take one tag off series `name`, and return whether it had it. No book
    changes. A tag that nothing uses any more is deleted."""
    cursor = db.execute(
        f"DELETE FROM series_tags WHERE {_MATCH} AND tag_id = ? "
        f"AND household_id = {household.SCOPE_SQL}",
        (series_names.key(name), tag_id),
    )
    tags.gc_orphans(db, [tag_id])
    return cursor.rowcount > 0


def default_location(db, name: str) -> int | None:
    """The id of the default location of series `name`, or None.

    By the key of the table, not `MATCH_SQL`: every write of the column folds a
    padded row into the clean one first, so only a clean row can hold it.
    """
    row = db.execute(
        "SELECT l.id FROM series_meta_live m JOIN locations_live l ON l.id = m.default_location_id "
        "WHERE m.name = ? COLLATE NOCASE",
        (series_names.key(name),),
    ).fetchone()
    return row["id"] if row else None


def series_by_location(db) -> dict[int, list[str]]:
    """The series that have each location as their default, by location id. A
    series is named only when this connection sees an item of it."""
    found: dict[int, list[str]] = {}
    for row in db.execute(
        "SELECT m.name, m.default_location_id AS location_id FROM series_meta_live m "
        "WHERE m.default_location_id IS NOT NULL ORDER BY m.name COLLATE NOCASE"
    ).fetchall():
        if has_books(db, row["name"]):
            found.setdefault(row["location_id"], []).append(row["name"])
    return found


def give_location(db, item_ids) -> None:
    """Give each of `item_ids` the default location of the series it is in now.

    Only a live, owned book with no location, on itself or on a copy of it, and
    never a file (`FILE_TYPES`, `FILE_SOURCES`). Through the item funnel, which
    makes the first copy in the usual way. That call names no `series_name`, so
    it does not come back here (G96).
    """
    ids = list(item_ids)
    marks = ", ".join("?" for _ in ids)
    rows = db.execute(
        "SELECT i.id, l.id AS location_id FROM items_live i "
        "JOIN series_meta_live m ON m.name = TRIM(i.series_name) COLLATE NOCASE "
        "JOIN locations_live l ON l.id = m.default_location_id "
        f"WHERE i.id IN ({marks}) AND i.owned = 1 AND i.location_id IS NULL "
        f"AND i.media_type NOT IN ({', '.join('?' for _ in FILE_TYPES)}) "
        f"AND COALESCE(i.source, '') NOT IN ({', '.join('?' for _ in FILE_SOURCES)}) "
        "AND NOT EXISTS (SELECT 1 FROM copies_live c "
        "WHERE c.item_id = i.id AND c.location_id IS NOT NULL)",
        [*ids, *FILE_TYPES, *FILE_SOURCES],
    ).fetchall()
    if not rows or not feature_enabled("series"):
        return
    from app.services import item_write  # deferred: it imports this module
    for row in rows:
        item_write.update_item_fields(db, row["id"], {"location_id": row["location_id"]})


def bought(db, item_ids, joins: str, *, shelf_named: bool = False) -> None:
    """Give the items that just became owned the location of their series. As a
    wish they could get none. `joins` and `shelf_named` are as in `joined`."""
    if item_ids and joins not in (SYNC, NOT_A_JOIN) and not shelf_named:
        give_location(db, item_ids)


def _tags_for_joining(db, name, joins: str) -> list[int]:
    """The ids of the tags a book gets that joins series `name` in this way.

    None while Series is turned off: nobody could see or change them then. The
    flag is asked last, so a series with no tags costs one indexed lookup.
    """
    if joins == NOT_A_JOIN or not isinstance(name, str) or not series_names.key(name):
        return []
    ids = [row["id"] for row in tags_of(db, name)]
    return ids if ids and feature_enabled("series") else []


def joining(db, name, item_ids, joins: str) -> list[int]:
    """Which of `item_ids` are not in series `name` yet. Ask **before** the
    write, which cannot say what it overwrote (G217), and hand the answer to
    `joined` after it. Empty when there is nothing to give.

    The physical table: a bulk edit and a rename write books in Trash too, and
    restoring one later is not a join, so it gets its tags now.
    """
    ids = list(item_ids)
    if not ids or joins == NOT_A_JOIN or not isinstance(name, str) or not (
            _tags_for_joining(db, name, joins) or default_location(db, name)):
        return []
    marks = ", ".join("?" for _ in ids)
    return [row["id"] for row in db.execute(
        f"SELECT id FROM items WHERE id IN ({marks}) AND household_id = {household.SCOPE_SQL} "
        f"AND NOT COALESCE({_IN_SERIES}, 0)",
        [*ids, series_names.key(name)],
    ).fetchall()]


def joined(db, name, item_ids, joins: str, *, shelf_named: bool = False) -> None:
    """Give the books that just joined series `name` its tags and its location.

    `item_ids` is `joining`'s answer, or a row that was just inserted. `AUTO`
    and `SYNC` leave out a tag that a person removed from that book
    (`item_tags_removed`). `shelf_named` says that an update wrote `location_id`
    itself: a save that clears the shelf means it, so no location is given.
    """
    ids = list(item_ids)
    if not ids or joins == NOT_A_JOIN or not isinstance(name, str) or not series_names.key(name):
        return
    skip = (" WHERE NOT EXISTS (SELECT 1 FROM item_tags_removed "
            "WHERE item_id = ?1 AND tag_id = ?2)" if joins in (AUTO, SYNC) else "")
    db.executemany(
        f"INSERT OR IGNORE INTO item_tags (item_id, tag_id) SELECT ?1, ?2{skip}",
        [(item_id, tag_id) for tag_id in _tags_for_joining(db, name, joins) for item_id in ids],
    )
    if joins != SYNC and not shelf_named:
        give_location(db, ids)


def renaming(db, name: str, new_name: str) -> list[int]:
    """The items that join `new_name` when series `name` is renamed to it. Call
    it before the items move, hand the answer to `joined`, `BY_HAND`, after that,
    and then call `take_over_tags`.

    Onto a free name, nobody joins and everything moves along. Onto a series that
    has books the two merge, by the rule of the synopsis: what the target has
    wins, and the books that arrive get it. What only the source has moves over
    **after** `joined`, so no book is touched by it. The items are read
    physically, as `joining` does and for its reason.
    """
    gc(db, new_name)  # what an emptied series left behind is nobody's
    if not tags_of(db, new_name) and not default_location(db, new_name):
        return []
    return [row["id"] for row in db.execute(
        f"SELECT id FROM items WHERE {_IN_SERIES} AND household_id = {household.SCOPE_SQL}",
        (series_names.key(name),),
    ).fetchall()]


def take_over_tags(db, name: str, new_name: str) -> None:
    """Move the tags of series `name` to `new_name`, unless that has its own."""
    if tags_of(db, new_name):
        return
    db.execute(
        f"UPDATE series_tags SET series_name = ? WHERE {_MATCH} "
        f"AND household_id = {household.SCOPE_SQL}",
        (new_name.strip(" "), series_names.key(name)),
    )


def gc(db, name: str) -> None:
    """Drop the tags and the default location of series `name` once no item is in
    it, and each tag that nothing else uses. An item in Trash still counts: it
    can come back.

    `database.gc_orphaned_series_meta` calls this, so every path that takes the
    last book out by hand does. A sync does not; they then stay stored, and
    work again if the series comes back.
    """
    tag_ids = [row["id"] for row in tags_of(db, name)]
    if not (tag_ids or default_location(db, name)) or db.execute(
        f"SELECT 1 FROM items WHERE {_IN_SERIES} AND household_id = {household.SCOPE_SQL} LIMIT 1",
        (series_names.key(name),),
    ).fetchone():
        return
    db.execute(
        f"DELETE FROM series_tags WHERE {_MATCH} AND household_id = {household.SCOPE_SQL}",
        (series_names.key(name),),
    )
    db.execute(
        "UPDATE series_meta SET default_location_id = NULL WHERE name = ? COLLATE NOCASE "
        f"AND household_id = {household.SCOPE_SQL}",
        (series_names.key(name),),
    )
    tags.gc_orphans(db, tag_ids)


# --- the series' own page ---

#: A live book of the series, and a tag of the series it does not have. Two
#: parameters, both the key of the name.
_LACKING = (
    f"FROM items_live i JOIN series_tags_live st ON st.{_MATCH} "
    f"WHERE {series_names.MATCH_SQL.format(col='i.series_name')} AND NOT EXISTS "
    "(SELECT 1 FROM item_tags it WHERE it.item_id = i.id AND it.tag_id = st.tag_id)"
)


def has_books(db, name: str) -> bool:
    """Whether a live item is in series `name`. Its page exists only then."""
    return db.execute(
        f"SELECT 1 FROM items_live WHERE {_IN_SERIES} LIMIT 1", (series_names.key(name),)
    ).fetchone() is not None


def lacking(db, name: str) -> int:
    """How many live books of the series lack at least one of its tags."""
    key = series_names.key(name)
    return db.execute(f"SELECT COUNT(DISTINCT i.id) {_LACKING}", (key, key)).fetchone()[0]


def give_to_all(db, name: str) -> int:
    """Give every live book of the series its tags, and return how many books
    changed. A person asked for all books, so this also adds a tag that was
    taken off one of them."""
    changed = lacking(db, name)
    key = series_names.key(name)
    db.execute(f"INSERT OR IGNORE INTO item_tags (item_id, tag_id) SELECT i.id, st.tag_id {_LACKING}",
               (key, key))
    return changed


def for_page(db, name: str) -> dict:
    """What `fragments/series_tags.html` shows. The template leaves out the
    count, the suggestions and the location for a viewer."""
    return {"tags": tags_of(db, name), "lacking": lacking(db, name),
            "suggestions": tags.get_all_tags(db),
            "default_location_id": default_location(db, name),
            "locations": db.execute(
                "SELECT id, name FROM locations_live ORDER BY sort_order, name").fetchall()}


# --- the portable archive ---

def with_tags(db, entries: list[dict]) -> list[dict]:
    """The archive's `series` entries, each with its `tags`: a list of names. A
    series that has tags and no entry gets one with just its name and tags."""
    found: dict[str, tuple[str, list[str]]] = {}
    for row in db.execute(
        "SELECT st.series_name, t.name FROM series_tags_live st JOIN tags_live t ON t.id = st.tag_id "
        "ORDER BY st.series_name COLLATE NOCASE, t.name COLLATE NOCASE"
    ).fetchall():
        found.setdefault(series_names.key(row["series_name"]), (row["series_name"], []))[1].append(row["name"])
    out = [{**entry, "tags": found.pop(series_names.key(entry["name"]), ("", []))[1]}
           for entry in entries]
    return out + [{"name": name, "tags": names} for name, names in found.values()]


def tags_to_import(db, entry: dict) -> list[str]:
    """The tag names an import takes from one archived series: none when the
    series has tags of its own here. Anything that is not a list of names is
    ignored, because an error would stop the whole import. The preview and the
    import both ask here, and neither tags a book by it."""
    name, names = entry.get("name"), entry.get("tags")
    if not isinstance(name, str) or not name.strip() or not isinstance(names, list):
        return []
    if tags_of(db, name.strip()):
        return []
    return [n.strip() for n in names if isinstance(n, str) and n.strip()]


def import_tags(db, entry: dict, get_tag_id) -> None:
    """Store what `tags_to_import` answers. `get_tag_id` is the import's own
    get-or-create, so a new tag keeps the scope the archive gave it."""
    for tag_id in [get_tag_id(n) for n in tags_to_import(db, entry)]:
        db.execute(
            "INSERT OR IGNORE INTO series_tags (household_id, series_name, tag_id) VALUES (?, ?, ?)",
            (household.scope_id(db), entry["name"].strip(), tag_id),
        )


def location_to_import(db, entry: dict, tree: set[str]) -> str | None:
    """The path of the default location an import takes from one archived series,
    or None: when the series has one here, or when the path is no location of the
    archive (`tree`, the names of its list) or of this library."""
    name, path = entry.get("name"), entry.get("default_location")
    if not isinstance(name, str) or not name.strip() or not isinstance(path, str):
        return None
    path = path.strip()
    if default_location(db, name.strip()):
        return None
    return path if path in tree or (path and locations.find_by_path(db, path)) else None


def locations_to_import(db, library: dict) -> set[str]:
    """Every location the archived series need. The preview and the import both
    take them out of what only items name, so both make them for the series, also
    when no item of the archive is written (G194)."""
    tree = {node["name"] for node in library["locations"]}
    return {path for entry in library.get("series") or [] if isinstance(entry, dict)
            and (path := location_to_import(db, entry, tree))}


def import_location(db, entry: dict, tree: set[str], get_location_id) -> None:
    """Store what `location_to_import` answers, on the `series_meta` row the
    import has made or found. No book moves by it."""
    path = location_to_import(db, entry, tree)
    if path:
        db.execute(
            "UPDATE series_meta SET default_location_id = ? WHERE name = ? COLLATE NOCASE "
            f"AND household_id = {household.SCOPE_SQL}",
            (get_location_id(path), entry["name"].strip()),
        )
