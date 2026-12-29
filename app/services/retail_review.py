"""Short-lived review of a book missed by a retailer barcode scan (#299).

The card carries the scan's defaults rather than a saved draft. Only the
receipt for the edition displayed on the confirmation screen can file
anything. No receipt is a substitute for checking access again.
"""

from dataclasses import asdict, dataclass, replace
from hashlib import sha256
import hmac
import json
import re
import sqlite3
import time

import jwt

from app import auth, features, household, numbers
from app.database import get_db, get_setting
from app.services import authors, barcode_resolve, fill_sessions, guardians, isbn, retail_book, series_number, title_match


@dataclass(frozen=True)
class Scan:
    raw: str
    mode: str
    location_id: int | None
    tags: str
    reading_status: str
    shelf_fill: bool = False
    session_id: int | None = None
    entry: int | None = None
    picker: str = "book"
    platform: str = ""
    noted: str = ""


def with_notes(scan: Scan, review: retail_book.Review) -> Scan:
    """Bind the ordered, visible ISBN notes to this confirmation, not the initial scan."""
    if not review.matches:
        return replace(scan, noted="")  # Includes confirmations from before this field.
    shown = [(m.item_id, m.media_type, m.title) for m in review.matches]
    return replace(scan, noted=sha256(json.dumps(shown).encode()).hexdigest())


MAX_TOKEN = 256 * 1024
REVIEW_SECONDS = 2 * 60 * 60
_FIELDS = ("title", "subtitle", "authors", "publisher", "publish_year", "language", "series_name", "series_position", "description")


def _key():
    # As for music_match: separate this purpose from both login and release review.
    return hmac.digest(auth.get_secret_key().encode(), b"retail-book-review-v1", "sha256")


def _owner(request):
    user = request.state.user
    return [auth.page_owner(user, request.state.reading_as), user["username"], user["token_version"]]


def sign(request, scan, *, edition=None, expires=None):
    if edition is not None and (expires is None or expired(expires)):
        return None  # a confirmation cannot start another review period
    if expires is None:
        expires = int(time.time()) + REVIEW_SECONDS
    token = jwt.encode({"owner": _owner(request), "scan": asdict(scan), "edition": edition, "exp": expires},
                       _key(), algorithm="HS256")
    return token if len(token) <= MAX_TOKEN else None


def expired(expires: int) -> bool:
    """A lookup or a wait for the filing lock can outlive a valid receipt."""
    return time.time() >= expires


def read(request, token: str, *, confirming: bool):
    if not token or len(token) > MAX_TOKEN:
        return None
    try:
        data = jwt.decode(token, _key(), algorithms=["HS256"], options={"require": ["exp"]})
        if type(data["exp"]) is not int or expired(data["exp"]) or data["owner"] != _owner(request):
            return None
        if (data["edition"] is not None) != confirming:
            return None
        return Scan(**data["scan"]), data["edition"], data["exp"]
    except (jwt.InvalidTokenError, KeyError, TypeError, ValueError, OverflowError, RecursionError):
        return None


def read_preview(request, token: str) -> tuple[Scan, int] | None:
    """Only a scan ticket can reopen review, with its original deadline."""
    receipt = read(request, token, confirming=False)
    if receipt is None:
        return None
    scan, _, expires = receipt
    return scan, expires


def expired_editor(request, token: str) -> bool:
    """One bit for a refused check. Never return claims, a receipt or filing authority."""
    if not token or len(token) > MAX_TOKEN:
        return False
    try:
        # Verify the signature and every other claim as usual. Here alone the
        # required integer deadline must have passed, not be in the future.
        data = jwt.decode(token, _key(), algorithms=["HS256"], options={"require": ["exp"], "verify_exp": False})
        if (type(data["exp"]) is not int or not expired(data["exp"]) or data["edition"] is not None
                or data["owner"] != _owner(request)):
            return False
        scan = Scan(**data["scan"])
        if not retail_book.retailer_code(scan.raw) or scan.mode not in ("add", "wishlist"):
            return False
        if scan.shelf_fill:
            if not scan.location_id or scan.mode != "add" or not features.feature_enabled("shelf_fill"):
                return False
        elif scan.session_id is not None:
            return False
        if scan.entry is not None and scan.session_id is None:
            return False
        sessions = request.headers.getlist("X-Shelf-Fill-Session")
        if sessions and (scan.session_id is None or sessions != [str(scan.session_id)]):
            return False
        with get_db() as db:
            db.execute("BEGIN")
            return available(db, request, scan)
    except (jwt.InvalidTokenError, KeyError, TypeError, ValueError, OverflowError, RecursionError, sqlite3.Error):
        return False


def _warning_key():
    # Disjoint from both ordinary ticket shapes, including tickets already in use.
    return hmac.digest(auth.get_secret_key().encode(), b"retail-book-product-warning-v1", "sha256")


def sign_warning(request, scan: Scan, status: int):
    if status not in (429, 503):
        return None
    token = jwt.encode({"owner": _owner(request), "scan": asdict(scan), "status": status,
                        "exp": int(time.time()) + REVIEW_SECONDS}, _warning_key(), algorithm="HS256")
    return token if len(token) <= MAX_TOKEN else None


