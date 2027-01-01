"""Match the books of a Kavita server to ebooks in Shelf, and store them.

Kavita gives a book a new number when its title or its series name changes, and
when its file moves to another library. So a record keeps the path and the hash
of the file as well, and the number alone is never trusted: a Kavita that was
set up again uses the same numbers for other books.

A record also keeps what Kavita sent last (`sent`). A field is written only when
Kavita's value differs from that, so a change that a person made in Shelf stays
until Kavita has something new to say.

Every function takes the caller's connection, scoped to the library the sync
fills. Nothing here logs (G3), and nothing here moves an item to Trash.
"""

from __future__ import annotations

import json
import sqlite3
from collections import Counter
from collections.abc import Iterable
from typing import Any

from app import household
from app.services import authors, isbn as isbn_svc, isbn_holder, series_defaults, title_match
from app.services.item_write import IdentifierInTrash, insert_item, update_item_fields
from app.services.kavita_client import Book

_SERIES = ("series_name", "series_position")

# A record is this household's only through its item, trashed or not.
_IN_SCOPE = "item_id IN (SELECT id FROM items WHERE household_id = (SELECT household_id FROM temp._scope))"


class Matcher:
    """One run of the sync: every book Kavita showed, and the records in Shelf."""

    def __init__(self, db, books: Iterable[Book]) -> None:
        books = list(books)
        self.seen = {book.chapter_id for book in books}
        self._title_of = {book.chapter_id: book.title for book in books}
        self._hashes = Counter(h for book in books for h in set(book.hashes))
        self._free_wrong_numbers(db, {book.chapter_id: book for book in books})
        # Asked once per book without an ISBN, so it is read once per run.
        self._by_title: dict[str, set[int]] = {}
        for row in db.execute(
            "SELECT id, title, subtitle FROM items_live WHERE media_type = 'ebook'"
        ):
            for name in title_match.names(row["title"], row["subtitle"]):
                self._remember_title(row["id"], name)

    def _remember_title(self, item_id: int, title: str) -> None:
        key = title_match.exact_key(title)
        if key:
            self._by_title.setdefault(key, set()).add(item_id)

    def _free_wrong_numbers(self, db, books: dict[int, Book]) -> None:
        """Take the number off every record whose number means another book now, or
        whose item is in another library of Shelf."""
        db.execute(
            f"UPDATE kavita_records SET chapter_id = NULL WHERE chapter_id IS NOT NULL AND NOT {_IN_SCOPE}")
        wrong = [
            (row["id"],) for row in db.execute(
                "SELECT id, chapter_id, file_path, file_hash, sent FROM kavita_records "
                "WHERE chapter_id IS NOT NULL")
            if row["chapter_id"] in books and not _same_book(row, books[row["chapter_id"]])
        ]
        db.executemany("UPDATE kavita_records SET chapter_id = NULL WHERE id = ?", wrong)

    # --- one book -----------------------------------------------------------

    def store(self, db, book: Book) -> dict[str, Any]:
        """Match and write one book: `{"action", "item_id"}`.

        The action is created, adopted, updated, unchanged or in_trash. The caller
        holds the write lock from before this call (G18).
        """
        record = self._by_number(db, book) or self._lost(db, book)
        if record is not None:
            if record["deleted_at"] is not None:
                # What a person deleted stays deleted. The record follows the
                # book, so that its next new number is not a new book either.
                self._save(db, record, book, _sent(record))
                return {"action": "in_trash", "item_id": record["item_id"]}
            written, sent = _refresh(db, record["item_id"], book, _sent(record),
                                     fill_only=bool(record["adopted"]) or book.several_files)
            self._save(db, record, book, sent)
            return {"action": "updated" if written else "unchanged", "item_id": record["item_id"]}

        fields = dict(book.fields)
        item_id = self._by_isbn(db, book)
        if item_id is None and fields["isbn"] and _isbn_taken(db, fields["isbn"], "ebook", None):
            fields["isbn"] = None  # another book of Kavita has it (see `_by_isbn`)
        if item_id is None:
            item_id = self._by_title_and_author(db, book)
        if item_id is not None:
            _written, sent = _refresh(db, item_id, book, {}, fill_only=True)
            # An item may have lost a record that says no more than this one.
            lost = self._lost_of_item(db, item_id, book)
            if lost is not None:
                self._save(db, lost, book, sent)
            else:
                self._add(db, item_id, book, sent, adopted=True)
            return {"action": "adopted", "item_id": item_id}

        try:
            item_id = insert_item(db, {**fields, "media_type": "ebook", "source": "kavita", "owned": 1},
                                  restore_trashed=False, joins=series_defaults.SYNC)
        except IdentifierInTrash as exc:
            return {"action": "in_trash", "item_id": exc.item_id}
        self._add(db, item_id, book, _values(fields), adopted=False)
        self._remember_title(item_id, fields["title"])
        return {"action": "created", "item_id": item_id}

    def _by_number(self, db, book: Book):
        return self._first(self._records(db, "kr.chapter_id = ?", (book.chapter_id,)))

    def _lost(self, db, book: Book):
        """The record of this book under a number that Kavita no longer has."""
        if book.paths:
            marks = ",".join("?" * len(book.paths))
            found = self._first(self._unseen(self._records(db, f"kr.file_path IN ({marks})", book.paths)))
            if found is not None:
                return found
        for file_hash in book.hashes:
            # Kavita hashes parts of a file, and small PDFs can share the result.
            if self._hashes[file_hash] != 1:
                continue
            records = self._records(db, "kr.file_hash = ?", (file_hash,))
            if len(records) == 1 and self._unseen(records):
                return records[0]
        return None

    def _lost_of_item(self, db, item_id: int, book: Book):
        return self._first([
            record for record in self._unseen(self._records(db, "kr.item_id = ?", (item_id,)))
            if record["file_hash"] in book.hashes])

    def _unseen(self, records: list) -> list:
        return [r for r in records if r["chapter_id"] is None or r["chapter_id"] not in self.seen]

    @staticmethod
    def _first(records: list):
        """The one whose item is not in Trash, if there is one."""
        return min(records, key=lambda r: (r["deleted_at"] is not None, r["id"]), default=None)

    @staticmethod
    def _records(db, where: str, params) -> list:
        # Physical: a record whose item is in Trash must be seen, or the sync
        # would add again what a person deleted.
        return db.execute(
            "SELECT kr.*, i.deleted_at FROM kavita_records kr JOIN items i ON i.id = kr.item_id "
            f"WHERE i.household_id = (SELECT household_id FROM temp._scope) AND {where}",
            tuple(params),
        ).fetchall()

    def _by_isbn(self, db, book: Book) -> int | None:
        isbn = book.fields["isbn"]
        if not isbn:
            return None
        row = isbn_holder.live_item(db, isbn, "ebook")
        if row is None:
            return None
        # Some publishers print one ISBN in every volume of a set. A second book
        # of this server must not disappear into the item of the first.
        for record in self._records(db, "kr.item_id = ?", (row["id"],)):
            title = self._title_of.get(record["chapter_id"])
            if title and not title_match.titles_match_exactly(title, book.title):
                return None
        return row["id"]

    def _by_title_and_author(self, db, book: Book) -> int | None:
        """The one ebook with the same title and author, if nothing speaks against it."""
        names = book.fields["authors"]
        if not names:
            return None
        found = []
        for item_id in sorted(self._by_title.get(title_match.exact_key(book.title), ())):
            row = db.execute(
                "SELECT id, title, subtitle, authors, isbn, series_position FROM items_live "
                "WHERE id = ? AND media_type = 'ebook'", (item_id,)).fetchone()
            if row is not None and _is_this_book(row, book):
                found.append(item_id)
        return found[0] if len(found) == 1 else None

    @staticmethod
    def _add(db, item_id: int, book: Book, sent: dict[str, Any], *, adopted: bool) -> None:
        db.execute(
            "INSERT INTO kavita_records (chapter_id, item_id, library_id, series_id, file_path, "
            "file_hash, sent, adopted, link_pending) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (book.chapter_id, item_id, book.library_id, book.series_id,
             next(iter(book.paths), None), next(iter(book.hashes), None),
             json.dumps(sent), int(adopted), int(not adopted)))

    @staticmethod
    def _save(db, record, book: Book, sent: dict[str, Any]) -> None:
        # Kavita can name the files of one book in another order.
        path = record["file_path"] if record["file_path"] in book.paths else next(iter(book.paths), None)
        file_hash = (record["file_hash"] if record["file_hash"] in book.hashes
                     else next(iter(book.hashes), None))
        values = {"chapter_id": book.chapter_id, "library_id": book.library_id,
                  "series_id": book.series_id, "file_path": path, "file_hash": file_hash,
                  "sent": json.dumps(sent), "missing_since": None}
        if all(record[name] == value for name, value in values.items()):
            return
        db.execute(
            f"UPDATE kavita_records SET {', '.join(f'{name} = ?' for name in values)}, "
            "updated_at = datetime('now') WHERE id = ?", (*values.values(), record["id"]))


