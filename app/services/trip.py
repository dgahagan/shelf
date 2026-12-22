"""The trip list: which books to pack, one shared list per library.

`items.trip` is NULL (not on the list), `listed` or `packed`. It is a library
fact, as a location is: every owner and member packs from the same list.

The suggestions are the reader's own. They read `items_live`, whose
`reading_status` is the scope user's, and nothing about why a book was
suggested is stored, so the list cannot tell anyone else what they have read.

Every function takes the caller's `db`; the writes expect `BEGIN IMMEDIATE`.
"""

from app.services import series_names
from app.services.item_write import update_items_fields

LISTED, PACKED = "listed", "packed"

#: What goes in a bag: the book family without its digital types.
MEDIA_TYPES = ("book", "comic", "manga")

#: The most books one section of the suggestions shows.
SECTION_MAX = 50

#: The most books one request adds.
ADD_MAX = 3 * SECTION_MAX

_UNREAD = (None, "want_to_read")

#: A book that can be packed: ours, on paper, and at home.
_PACKABLE = (
    "i.owned = 1 AND i.media_type IN ({}) AND NOT EXISTS ("
    "SELECT 1 FROM checkouts_live c WHERE c.item_id = i.id AND c.checked_in IS NULL)"
).format(", ".join(f"'{t}'" for t in MEDIA_TYPES))

_COLUMNS = (
    "i.id, i.title, i.authors, i.media_type, i.cover_path, i.series_name, "
    "i.series_position, i.reading_status, i.trip"
)


def listing(db) -> list[dict]:
    """The packing list in walking order: by place, then title. A book whose
    copies are in two places names both."""
    rows = [dict(r) for r in db.execute(
        f"SELECT {_COLUMNS}, l.name AS location FROM items_live i "
        "LEFT JOIN locations_live l ON l.id = i.location_id "
        "WHERE i.trip IS NOT NULL").fetchall()]
    places: dict[int, list[str]] = {}
    for r in db.execute(
            "SELECT DISTINCT c.item_id, l.name FROM copies_live c "
            "JOIN items_live i ON i.id = c.item_id "
            "JOIN locations_live l ON l.id = c.location_id "
            "WHERE i.trip IS NOT NULL ORDER BY l.name COLLATE NOCASE"):
        places.setdefault(r["item_id"], []).append(r["name"])
    for row in rows:
        row["location"] = ", ".join(places.get(row["id"], [])) or row["location"]
    rows.sort(key=lambda r: (r["location"] is None, (r["location"] or "").casefold(),
                             r["title"].casefold(), r["id"]))
    return rows


def _next_volumes(db) -> set[int]:
    """The next unread volume of each series the reader has started: the first
    unread position after the last one they read or are reading. It may be a
    book the library does not own; then the series suggests nothing."""
    series: dict[str, list] = {}
    for r in db.execute(
            "SELECT id, series_name, series_position, reading_status FROM items_live "
            "WHERE TRIM(COALESCE(series_name, '')) != '' AND series_position IS NOT NULL"):
        series.setdefault(series_names.key(r["series_name"]), []).append(r)
    found: set[int] = set()
    for rows in series.values():
        started = [r["series_position"] for r in rows
                   if r["reading_status"] in ("read", "reading", "paused")]
        if not started:
            continue
        ahead = [r for r in rows if r["series_position"] > max(started)
                 and r["reading_status"] in _UNREAD]
        if ahead:
            place = min(r["series_position"] for r in ahead)
            found.update(r["id"] for r in ahead if r["series_position"] == place)
    return found


def suggestions(db, q: str = "") -> dict[str, dict]:
    """Unread books to choose from, in three sections: `next`, `want`, `other`.

    Each is `{"rows": at most SECTION_MAX, "total": all of them}`. `q` narrows
    them by title, author or series, which is how a book past the limit is
    reached.
    """
    # ponytail: reads every unread book and sorts in Python; push the sections
    # into SQL if a library of tens of thousands makes the page slow.
    like = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
    rows = db.execute(
        f"SELECT {_COLUMNS} FROM items_live i WHERE {_PACKABLE} AND i.trip IS NULL "
        "AND (i.reading_status IS NULL OR i.reading_status = 'want_to_read') "
        "AND (? = '' OR i.title LIKE ? ESCAPE '\\' OR i.authors LIKE ? ESCAPE '\\' "
        "OR i.series_name LIKE ? ESCAPE '\\') "
        "ORDER BY i.created_at DESC, i.id DESC", (q, like, like, like)).fetchall()
    ahead = _next_volumes(db)
    sections: dict[str, list] = {"next": [], "want": [], "other": []}
    for r in rows:
        key = "next" if r["id"] in ahead else "want" if r["reading_status"] else "other"
        sections[key].append(dict(r))
    sections["next"].sort(key=lambda r: r["series_name"].casefold())
    return {k: {"rows": v[:SECTION_MAX], "total": len(v)} for k, v in sections.items()}


def add(db, item_ids: list[int]) -> int:
    """Put books on the list; the count added. An id that cannot be packed, is
    listed already or is not this library's is left alone."""
    marks = ", ".join("?" for _ in item_ids)
    ids = [r["id"] for r in db.execute(
        f"SELECT i.id FROM items_live i WHERE i.id IN ({marks}) "
        f"AND i.trip IS NULL AND {_PACKABLE}", item_ids)]
    return update_items_fields(db, ids, {"trip": LISTED})


def put(db, item_id: int, state: str | None) -> bool:
    """Set a listed book to `listed` or `packed`, or take it off with None.
    False when it is not on the list any more."""
    if db.execute("SELECT 1 FROM items_live WHERE id = ? AND trip IS NOT NULL",
                  (item_id,)).fetchone() is None:
        return False
    update_items_fields(db, [item_id], {"trip": state})
    return True


def clear(db) -> None:
    """Empty the list."""
    update_items_fields(
        db, [r["id"] for r in db.execute("SELECT id FROM items_live WHERE trip IS NOT NULL")],
        {"trip": None})
