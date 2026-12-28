"""Read-only edition checks for a book whose retailer barcode was not found."""

from dataclasses import dataclass
import re

from app.services import isbn as isbn_svc, isbn_holder, legacy_book, upc as upc_svc


@dataclass(frozen=True, slots=True)
class Match:
    item_id: int
    title: str
    media_type: str
    by_isbn: bool
    by_retailer: bool


@dataclass(frozen=True, slots=True)
class Review:
    scanned: str
    upc: str
    isbn: str | None
    matches: tuple[Match, ...]


def retailer_code(scanned: str) -> str | None:
    """Only a whole retail barcode. A price-point UPC needs its own supplement."""
    if not re.fullmatch(r"[0-9]{12,13}", scanned) or legacy_book.incomplete(scanned):
        return None
    valid, code = upc_svc.canonical_retail_barcode(scanned)
    return code if valid else None


def standard_isbn(number: str) -> str | None:
    if not isinstance(number, str) or not re.fullmatch(r"[0-9Xx -]+", number):
        return None
    pair = isbn_svc.canonical_isbn_pair(number)
    return pair[0] if pair else None


def review(db, *, scanned: str, isbn: str = "") -> Review:
    """Check both numbers in the caller's scoped snapshot, including other formats.

    A match by one number cannot hide a different item holding the other. Show
    only visible titles; no visible match is not permission to insert or restore.
    The confirmation must repeat the check under its own write lock.
    """
    upc = retailer_code(scanned)
    if upc is None:
        raise ValueError("retailer")
    isbn13 = None
    forms = []
    if isbn.strip():
        isbn13 = standard_isbn(isbn)
        if isbn13 is None:
            raise ValueError("isbn")
        # Keep Shelf's wider legacy equivalence for stored text. A match is
        # a reason to review an existing item, never to rewrite its identifier.
        forms = isbn_holder.stored_forms(db, isbn13)

    # Check both UPC-A spellings. Never look for either in the ISBN column,
    # or an ISBN in the UPC column.
    codes = [upc, upc[1:]] if upc.startswith("0") else [upc]
    slots = ", ".join("?" for _ in codes)
    where = f"upc IN ({slots})"
    if forms:
        where += f" OR isbn IN ({', '.join('?' for _ in forms)})"
    rows = db.execute(
        f"SELECT id, title, media_type, upc, isbn FROM items_live WHERE {where} ORDER BY id",
        [*codes, *forms],
    )
    matches = tuple(Match(row["id"], row["title"], row["media_type"], row["isbn"] in forms, row["upc"] in codes)
                    for row in rows)
    return Review(scanned, upc, isbn13, matches)
