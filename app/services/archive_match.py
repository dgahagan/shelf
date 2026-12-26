"""The archive import's matching rules: which local row a record is, and
what an update must not write onto it. Matching only, no planning."""

from typing import NamedTuple

from app.services import digitization, disc_format, item_write
from app.services import isbn as isbn_svc


def refused_isbn(item: dict, isbn_val: str | None) -> str | None:
    """The record's ISBN text when the validator refused it (`isbn_val` is
    None), else None. An item saved before the validator can hold such text,
    so the title arms match on it as well."""
    return None if isbn_val else (item.get("isbn") or "").strip() or None


def old_isbn_forms(library) -> dict[tuple[str, str], int]:
    """The live items stored under another form of a valid ISBN (the ISBN-10, or
    hyphens or spaces in it): `(ISBN-13, type)` to the lowest id.

    Read once from the library in memory. `isbn_holder` looks through the whole
    index, which is too slow for each record of a large archive."""
    out: dict[tuple[str, str], int] = {}
    for item in library.items.values():  # in id order
        text = (item.isbn or "").strip()
        if item.trashed or not text or (len(text) == 13 and text.isdigit()):
            continue
        pair = isbn_svc.canonical_isbn_pair(text)
        if pair:
            out.setdefault((pair[0], library.keys[item.id][2]), item.id)
    return out


def _dedupe_lookup(db, *, isbn_val: str | None, upc: str | None, media: str, max_id: int,
                   paired):
    """The live item an archive record's ISBN or barcode names, plus the path
    that found it: `(row_or_None, basis)`, basis "isbn" or "upc".

    Both are bounded to rows that predate the import (id <= max_id), for the
    reason `archive_pairs.pair_records` gives. A record these do not place, and
    that carries no valid ISBN, is placed by its title there: a valid unseen
    ISBN is a create even when an ISBN-less row shares its title (G81).

    `upc` is the archive's raw value, tested `is not None` as the funnel
    tests it. A live row holding it is a match: the insert funnel's UNIQUE
    key on (household, upc, media_type) would otherwise fail the record.
    Each row carries its `isbn`, so the caller can tell whether the match
    already holds a refused text.

    `paired` (`archive_pairs.Paired`, under the same bound) finds an old row
    whose valid ISBN is stored with white space around it, and then one that
    holds another form of it."""
    if isbn_val:
        row = db.execute(
            "SELECT id, isbn FROM items_live WHERE isbn = ? AND media_type = ? AND id <= ?",
            (isbn_val, media, max_id),
        ).fetchone()
        if row is None:
            held = paired.library.holding("isbn", isbn_val, media)
            row = _paired_row(db, held.id) if held is not None and not held.trashed else None
        if row is None:
            row = db.execute("SELECT id, isbn FROM items_live WHERE id = ?",
                             (paired.old_isbns.get((isbn_val, media)),)).fetchone()
        if row is not None:
            return row, "isbn"
    if upc is not None:
        row = db.execute(
            "SELECT id, isbn FROM items_live WHERE upc = ? AND media_type = ? AND id <= ?",
            (upc, media, max_id),
        ).fetchone()
        if row is not None:
            return row, "upc"
    return None, None


