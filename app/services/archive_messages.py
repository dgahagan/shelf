"""Portable library archive — the sentences of the import report, one function
each. They are translated when built, for the person who asked for the import.
Imports nothing of the archive, so every module of it can use them.
"""
from app import i18n


def record(archive_id, reason, title: str | None = None) -> str:
    """A line about one archive record; `reason` is a sentence below, or an exception's text."""
    if title is None:
        return i18n.gettext("Archive item %(id)s: %(reason)s") % {"id": archive_id, "reason": reason}
    return i18n.gettext("Archive item %(id)s (%(title)r): %(reason)s") % {
        "id": archive_id, "title": title, "reason": reason}


def missing_title() -> str:
    return i18n.gettext("missing title")


def untitled() -> str:
    return i18n.gettext("(untitled)")


def platform_not_a_slug(value) -> str:
    return i18n.gettext("its game platform %(value)r is not a platform slug") % {"value": value}


def platform_unknown(slug: str) -> str:
    return i18n.gettext("unknown game platform %(value)r") % {"value": slug}


def platform_needs_admin(slug: str) -> str:
    return i18n.gettext(
        "unknown game platform %(value)r — a server admin must add this platform") % {"value": slug}


def location_not_a_name(shown: str) -> str:
    return i18n.gettext("its location %(value)s is not a location name") % {"value": shown}


def same_book(title: str, kept: str) -> str:
    return i18n.gettext(
        "%(title)r becomes the same book as %(kept)r once its retired media type is canonicalised, "
        "and both cannot occupy one identity — importing %(kept)r only") % {"title": title, "kept": kept}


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


def checkout(archive_id, reason) -> str:
    return i18n.gettext("Checkout for archive item %(id)s: %(reason)s") % {"id": archive_id, "reason": reason}


def borrowed(archive_id, reason) -> str:
    return i18n.gettext("Borrowed item, archive item %(id)s: %(reason)s") % {"id": archive_id, "reason": reason}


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


def reads(archive_id, reason) -> str:
    return i18n.gettext("reads for archive item %(id)s: %(reason)s") % {"id": archive_id, "reason": reason}


def valuation_failed(reason) -> str:
    return i18n.gettext("valuation_history: not merged — %(reason)s") % {"reason": reason}


def valuation_kept(count: int) -> str:
    return i18n.gettext(
        "valuation_history: %(count)s row(s) not merged — local valuation history already exists") % {
        "count": count}
