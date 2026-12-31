"""UPC/EAN barcode detection and validation."""

import re


def normalize_barcode(raw: str) -> str:
    return re.sub(r"[^0-9]", "", raw.strip())


def normalize_upc(raw: str) -> str:
    """Canonical storage form for a UPC/EAN barcode: EAN-13.

    UPC-A is EAN-13 with a leading zero, so the same disc scanned as a
    12-digit UPC-A and as a 13-digit EAN-13 has to land on one value or the
    duplicate check silently misses. Everything is stored padded to 13.
    Idempotent — passing an already-canonical code back through is a no-op.

    This is the *storage* form only. External lookups (UPC Item DB, TMDb)
    still get the barcode as scanned.
    """
    code = normalize_barcode(raw)
    if len(code) == 12:
        code = "0" + code
    return code


def match_codes(value: str | None) -> list[str]:
    """Every form a scanner can read a stored UPC/EAN in: the 13 digits, and
    the 12 when the first is a zero. Sorted; `[]` for none.

    A 977 code gives none: it names the magazine and not the issue, so a match
    on it would answer for every other issue too.
    """
    code = normalize_upc(value or "")
    if not code or (len(code) == 13 and code.startswith("977")):
        return []
    return sorted({code, code[1:]} if len(code) == 13 and code[0] == "0" else {code})


def detect_barcode_type(code: str) -> str:
    """Detect barcode type: 'isbn', 'upc', or 'unknown'."""
    code = normalize_barcode(code)

    if len(code) == 10:
        return "isbn"  # ISBN-10
    if len(code) == 13:
        if code.startswith("978") or code.startswith("979"):
            return "isbn"
        return "upc"  # EAN-13 (non-ISBN)
    if len(code) == 12:
        return "upc"  # UPC-A
    return "unknown"


def validate_upc(code: str) -> bool:
    """Validate a UPC-A (12-digit) check digit.

    UPC-A weights positions 1, 3, 5, ... by three and positions 2, 4, 6, ...
    by one. The previous implementation had those weights reversed, which
    rejected valid retail barcodes such as 078073003501.
    """
    code = normalize_barcode(code)
    if len(code) != 12 or not code.isdigit():
        return False
    total = sum(int(d) * (3 if i % 2 == 0 else 1) for i, d in enumerate(code[:11]))
    check = (10 - (total % 10)) % 10
    return int(code[11]) == check


def validate_ean13(code: str) -> bool:
    """Validate a 13-digit EAN check digit."""
    code = normalize_barcode(code)
    if len(code) != 13 or not code.isdigit():
        return False
    total = sum(
        int(digit) * (3 if index % 2 else 1)
        for index, digit in enumerate(code[:12])
    )
    return (10 - (total % 10)) % 10 == int(code[-1])


def canonical_retail_barcode(value: str | None) -> tuple[bool, str | None]:
    """Validate an editable UPC-A/EAN-13 and return EAN-13 storage form.

    Empty input clears the field. Bookland 978/979 carriers belong to the
    ISBN field and are deliberately refused here.
    """
    raw = str(value or "").strip()
    if not raw:
        return True, None
    code = normalize_barcode(raw)
    if len(code) == 12:
        if not validate_upc(code):
            return False, None
        return True, normalize_upc(code)
    if len(code) == 13:
        if code.startswith(("978", "979")) or not validate_ean13(code):
            return False, None
        return True, code
    return False, None