def _trashed_twin_lookup(db, *, isbn_val: str | None, upc: str | None, media: str, max_id: int,
                         library):
    """The trashed row an archive record's ISBN or barcode names, plus the path
    that found it — `(row_or_None, basis)`, `row` carrying `id` and `cover_path`.

    Physical on purpose: it exists to find the row items_live hides. It counts
    only when no live row matches, so a live row always wins a live record.

    `_dedupe_lookup`'s bases, the same `id <= max_id` bound, over the
    trashed rows. UPC is in both because the insert funnel's own collision rule
    keys on it: a live archive row whose UPC a trashed row holds is restored
    by `insert_item` whatever this says, so the plan must say `restore` for
    it or plan and apply disagree (G85). `upc` is the archive's raw value and
    is tested `is not None`, exactly as `item_write._trashed_twin` sees and
    tests it, for the same reason.

    An old row stored under the record's ISBN-10 is found after the ISBN-13 and
    before the barcode, in that function's order. It needs no look for a live
    holder of the ISBN-13: the caller has already ruled one out.
    """
    if isbn_val:
        row = db.execute(
            "SELECT id, cover_path FROM items WHERE isbn = ? AND media_type = ? "
            "AND deleted_at IS NOT NULL AND id <= ? AND household_id = (SELECT household_id FROM temp._scope) "
            "ORDER BY id LIMIT 1",
            (isbn_val, media, max_id),
        ).fetchone()
        if row is None:
            held = library.holding("isbn", isbn_val, media)
            row = _paired_row(db, held.id) if held is not None and held.trashed else None
        isbn10 = isbn_svc.isbn13_to_isbn10(isbn_val)
        if row is None and isbn10:
            row = db.execute(
                "SELECT id, isbn, cover_path FROM items WHERE isbn = ? AND media_type = ? "
                "AND deleted_at IS NOT NULL AND id <= ? AND household_id = (SELECT household_id FROM temp._scope) "
                "ORDER BY id LIMIT 1",
                (isbn10, media, max_id),
            ).fetchone()
        if row is not None:
            return row, "isbn"
    if upc is not None:
        row = db.execute(
            "SELECT id, cover_path FROM items WHERE upc = ? AND media_type = ? "
            "AND deleted_at IS NOT NULL AND id <= ? AND household_id = (SELECT household_id FROM temp._scope) "
            "ORDER BY id LIMIT 1",
            (upc, media, max_id),
        ).fetchone()
        if row is not None:
            return row, "upc"
    return None, None


def _paired_row(db, item_id: int):
    """The item the pairing gave a record, live or in Trash: the columns both
    lookups above return."""
    return db.execute(
        "SELECT id, isbn, cover_path FROM items WHERE id = ? "
        "AND household_id = (SELECT household_id FROM temp._scope)",
        (item_id,),
    ).fetchone()


class _Verdict(NamedTuple):
    """One archive record's classification — see `_classify`."""
    verdict: str            # create / skip / update / restore
    basis: str | None       # the lookup path that found the twin
    twin: object            # the matched row (live or trashed), or None
    deleted: bool           # the incoming record is in its source's Trash
    twin_in_trash: bool     # the matched row is in local Trash
    aside: str | None = None  # why the record was set aside (`title_pairs`)


def _classify(db, item: dict, *, isbn_val: str | None, media: str, mode: str,
              max_id: int, paired, pos: int) -> _Verdict:
    """The import rule table, in one place. `plan_archive` and `apply_plan`
    both call it, so the drift check compares two answers the same code gave.

    | incoming | local twin | verdict |
    |---|---|---|
    | either  | live    | `skip` / `update` by mode — an import never trashes a live row |
    | live    | trashed | `restore` |
    | deleted | trashed | `skip` — left in Trash, its own deletion date kept |
    | deleted | live by title, and trashed | `skip` — the trashed row is the twin |
    | either  | none    | `create` (a deleted one is created into Trash) |
    | either  | unclear | `skip`, with `aside` saying why |

    `deleted` is whether the record carries a non-null `deleted_at`. Read
    with `.get` on purpose (G87): an absent key is a v1 archive, and every
    one of its rows is live.

    `paired` holds the answers by title (`archive_pairs.Paired`), and `pos` is
    the record's position in the archive. The order is a live ISBN or barcode,
    a live title, then Trash the same way. A title match is a guess, so a
    deleted record takes a trashed twin's identifier before it.

    Raises what kept a malformed record out of the pairing.
    """
    if pos in paired.malformed:
        raise paired.malformed[pos]
    deleted = item.get("deleted_at") is not None
    upc = item.get("upc")
    answer = paired.answers.get(pos)
    if answer is not None and answer.aside:
        return _Verdict("skip", None, None, deleted, False, answer.aside)
    row, basis = _dedupe_lookup(db, isbn_val=isbn_val, upc=upc, media=media, max_id=max_id,
                                paired=paired)
    by_title = answer.item if answer is not None else None
    if row is None and by_title is not None and not by_title.trashed and not deleted:
        row, basis = _paired_row(db, by_title.id), "title_authors"
    if row is None:
        twin, twin_basis = _trashed_twin_lookup(
            db, isbn_val=isbn_val, upc=upc, media=media, max_id=max_id, library=paired.library)
        if twin is None and by_title is not None:
            twin, twin_basis = _paired_row(db, by_title.id), "title_authors"
            if not by_title.trashed:
                row, basis, twin = twin, twin_basis, None
        if twin is not None:
            return _Verdict("skip" if deleted else "restore", twin_basis, twin,
                            deleted, True)
    if row is not None:
        return _Verdict("update" if mode == "update" else "skip", basis, row,
                        deleted, False)
    return _Verdict("create", None, None, deleted, False)