def read_warning(request, token):
    if not isinstance(token, str) or not token or len(token) > MAX_TOKEN:
        return None
    try:
        data = jwt.decode(token, _warning_key(), algorithms=["HS256"],
                          options={"require": ["exp", "owner", "scan", "status"]})
        if (type(data["exp"]) is not int or expired(data["exp"]) or data["owner"] != _owner(request)
                or data["status"] not in (429, 503)):
            return None
        scan = Scan(**data["scan"])
        if scan.mode not in ("add", "wishlist") or scan.picker != "book" or not retail_book.retailer_code(scan.raw):
            return None
        return scan, data["exp"]
    except (jwt.InvalidTokenError, RecursionError, TypeError, ValueError):
        return None


def authorised(db, request, scan: Scan) -> bool:
    """Check the editor and reader afresh in the caller's transaction."""
    if scan.shelf_fill:
        try:
            if get_setting(db, features.setting_key("shelf_fill")) == "0":
                return False
        except sqlite3.Error:
            return False
    user, reader = request.state.user, request.state.reading_as
    uid, hid = user["id"], user["household_id"]
    if (household.scope_id(db) != hid or household.actor(db) != uid
            or household.scope_user(db) != (reader["id"] if reader else uid)):
        return False
    membership = auth.resolve_memberships(db, uid, hid)
    if membership["household_id"] != hid or membership["role"] not in ("admin", "editor"):
        return False
    if not db.execute("SELECT 1 FROM users WHERE id = ? AND token_version = ? AND username = ? AND managed = 0",
                      (uid, user["token_version"], user["username"])).fetchone():
        return False
    return not reader or guardians.is_guardian(db, reader["id"], uid)


def available(db, request, scan: Scan, *, filing=False) -> bool:
    """Before filing only: the decision must still be open, on the original shelf."""
    if not authorised(db, request, scan):
        return False
    if filing and scan.session_id is not None:
        # A rival may have decided the entry since the Shelf Fill preflight.
        # Give its recorded answer before checking for an open decision.
        fill_sessions.refuse_decided(db)
    if scan.location_id is not None and not db.execute(
            "SELECT 1 FROM locations_live WHERE id = ?", (scan.location_id,)).fetchone():
        return False
    if scan.session_id is not None:
        session = fill_sessions.get_session(db, scan.session_id)
        if not session or not session["is_open"]:
            return False
        if scan.entry is not None:
            entry = fill_sessions.get_entry(db, scan.session_id, scan.entry)
            if not entry or entry["result"] != "deferred" or entry["barcode"] != scan.raw:
                return False
            if (entry["location_id"], entry["media_type"], entry["platform"], entry["tags"]) != (
                    scan.location_id, scan.picker, scan.platform, scan.tags):
                return False
    return True


def unplaced_copy(db, scan: Scan, item_id: int) -> int | None:
    """Identify the primary created by filing. Never pull back a book moved since."""
    row = db.execute(
        "SELECT c.id FROM copies_live c JOIN items_live i ON i.id = c.item_id "
        "WHERE i.id = ? AND i.media_type = 'book' AND i.owned = 1 AND i.upc = ? "
        "AND i.location_id = ? AND c.location_id = i.location_id AND c.is_primary = 1 "
        "AND c.position_order IS NULL AND c.missing_since IS NULL",
        (item_id, retail_book.retailer_code(scan.raw), scan.location_id),
    ).fetchone()
    return row[0] if row else None


def draft(values, *, number: str) -> dict:
    """Only editable book text. No provider IDs, cover addresses or ownership fields."""
    return {"isbn": number, **{name: "" if values.get(name) is None else str(values[name]).strip()
                              for name in _FIELDS}}


def full_title(book) -> str:
    # Use the fullest name: the same main title can name different volumes.
    return title_match.names(book.get("title") or "", book.get("subtitle"))[-1]


def agrees(selected, found) -> bool:
    """A work's ISBN can belong to a different volume or author."""
    return (title_match.search_title_agrees(full_title(selected), [full_title(found)])
            and authors.matches(selected.get("authors"), found.get("authors")))


def _review_spelling(name: str) -> str:
    def join_group(match):
        # Only explicit volumes. Don't turn separate numbers in the title
        # into one, or change the spelling shown to the reader.
        marker, gap, number = match.groups()
        word = title_match.title_key(marker)
        if marker in ("#", "＃") or word == "issue" or word in title_match._VOLUME_NOUNS:
            return marker + gap + number.replace("\u202f", "").replace("\u00a0", "")
        return match[0]

    # Both the narrow and ordinary no-break spaces group thousands in French.
    grouped = re.compile(r"(\b[^\W\d_]+\.?|[#＃])(\s*)(\d{1,3}(?:[\u00a0\u202f]\d{3})+)(?!\w|[\u00a0\u202f]\d)")
    return grouped.sub(join_group, name)


