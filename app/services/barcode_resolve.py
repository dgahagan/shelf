"""Resolve a scanned barcode to the item it names — and, for a copy label, the copy.

One question every existing-item scan mode asks first: *what is this barcode?*
A generated copy label (`SHF-000012`), a hand-typed copy barcode, an ISBN, or a
UPC. The answer is a `Match`.

**`Match` is the item row as a `dict`** — `SELECT i.*` plus `location_name`, the
shape every mode has always read (`item["id"]`, `item.get("media_type")`,
`item["title"]`) — with seven more keys:

- `copy_id`, `copy_number`, `copy_location_id`, `copy_location_name` — set only
  when the match came from a copy barcode, `None` otherwise. A mode that acts on
  the exact copy reads `copy_id`; one that acts on the item ignores all four.
- `copy_in_trash` — `True` when the copy is trashed and its item is live. The
  row's `deleted_at` then carries the *copy's* stamp, so the dispatcher's
  existing `item.get("deleted_at")` check still routes to the in-Trash card. A
  trashed *item* carries the item's own `deleted_at` and `copy_in_trash` stays
  `False`.
- `copy_left_on`, `copy_left_reason` — set only when the match is a copy that
  has left (donated, sold and so on), `None` otherwise. Such a copy is not
  trashed, so its row carries no `deleted_at`: a mode must test these two before
  it acts, or it would treat a copy that is gone as one on the shelf. An item
  in Trash outranks it, because the item's own stamp still routes first.

A dict rather than a dataclass because every caller already indexes it, and
`tests/test_upc_manual_add.py` from-imports the old resolver by name.

**Copy barcode first.** An exact copy label is the more specific claim: a
hand-typed copy barcode shaped like an ISBN names that copy, not the book. The
copy read compares `raw` as typed — it never goes through `detect_barcode_type`,
which would reshape it.

**ISBN order.** One ISBN can name several records. The read picks live before
trashed, then a record that can sit on a shelf before an ebook or a record
linked to Audiobookshelf, then the lowest id. It is an order, not a filter: an
ebook alone still resolves.

An old row can hold the ISBN-10, or a text with hyphens or spaces, so the read
looks for every form the library stores (`isbn_holder.stored_forms`). Of two
rows that are alike in the rest, the one stored under the ISBN-13 comes before
the lower id. A code with a wrong check digit is compared only as scanned: a
computed digit would name a book nobody scanned.

A barcode can be on two items too, of different types: live before trashed, an
owned one before one that is not, then the lowest id.

**`shelf_hint`.** Shelf Fill passes its media-type choice, because the scan puts
an object on a shelf. The ISBN read then picks by type, live records before
trashed. Within each group: the type Add would file; else, for a printed type,
another printed record; else, unless the user chose a book type, an audiobook
that can be an object (not linked to Audiobookshelf, or with a live copy). Two
rows of one type go in the order above. If nothing fits the answer is `None`,
and Add files the physical edition. Any string is a hint, the empty one
included. Copy barcodes and UPCs ignore it.

Split from `app/routers/items_scan_modes.py` (`_find_item_by_barcode`, which is
now a shim over `resolve`) by the copy-labels plan, 2026-10-19.
"""

from contextlib import nullcontext

from app.config import BOOK_MEDIA_TYPES, canonical_media_type
from app.database import get_db
from app.services import detect
from app.services import isbn as isbn_svc
from app.services import isbn_holder, lists
from app.services import upc as upc_svc

#: A `Match` is a dict; the contract is the module docstring above.
Match = dict

#: These three stand in for each other: which one a printed book is filed under
#: is a cataloguing judgement about one object, not a different edition.
_PRINT_FAMILY = frozenset({"book", "comic", "manga"})

_NO_COPY = {
    "copy_id": None,
    "copy_number": None,
    "copy_location_id": None,
    "copy_location_name": None,
    "copy_in_trash": False,
    "copy_left_on": None,
    "copy_left_reason": None,
}


