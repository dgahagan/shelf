"""The trip list: which books to pack, one shared list per library.

A row of `trip_items` means the item is on its library's list, and `packed`
says whether it is in the bag. It is a library fact, as a location is: every
owner and member packs from the same list. No person, date or reason is stored,
so the list cannot tell anyone what somebody has read. The suggestions are the
reader's own: they read `items_live`, whose `reading_status` is the scope
user's.

This module is the only code that writes `trip_items`;
`tests/test_item_write.py::TestSingleWritePath::test_only_trip_writes_trip_items`
pins that. Reads go through `trip_items_live` and join `items_live`, so an item
in Trash is hidden, and returns with its box when it is restored. `clear` alone
reads no item, so that an old trip never comes back out of the Trash.

Every function takes the caller's `db` and logs nothing (G3); the writes expect
`BEGIN IMMEDIATE`. The Lending and Series switches come in as arguments, because
reading one opens a connection of its own (G112): the caller reads them first.
"""

import json

from app.services import lists, series_list, series_names, series_number

#: What goes in a bag: the book family without its digital types.
MEDIA_TYPES = ("book", "comic", "manga")

#: The most books one section of the suggestions shows.
SECTION_MAX = 50

#: The most books one request adds.
ADD_MAX = 3 * SECTION_MAX

#: The last copy left, and the book may still count as owned (as an eBook, say).
#: `copies_live` hides a copy that left, so this reads the table. A copy in Trash
#: is not one that left: an item with no other copy is an item with none (G86).
_LEFT = (
    "EXISTS (SELECT 1 FROM item_copies d WHERE d.item_id = i.id "
    "AND d.left_on IS NOT NULL AND d.deleted_at IS NULL)"
)

#: A book that can go in the bag: ours, on paper, not lent out and at home. At
#: home is one copy that is not missing, or no copy ever recorded (G86). A loan
#: names an item, not a copy. With Lending off (`:lending` is 0) loans are
#: ignored: nobody could see or end the one that hides the book.
_PACKABLE = (
    "i.owned = 1 AND i.media_type IN ({}) AND (:lending = 0 OR NOT EXISTS ("
    "SELECT 1 FROM checkouts_live o WHERE o.item_id = i.id AND o.checked_in IS NULL)) "
    "AND (EXISTS (SELECT 1 FROM copies_live c WHERE c.item_id = i.id AND c.missing_since IS NULL) "
    "OR NOT (EXISTS (SELECT 1 FROM copies_live c WHERE c.item_id = i.id) OR {}))"
).format(", ".join(f"'{t}'" for t in MEDIA_TYPES), _LEFT)

#: What `series_list.next_volume` reads, and what a suggestion shows.
_COLUMNS = (
    "i.id, i.title, i.authors, i.media_type, i.owned, i.series_name, i.series_position, "
    f"i.series_label, i.reading_status, {lists.WISHLISTED_SQL} AS wishlisted"
)


def name(item) -> str:
    """What to call a book where there is only one line for it: the volumes of a
    series may share one title, and then the number tells them apart."""
    number = series_number.for_row(item)
    if not item["series_name"] or not number:
        return item["title"]
    if item["series_name"].casefold() == item["title"].casefold():
        return f"{item['title']} #{number}"
    return f"{item['title']} ({item['series_name']} #{number})"


def listing(db, *, lending: bool, item_id: int | None = None) -> list[dict]:
    """The packing list in walking order: by place, title and volume. With `item_id`
    only that book's row, or none.

    `location` names every place that has a copy to take. When all copies are
    missing it names where they were, and with no copy at all it is the item's
    own location. `note` says why a listed book cannot be packed: `gone` (an
    item whose type was changed to eBook is no book to pack either), `lent` (to
    `lent_to`) or `missing`, the first that fits. Such a book stays on the
    list, because it may come back before the trip, or be in the bag already.
    """
    only = {"item": item_id}
    copies: dict[int, list] = {}
    for r in db.execute(
            "SELECT c.item_id, c.missing_since, l.name FROM trip_items_live t "
            "JOIN copies_live c ON c.item_id = t.item_id "
            "LEFT JOIN locations_live l ON l.id = c.location_id "
            "WHERE :item IS NULL OR t.item_id = :item ORDER BY l.name COLLATE NOCASE", only):
        copies.setdefault(r["item_id"], []).append(r)
    rows = []
    for r in db.execute(
            "SELECT i.id, i.title, i.authors, i.series_name, i.series_position, i.series_label, "
            f"i.owned, i.media_type, t.packed, l.name AS location, {_LEFT} AS has_left, "
            "(SELECT b.name FROM checkouts_live o JOIN borrowers_live b ON b.id = o.borrower_id "
            "WHERE o.item_id = i.id AND o.checked_in IS NULL LIMIT 1) AS lent_to "
            "FROM trip_items_live t JOIN items_live i ON i.id = t.item_id "
            "LEFT JOIN locations_live l ON l.id = i.location_id "
            "WHERE :item IS NULL OR t.item_id = :item", only):
        row = {**dict(r), "name": name(r)}
        recorded = copies.get(row["id"], [])
        here = [c for c in recorded if c["missing_since"] is None]
        if recorded:
            names = dict.fromkeys(c["name"] for c in here or recorded if c["name"])
            row["location"] = ", ".join(names) or None
        row["note"] = (
            "gone" if not row["owned"] or row["media_type"] not in MEDIA_TYPES or (not recorded and row["has_left"])
            else "lent" if lending and row["lent_to"]
            else "missing" if recorded and not here
            else None)
        rows.append(row)
    rows.sort(key=lambda r: (r["location"] is None, (r["location"] or "").casefold(),
                             r["title"].casefold(),
                             series_number.sort_key(r["series_position"], r["series_label"]), r["id"]))
    return rows


