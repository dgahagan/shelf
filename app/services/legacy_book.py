"""Conservative support for legacy price-point UPC-A + 5 book barcodes.

Before Bookland EAN became the normal book barcode, many US paperbacks
carried a shared price-point UPC-A and a five-digit title supplement.  The
UPC identifies a publisher/price family; the supplement supplies the title
number.  Treating that UPC as an ordinary product barcode can therefore file
the wrong book.

This module recognizes only the publishers in its table and produces the
small set of checksum-valid ISBN candidates implied by their known ISBN
prefixes.  The caller verifies those candidates through Shelf's normal
metadata cascade.  It must not choose between multiple verified matches by
guesswork, nor file a single match whose table row no real book has proved.
"""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Literal

from app.config import BOOK_MEDIA_TYPES, MEDIA_TYPES
from app.services import isbn as isbn_svc
from app.services import upc as upc_svc


@dataclass(frozen=True, slots=True)
class LegacyBookBarcode:
    """The parsed identity of a supported legacy barcode."""

    upc: str
    supplement: str
    isbn10_prefixes: tuple[str, ...]
    proved_prefixes: frozenset[str] = frozenset()


@dataclass(frozen=True, slots=True)
class LegacyBookMatch:
    """One candidate positively verified by the normal metadata cascade."""

    isbn13: str
    metadata: dict[str, Any]
    source: str
    hc_ids: dict[str, Any]
    cascade: Any


ResolutionOutcome = Literal[
    "not_legacy",
    "found",
    "unproved",
    "not_found",
    "ambiguous",
    "inconclusive",
]


@dataclass(frozen=True, slots=True)
class LegacyBookResolution:
    outcome: ResolutionOutcome
    candidates: tuple[str, ...] = ()
    matches: tuple[LegacyBookMatch, ...] = ()
    isbn13: str | None = None
    metadata: dict[str, Any] | None = None
    source: str = "manual"
    hc_ids: dict[str, Any] | None = None
    cascade: Any = None


# There is no official list of these pairs, and nothing in the UPC gives the
# ISBN prefix.  A row needs a named source: inferring a global prefix rule
# would recreate the wrong-book failure this module is designed to prevent.
#
# SOURCE_SCHOLASTIC: Shelf's own row, from books in hand (issue #88).
# SOURCE_BOOKSCAN: Andrew Plotkin's Book-Scanning Project, 2000.  Its rows come
#   from books that carry both barcodes.
# SOURCE_TELLICO: readerware-to-tellico (Unlicense).  It holds all the rows of
#   SOURCE_BOOKSCAN; only its alternative ISBN prefixes for them are used here.
SOURCE_SCHOLASTIC = "https://github.com/dgahagan/shelf/issues/88"
SOURCE_BOOKSCAN = "https://www.eblong.com/zarf/bookscan/shelvescripts/upc-map"
SOURCE_TELLICO = "https://github.com/DryHumour/readerware-to-tellico (cmd/upc.go)"

_SCHOLASTIC = "078073"


@dataclass(frozen=True, slots=True)
class PublisherRow:
    """The ISBN-10 prefixes one six-digit UPC prefix can stand for.

    ``proved`` holds the prefixes a real book confirmed: only their single
    match may be filed without asking.
    """

    isbn10_prefixes: tuple[str, ...]
    sources: tuple[str, ...]
    proved: frozenset[str] = frozenset()


_BOOKSCAN_ROWS: dict[str, str] = {
    "014794": "08041", "018926": "0445", "027778": "0449", "037145": "0812",
    "042799": "0785", "043144": "0688", "044903": "0312", "045863": "0517",
    "046594": "0064", "047132": "0152", "051487": "08167", "051488": "0140",
    "060771": "0002", "065373": "0373", "070992": "0523", "070993": "0446",
    "070999": "0345", "071001": "0380", "071009": "0440", "071125": "088677",
    "071136": "0451", "071149": "0451", "071152": "0515", "071162": "0451",
    "071268": "08217", "071831": "0425", "071842": "08439", "072742": "0441",
    "076714": "0671", "076783": "0553", "076814": "0449", "078021": "0872",
    "079808": "0394", "090129": "0679", "099455": "0061", "099769": "0451",
}