def current_item(db, match: Match, copy_row) -> Match:
    """`match` re-pointed at the item that owns `copy_row` now.

    For a mode that re-reads the labelled copy under its write lock. `resolve`
    ran on its own connection before that lock, and an item merge in between
    reparents (and renumbers) the copy, so the card and the scan log would
    otherwise name the merged-away item while the write lands on the survivor's
    copy. `copy_row` needs `item_id` and `copy_number`; the item read goes
    through `items_live`, which `copies_live` has already made live.
    """
    if copy_row["item_id"] == match["id"] and copy_row["copy_number"] == match["copy_number"]:
        return match
    item = db.execute(
        "SELECT i.*, l.name AS location_name FROM items_live i "
        "LEFT JOIN locations_live l ON i.location_id = l.id WHERE i.id = ?",
        (copy_row["item_id"],),
    ).fetchone()
    if item is None:
        return match
    return {**match, **dict(item), "copy_number": copy_row["copy_number"]}


def _shelf_row(db, rows, hint: str, isbn: str):
    """The row of `rows` (all on one ISBN) to shelve, or `None`. One stored as
    `isbn` itself comes before one stored under another form."""
    wanted = detect.detect_media_type("isbn", hint, None, None).media_type
    # A stale "DVD" hint counts as Auto, as it does for `detect_media_type`.
    chose_book_type = canonical_media_type(hint) in BOOK_MEDIA_TYPES

    def is_object(row):
        return row["abs_id"] is None or db.execute(
            "SELECT 1 FROM copies_live WHERE item_id = ? LIMIT 1", (row["id"],)
        ).fetchone() is not None

    live = [r for r in rows if r["deleted_at"] is None]
    trashed = [r for r in rows if r["deleted_at"] is not None]
    for group in (live, trashed):
        group.sort(key=lambda r: (r["isbn"] != isbn, r["id"]))
        for row in group:
            if row["media_type"] == wanted:
                return row
        if wanted in _PRINT_FAMILY:
            for row in group:
                if row["media_type"] in _PRINT_FAMILY:
                    return row
        if not chose_book_type:
            for row in group:
                if row["media_type"] == "audiobook" and is_object(row):
                    return row
    return None


def resolve(raw: str, *, shelf_hint: str | None = None) -> Match | None:
    """Find the item (and copy) a scanned barcode names, or `None`.

    `shelf_hint` is Shelf Fill's media-type choice; see the module docstring.
    """
    return _resolve(raw, shelf_hint=shelf_hint)


def reserved(db, raw: str) -> bool:
    """Is this exact copy label or product code taken, including in Trash?

    For an edition review the caller checks both UPC spellings, and each
    ISBN form. Use its transaction. Do not expose physical rows to the card.
    """
    return _resolve(raw, db=db) is not None


def book_add_conflict(db, codes: set[str], isbn_only: set[int]) -> str | None:
    """Check the reviewed ISBN holders and all codes in the caller's snapshot.

    Only the live view can establish which holders may be noted. A physical
    hit outside those ISBN claims is a veto, never a source of titles or ids.
    """
    if not isbn_only:
        return "reserved" if any(reserved(db, code) for code in codes) else None
    marks = ", ".join("?" for _ in isbn_only)
    rows = db.execute(
        "SELECT i.id, i.media_type, i.abs_id, EXISTS (SELECT 1 FROM copies_live c WHERE c.item_id = i.id) "
        f"FROM items_live i WHERE i.id IN ({marks}) AND i.owned = 1 "
        "AND i.media_type IN ('audiobook', 'ebook') "
        f"AND NOT {lists.WISHLISTED_SQL}",
        tuple(isbn_only),
    )
    # SQLite's one-argument trim removes only ASCII spaces. A blank
    # identifier does not establish an Audiobookshelf link.
    holders = {item_id: has_copy or (kind == "audiobook" and not (isinstance(link, str) and link.strip()))
               for item_id, kind, link, has_copy in rows}
    notes = frozenset(holders)
    if notes != isbn_only:
        return "held"
    if any(_resolve(code, db=db, book_notes=notes) is not None for code in codes):
        return "reserved"
    # Test the physical reservation first: even this row's own label vetoes.
    return "held" if any(holders.values()) else None


