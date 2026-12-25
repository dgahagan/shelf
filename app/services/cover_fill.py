"""Add an automatic cover to an item, unless a person changed it meanwhile.

A cover job reads the item, spends seconds or minutes on the network, and only
then writes. The rule here: **an automatic cover is only ever added to an item
that still has none, and only when what it was found by is still true.** So a
job reads the item first (`read`), keeps the image in memory
(`covers.Staged`), and hands both to `attach`, which reads the item again under
the write lock before it stores anything. `store_isbn` is the same rule for an
ISBN the title search found.

A person's own choice of cover does not come here: the last choice wins.

Each function opens its own connection. Call it inside the item's
`household_scope` (G174) and outside any other `get_db()` block (G112). None
of them awaits, so no other task runs between the lock and the commit.
"""

import logging
from collections.abc import Callable

from app.database import get_db
from app.services import covers, isbn as isbn_svc
from app.services.item_write import IdentifierInTrash, update_item_fields

logger = logging.getLogger(__name__)

# What must be unchanged, by what the image was found by. The other writers
# pass their own: the Audiobookshelf id, the Hardcover book, the BGG game.
BY_EDITION = ("isbn", "asin", "media_type")  # a hint, the ISBN, the ASIN, LibraryThing
BY_TITLE = BY_EDITION + ("title", "authors")  # the title search

_ISBN_FOUND_BY = ("title", "authors", "isbn", "media_type", "source")


def _reading(db, item_id: int) -> dict | None:
    row = db.execute(
        "SELECT id, title, authors, isbn, asin, media_type, source, abs_id, hardcover_book_id, "
        "bgg_id, cover_path, cover_review_dismissed FROM items_live WHERE id = ?",
        (item_id,),
    ).fetchone()
    # The file as well as the column: a picked cover is on disk before its
    # `cover_path` is written, and in that gap the column is still empty.
    return {**dict(row), "file": covers.file_version(item_id)} if row else None


def read(item_id: int) -> dict | None:
    """The item as it is before the search, or None when it is not live here.

    Raises `OSError` when the covers folder cannot be read.
    """
    with get_db() as db:
        return _reading(db, item_id)


def store_isbn(seen: dict, isbn13: str) -> bool:
    """Store the ISBN a title search found on the item `seen` is a reading of.

    False only when the item changed (or is gone) since that reading: the ISBN
    then belongs to an item that no longer exists, and must not be used at
    all. True otherwise, stored or not: one that is invalid, held by another
    item or held in Trash is skipped and may still find a cover. When it is
    stored, `seen["isbn"]` becomes it, so that `attach` does not mistake it
    for a person's edit.
    """
    # A provider's ISBN: pre-cleaned, dropped on failure (#54).
    pair = isbn_svc.canonical_isbn_pair(isbn13)
    if pair is None:
        logger.info("Recovered ISBN %r for item %s is not a valid ISBN — not stored",
                    isbn13, seen["id"])
        return True
    skipped_in_trash = False
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        current = _reading(db, seen["id"])
        unchanged = current is not None and all(current[n] == seen[n] for n in _ISBN_FOUND_BY)
        # The `taken` check stays — UNIQUE(isbn, media_type) would raise.
        if unchanged and not db.execute(
            "SELECT id FROM items_live WHERE isbn = ? AND id != ?", (pair[0], seen["id"])
        ).fetchone():
            try:
                update_item_fields(db, seen["id"], {"isbn": pair[0]})
                stored = True
            except IdentifierInTrash:
                # A trashed row holds the slot. Same outcome as `taken`: skip
                # the write and let the caller carry on with the cover.
                stored, skipped_in_trash = False, True
        else:
            stored = False
    # Logged outside the `with` block — a log handler opening its own
    # connection would wait on the write lock (G3).
    if stored:
        seen["isbn"] = pair[0]
    if skipped_in_trash:
        logger.info("Recovered ISBN %r for item %s is held by an item in Trash — not stored",
                    pair[0], seen["id"])
    if not unchanged:
        logger.info("ISBN %r found for item %s was not stored: the item changed during the search",
                    pair[0], seen["id"])
    return unchanged


def attach(seen: dict, content: bytes | None, *, same: tuple[str, ...], touch: bool,
           min_size: int = covers._DOWNLOAD_MIN_SIZE, edition: dict | None = None,
           check: Callable | None = None) -> str | None:
    """Store `content` as the cover of the item `seen` is a reading of.

    Returns the cover path, or None when the image was dropped. It is stored
    only when the item is still live, still has no cover, and still has the
    file, the "no cover" answer and the `same` values that `seen` has.

    `touch` stamps `updated_at`. `edition` (`edition_isbn`,
    `edition_language`) says which other edition the image shows; it is written
    with the cover and always stamps `updated_at`. `check(db)` runs first under
    the lock and may raise to stop the caller. A database or file error is
    raised, with the old file back in place.
    """
    if not content:  # "found" without an image must never set the column
        return None
    path = None
    with get_db() as db:
        # Database first, file second: the order every publisher follows.
        db.execute("BEGIN IMMEDIATE")
        with covers.publication_lock():
            if check is not None:
                check(db)
            current = _reading(db, seen["id"])
            unchanged = current is not None and not current["cover_path"] and all(
                current[n] == seen[n] for n in ("file", "cover_review_dismissed", *same))
            if unchanged:
                name = f"{seen['id']}.jpg"
                covers.set_item_cover(db, seen["id"], f"covers/{name}", touch=touch)
                if edition:
                    update_item_fields(db, seen["id"], {
                        "cover_edition_isbn": edition["edition_isbn"],
                        "cover_edition_language": edition["edition_language"]})
                path = covers.store_cover(name, content, min_size=min_size, commit=db.commit)
                if path is None:
                    # Leaving the block commits, and the item would point at a
                    # file that was never written.
                    db.rollback()
    if not unchanged:
        logger.info("Cover found for item %s was not stored: the item changed during the search",
                    seen["id"])
    return path
