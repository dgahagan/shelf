"""Portable library archive — which values of a file Shelf can store and send, and the
sentences that refuse the others. The preview and the import ask the same functions,
so both refuse the same records. A leaf: the reader and the services that check a part
of a record use it too.
"""
import json
import math
import re

from app import i18n
from app.row_ids import fits_sqlite_int
from app.services import archive_format, series_number

_TEXT = ("title", "authors", "isbn", "media_type", "digitization_note", "cover", "borrower")
_LISTS = ("tags", "copies", "contents", "entries")
#: Columns whose bad value does not cost the record: a malformed identifier is dropped
#: and reported, and the last three are never written as the file has them.
_OWN_RULE = ("asin", "isbn", "isbn10", "cover_review_dismissed", "hardcover_user_book_id")
#: `copies` and `contents` are checked entry by entry, and only where they are written.
_CHECKED = ("title", "id", "tags", "cover", "platform", *(
    c for c in archive_format._ITEM_COLUMNS if c not in _OWN_RULE and c not in ("title", "platform")))

#: The number columns of an item, `True` for a whole number. The media type, the rating,
#: the piece count and the like have a check of their own in `item_write`.
_NUMBERS = {"publish_year": True, "page_count": True, "duration_mins": True, "min_players": True,
            "max_players": True, "min_age": True, "bgg_id": True, "hardcover_book_id": True,
            "hardcover_edition_id": True, "series_position": False, "estimated_value": False,
            "manual_value": False}
#: Older versions stored a provider's text in these, so a real archive can hold one. It
#: does not cost the record: a year stays as it is, the others are left out and reported.
_PROVIDER_TEXT = ("publish_year", "page_count", "series_position")
#: The text a number column turns into a number. ASCII digits only, as in SQLite.
_NUMBER = re.compile(r"[+-]?(?:[0-9]+\.?[0-9]*|\.[0-9]+)(?:[eE][+-]?[0-9]+)?")


def sendable(value) -> bool:
    """Whether a browser can be sent `value`. JSON holds half a Unicode character
    (`\\ud800`) and a number without end (`1e999`), but no answer can carry them, and
    the database refuses the first."""
    try:
        json.dumps(value, ensure_ascii=False, allow_nan=False).encode()
    except ValueError:
        return False
    return True


def unreadable(name: str, value) -> bool:
    """Whether the field `name` can never hold `value`. Only what no column takes: a
    value a field has a rule for (a rating of 7) is that rule's to refuse."""
    if value is None:
        return False
    if name in _LISTS:
        return not isinstance(value, list) or name == "tags" and not all(
            tag is None or isinstance(tag, str) and sendable(tag) for tag in value)
    if name in _TEXT and not isinstance(value, str) or isinstance(value, (list, dict)):
        return True
    if isinstance(value, str):
        return not value.isascii() and not sendable(value)
    if isinstance(value, float):
        return not math.isfinite(value)
    return not fits_sqlite_int(value)


def number(value, *, whole: bool, low: float | None = None) -> int | float | None:
    """`value` as a number column stores it: "4" is 4, and a blank text is no value.
    `ValueError` for what no form of Shelf would store there, such as "x", half a player
    or an amount below `low`. SQLite keeps such a value, and the pages then fail on it."""
    if isinstance(value, str):
        value = value.strip()
        if not value:
            return None
        if not _NUMBER.fullmatch(value):
            raise ValueError(value)
        value = float(value)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)) or unreadable("", value):
        raise ValueError(value)
    if whole and isinstance(value, float):
        if not value.is_integer() or not fits_sqlite_int(int(value)):
            raise ValueError(value)
        value = int(value)
    if low is not None and value < low:
        raise ValueError(value)
    return value


def _item_number(name: str, value):
    return number(value, whole=_NUMBERS[name], low=0 if name.endswith("_value") else None)


def item_numbers(item: dict) -> tuple[dict, list[str]]:
    """The number columns of a record that is not `refused`, as they are stored, and a
    sentence for each that is left out. A series number that is a text, such as "1-3", is
    read as the edit form reads it."""
    values, left_out = {}, []
    for name in _NUMBERS:
        value = item.get(name)
        if name not in item:
            continue
        try:
            values[name] = _item_number(name, value)
            continue
        except ValueError:
            if name == "publish_year":
                continue  # as it is: `item_write` reads the year out of a date
        values[name] = None
        if name == "series_position":
            try:
                values[name], label = series_number.parse(value)
                values["series_label"] = item.get("series_label") or label
                continue
            except (AttributeError, ValueError):
                pass
        left_out.append(i18n.gettext("imported without its field “%(field)s” — %(value)r is not a number") % {
            "field": name, "value": value if len(str(value)) <= 80 else str(value)[:80] + "…"})
    return values, left_out


