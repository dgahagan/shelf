"""The archive import's matching rules: which local row a record is, and
what an update must not write onto it. Matching only, no planning."""

from typing import NamedTuple

from app.services import digitization, disc_format


def refused_isbn(item: dict, isbn_val: str | None) -> str | None:
    """The record's ISBN text when the validator refused it (`isbn_val` is
    None), else None. An item saved before the validator can hold such text,
    so the title arms match on it as well."""
    return None if isbn_val else (item.get("isbn") or "").strip() or None


def _dedupe_lookup(db, *, title: str, isbn_val: str | None, refused: str | None,
                   upc: str | None = None, media: str, authors, max_id: int):
    """The merge's dedupe lookup, plus the path that found it.

    Returns (row_or_None, basis) where basis is "isbn" for the exact path,
    "upc" for the barcode path and "title_authors" for the casefolded
    fallback. Every branch is bounded to rows that predate the import
    (id <= max_id) for the reason merge_archive documents — at plan time
    nothing has been inserted, so the bound covers every row and archive
    duplicates classify independently.

    The arms run in `_trashed_twin_lookup`'s order, with its guard: a record
    that carries an ISBN never reaches the title/author heuristic, so a valid
    unseen ISBN is a create even when an ISBN-less row shares its title (G81).
    `upc` is the archive's raw value, tested `is not None` as the funnel
    tests it. A live row holding it is a match: the insert funnel's UNIQUE
    key on (household, upc, media_type) would otherwise fail the record.

    `refused` is `refused_isbn`'s text. The title arm takes a row that holds
    no ISBN or that same text, and the row with the text first. With no such
    text it takes only a row with no ISBN. Each arm returns the row's `isbn`,
    so the caller can tell whether the match already holds the text."""
    if isbn_val:
        row = db.execute(
            "SELECT id, isbn FROM items_live WHERE isbn = ? AND media_type = ? AND id <= ?",
            (isbn_val, media, max_id),
        ).fetchone()
        if row is not None:
            return row, "isbn"
    if upc is not None:
        row = db.execute(
            "SELECT id, isbn FROM items_live WHERE upc = ? AND media_type = ? AND id <= ?",
            (upc, media, max_id),
        ).fetchone()
        if row is not None:
            return row, "upc"
    if not isbn_val:
        row = db.execute(
            "SELECT id, isbn FROM items_live "
            "WHERE (isbn IS NULL OR isbn = '' OR TRIM(isbn) = ?) "
            "AND media_type = ? AND title = ? COLLATE NOCASE "
            "AND COALESCE(authors, '') = ? COLLATE NOCASE AND id <= ? "
            "ORDER BY COALESCE(TRIM(isbn) = ?, 0) DESC, id LIMIT 1",
            (refused, media, title, authors or "", max_id, refused),
        ).fetchone()
        if row is not None:
            return row, "title_authors"
    return None, None


