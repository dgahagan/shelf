"""Merge one item row into another (#86).

``merge_into`` is the whole merge of one pair: it checks the values to copy,
settles shelf and ownership, moves the children, deletes the merged-away row
and writes the copied values. ``copy_cover`` then brings the cover file over,
once, after the last pair. The merge route owns the request, the transaction
and the wording of a refusal. The boot step that retires the
``kids_book`` type calls only ``reparent_children``: it runs with no user, on
rows that may be trashed, and raises ownership itself.

``items`` has five child tables declared ``ON DELETE CASCADE``. Deleting the
merged row therefore destroys its loan history, tags, cross-format links and
physical copies unless each one is re-pointed at the kept row first. Only
``scan_log`` and the reading history ever were, so a merge looked like it worked
and silently took the rest with it.

``item_copies`` became a casualty after the issue was written: first-class
physical copies shipped in 0.36.0, and that table carries acquisition price,
provenance, condition and copy barcode — the least reconstructible data in
Shelf.

Re-pointing is not a plain UPDATE for most of them. Each child table has its
own conflict rule, and getting one wrong raises ``IntegrityError`` mid-merge:

- ``item_tags`` is keyed on (item_id, tag_id), so a tag both rows carry
  collides.
- ``item_links`` is unique on (item_a_id, item_b_id), needs both columns
  re-pointed, and collapses into a self-link when the two rows were linked to
  each other.
- ``item_copies`` is unique on (item_id, copy_number) and has a partial unique
  index allowing one primary copy per item, so copies must be renumbered and
  at most one primary may survive.
- ``checkouts`` has no uniqueness constraint and is the only plain UPDATE.
- ``borrow_requests`` allows one pending request per (item, requester), so a
  requester pending on both rows collides; the two collapse into one.
- ``list_items`` is keyed on (list_id, item_id), so a list both rows are on
  collides — and it carries one rule the others do not, because ownership
  and wanting are mutually exclusive. ``app.services.lists.reparent`` holds
  both; the move lives there because that module is the one write path for
  the table.
"""

from dataclasses import dataclass
import json

from app import household, i18n
from app.services import (borrow_requests, borrowings, covers, fill_sessions, gifts, item_contents, item_copies, item_write,
                          kavita_records, komga_records, lists, periodical_records, player_limits, reading, romm_records,
                          series_defaults, series_names, trip,
                          up_next)
from app.services.isbn import canonical_isbn_pair

FILL = "fill"          # take the other row's value when the kept row has none
JOIN = "join"          # keep both texts
RULED = "ruled"        # has a rule of its own, named beside the column
PERSONAL = "personal"  # each reader's, moved by `_reparent_state`
KEPT = "kept"          # the kept row's value stands, for the reason beside it

# A record from one of these is a file, whatever its type says.
_FILE_SOURCES = (*series_defaults.FILE_SOURCES, "audible_import")


@dataclass(frozen=True)
class Group:
    """Columns that describe one thing, so they are filled together or not at all."""
    name: str


# What a merge does with every column of `items`. A new column fails
# tests/test_item_merge.py until it is given a rule here.
MERGE_RULES = {
    "subtitle": FILL,
    "authors": FILL,
    "publisher": FILL,
    "publish_year": FILL,
    "page_count": FILL,
    "description": FILL,
    "narrator": FILL,
    "isbn": FILL,
    "asin": FILL,
    "disc_format": FILL,
    "manual_value": FILL,
    "language": FILL,
    "original_title": FILL,
    "upc": FILL,
    "platform": FILL,
    "duration_mins": FILL,
    "min_players": FILL,
    "max_players": FILL,
    "min_age": FILL,
    "piece_count": FILL,
    "bgg_id": FILL,

    # Typed by a person, and nothing can fetch it again.
    "notes": JOIN,

    # A note under another release's state would be wrong.
    "digitization": Group("digitization"),
    "digitization_note": Group("digitization"),
    # A number means nothing in another series (`_series_fill`).
    "series_name": Group("series"),
    "series_position": Group("series"),
    "series_label": Group("series"),
    # An id is only good in the library, or for the book, it came with.
    "abs_id": Group("audiobookshelf"),
    "abs_library_id": Group("audiobookshelf"),
    "hardcover_book_id": Group("hardcover"),
    "hardcover_edition_id": Group("hardcover"),
    # Not written by `merge_fill`: the path names a file kept under the item's
    # own id, so it is good only once `copy_cover` has copied that file.
    "cover_path": Group("cover"),
    "cover_edition_isbn": Group("cover"),
    "cover_edition_language": Group("cover"),

    "visibility": RULED,   # `merge_fill`: private wins
    "owned": RULED,        # `merge_into`: owned wins
    "location_id": RULED,  # `_settle_location`: the primary copy's

    **{column: PERSONAL for column in household.PERSONAL_ITEM_COLUMNS},

    "id": KEPT,                      # which record this is
    "household_id": KEPT,            # both rows are in one library
    "title": KEPT,                   # never empty
    "media_type": KEPT,              # never empty
    "source": KEPT,                  # how the kept record was added
    "created_at": KEPT,              # when the kept record was added
    "updated_at": KEPT,              # stamped by the write funnel
    "deleted_at": KEPT,              # both rows are live
    "estimated_value": KEPT,         # fetched again for the kept identifier
    "value_updated_at": KEPT,        # goes with the estimate
    "cover_review_dismissed": KEPT,  # an answer about the kept record's cover
    "isbn10": KEPT,                  # the write funnel derives it from `isbn`
}