def _resolve(raw: str, *, shelf_hint: str | None = None, db=None,
             book_notes: frozenset[int] = frozenset()) -> Match | None:
    exact_upc = db is not None
    with nullcontext(db) if exact_upc else get_db() as db:
        # Physical on both tables, and so is the join: this read exists to
        # find the row the view hides, not to predict a UNIQUE violation
        # (G107's second class). A trashed copy or a trashed item must still
        # resolve, so the scan can report it instead of "not in collection".
        row = db.execute(
            "SELECT i.*, l.name AS location_name, c.id AS copy_id, "
            "c.copy_number, c.location_id AS copy_location_id, "
            "cl.name AS copy_location_name, "
            "c.left_on AS copy_left_on, c.left_reason AS copy_left_reason, "
            "COALESCE(i.deleted_at, c.deleted_at) AS trash_stamp, "
            "(i.deleted_at IS NULL AND c.deleted_at IS NOT NULL) AS copy_trashed "
            "FROM item_copies c JOIN items i ON i.id = c.item_id "
            "LEFT JOIN locations_live l ON i.location_id = l.id "
            "LEFT JOIN locations_live cl ON c.location_id = cl.id "
            "WHERE c.copy_barcode = ? AND i.household_id = (SELECT household_id FROM temp._scope) "
            "ORDER BY i.deleted_at IS NOT NULL, c.deleted_at IS NOT NULL, c.id",
            (raw,),
        ).fetchone()
        if row:
            match = dict(row)
            # The row's own `deleted_at` becomes the item's stamp, else the
            # copy's — a key in the returned dict, never a column write (the
            # Trash funnel's source pin counts assignments, and this is none).
            stamp, trashed = match.pop("trash_stamp"), match.pop("copy_trashed")
            return {**match, "deleted_at": stamp, "copy_in_trash": bool(trashed)}

        barcode_type = upc_svc.detect_barcode_type(raw)
        # to_isbn13() zero-pads a UPC-A into an ISBN-shaped string, so a UPC must
        # not be looked up against items.isbn — that is what mis-filed them (#20).
        is_isbn = barcode_type != "upc" and isbn_svc.to_isbn13(raw) is not None
        upc_norm = (raw if exact_upc else upc_svc.normalize_upc(raw)) if barcode_type == "upc" else None

        if is_isbn:
            # The code as scanned, not `to_isbn13`'s answer: that computes a
            # fresh check digit for an ISBN-10, so a wrong one would pass (G240).
            pair = isbn_svc.canonical_isbn_pair(raw)
            isbn = pair[0] if pair else isbn_svc.normalize_isbn(raw)
            forms = isbn_holder.stored_forms(db, isbn)
            marks = ", ".join("?" for _ in forms)
            rows = db.execute(
                "SELECT i.*, l.name as location_name FROM items i "
                f"LEFT JOIN locations_live l ON i.location_id = l.id WHERE i.isbn IN ({marks}) "
                "AND i.household_id = (SELECT household_id FROM temp._scope) "
                # Live wins over Trash; then a shelf object over an ebook or an
                # Audiobookshelf-linked row (an order, never a filter).
                "ORDER BY i.deleted_at IS NOT NULL, (i.media_type = 'ebook' OR i.abs_id IS NOT NULL), "
                "i.isbn IS NOT ?, i.id",
                (*forms, isbn),
            ).fetchall()
            if exact_upc and book_notes:
                # Only here: even a noted item's own copy label or UPC vetoes.
                # The first ISBN hit can hide another holder, including in Trash.
                item = next((row for row in rows if row["id"] not in book_notes), None)
            elif shelf_hint is None:
                item = rows[0] if rows else None
            else:
                item = _shelf_row(db, rows, shelf_hint, isbn)
            if item:
                return {**dict(item), **_NO_COPY}
        if upc_norm:
            item = db.execute(
                "SELECT i.*, l.name as location_name FROM items i "
                "LEFT JOIN locations_live l ON i.location_id = l.id WHERE i.upc = ? "
                "AND i.household_id = (SELECT household_id FROM temp._scope) "
                # Live wins over Trash, then an owned item over a wish.
                "ORDER BY i.deleted_at IS NOT NULL, i.owned = 0, i.id",
                (upc_norm,),
            ).fetchone()
            if item:
                return {**dict(item), **_NO_COPY}
    return None
