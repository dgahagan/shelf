"""Portable library archive — the sentences of the import report, one function
each. They are translated when built, for the person who asked for the import.
Of the archive it imports only `archive_values`, which has the sentences about a value, so
every module but the reader can use it (`tests/test_archive_modules.py`).
"""
import logging
import sqlite3

from app import i18n
from app.log_handler import CONTAINER_ONLY
from app.services import archive_values

logger = logging.getLogger(__name__)

# What a wrong value in the file raises. Anything else is a fault of the disk or of Shelf.
_BAD_VALUE = (TypeError, AttributeError, LookupError, OverflowError, UnicodeError, sqlite3.Error)


def title_of(item) -> str | None:
    """The record's title for its line, or None when it has none that can be read."""
    title = item.get("title") if isinstance(item, dict) else None
    return title.strip() or None if isinstance(title, str) else None


def refusal(error: Exception, row: dict | None = None) -> str:
    """Why `row` was refused, for a person. Shelf's own refusals are `ValueError`s with a
    sentence. The text of any other error is for programmers, so it goes to the
    container's log only (the import holds the write lock, G3), and the line names the
    field instead, when a single one can be at fault."""
    if isinstance(error, ValueError) and not isinstance(error, UnicodeError):
        return str(error)
    logger.warning("Archive record refused: %s: %s", type(error).__name__, error, extra=CONTAINER_ONLY)
    if isinstance(error, sqlite3.OperationalError) or not isinstance(error, _BAD_VALUE):
        return i18n.gettext("it could not be saved")
    bad = [name for name, value in (row or {}).items() if archive_values.unreadable(name, value)]
    if len(bad) == 1:
        return archive_values.field_refused(bad[0])
    return i18n.gettext("it has a value that Shelf cannot read")


def _shown(archive_id):
    """The id as a line can carry it: one that cannot be sent is escaped."""
    return archive_id if archive_values.sendable(archive_id) else ascii(archive_id)


def _named(archive_id, title: str | None):
    """The id, with the title in the same form as in `record`."""
    return _shown(archive_id) if title is None else f"{_shown(archive_id)} ({title!r})"


def record(archive_id, reason, title: str | None = None) -> str:
    """A line about one archive record; `reason` is a sentence below, or a `refusal`."""
    if title is None:
        return i18n.gettext("Archive item %(id)s: %(reason)s") % {"id": _shown(archive_id), "reason": reason}
    return i18n.gettext("Archive item %(id)s (%(title)r): %(reason)s") % {
        "id": _shown(archive_id), "title": title, "reason": reason}


def missing_title() -> str:
    return i18n.gettext("missing title")


def untitled() -> str:
    return i18n.gettext("(untitled)")


def platform_unknown(slug: str) -> str:
    return i18n.gettext("unknown game platform %(value)r") % {"value": slug}


def platform_needs_admin(slug: str) -> str:
    return i18n.gettext(
        "unknown game platform %(value)r — a server admin must add this platform") % {"value": slug}


def same_book(kept: str) -> str:
    return i18n.gettext(
        "its media type does not exist any more, and as a book it is the same as %(kept)r — "
        "only %(kept)r is imported") % {"kept": kept}


def cover_not_installed(reason) -> str:
    return i18n.gettext("cover not installed — %(reason)s") % {"reason": reason}


def without_isbn(value: str) -> str:
    return i18n.gettext("imported without its ISBN — %(value)r is not a valid ISBN") % {"value": value}


def without_asin(value: str) -> str:
    return i18n.gettext("imported without its ASIN — %(value)r is not a valid ASIN") % {"value": value}


def without_finish_date() -> str:
    return i18n.gettext("imported without its finish date, because it is in the future")


def read_without_finish_date() -> str:
    return i18n.gettext("one of its reads was imported without its finish date, because it is in the future")


def copy_without_barcode(number, barcode: str, item_id: int | None) -> str:
    """`item_id` holds the barcode; None when its holder is in another library."""
    if item_id is None:
        return i18n.gettext(
            "copy %(number)s imported without barcode %(barcode)r — already used by "
            "another library on this server") % {"number": number, "barcode": barcode}
    return i18n.gettext(
        "copy %(number)s imported without barcode %(barcode)r — already used by item %(id)s") % {
        "number": number, "barcode": barcode, "id": item_id}


def trashed_now(value) -> str:
    return i18n.gettext(
        "moved to Trash as of now — its deletion date %(value)r is not a valid past date") % {"value": value}


def copy_trashed_now(number) -> str:
    return i18n.gettext(
        "copy %(number)s moved to Trash as of now — its deletion date is not a valid past date") % {
        "number": number}


def checkout(archive_id, reason, title: str | None = None) -> str:
    return i18n.gettext("Checkout for archive item %(id)s: %(reason)s") % {
        "id": _named(archive_id, title), "reason": reason}


def borrowed(archive_id, reason, title: str | None = None) -> str:
    return i18n.gettext("Borrowed item, archive item %(id)s: %(reason)s") % {
        "id": _named(archive_id, title), "reason": reason}


def borrowed_refused(code: str) -> str:
    """Why `borrowings.import_archived` refused a loan."""
    if code == "second_open":
        return i18n.gettext("it has another open loan already")
    if code == "lender_too_long":
        return i18n.gettext("the name has more than 100 characters")
    return i18n.gettext("one of its dates is not valid")


def missing_borrower() -> str:
    return i18n.gettext("missing borrower name")


def not_in_this_library() -> str:
    return i18n.gettext("not in this library")


def reads(archive_id, reason, title: str | None = None) -> str:
    return i18n.gettext("reads for archive item %(id)s: %(reason)s") % {
        "id": _named(archive_id, title), "reason": reason}


def valuation_failed(reason) -> str:
    return i18n.gettext("The valuation history was not imported: %(reason)s") % {"reason": reason}


def valuation_kept(count: int) -> str:
    return i18n.gettext(
        "The valuation history was not imported (%(count)s entries), because this library has one already") % {
        "count": count}