# Both derived, so the table above is the only list.
MERGE_FILLABLE = frozenset(c for c, rule in MERGE_RULES.items() if rule == FILL)
MERGE_GROUPS: dict[str, tuple[str, ...]] = {}
for _column, _rule in MERGE_RULES.items():
    if isinstance(_rule, Group):
        MERGE_GROUPS[_rule.name] = (*MERGE_GROUPS.get(_rule.name, ()), _column)


def is_empty(value) -> bool:
    """Whether a merge may fill over this value. A 0 is an answer, not a gap."""
    return value is None or value == ""


def _series_fill(primary, other) -> dict:
    """The whole series when the kept row names none, or the missing place in
    a series both rows name. Nothing when the other row has nothing to give."""
    if is_empty(other["series_name"]):
        return {}
    if is_empty(primary["series_name"]):
        return {f: other[f] for f in MERGE_GROUPS["series"]}
    place = ("series_position", "series_label")
    if (series_names.key(primary["series_name"]) != series_names.key(other["series_name"])
            or not all(is_empty(primary[f]) for f in place)
            or all(is_empty(other[f]) for f in place)):
        return {}
    return {f: other[f] for f in place}


def _joined_notes(kept, other):
    """The notes to write, or None when the kept ones already say it all.

    The other text is skipped only when it stands in the kept notes as a whole
    block between blank lines, so merging the same note twice adds it once and
    a short note is not lost because a longer sentence contains it.
    """
    if is_empty(other):
        return None
    if is_empty(kept):
        return other

    def block(text):
        # A form posts CRLF line ends; an import stores what the file had.
        return "\n\n" + text.replace("\r\n", "\n") + "\n\n"

    if block(other) in block(kept):
        return None
    return f"{kept}\n\n{other}"


def merge_fill(primary, other) -> dict:
    """The values a merge writes onto the kept row from one merged-away row.

    By `MERGE_RULES`: each fillable field the kept row lacks and the other row
    has, each group the kept row has none of, and the two notes joined. The
    cover, `owned` and `location_id` are not here; `MERGE_RULES` says where
    each is settled. A player limit that would put the kept row's minimum above
    its maximum is left out (`player_limits`).

    One rule is not a fill: a `private` merged-away row makes the kept row
    `private` (row 14d, R8). The merge moves the other row's loans, tags,
    copies and filled fields onto the kept row, so keeping the kept row's
    `household` would show a library's viewers what an owner or member had
    hidden. The rule only ever tightens: a visible merged-away row never makes
    a private kept row visible.

    Reads nothing but its two arguments, which may be plain dicts. A value the
    database would refuse is `merge_into`'s concern.
    """
    fill = {f: other[f] for f in MERGE_FILLABLE
            if is_empty(primary[f]) and not is_empty(other[f])}
    for name, columns in MERGE_GROUPS.items():
        if name in ("series", "cover"):
            continue
        if (all(is_empty(primary[f]) for f in columns)
                and not all(is_empty(other[f]) for f in columns)):
            fill.update({f: other[f] for f in columns})
    player_limits.drop_inverted(primary, fill)
    fill.update(_series_fill(primary, other))
    notes = _joined_notes(primary["notes"], other["notes"])
    if notes is not None:
        fill["notes"] = notes
    if other["visibility"] == "private" and primary["visibility"] != "private":
        fill["visibility"] = "private"
    return fill