def _same_book(record, book: Book) -> bool:
    if record["file_path"] in book.paths or record["file_hash"] in book.hashes:
        return True
    return title_match.titles_match_exactly(_sent(record).get("title"), book.title)


def _sent(record) -> dict[str, Any]:
    try:
        value = json.loads(record["sent"] or "{}")
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def _values(fields: dict[str, Any]) -> dict[str, Any]:
    return {name: value for name, value in fields.items() if value is not None}


def _is_this_book(row, book: Book) -> bool:
    ours, theirs = row["authors"], book.fields["authors"]
    if not ours or not (authors.matches(ours, theirs) or authors.matches(theirs, ours)):
        return False
    isbn, position = book.fields["isbn"], book.fields["series_position"]
    if row["isbn"] and isbn and isbn_svc.canonical_isbn_pair(row["isbn"]) != isbn_svc.canonical_isbn_pair(isbn):
        return False
    if row["series_position"] is not None and position is not None and row["series_position"] != position:
        return False
    return not title_match.volumes_differ(
        title_match.names(row["title"], row["subtitle"])[-1], book.title)


def _isbn_taken(db, isbn: str, media_type: str, item_id: int | None) -> bool:
    forms = isbn_holder.stored_forms(db, isbn)
    return db.execute(
        f"SELECT 1 FROM items_live WHERE media_type = ? AND id IS NOT ? "
        f"AND isbn IN ({','.join('?' * len(forms))})", (media_type, item_id, *forms)).fetchone() is not None