def review_names(selected: str, found: str) -> bool | None:
    """Compare the two complete names for a reader, never for automatic enrichment.

    A bare work title cannot justify a numbered edition. Compare the subtitle
    on its own too: a number in the main title can hide one in the subtitle.
    """
    if not selected or not found:
        return False

    selected, found = _review_spelling(selected), _review_spelling(found)

    # Whole-name agreement already includes the volume. The same number
    # can fall on either side of a subtitle boundary (", Volume 1" or
    # ": Volume 1"). Only a looser match needs the extra checks below.
    if title_match.search_title_agrees(selected, [found]):
        return True

    def volumes(name):
        # title_key drops punctuation. Preserve an explicit issue marker
        # first, even beyond the first two words ("Stone Harbour #2").
        name = re.sub(r"[#＃]\s*(?=\d)", " volume ", name)
        # Read explicit numbers after title_key has joined digit groups
        # ("#1,000") and folded full-width digits. An unmarked year on
        # its own is still not evidence for or against a volume.
        key = title_match.title_key(name)
        subtitle = title_match.title_key(title_match.split_subtitle(name)[1])
        marked = re.findall(r"\b([^\W\d_]+) *([0-9]+)", key)
        long_issues = tuple(n.lstrip("0") for word, n in marked
                            if (word == "issue" or word in title_match._VOLUME_NOUNS) and len(n.lstrip("0")) > 3)
        return long_issues, title_match.stored_volume(("", key)), title_match.stored_volume(("", subtitle))

    if volumes(selected) != volumes(found):
        return False
    return title_match.names_one_book(selected, found)


def review_edition(selected, found) -> bool | None:
    """An uncertain name is reviewable, but an author mismatch is a veto."""
    if not authors.matches(selected.get("authors"), found.get("authors")):
        return False
    return review_names(full_title(selected), full_title(found))


def search_choice(book) -> dict | None:
    """Only the last name of the ISBN record can support the number.

    A nameless edition uses the work names supplied by Open Library. Missing
    lists fall back to the work title; explicit empty lists never match (G87).
    """
    title = book.get("title")
    name = book.get("work_title_with_subtitle") or title
    if not isinstance(title, str) or not title or not isinstance(name, str):
        return None
    if not title_match.search_title_agrees(name, book.get("titles", [title])):
        return None
    # The provider made this pair with title_match.names. A colon in a
    # title itself (including in a manual edit) is not a field separator.
    if name != title and not name.startswith(title + ": "):
        return None
    subtitle = name[len(title) + 2:] if name != title else ""
    names = book.get("isbn_titles", [title])
    other = names[-1] if isinstance(names, (list, tuple)) and names else None
    number = retail_book.standard_isbn(book.get("isbn")) or ""
    if not isinstance(other, str) or review_names(name, other) is False:
        number = ""
    choice = draft({**book, "title": title, "subtitle": subtitle}, number=number)
    if number and name != other:
        choice["isbn_title"] = other
    return choice


def merge_details(selected, found) -> dict:
    """Prefer the ISBN's imprint and year. Keep a name and its subtitle together."""
    result = {key: value or selected[key] for key, value in found.items()}
    name = selected
    if not selected["subtitle"] and found["subtitle"]:
        # A flat work name can include the ISBN subtitle. Compare grouped
        # volumes as in review_names, but store the actual structured pair.
        titles = [_review_spelling(found["title"]), _review_spelling(full_title(found))]
        if title_match.search_title_agrees(_review_spelling(selected["title"]), titles):
            name = found
    return {**result, "title": name["title"], "subtitle": name["subtitle"]}


def fields(edition: dict) -> dict:
    # Already issued receipts predate the optional subtitle field.
    edition = {"subtitle": "", **edition}
    if not edition["title"]:
        raise ValueError("title")
    year = edition["publish_year"]
    if year and numbers.whole(year) is None:
        raise ValueError("year")
    try:
        position, label = series_number.parse(edition["series_position"])
    except ValueError:
        raise ValueError("position") from None
    if position is not None and not edition["series_name"]:
        raise ValueError("position")
    if len(edition["series_name"]) > 1000 or any("\x00" in value for value in edition.values()):
        raise ValueError("invalid")
    return {**{k: edition[k] or None for k in _FIELDS}, "publish_year": numbers.whole(year) if year else None,
            "series_position": position, "series_label": label}


def reserved(db, review: retail_book.Review, number: str) -> bool:
    """Would a Book/Add review be blocked in this snapshot?"""
    return conflict(db, review, number) is not None


def conflict(db, review: retail_book.Review, number: str) -> str | None:
    """Keep the full visible census for a refusal, even beside another format."""
    if any(not match.by_isbn or match.by_retailer for match in review.matches):
        return "held"
    # Exact copy labels include the typed spelling as well as both canonical forms.
    codes = {review.scanned, review.upc}
    if review.upc.startswith("0"):
        codes.add(review.upc[1:])
    if review.isbn:
        codes.add(number.strip())
        codes.update(form for form in isbn.canonical_isbn_pair(review.isbn) if form)
    return barcode_resolve.book_add_conflict(db, codes, {match.item_id for match in review.matches})