def counts(db) -> dict[str, int]:
    """How many books are on the list, and how many of them are packed."""
    total, packed = db.execute(
        "SELECT COUNT(*), COALESCE(SUM(t.packed), 0) FROM trip_items_live t "
        "JOIN items_live i ON i.id = t.item_id").fetchone()
    return {"total": total, "packed": packed}


def in_trash(db) -> int:
    """How many listed books are in Trash. The list hides them, so the page needs
    the number to say why it is empty. Only owners and members get here, and they
    see private items, so nothing but Trash can hide a listed one."""
    return db.execute(
        "SELECT COUNT(*) FROM trip_items_live t "
        "WHERE NOT EXISTS (SELECT 1 FROM items_live i WHERE i.id = t.item_id)").fetchone()[0]


def _next_volumes(db) -> dict[int, int | None]:
    """What follows the volume the reader is on, in each series they started:
    item id -> the missing number before it, or None. The rule is the Series
    page's (`series_list.next_volume`), over all of a series' items, so a next
    number that is only wished for or an eBook is found here and not skipped."""
    series: dict[str, list[dict]] = {}
    for r in db.execute(
            f"SELECT {_COLUMNS} FROM items_live i "
            "WHERE TRIM(COALESCE(i.series_name, '')) != '' AND i.series_position IS NOT NULL"):
        series.setdefault(series_names.key(r["series_name"]), []).append(dict(r))
    ahead: dict[int, int | None] = {}
    for items in series.values():
        found = series_list.next_volume(items)
        if found:
            ahead.update((i["id"], found["missing"]) for i in found["following"])
    return ahead


#: Every word of the search is in the title, the author or the series, or is the
#: volume number. Without the number, search could not reach the later volumes of
#: a long series whose books share one title, and nothing else gets past
#: SECTION_MAX.
_FOUND = """NOT EXISTS (SELECT 1 FROM json_each(:words) w WHERE NOT COALESCE(
    i.title LIKE json_extract(w.value, '$.like') ESCAPE '\\'
    OR i.authors LIKE json_extract(w.value, '$.like') ESCAPE '\\'
    OR i.series_name LIKE json_extract(w.value, '$.like') ESCAPE '\\'
    OR i.series_label = json_extract(w.value, '$.label') COLLATE NOCASE
    OR i.series_position = json_extract(w.value, '$.number'), 0))"""


def _words(q: str) -> str:
    """The search as `_FOUND` reads it. `%`, `_` and `\\` are plain letters."""
    words = []
    for word in q.split():
        volume = word.removeprefix("#")
        try:
            number, label = series_number.parse(volume)
        except ValueError:
            number, label = None, None
        words.append({
            "like": "%" + word.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%",
            "label": label, "number": None if label else number})
    return json.dumps(words)


#: A book to choose from: it can go in the bag and is not on the list.
_OFFERED = f"FROM items_live i WHERE {_PACKABLE} AND i.id NOT IN (SELECT item_id FROM trip_items_live)"


def chosen(db, ids: list[int], *, lending: bool) -> list[dict]:
    """The books ticked on the page before, in that order, for a search to keep.
    All of them, whatever SECTION_MAX is: one left out would be a tick lost. An id
    that `add` would leave alone is left out."""
    rows = {r["id"]: dict(r) for r in db.execute(
        f"SELECT {_COLUMNS} {_OFFERED} AND i.id IN (SELECT value FROM json_each(:ids))",
        {"ids": json.dumps(ids), "lending": int(lending)})}
    return [rows[i] for i in dict.fromkeys(ids) if i in rows]


def dropped(db, ids: list[int]) -> tuple[list[str], int]:
    """What became of ticked books that `chosen` or `add` left out: the names of
    those still in the library, in tick order, and how many are not. Reads at most
    ADD_MAX."""
    ids = list(dict.fromkeys(ids))[:ADD_MAX]
    # As JSON, because an id can be longer than SQLite's integers (as in `chosen`).
    names = {r["id"]: name(r) for r in db.execute(
        "SELECT id, title, series_name, series_position, series_label FROM items_live "
        "WHERE id IN (SELECT value FROM json_each(?))", (json.dumps(ids),))}
    return [names[i] for i in ids if i in names], len(ids) - len(names)