_TELLICO_ALTERNATIVES: dict[str, tuple[str, ...]] = {
    "037145": ("0765",),
    "046594": ("0694",),
    "076714": ("0743", "07434"),
    "076814": ("0445",),
}

# Issue #340: *Other* (Tor), *Dune* (Berkley) and *This Immortal* (Baen).
_PROVED_BY_A_BOOK = {("037145", "0812"), ("071831", "0425"), ("076714", "0671")}


def _bookscan_row(upc_prefix: str, isbn_prefix: str) -> PublisherRow:
    alternatives = _TELLICO_ALTERNATIVES.get(upc_prefix, ())
    return PublisherRow(
        (isbn_prefix, *alternatives),
        (SOURCE_BOOKSCAN, SOURCE_TELLICO) if alternatives else (SOURCE_BOOKSCAN,),
        frozenset({isbn_prefix} if (upc_prefix, isbn_prefix) in _PROVED_BY_A_BOOK else ()),
    )


_PUBLISHER_PREFIXES: dict[str, PublisherRow] = {
    _SCHOLASTIC: PublisherRow(
        ("0590", "0439"), (SOURCE_SCHOLASTIC,), frozenset({"0590", "0439"})
    ),
    **{upc: _bookscan_row(upc, isbn) for upc, isbn in _BOOKSCAN_ROWS.items()},
}


def applies_to_pick(raw: str, media_type: str | None) -> bool:
    """Whether an Add scan of ``raw`` is read as an older book under this pick.

    Some of these UPC prefixes may also be on films, music or games, so a
    picked type outside the book family outranks the table. Auto, and any
    value that is no media type, is not a pick. Scholastic's prefix is read as
    a book whatever is picked (issue #90).
    """

    digits = upc_svc.normalize_barcode(raw)
    if len(digits) in (13, 18) and digits.startswith("0"):
        digits = digits[1:]
    if digits.startswith(_SCHOLASTIC):
        return True
    return media_type not in MEDIA_TYPES or media_type in BOOK_MEDIA_TYPES


def parse(raw: str) -> LegacyBookBarcode | None:
    """Parse a supported UPC-A + 5 barcode, or return ``None``.

    A few scanners emit the UPC-A as its exact leading-zero EAN-13 form.  A
    non-zero EAN-13 prefix is not equivalent and is deliberately rejected.
    ``normalize_barcode`` provides the same separator-tolerant behavior as
    the rest of Shelf's scan paths.
    """

    digits = upc_svc.normalize_barcode(raw)
    if len(digits) == 18 and digits.startswith("0"):
        digits = digits[1:]
    if len(digits) != 17:
        return None

    upc = digits[:12]
    supplement = digits[12:]
    if not upc_svc.validate_upc(upc):
        return None

    row = _PUBLISHER_PREFIXES.get(upc[:6])
    if row is None:
        return None
    return LegacyBookBarcode(upc, supplement, row.isbn10_prefixes, row.proved)


def incomplete(raw: str) -> str | None:
    """Return the bare UPC-A if it is a *known* legacy book barcode, else ``None``.

    This recognizes a specific, evidence-backed publisher prefix — never a
    shape. A bare 12-digit UPC-A with no supplement does not by itself
    identify a book (the supplement carries the title number), so nothing is
    ever mapped or stored under it; the caller's only use for this result is
    to prompt for the missing five digits.

    Accepts 12 digits, or 13 with a leading zero (the same UPC-A-as-EAN-13
    tolerance ``parse`` applies at the 18/17 boundary). Any other length
    returns ``None``, which keeps this function and ``parse`` disjoint by
    construction: a 17- or 18-digit input is never "incomplete".
    """

    digits = upc_svc.normalize_barcode(raw)
    if len(digits) == 13 and digits.startswith("0"):
        digits = digits[1:]
    if len(digits) != 12:
        return None

    if not upc_svc.validate_upc(digits):
        return None
    if digits[:6] not in _PUBLISHER_PREFIXES:
        return None
    return digits


