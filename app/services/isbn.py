import re


def normalize_isbn(isbn: str) -> str:
    return re.sub(r"[^0-9X]", "", isbn.upper())


def isbn10_to_isbn13(isbn10: str) -> str | None:
    if len(isbn10) != 10 or not isbn10[:9].isdigit():
        return None
    digits = "978" + isbn10[:9]
    check = sum(int(d) * (1 if i % 2 == 0 else 3) for i, d in enumerate(digits))
    check = (10 - (check % 10)) % 10
    return digits + str(check)


def to_isbn13(raw: str) -> str | None:
    """Return Shelf's historical 13-digit barcode/ISBN representation.

    This helper is intentionally permissive. It is used by legacy lookup and
    compatibility paths as well as by ISBN code, so checksum enforcement does
    not belong here. User-facing ISBN write boundaries must use
    ``canonical_isbn_pair`` instead.
    """
    isbn = normalize_isbn(raw)
    # UPC-A (12 digits) -> EAN-13 by prepending 0
    if len(isbn) == 12 and isbn.isdigit():
        isbn = "0" + isbn
    if len(isbn) == 13 and isbn.isdigit():
        return isbn
    if len(isbn) == 10:
        return isbn10_to_isbn13(isbn)
    return None


def validate_isbn10(s: str) -> bool:
    if not isinstance(s, str) or not s:
        return False
    isbn = normalize_isbn(s)
    if len(isbn) != 10:
        return False
    if not isbn[:9].isdigit():
        return False
    if not (isbn[9].isdigit() or isbn[9] == "X"):
        return False
    digits = [10 if c == "X" else int(c) for c in isbn]
    total = sum((10 - i) * d for i, d in enumerate(digits))
    return total % 11 == 0


def validate_isbn13(s: str) -> bool:
    if not isinstance(s, str) or not s:
        return False
    isbn = normalize_isbn(s)
    if len(isbn) != 13 or not isbn.isdigit():
        return False
    if not (isbn.startswith("978") or isbn.startswith("979")):
        return False
    total = sum(int(d) * (1 if i % 2 == 0 else 3) for i, d in enumerate(isbn))
    return total % 10 == 0


def isbn13_to_isbn10(isbn13: str) -> str | None:
    if len(isbn13) != 13 or not isbn13.isdigit() or not isbn13.startswith("978"):
        return None
    body = isbn13[3:12]
    total = sum(int(d) * (10 - i) for i, d in enumerate(body))
    check = (11 - (total % 11)) % 11
    check_char = "X" if check == 10 else str(check)
    return body + check_char


def canonical_isbn_pair(raw: str) -> tuple[str, str | None] | None:
    """Validate an ISBN and return its canonical ISBN-13/ISBN-10 pair.

    This is for persistence boundaries where the value is known to be an
    ISBN, not a generic retail barcode. A 979 ISBN has no ISBN-10 equivalent,
    so the second element is ``None``.
    """
    if not isinstance(raw, str) or not raw.strip():
        return None
    isbn = normalize_isbn(raw)
    if validate_isbn10(isbn):
        isbn13 = isbn10_to_isbn13(isbn)
        return (isbn13, isbn) if isbn13 else None
    if validate_isbn13(isbn):
        return isbn, isbn13_to_isbn10(isbn)
    return None


def clean_asin(value) -> str | None:
    """Return an upper-cased 10-character ASIN, or ``None``.

    Strips surrounding spaces and tabs only (not newlines) so a value with a
    trailing newline is refused rather than silently repaired.
    """
    if not isinstance(value, str):
        return None
    v = value.strip(" \t").upper()
    return v if re.fullmatch(r"[A-Z0-9]{10}", v) else None


def match_codes(*values) -> list[str]:
    """Every barcode form an item can be matched by: each value normalized,
    plus its ISBN-13/ISBN-10 conversion when one exists. Sorted, deduplicated.

    Shared by `store.store_data` (the offline verdict dataset) and
    `cross_library.owned_codes` (the "Also in" note) so both match the same
    codes. No checksum validation: a non-convertible digit string is kept as is.
    """
    codes = set()
    for value in values:
        if not value:
            continue
        c = normalize_isbn(value)
        if not c:
            continue
        codes.add(c)
        conv = isbn13_to_isbn10(c) if len(c) == 13 else isbn10_to_isbn13(c)
        if conv:
            codes.add(conv)
    return sorted(codes)