def _drop_held_by(fill: dict, remaining) -> None:
    """`_drop_taken_identifiers` for rows in memory: leave out an ISBN or
    barcode that one of the ``remaining`` rows holds.

    Compared the same way: the value as it would be written against the value
    as it is stored.
    """
    if "isbn" in fill:
        pair = canonical_isbn_pair(str(fill["isbn"]))
        if pair and any(row["isbn"] == pair[0] for row in remaining):
            del fill["isbn"]
    if "upc" in fill and any(row["upc"] == fill["upc"] for row in remaining):
        del fill["upc"]


def preview(keep, others) -> list[tuple[int, dict, bool]]:
    """What merging ``others`` into ``keep`` would write, without a database.

    One ``(other id, fill, notes are added)`` for each record that gives
    something, in merge order; the flag tells notes joined to the kept ones
    from notes copied into an empty field. Each fill is worked out against
    what the earlier ones left, as the merge does it.

    The rows are of one media type. Only they are looked at, so an identifier
    held by a live record outside ``others`` is still listed, although the
    merge leaves it out. The cover, ownership and shelf are not in a fill.
    """
    kept = dict(keep)
    steps = []
    for i, other in enumerate(others):
        fill = merge_fill(kept, other)
        if "isbn" in fill or "upc" in fill:
            _drop_held_by(fill, others[i + 1:])
        if fill:
            steps.append((other["id"], fill, "notes" in fill and not is_empty(kept["notes"])))
            kept.update(fill)
    return steps


def _drop_taken_identifiers(db, fill: dict, keep, other_id: int) -> None:
    """Leave out an ISBN or barcode that a third live item holds.

    The kept row cannot take it (each is unique per media type), and the
    merge is still right without it. Takes validated values, so an ISBN stored
    in its short form is compared as it would be written.
    """
    for field in ("isbn", "upc"):
        if is_empty(fill.get(field)):
            continue
        if db.execute(
            f"SELECT 1 FROM items_live WHERE {field} = ? AND media_type = ? "
            "AND id NOT IN (?, ?)",
            (fill[field], keep["media_type"], keep["id"], other_id),
        ).fetchone():
            del fill[field]
            if field == "isbn":
                # Left behind, it would bring the ISBN back: the write
                # validates again and derives either form from the other.
                fill.pop("isbn10", None)


def active_loan_ids(db, item_ids) -> set[int]:
    """Which of these items are currently checked out.

    Merging two rows that are both on loan would leave the kept row with two
    open checkouts, which no surface in Shelf can represent — ``pages.py``
    resolves ``lent_to`` with a ``LIMIT 1`` subquery, so the second loan would
    exist in the database and nowhere in the UI.
    """
    ids = list(item_ids)
    if not ids:
        return set()
    marks = ",".join("?" for _ in ids)
    rows = db.execute(
        f"SELECT DISTINCT item_id FROM checkouts_live "
        f"WHERE checked_in IS NULL AND item_id IN ({marks})",
        ids,
    ).fetchall()
    return {row["item_id"] for row in rows}


def _reparent_tags(db, keep_id: int, other_id: int) -> None:
    # OR IGNORE skips a tag the kept row already carries; the leftover row
    # stays on other_id and is cleared explicitly rather than left to the
    # cascade, so this function's effect does not depend on the DELETE.
    db.execute(
        "UPDATE OR IGNORE item_tags SET item_id = ? WHERE item_id = ?",
        (keep_id, other_id),
    )
    db.execute("DELETE FROM item_tags WHERE item_id = ?", (other_id,))
    # What a person took off the merged-away record stays off the kept one: a
    # later sync that puts it in a series must not bring the tag back (G208).
    db.execute(
        "UPDATE OR IGNORE item_tags_removed SET item_id = ? WHERE item_id = ?",
        (keep_id, other_id),
    )
    db.execute("DELETE FROM item_tags_removed WHERE item_id = ?", (other_id,))


def _reparent_requests(db, keep_id: int, other_id: int) -> None:
    # Borrow requests follow the item, decided ones included: an approved
    # request names the loan the line above just moved. One requester may
    # hold one pending request per item (the partial key), so a requester
    # pending on both records keeps the kept record's: OR IGNORE skips the
    # move, and the leftover is cleared explicitly, the `_reparent_tags` way.
    # Two pending asks by one person for two records of one book are one ask.
    db.execute(
        "UPDATE OR IGNORE borrow_requests SET item_id = ? WHERE item_id = ? "
        "AND household_id = (SELECT household_id FROM temp._scope)",
        (keep_id, other_id),
    )
    db.execute(
        "DELETE FROM borrow_requests WHERE item_id = ? "
        "AND household_id = (SELECT household_id FROM temp._scope)",
        (other_id,),
    )
    # A kept row that is already private hides what just moved onto it, so
    # those pending asks are answered now. A kept row the merge *makes*
    # private is answered by the update funnel when `merge_fill`'s
    # visibility is written; this call is a no-op for a visible kept row.
    borrow_requests.decline_pending_for_items(db, [keep_id])