def _refresh(db, item_id: int, book: Book, sent: dict[str, Any], *,
             fill_only: bool) -> tuple[bool, dict[str, Any]]:
    """Write what Kavita says anew. Returns whether the item changed, and the new
    `sent`. A value that Kavita no longer sends is not taken off the item."""
    fields = _values(book.fields)
    new = {name: value for name, value in fields.items() if sent.get(name) != value}
    if any(name in new for name in _SERIES):  # one fact: the number belongs to the name
        new.update({name: fields[name] for name in _SERIES})
    if not new:
        return False, sent
    row = db.execute("SELECT * FROM items_live WHERE id = ?", (item_id,)).fetchone()
    writes = {name: value for name, value in new.items() if not _agrees(name, row[name], value)}
    if fill_only:
        writes = {name: value for name, value in writes.items()
                  if row["series_name" if name in _SERIES else name] in (None, "")}
    refused = False
    if "isbn" in writes and _isbn_taken(db, writes["isbn"], row["media_type"], item_id):
        refused = True
        del writes["isbn"]
    if writes:
        try:
            update_item_fields(db, item_id, writes, joins=series_defaults.SYNC)
        except IdentifierInTrash:  # raised before the first write
            refused = True
            del writes["isbn"]
            if writes:
                update_item_fields(db, item_id, writes, joins=series_defaults.SYNC)
    if refused:
        # Not remembered, so that it arrives once the other item is gone.
        del new["isbn"]
    return bool(writes), {**sent, **new}