def suggestions(db, q: str = "", *, lending: bool, series: bool, skip: list[int] = ()) -> dict[str, dict]:
    """Books to choose from that can go in the bag and are not on the list,
    without those of `skip`, which the page shows as `chosen`.

    Without `q`, the unread ones in three sections: `next`, `want` and `other`,
    newest first; no `next` when the Series feature is off. With `q`, one
    section `found`, by title: every such book that fits all its words, read or
    not (`_FOUND`). Each section is `{"rows": at most SECTION_MAX,
    "total": all of them}`.
    """
    # Reads every book that fits and sorts in Python: 153 ms with 20,000 books,
    # on this page only.
    fits = f"{_OFFERED} AND i.id NOT IN (SELECT value FROM json_each(:skip)) "
    asked = {"lending": int(lending), "skip": json.dumps(list(skip))}
    sections: dict[str, list[dict]]
    if q:
        sections = {"found": [dict(r) for r in db.execute(
            f"SELECT {_COLUMNS} {fits} AND {_FOUND} ORDER BY i.title COLLATE NOCASE, i.id",
            {**asked, "words": _words(q)})]}
    else:
        ahead = _next_volumes(db) if series else {}
        sections = {"next": [], "want": [], "other": []} if series else {"want": [], "other": []}
        for r in db.execute(
                f"SELECT {_COLUMNS} {fits}"
                "AND (i.reading_status IS NULL OR i.reading_status = 'want_to_read') "
                "ORDER BY i.created_at DESC, i.id DESC", asked):
            if r["id"] in ahead:
                sections["next"].append({**dict(r), "missing": ahead[r["id"]]})
            else:
                sections["want" if r["reading_status"] else "other"].append(dict(r))
        if series:
            sections["next"].sort(key=lambda r: (r["series_name"].casefold(), r["title"].casefold()))
    return {k: {"rows": v[:SECTION_MAX], "total": len(v)} for k, v in sections.items()}


def add(db, item_ids: list[int], *, lending: bool) -> int:
    """Put books on the list, unpacked. Returns how many of them are on it now.

    An id that cannot go in the bag, or is not this library's, is left alone,
    and so is a book that is listed already, its box included.
    """
    asked = {"ids": json.dumps(item_ids), "lending": int(lending)}
    db.execute(
        "INSERT OR IGNORE INTO trip_items (item_id, household_id) "
        "SELECT i.id, i.household_id FROM items_live i "
        f"WHERE i.id IN (SELECT value FROM json_each(:ids)) AND {_PACKABLE}", asked)
    return db.execute(
        "SELECT COUNT(*) FROM trip_items_live t JOIN items_live i ON i.id = t.item_id "
        "WHERE t.item_id IN (SELECT value FROM json_each(:ids))", asked).fetchone()[0]


def not_listed(db, item_ids: list[int]) -> list[int]:
    """Which of these books are not on the list, in the order given: after `add`,
    the ones it left alone. One in Trash is not on it, its hidden row or not."""
    on = {r[0] for r in db.execute(
        "SELECT t.item_id FROM trip_items_live t JOIN items_live i ON i.id = t.item_id "
        "WHERE t.item_id IN (SELECT value FROM json_each(?))", (json.dumps(item_ids),))}
    return [i for i in dict.fromkeys(item_ids) if i not in on]


def set_packed(db, item_id: int, packed: bool) -> None:
    """Pack or unpack a listed book. One that is not on the list any more is
    not put back on it."""
    db.execute(
        "UPDATE trip_items SET packed = ? WHERE item_id = ? "
        "AND household_id = (SELECT household_id FROM temp._scope)",
        (int(packed), item_id))


def remove(db, item_id: int) -> None:
    """Take a book off the list."""
    db.execute(
        "DELETE FROM trip_items WHERE item_id = ? "
        "AND household_id = (SELECT household_id FROM temp._scope)", (item_id,))


def put_back(db, item_id: int) -> None:
    """Undo `remove`: the book is listed again, unpacked. It need not fit the bag
    now, because it was on the list as it is."""
    db.execute(
        "INSERT OR IGNORE INTO trip_items (item_id, household_id) "
        "SELECT i.id, i.household_id FROM items_live i WHERE i.id = ?", (item_id,))


def clear(db) -> None:
    """Empty the library's list, the rows of items in Trash included."""
    db.execute(
        "DELETE FROM trip_items WHERE household_id = (SELECT household_id FROM temp._scope)")


def reparent(db, keep_id: int, other_id: int) -> None:
    """Move `other_id`'s row onto `keep_id` before a merge deletes it (G208).

    The kept item is listed if either was, and packed if either was. When both
    are listed the move is skipped and the other row goes with its item. Both
    items are the scope's own, as in the merge's other steps.
    """
    db.execute(
        "UPDATE trip_items SET packed = MAX(packed, COALESCE("
        "(SELECT o.packed FROM trip_items_live o WHERE o.item_id = ?), 0)) "
        "WHERE item_id = ? AND household_id = (SELECT household_id FROM temp._scope)",
        (other_id, keep_id))
    db.execute(
        "UPDATE OR IGNORE trip_items SET item_id = ? WHERE item_id = ? "
        "AND household_id = (SELECT household_id FROM temp._scope)",
        (keep_id, other_id))