def _reparent_state(db, keep_id: int, other_id: int) -> None:
    # Per-user personal state (Households 2b, D9), folded per column. For a
    # user holding a row on both items, every personal column the kept row has
    # NULL takes the other row's value, so a kept row holding only a rating
    # still receives the other item's status and dates, and the reverse. The
    # kept row wins a conflict; nothing non-NULL on either side is lost. A user
    # with a row on the other item only has it moved, the `_reparent_tags` way.
    # The column list comes from `household.PERSONAL_ITEM_COLUMNS`, so a new
    # personal column is folded without editing this function. Plain per-row
    # SQL with no scope read, because `_retire_kids_book` runs this at boot
    # with no user.
    fill = ", ".join(
        f"{c} = COALESCE({c}, (SELECT o.{c} FROM user_item_state o "
        f"WHERE o.item_id = :other AND o.user_id = user_item_state.user_id))"
        for c in household.PERSONAL_ITEM_COLUMNS
    )
    both = (
        "item_id = :keep AND EXISTS (SELECT 1 FROM user_item_state o "
        "WHERE o.item_id = :other AND o.user_id = user_item_state.user_id)"
    )
    db.execute(f"UPDATE user_item_state SET {fill} WHERE {both}",
               {"keep": keep_id, "other": other_id})
    # The column fold can pair a `reading`/`paused` status with a finish date
    # taken from the other row. An open read has no finish date, so clear it
    # (a physical UPDATE, as the fold above is: this function has no scope).
    db.execute(
        "UPDATE user_item_state SET date_finished = NULL "
        f"WHERE {both} AND reading_status IN ('reading', 'paused') "
        "AND date_finished IS NOT NULL",
        {"keep": keep_id, "other": other_id},
    )
    db.execute(
        "UPDATE OR IGNORE user_item_state SET item_id = ? WHERE item_id = ?",
        (keep_id, other_id),
    )
    db.execute("DELETE FROM user_item_state WHERE item_id = ?", (other_id,))


def _reparent_links(db, keep_id: int, other_id: int) -> None:
    # A link between the two rows describes a relationship that stops existing
    # the moment they are one row. Drop it first, in both directions, or the
    # re-point below turns it into a self-link.
    db.execute(
        "DELETE FROM item_links WHERE (item_a_id = ? AND item_b_id = ?) "
        "OR (item_a_id = ? AND item_b_id = ?)",
        (keep_id, other_id, other_id, keep_id),
    )
    db.execute(
        "UPDATE OR IGNORE item_links SET item_a_id = ? WHERE item_a_id = ?",
        (keep_id, other_id),
    )
    db.execute(
        "UPDATE OR IGNORE item_links SET item_b_id = ? WHERE item_b_id = ?",
        (keep_id, other_id),
    )
    db.execute(
        "DELETE FROM item_links WHERE item_a_id = ? OR item_b_id = ?",
        (other_id, other_id),
    )


def _reparent_copies(db, keep_id: int, other_id: int) -> None:
    keep_has_primary = db.execute(
        "SELECT 1 FROM copies_live WHERE item_id = ? AND is_primary = 1", (keep_id,)
    ).fetchone() is not None
    highest = db.execute(
        "SELECT COALESCE(MAX(copy_number), 0) AS n FROM item_copies WHERE item_id = ?",
        (keep_id,),
    ).fetchone()["n"]
    # Physical, deliberately, and NOT the predict-a-UNIQUE-violation class
    # most of this module's exemptions are: reading copies_live here would
    # make a trashed copy of the losing item invisible, so it would stay
    # parented to `other_id` and be destroyed by the caller's cascading
    # DELETE two lines later — a restorable row lost for good. A copy that has
    # left is hidden the same way, and its date, reason and note are the
    # history kept for it. `deleted_at`, the three `left_*` columns and
    # `is_primary` are carried through untouched below; this read only
    # changes which rows are found, not what is done with them.
    rows = db.execute(
        "SELECT id FROM item_copies WHERE item_id = ? ORDER BY copy_number, id",
        (other_id,),
    ).fetchall()

    # Numbering continues above the kept row's highest, so no copy_number
    # collides and the kept row's own copies keep the numbers the user knows.
    # The merged row has at most one primary (its own partial unique index
    # guarantees that), so demoting every moved copy when the kept row already
    # has one leaves exactly one primary either way. A trashed copy always
    # carries is_primary = 0 by trash_copy's own demote contract (it demotes
    # in the same statement that stamps deleted_at), and a departed one by
    # depart_copy's, so moving one along with the rest can never mint a second
    # primary.
    for offset, row in enumerate(rows, start=1):
        fields = {"item_id": keep_id, "copy_number": highest + offset}
        if keep_has_primary:
            fields["is_primary"] = 0
        item_copies.update_copy(db, row["id"], fields)