def withheld_columns(row, item_norm: dict, updates: dict, same_title: int) -> set[str]:
    """What a matched row must not be given: a film's disc format, or a
    digitization state and note, when the record cannot be told from another
    release of the same title. `row` is the stored row, and `same_title` how
    many items, Trash included, the record's title and authors match.

    A photographed book also keeps its source: `resolve_missing_cover` reads
    it to keep a refused printed ISBN off the book."""
    kept = {"source"} if row["source"] == "photo_intake" else set()
    offers = any(c in updates for c in digitization.COLUMNS)
    if not (item_norm["media_type"] == "dvd" or "disc_format" in updates
            or offers or any(row[c] for c in digitization.COLUMNS)):
        return kept
    # One comparison for both rules, so they cannot disagree on the release.
    match = disc_format.release_match(row, item_norm)
    refused = disc_format.withheld(row, item_norm, same_title, match=match)
    return kept | refused | digitization.withheld(
        row, item_norm, same_title, same_release=match[0],
        different_release=match[1], format_refused="upc" in refused)


def keep_stored_isbn(db, item_id, updates: dict) -> None:
    """Drop the ISBN from `updates` when the item holds the same one in another
    form. It is no new identifier, so the item in Trash that holds the ISBN-13
    must not refuse the update: called before that check. White space round the
    ISBN-13 is cleaned, unless an item in Trash holds the clean one."""
    row = db.execute("SELECT isbn FROM items_live WHERE id = ?", (item_id,)).fetchone()
    held = (row["isbn"] if row else None) or ""
    text = held.strip()
    pair = isbn_svc.canonical_isbn_pair(text)
    if not pair or held == pair[0] or pair[0] != updates.get("isbn"):
        return
    if text == pair[0]:
        try:
            item_write.refuse_trash_collision(db, "id = ?", [item_id], {"isbn": text})
            return
        except item_write.IdentifierInTrash:
            pass
    del updates["isbn"]
    updates.pop("isbn10", None)


def withhold_doubtful(db, item_id, item_norm: dict, updates: dict, same_title: int) -> None:
    """Drop `withheld_columns` from `updates`.
    Called last by `_record_preflight`, so a bad value is always refused first.

    A state and note that may be written are written whole, a missing half as
    NULL: the record's state beside the row's old note would describe neither."""
    row = db.execute("SELECT isbn, upc, source, disc_format, digitization, digitization_note "
                     "FROM items_live WHERE id = ?", (item_id,)).fetchone()
    refused = withheld_columns(row, item_norm, updates, same_title)
    if any(c in updates for c in digitization.COLUMNS):
        for column in digitization.COLUMNS:
            updates.setdefault(column, None)
    for column in refused:
        updates.pop(column, None)