def refused(item: dict) -> str | None:
    """Why no import can take this record, whatever it would do with it, or `None`.

    Asked for every record, in the preview, the pairing and the import, before anything
    is classified or written: an error met later is one the preview does not show, or one
    the import counts as a change since the preview. An `id` only has to be sendable.
    """
    for name in _CHECKED:
        value = item.get(name)
        if not sendable(value) if name == "id" else unreadable(name, value):
            return field_refused(name)
        if name in _NUMBERS and name not in _PROVIDER_TEXT:
            try:
                _item_number(name, value)
            except ValueError:
                return field_refused(name)
    value = item.get("location")
    if value is not None and not isinstance(value, str):
        shown = repr(value)
        return i18n.gettext("its location %(value)s is not a location name") % {
            "value": shown if len(shown) <= 80 else shown[:80] + "…"}
    return field_refused("location") if unreadable("location", value) else None


def library_refused(library: dict) -> str | None:
    """Why the file as a whole cannot be taken, or `None`. Its lists of names belong to
    no record, and their names go into the preview and into the refusals themselves."""
    for key in ("locations", "tags", "borrowers", "series", "game_platforms"):
        entries = library.get(key)
        for n, entry in enumerate(entries if isinstance(entries, list) else [], start=1):
            if not sendable(entry) or key == "series" and any(
                    unreadable(f, entry.get(f)) for f in ("description", "source", "hc_checked_at", "updated_at")):
                return i18n.gettext(
                    "Entry %(n)s of %(key)s in library.json has a value that Shelf cannot read.") % {
                    "n": n, "key": key}
    return None


def series_numbers(entry: dict) -> tuple:
    """`complete`, `hc_total` and `hc_missing` of a series. A wrong one is no value: the
    last two are a copy of Hardcover's answer, which the next check writes again."""
    out = []
    for name in ("complete", "hc_total", "hc_missing"):
        try:
            out.append(number(entry.get(name), whole=True, low=0))
        except ValueError:
            out.append(None)
    return tuple(out)


def valuation_numbers(row: dict) -> tuple:
    """The total and the count of a row of the valuation history, which must have both."""
    out = []
    for name, whole in (("total_value", False), ("priced_count", True)):
        try:
            value = number(row.get(name), whole=whole, low=0)
        except ValueError:
            value = None
        if value is None:
            raise ValueError(field_refused(name))
        out.append(value)
    return tuple(out)


def field_refused(name: str) -> str:
    return i18n.gettext("its field “%(field)s” has a value that Shelf cannot read") % {"field": name}


def copy_refused(name: str) -> str:
    return i18n.gettext(
        "one of its copies has a value in the field “%(field)s” that Shelf cannot read") % {"field": name}


def copy_number_twice(number: int) -> str:
    return i18n.gettext("two of its copies have the number %(number)s") % {"number": number}


def copy_price_negative() -> str:
    return i18n.gettext("one of its copies has a price below zero")


def copy_left_without_date(number: int) -> str:
    return i18n.gettext("copy %(number)s has left the library, but the day is missing") % {"number": number}


def copy_left_and_in_trash(number: int) -> str:
    return i18n.gettext("copy %(number)s has left the library, but it is also in Trash") % {"number": number}


def copy_note_too_long(number: int, limit: int) -> str:
    return i18n.gettext("the note on why copy %(number)s left is longer than %(max)s characters") % {
        "number": number, "max": limit}


def read_refused(name: str) -> str:
    return i18n.gettext("a read has a value in the field “%(field)s” that Shelf cannot read") % {"field": name}


def open_read_with_end() -> str:
    return i18n.gettext("a read that is not finished has an end date")


def journal_entry_refused(number: int, reason: str | None = None) -> str:
    """`reason` is the sentence of the journal's own check."""
    if reason is None:
        return i18n.gettext("journal entry %(number)s has a value that Shelf cannot read") % {"number": number}
    return i18n.gettext("journal entry %(number)s: %(reason)s") % {"number": number, "reason": reason}