def _reparent_server_records(db, keep_id: int, other_id: int) -> None:
    # Each names one file, and an item may hold several: no conflict.
    for source, records in (("komga", komga_records), ("romm", romm_records)):
        own = not records.has_own(db, keep_id) and _made_from_one_file(db, keep_id, other_id, source)
        records.reparent(db, keep_id, other_id, own=own)
    kavita_records.reparent(db, keep_id, other_id)


def _made_from_one_file(db, keep_id: int, other_id: int, source: str) -> bool:
    """Whether this server made both items, with the same title, series, number and
    platform. An archive holds no records, so an imported item is made once more by
    the next sync. Merged, it gets its file back and is updated again. Never true with
    an item in Trash, which only the start-up step for old kids' books merges into."""
    keep, other = (db.execute(
        "SELECT source, title, series_name, series_position, platform FROM items_live WHERE id = ?",
        (item_id,)).fetchone() for item_id in (keep_id, other_id))
    return bool(keep and other) and keep["source"] == source and tuple(keep) == tuple(other)


def reparent_children(db, keep_id: int, other_id: int) -> None:
    """Move every child record of ``other_id`` onto ``keep_id``.

    Must run before the caller deletes the ``other_id`` row. Safe to call
    when the merged row has no children.

    **What is deliberately not moved, and why.** The ``music_*`` tables key a
    single item by design — a row there describes *this* item's release and
    track list, not a fact about the work that should survive onto another
    row. They are left to the cascade. So is
    ``item_authors``: it is an index derived from each row's own ``authors``
    string, and the kept row's fill re-derives it through ``item_write``.
    ``price_history`` is left to the cascade as well: prices are re-fetched
    for the kept record's identifier, and the merged-away record's series
    belongs to another barcode. ``duplicate_dismissals`` is left to the
    cascade too: a dismissal names a pair of records, and the merged-away
    record's rows go with it (ON DELETE CASCADE).
    Everything whose loss the user would notice, and could not reconstruct, is
    moved here. That includes ``audit_entries``: an audit report keeps the
    merged-away record's *found* and *moved here* rows. So does a Shelf Fill
    session's ``fill_entries`` (``fill_sessions.reparent``): what was filed
    stays in the session. It also includes a
    trashed copy, which is restorable, and a copy that has left, whose row is
    its only history, so losing either is exactly what this rule forbids; ``_reparent_copies`` selects from the physical table for
    that reason.

    ``user_item_state`` is moved too, per user (``_reparent_state``): each
    reader's reading state follows the kept row, and every user's
    ``user_reads`` rows move with it (``reading.reparent``). So does each
    reader's place in their Up Next queue (``up_next.reparent``).

    The library's packing list follows too, with its packed box
    (``trip.reparent``): the kept item is listed if either was, and packed if
    either was.

    The Komga, RomM and Kavita records follow (``_reparent_server_records``): a server
    still holds that file, and a sync that finds no record for it makes the
    merged-away item again. The kept item keeps its own details: a moved record
    is a link and nothing more.

    A magazine's publication, volume and number follow a kept item that has
    none (``periodical_records.reparent``): people type them by hand. Its
    contents follow in every case, behind the ones the kept item has
    (``item_contents.reparent``).

    What the library borrowed follows with its history (``borrowings.reparent``).

    ``borrow_requests`` are moved, pending and decided alike
    (``_reparent_requests``). A pending request is a person waiting on an
    answer; losing it to the cascade would leave them waiting with nobody
    told. A requester pending on both records keeps one request.
    """
    db.execute(
        "UPDATE scan_log SET item_id = ? WHERE item_id = ? "
        "AND household_id = (SELECT household_id FROM temp._scope)",
        (keep_id, other_id),
    )
    db.execute("UPDATE audit_entries SET item_id = ? WHERE item_id = ?", (keep_id, other_id))
    fill_sessions.reparent(db, keep_id, other_id)
    db.execute("UPDATE checkouts SET item_id = ? WHERE item_id = ?", (keep_id, other_id))
    borrowings.reparent(db, keep_id, other_id)
    _reparent_requests(db, keep_id, other_id)
    _reparent_tags(db, keep_id, other_id)
    _reparent_state(db, keep_id, other_id)
    # After the state fold: the reads are fitted to the folded summary (G208).
    reading.reparent(db, keep_id, other_id)
    # reading_entries cascade from user_reads, not from items, so they need no
    # line here: they move with the reads reading.reparent moves, and where it
    # deletes the other item's open read it first moves that read's entries
    # onto the keeper's open read (G208).
    # Also after the state fold: an item now being read leaves the queue.
    up_next.reparent(db, keep_id, other_id)
    _reparent_links(db, keep_id, other_id)
    _reparent_copies(db, keep_id, other_id)
    lists.reparent(db, keep_id, other_id)
    gifts.reparent(db, keep_id, other_id)
    trip.reparent(db, keep_id, other_id)
    periodical_records.reparent(db, keep_id, other_id)
    item_contents.reparent(db, keep_id, other_id)
    _reparent_server_records(db, keep_id, other_id)


