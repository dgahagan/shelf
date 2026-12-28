"""Short-lived review of a book missed by a retailer barcode scan (#299).

The card carries the scan's defaults rather than a saved draft. Only the
second receipt, for the edition displayed on the confirmation screen, can
file anything. Neither receipt is a substitute for checking access again.
"""

from dataclasses import asdict, dataclass
import hmac
import sqlite3
import time

import jwt

from app import auth, features, household, numbers
from app.database import get_setting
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


MAX_TOKEN = 256 * 1024
_FIELDS = ("title", "authors", "publisher", "publish_year", "language", "series_name", "series_position", "description")


def _key():
    # As for music_match: separate this purpose from both login and release review.
    return hmac.digest(auth.get_secret_key().encode(), b"retail-book-review-v1", "sha256")


def _owner(request):
    user = request.state.user
    return [auth.page_owner(user, request.state.reading_as), user["username"], user["token_version"]]


def sign(request, scan, *, edition=None, expires=None):
    token = jwt.encode({"owner": _owner(request), "scan": asdict(scan), "edition": edition,
                        "exp": int(time.time()) + 30 * 60 if expires is None else expires},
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
    except (jwt.InvalidTokenError, RecursionError):
        return None
    if data["owner"] != _owner(request) or (data["edition"] is not None) != confirming:
        return None
    return Scan(**data["scan"]), data["edition"], data["exp"]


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


def fields(edition: dict) -> dict:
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
    """Only a veto: the physical resolver must never supply UI data.

    A copy label can be numeric and can name a departed or trashed copy.
    A live or trashed holder in another format still occupies its barcode.
    """
    codes = {review.scanned, review.upc}
    if review.upc.startswith("0"):
        codes.add(review.upc[1:])
    if review.isbn:
        codes.add(number.strip())
        codes.update(form for form in isbn.canonical_isbn_pair(review.isbn) if form)
    return any(barcode_resolve.reserved(db, code) for code in codes)