def _agrees(name: str, stored: Any, value: Any) -> bool:
    if stored == value:
        return True
    if not stored:
        return False
    if name == "authors":  # the same people in another order
        return sorted(map(str.strip, stored.split(","))) == sorted(map(str.strip, value.split(",")))
    if name == "isbn":  # an old item holds the ISBN-10
        return isbn_svc.canonical_isbn_pair(stored) == isbn_svc.canonical_isbn_pair(value)
    return False


# --- after the books ---------------------------------------------------------


def libraries_with_books(db) -> set[int]:
    """The Kavita libraries that a record says had a book at the last look, for
    items that are not in Trash."""
    return {row[0] for row in db.execute(
        "SELECT DISTINCT library_id FROM kavita_records WHERE missing_since IS NULL "
        "AND item_id IN (SELECT id FROM items_live)")}


def mark_missing(db, library_ids: Iterable[int], seen: Iterable[int]) -> None:
    """Note every book of these libraries that Kavita did not show. The item stays
    as it is. Only for a library that was read to its end."""
    ids, seen = list(library_ids), set(seen)
    if not ids:
        return
    gone = [
        (row["id"],) for row in db.execute(
            f"SELECT id, chapter_id FROM kavita_records WHERE library_id IN ({','.join('?' * len(ids))}) "
            f"AND missing_since IS NULL AND {_IN_SCOPE}", ids)
        if row["chapter_id"] not in seen
    ]
    db.executemany("UPDATE kavita_records SET missing_since = datetime('now') WHERE id = ?", gone)


def count_missing(db) -> int:
    """How many items were in Kavita and are no longer."""
    return db.execute(
        "SELECT COUNT(*) FROM items_live WHERE id IN (SELECT item_id FROM kavita_records "
        "GROUP BY item_id HAVING COUNT(missing_since) = COUNT(*))").fetchone()[0]


def link_pending(db) -> list[int]:
    """Items the sync made and has not yet linked to their other formats."""
    return [row[0] for row in db.execute(
        "SELECT DISTINCT item_id FROM kavita_records WHERE link_pending = 1 "
        "AND item_id IN (SELECT id FROM items_live) ORDER BY item_id")]


def linked(db, item_ids: Iterable[int]) -> None:
    db.executemany(
        f"UPDATE kavita_records SET link_pending = 0 WHERE item_id = ? AND {_IN_SCOPE}",
        [(item_id,) for item_id in item_ids])


def reparent(db, keep_id: int, other_id: int) -> None:
    """Move the records of an item that is merged away. The kept item's details
    are a person's choice, so from then on a sync only fills what is empty."""
    db.execute("UPDATE kavita_records SET item_id = ?, adopted = 1 WHERE item_id = ?", (keep_id, other_id))


def places(db, item_ids: Iterable[int]) -> dict[int, sqlite3.Row]:
    """Where to open each item in Kavita: the EPUB before the PDF. An item that is
    not in Kavita now is absent, and so is a private one this reader may not see."""
    ids = list(dict.fromkeys(item_ids))
    if not ids:
        return {}
    rows = db.execute(
        "SELECT item_id, library_id, series_id, chapter_id FROM kavita_records "
        f"WHERE item_id IN ({','.join('?' * len(ids))}) AND chapter_id IS NOT NULL "
        "AND missing_since IS NULL AND item_id IN (SELECT id FROM items "
        "WHERE household_id = (SELECT household_id FROM temp._scope) "
        f"AND {household.visible_sql('items')}) "
        # COALESCE: LIKE says NULL for a record without a path.
        "ORDER BY COALESCE(file_path LIKE '%.pdf', 0), id", ids)
    found: dict[int, sqlite3.Row] = {}
    for row in rows:
        found.setdefault(row["item_id"], row)
    return found