def _seed_first_copy(db, item) -> None:
    """Give an owned, located item that never had a copy row its first copy.

    Such a row is a real state (G86): its shelf lives only in
    `items.location_id`. A merge would lose that shelf with the merged-away
    row, or overwrite it on the kept row with an arriving copy's. The rule is
    `item_copies.backfill_legacy_locations`'s: owned and located is evidence
    of a placed object, and a location on an unowned row is not.
    """
    if not item["owned"] or item["location_id"] is None:
        return
    # Physical, deliberately: a trashed or departed copy also means the shelf
    # was recorded on a copy, and a new one would be an object nobody has.
    if db.execute(
        "SELECT 1 FROM item_copies WHERE item_id = ? LIMIT 1", (item["id"],)
    ).fetchone():
        return
    item_copies.sync_primary_location(db, item["id"], item["location_id"])


def owned_objects(db, item_ids) -> dict[int, dict]:
    """The records among ``item_ids`` that stand for an object the library owns,
    as ``{id: {"location_id", "has_copy"}}``. One statement for any number of ids.

    Left out: a record nobody owns, and a file (an eBook, or an item that a
    digital server or an Audible import supplied). Neither ever gets a copy.
    """
    types, sources = series_defaults.FILE_TYPES, _FILE_SOURCES
    rows = db.execute(
        "SELECT i.id, l.id AS location_id, "
        "EXISTS (SELECT 1 FROM copies_live c WHERE c.item_id = i.id) AS has_copy "
        "FROM items_live i LEFT JOIN locations_live l ON l.id = i.location_id "
        "WHERE i.id IN (SELECT value FROM json_each(?)) AND i.owned = 1 "
        "AND COALESCE(i.abs_id, '') = '' "
        f"AND i.media_type NOT IN ({', '.join('?' for _ in types)}) "
        f"AND COALESCE(i.source, '') NOT IN ({', '.join('?' for _ in sources)})",
        (json.dumps(list(item_ids)), *types, *sources),
    ).fetchall()
    return {r["id"]: {"location_id": r["location_id"], "has_copy": bool(r["has_copy"])}
            for r in rows}


def asks_own_each(objects) -> bool:
    """Whether only a person can say how many objects these records stand for.

    ``objects`` are values of ``owned_objects``. Two owned records may be one
    book entered twice, and a record without a copy leaves that open. One with a
    location does not: the merge gives it a copy there (``_seed_first_copy``).
    """
    objects = list(objects)
    return len(objects) > 1 and any(
        not o["has_copy"] and o["location_id"] is None for o in objects)