def _trashed_twin_lookup(db, *, title: str, isbn_val: str | None,
                         refused: str | None, upc: str | None, media: str, authors, max_id: int):
    """The trashed row an archive record would bring back, plus the path that
    found it — `(row_or_None, basis)`, `row` carrying `id` and `cover_path`.

    Physical on purpose: it exists to find the row items_live hides. It runs
    only after `_dedupe_lookup` has found no live twin, or only a title match
    for a deleted record, so a live row always wins a live record.

    `_dedupe_lookup`'s three bases, the same `id <= max_id` bound, over the
    trashed rows. UPC is in both because the insert funnel's own collision rule
    keys on it: a live archive row whose UPC a trashed row holds is restored
    by `insert_item` whatever this says, so the plan must say `restore` for
    it or plan and apply disagree (G85). `upc` is the archive's raw value and
    is tested `is not None`, exactly as `item_write._trashed_twin` sees and
    tests it, for the same reason. The title/author base is the one the
    funnel cannot see at all — without it an ISBN-less row with a trashed
    twin was created as a second live row. It takes `refused` as the live
    title arm does.
    """
    if isbn_val:
        row = db.execute(
            "SELECT id, cover_path FROM items WHERE isbn = ? AND media_type = ? "
            "AND deleted_at IS NOT NULL AND id <= ? AND household_id = (SELECT household_id FROM temp._scope) "
            "ORDER BY id LIMIT 1",
            (isbn_val, media, max_id),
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
    if not isbn_val:
        row = db.execute(
            "SELECT id, cover_path FROM items "
            "WHERE (isbn IS NULL OR isbn = '' OR TRIM(isbn) = ?) "
            "AND media_type = ? AND title = ? COLLATE NOCASE "
            "AND COALESCE(authors, '') = ? COLLATE NOCASE "
            "AND deleted_at IS NOT NULL AND id <= ? AND household_id = (SELECT household_id FROM temp._scope) "
            "ORDER BY COALESCE(TRIM(isbn) = ?, 0) DESC, id LIMIT 1",
            (refused, media, title, authors or "", max_id, refused),
        ).fetchone()
        if row is not None:
            return row, "title_authors"
    return None, None


class _Verdict(NamedTuple):
    """One archive record's classification — see `_classify`."""
    verdict: str            # create / skip / update / restore
    basis: str | None       # the lookup path that found the twin
    twin: object            # the matched row (live or trashed), or None
    deleted: bool           # the incoming record is in its source's Trash
    twin_in_trash: bool     # the matched row is in local Trash


def _classify(db, item: dict, *, title: str, isbn_val: str | None,
              media: str, mode: str, max_id: int) -> _Verdict:
    """The import rule table, in one place. `plan_archive` and `apply_plan`
    both call it, so the drift check compares two answers the same code gave.

    | incoming | local twin | verdict |
    |---|---|---|
    | either  | live    | `skip` / `update` by mode — an import never trashes a live row |
    | live    | trashed | `restore` |
    | deleted | trashed | `skip` — left in Trash, its own deletion date kept |
    | deleted | live by title, and trashed | `skip` — the trashed row is the twin |
    | either  | none    | `create` (a deleted one is created into Trash) |

    `deleted` is whether the record carries a non-null `deleted_at`. Read
    with `.get` on purpose (G87): an absent key is a v1 archive, and every
    one of its rows is live.

    A title match is a guess, so a deleted record takes a trashed twin before
    it. Otherwise an archive of this library would write the item in Trash over
    the live one that shares its title. A live match on the ISBN or the barcode
    stands.
    """
    deleted = item.get("deleted_at") is not None
    authors = item.get("authors")
    refused = refused_isbn(item, isbn_val)
    row, basis = _dedupe_lookup(
        db, title=title, isbn_val=isbn_val, refused=refused,
        upc=item.get("upc"), media=media, authors=authors, max_id=max_id,
    )
    if row is None or (deleted and basis == "title_authors"):
        twin, twin_basis = _trashed_twin_lookup(
            db, title=title, isbn_val=isbn_val, refused=refused,
            upc=item.get("upc"), media=media, authors=authors, max_id=max_id,
        )
        if twin is not None:
            return _Verdict("skip" if deleted else "restore", twin_basis, twin,
                            deleted, True)
    if row is not None:
        return _Verdict("update" if mode == "update" else "skip", basis, row,
                        deleted, False)
    return _Verdict("create", None, None, deleted, False)


def withhold_doubtful(db, item_id, item_norm: dict, updates: dict, max_id: int) -> None:
    """Drop from `updates` what a matched row must not be given: a film's disc
    format, or a digitization state and note, when the record cannot be told
    from another release of the same title.
    Called last by `_record_preflight`, so a bad value is always refused first.

    A state and note that may be written are written whole, a missing half as
    NULL: the record's state beside the row's old note would describe neither."""
    row = db.execute("SELECT isbn, upc, disc_format, digitization, digitization_note "
                     "FROM items_live WHERE id = ?", (item_id,)).fetchone()
    offers = any(c in updates for c in digitization.COLUMNS)
    if not (item_norm["media_type"] == "dvd" or "disc_format" in updates
            or offers or any(row[c] for c in digitization.COLUMNS)):
        return
    same_title = db.execute(  # `_dedupe_lookup`'s title arm, Trash included
        "SELECT COUNT(*) FROM items "
        "WHERE (isbn IS NULL OR isbn = '' OR TRIM(isbn) = ?) AND media_type = ? "
        "AND title = ? COLLATE NOCASE AND COALESCE(authors, '') = ? COLLATE NOCASE "
        "AND id <= ? AND household_id = (SELECT household_id FROM temp._scope)",
        (item_norm["refused_isbn"], item_norm["media_type"], item_norm["title"],
         item_norm.get("authors") or "", max_id),
    ).fetchone()[0]
    # One comparison for both rules, so they cannot disagree on the release.
    match = disc_format.release_match(row, item_norm)
    refused = disc_format.withheld(row, item_norm, same_title, match=match)
    refused |= digitization.withheld(
        row, item_norm, same_title, same_release=match[0],
        different_release=match[1], format_refused="upc" in refused)
    if offers:
        for column in digitization.COLUMNS:
            updates.setdefault(column, None)
    for column in refused:
        updates.pop(column, None)