def complete(raw: str, supplement: str) -> str | None:
    """Combine a known-incomplete UPC-A with a typed five-digit supplement.

    Returns the same 17-digit form ``parse`` accepts, or ``None`` if ``raw``
    is not a recognized legacy UPC or ``supplement`` is not exactly five
    digits once normalized. ``supplement`` is user-typed input and may be
    anything, including empty or non-numeric junk; this never raises on it.
    """

    upc = incomplete(raw)
    if upc is None:
        return None

    digits = upc_svc.normalize_barcode(supplement)
    if len(digits) != 5:
        return None
    return upc + digits


def mapping_key(raw: str) -> str | None:
    """Return the canonical 17-digit identity shared by supported forms."""

    barcode = parse(raw)
    return None if barcode is None else barcode.upc + barcode.supplement


def _isbn10_check_digit(body9: str) -> str:
    """Return the ISBN-10 check character for nine numeric body digits."""

    total = sum(int(digit) * (10 - index) for index, digit in enumerate(body9))
    check = (11 - (total % 11)) % 11
    return "X" if check == 10 else str(check)


def _candidates(raw: str) -> dict[str, bool]:
    """Each ISBN-13 candidate of ``raw``, and whether a proved prefix gave it.

    A publisher prefix longer than four digits leaves less room for the title
    number, so only the last digits of the supplement are used.
    """

    barcode = parse(raw)
    if barcode is None:
        return {}

    candidates: dict[str, bool] = {}
    for prefix in barcode.isbn10_prefixes:
        body9 = prefix + barcode.supplement[len(prefix) - 4:]
        if len(body9) != 9 or not body9.isdigit():
            continue
        isbn10 = body9 + _isbn10_check_digit(body9)
        if not isbn_svc.validate_isbn10(isbn10):
            continue
        isbn13 = isbn_svc.isbn10_to_isbn13(isbn10)
        if isbn13:
            candidates[isbn13] = (
                candidates.get(isbn13, False) or prefix in barcode.proved_prefixes
            )
    return candidates


def isbn13_candidates(raw: str) -> tuple[str, ...]:
    """Generate only checksum-valid ISBN-13 candidates implied by ``raw``."""

    return tuple(_candidates(raw))


LookupResult = tuple[dict[str, Any] | None, str, dict[str, Any], Any]
Lookup = Callable[[str], Awaitable[LookupResult]]


async def resolve(raw: str, lookup: Lookup) -> LegacyBookResolution:
    """Verify every candidate without converting provider uncertainty to a miss.

    Exactly one positive result is enough for automatic resolution only when
    every other candidate was checked and reported an ordinary miss, and only
    under a prefix a real book proved: otherwise it is ``unproved``, which the
    caller shows for confirmation and never files by itself.  A
    transport, rate-limit, or credential failure on another candidate also
    makes a single match ``unproved``: the refused one could be the book in
    hand, but the user can see whether the one found is.  With no match at all
    such a failure is ``inconclusive``, never a miss.  Multiple positive results
    remain explicitly ambiguous so the user can choose the physical book.
    """

    proved = _candidates(raw)
    candidates = tuple(proved)
    if not candidates:
        return LegacyBookResolution("not_legacy")

    matches: list[LegacyBookMatch] = []
    inconclusive = False
    for candidate in candidates:
        metadata, source, hc_ids, cascade = await lookup(candidate)
        if metadata:
            matches.append(
                LegacyBookMatch(
                    isbn13=candidate,
                    metadata=metadata,
                    source=source,
                    hc_ids=hc_ids,
                    cascade=cascade,
                )
            )
            continue

        outcome = getattr(cascade, "outcome", "no_match")
        if outcome not in {"no_match", "no_credential"}:
            inconclusive = True

    verified = tuple(matches)
    if inconclusive and not matches:
        return LegacyBookResolution(
            "inconclusive", candidates=candidates, matches=verified
        )
    if len(matches) > 1:
        return LegacyBookResolution(
            "ambiguous", candidates=candidates, matches=verified
        )
    if not matches:
        return LegacyBookResolution("not_found", candidates=candidates)

    match = matches[0]
    if inconclusive or not proved[match.isbn13]:
        return LegacyBookResolution(
            "unproved", candidates=candidates, matches=verified
        )
    return LegacyBookResolution(
        "found",
        candidates=candidates,
        matches=verified,
        isbn13=match.isbn13,
        metadata=match.metadata,
        source=match.source,
        hc_ids=match.hc_ids,
        cascade=match.cascade,
    )