def hides_borrowed_copy(db, borrowed_id: int, item_ids) -> bool:
    """Whether this merge would leave the place of a borrowed object as one of ours.

    The kept item is owned when any record was, so **Returned** leaves its copies
    alone, and no column says which copy is the borrowed one. So a borrowed record
    with a copy may not join an owned one while its loan is open, also not with one that
    went to Trash or left meanwhile and could come back. Nor may one whose
    location would become the merged item's, because no owned record has a copy or a
    location. A borrowed record that is owned already takes part like any other.
    """
    rows = {r["id"]: r for r in db.execute(
        "SELECT i.id, i.owned, i.location_id, "
        "EXISTS (SELECT 1 FROM copies_live c WHERE c.item_id = i.id) AS has_copy "
        "FROM items_live i WHERE i.id IN (SELECT value FROM json_each(?))", (json.dumps(list(item_ids)),))}
    borrowed = rows[borrowed_id]
    ours = [r for r in rows.values() if r["owned"]]
    if borrowed["owned"] or not ours:
        return False
    if borrowed["has_copy"] or borrowings.gone_copies(db, borrowings.open_loan(db, borrowed_id)):
        return True
    return borrowed["location_id"] is not None and not any(
        r["has_copy"] or r["location_id"] is not None for r in ours)


def borrowed_refusal(db, item_ids) -> str | None:
    """Why these items cannot be merged while one of them is borrowed, or None."""
    borrowed = sorted(borrowings.borrowed_ids(db, item_ids))
    titles = {row["id"]: row["title"] for row in db.execute(
        f"SELECT id, title FROM items_live WHERE id IN ({','.join('?' for _ in borrowed)})", borrowed)}
    if len(borrowed) > 1:
        return i18n.gettext("Cannot merge items that are both borrowed: %(titles)s. Return one first.") % {
            "titles": ", ".join(f'"{titles[item_id]}"' for item_id in borrowed)}
    for item_id in borrowed:
        if hides_borrowed_copy(db, item_id, item_ids):
            return i18n.gettext(
                "Cannot merge \"%(title)s\" while it is borrowed: Shelf could not tell its copy from yours. "
                "Press Returned first.") % {"title": titles[item_id]}
    return None


def give_each_a_copy(db, item_ids) -> None:
    """Record a copy for each owned object that has none, because a person said
    that they own each of these records.

    Call it before the first ``merge_into``, which then moves and numbers these
    copies like any other, and ``settle_primary`` after the last. A new copy
    without a location is not primary meanwhile: the kept item would take that
    blank for its location, ahead of a copy that has a place. Does nothing where
    the page would not have asked. The caller holds ``BEGIN IMMEDIATE`` (G18).
    """
    objects = owned_objects(db, item_ids)
    if not asks_own_each(objects.values()):
        return
    for item_id, o in objects.items():
        if not o["has_copy"]:
            copy_id = item_copies.add_copy(db, item_id, {"location_id": o["location_id"]})
            if o["location_id"] is None:
                item_copies.update_copy(db, copy_id, {"is_primary": 0})


def _settle_location(db, keep_id: int, other_location_id: int | None) -> None:
    """Make the kept item's location its primary copy's, after the copies moved.

    `items.location_id` mirrors the primary copy, and the edit form posts it
    back on every save, so a stale value here would later clear the copy's
    shelf. A primary with no location keeps that answer.

    With no live copy, the location is only a field: the kept row's stands,
    and an empty one takes the merged-away row's without inventing a copy.
    """
    kept = db.execute("SELECT location_id FROM items_live WHERE id = ?", (keep_id,)).fetchone()
    copy = db.execute(
        "SELECT location_id FROM copies_live WHERE item_id = ? AND is_primary = 1", (keep_id,)
    ).fetchone()
    if copy is not None:
        if copy["location_id"] != kept["location_id"]:
            item_write.update_item_fields(db, keep_id, {"location_id": copy["location_id"]})
    elif kept["location_id"] is None and other_location_id is not None:
        item_write.set_location_without_copy(db, keep_id, other_location_id)


def settle_primary(db, keep_id: int) -> None:
    """Make the first copy primary when no copy that was there before is
    (``give_each_a_copy``)."""
    copies = item_copies.copies_for_item(db, keep_id)
    if copies and not any(c["is_primary"] for c in copies):
        item_copies.update_copy(db, copies[0]["id"], {"is_primary": 1})
        _settle_location(db, keep_id, None)


def merge_into(db, keep_id: int, other_id: int) -> dict | None:
    """Merge ``other_id`` into ``keep_id`` and delete it; return its cover columns.

    The cover columns are for ``copy_cover``: the row that named the file is
    gone when this returns, the file is not. Both rows are read here, so a
    second merge onto the same kept row sees what the first one wrote. Returns
    None, writing nothing, when either row is not live.

    Raises ``ItemValueError`` when a value to copy is refused. Nothing has been
    written for this pair by then, but earlier pairs in the same transaction
    have been, so the caller must roll back.

    The two ids must differ, and the caller holds ``BEGIN IMMEDIATE`` (G18).
    Nothing here logs or opens a second connection (G3).
    """
    keep = db.execute("SELECT * FROM items_live WHERE id = ?", (keep_id,)).fetchone()
    other = db.execute("SELECT * FROM items_live WHERE id = ?", (other_id,)).fetchone()
    if keep is None or other is None:
        return None

    fill = merge_fill(keep, other)
    if fill:
        # Validate *before* the DELETE: a merge must not delete a row whose
        # values it failed to copy (#54). The write itself comes after the
        # delete, because a filled isbn is still on the other row until then
        # and UNIQUE(isbn, media_type) would refuse the copy.
        fill = item_write.validate_item_fields(db, fill)
        _drop_taken_identifiers(db, fill, keep, other_id)
        # Collision preflight here, not at the write below: that runs after
        # the DELETE, so a refusal there would arrive with the husk gone. The
        # husk is live, and an identifier a third live row holds was just left
        # out, so only a trashed row can collide.
        item_write.refuse_trash_collision(db, "id = ?", [keep_id], fill)

    # Judged on the stored `owned`, so before it is raised: a wishlist row's
    # shelf does not become a copy because its twin is owned.
    _seed_first_copy(db, keep)
    _seed_first_copy(db, other)
    if other["owned"] and not keep["owned"]:
        # Before the lists move: `lists.reparent` drops the wishlist entry the
        # kept row inherits only when that row already reads as owned. Without
        # a copy, for the reason above.
        item_write.mark_owned_without_copy(db, keep_id)

    # Every child table of `items` is ON DELETE CASCADE, so this has to happen
    # before the DELETE or the cascade takes the merged row's loans, tags,
    # links and physical copies with it (#86).
    reparent_children(db, keep_id, other_id)
    db.execute(
        "DELETE FROM items WHERE id = ? "
        "AND household_id = (SELECT household_id FROM temp._scope)",
        (other_id,),
    )
    if fill:
        # Its tags came with the merged-away record, so a copied series is no join.
        item_write.update_item_fields(db, keep_id, fill, joins=series_defaults.NOT_A_JOIN)
    # After the copies moved: written earlier, the location would create a
    # primary copy of its own (G96).
    _settle_location(db, keep_id, other["location_id"])
    return {f: other[f] for f in MERGE_GROUPS["cover"]}


def copy_cover(db, keep_id: int, merged_covers: list[dict]) -> None:
    """Give a kept item with no cover the first merged-away one that can be copied.

    ``merged_covers`` is what ``merge_into`` returned, in merge order. Call it
    last: a copied cover commits the caller's transaction, so that the file
    and the path naming it land together. With nothing to copy, the commit is
    still the caller's.

    The file is copied, never shared: the kept item's cover belongs under its
    own id, where the archive export looks for it. The old file stays on disk,
    as every delete leaves it. A cover that cannot be read or stored never
    fails the merge.
    """
    if not merged_covers:
        return
    kept = db.execute("SELECT cover_path FROM items_live WHERE id = ?", (keep_id,)).fetchone()
    if not is_empty(kept["cover_path"]):
        return
    for cover in merged_covers:
        if not is_empty(cover["cover_path"]) and _copy_one_cover(db, keep_id, cover):
            return


def _copy_one_cover(db, keep_id: int, cover: dict) -> bool:
    """Copy one cover file and commit; False, with nothing written, if it cannot be.

    Raises when the database write or the commit fails. ``store_cover`` has
    put the old file back by then, and the caller's transaction must roll back.
    """
    begun = committed = False

    def commit():
        nonlocal begun, committed
        begun = True
        # One write for all three columns: a path written alone clears the
        # edition it came from (G143).
        item_write.update_item_fields(
            db, keep_id, {**cover, "cover_path": f"covers/{keep_id}.jpg"})
        db.commit()
        committed = True

    try:
        source = covers.cover_file(cover["cover_path"])
        if source is None:
            return False
        with source.open("rb") as f:
            # One byte past the limit, so an oversized file is refused, not cut.
            content = f.read(covers.MAX_COVER_SIZE + 1)
        return covers.store_cover(f"{keep_id}.jpg", content, commit=commit) is not None
    except Exception as e:
        if committed:
            # Only the tidying up failed. The merge is permanent, so it must
            # not be reported as a failure (G118).
            return True
        if begun or not isinstance(e, OSError):
            raise
        return False
