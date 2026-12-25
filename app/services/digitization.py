"""Whether a disc or tape has been copied to a server, and a note about it.

The one owner of the vocabulary. `items.digitization` holds NULL (not done) or
one key of `STATES`, and `items.digitization_note` holds NULL or text of at
most `NOTE_MAX` characters. `item_write.validate_item_fields` calls
`parse_state` and `parse_note` on every write, so nothing else reaches the
table. The note is kept whatever the state: "disc 2 missing" is a reason for
an item not being done.

Both mean something on owned discs and tapes only. An item that is sold or
changes type keeps them, unshown and uncounted, which is why `condition`
tests ownership and type too.

Pure functions only: no I/O and no DB. This module must not import
`item_write`, which imports it.
"""

from app import i18n
from app.config import MUSIC_MEDIA_TYPES
from app.i18n import N_

#: The two columns, the state first.
COLUMNS = ("digitization", "digitization_note")

#: Every stored state and its word, in the order a select offers them.
STATES = {
    "done": N_("Digitized"),
    "verified": N_("Digitized and checked"),
    "skipped": N_("Skipped"),
}

#: What a form or a filter sends for "not done". Never stored.
TODO = "todo"
_TODO_WORD = N_("Not digitized")

#: The longest note, in characters, after `parse_note` has cleaned it.
NOTE_MAX = 500

#: The types with something to transfer: films on disc, and physical music.
MEDIA_TYPES = frozenset({"dvd"}) | (MUSIC_MEDIA_TYPES - {"digital_music"})

# Sorted, so the SQL text is the same in every process.
_IS_TRANSFERABLE = "i.owned = 1 AND i.media_type IN ({})".format(
    ", ".join(f"'{t}'" for t in sorted(MEDIA_TYPES)))


def parse_state(value) -> str | None:
    """The stored form of a state a file or a caller gives.

    None and blank text are not done. `TODO` is refused with every other
    unknown word: it belongs to the form, and a file says "not done" by
    leaving the cell empty.
    """
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(f"not a digitization state: {value!r}")
    key = value.strip().lower()
    if not key:
        return None
    if key not in STATES:
        raise ValueError(f"not a digitization state: {value!r}")
    return key


def from_choice(value) -> str | None:
    """The stored form of what a person chose on a page.

    A blank or missing choice is refused, so a broken request cannot clear a
    state: only `TODO` does that.
    """
    if value == TODO:
        return None
    if not isinstance(value, str) or value not in STATES:
        raise ValueError(f"not a digitization choice: {value!r}")
    return value


def parse_note(value) -> str | None:
    """The stored form of a note; None when it is missing or blank.

    Browsers send a line break as two characters. They are made one before
    counting, so the limit is the one the person sees.
    """
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(f"not a digitization note: {value!r}")
    note = value.replace("\r\n", "\n").strip()
    if len(note) > NOTE_MAX:
        raise ValueError(i18n.gettext("digitization note is longer than %(max)s characters") % {"max": NOTE_MAX})
    return note or None


def takes(item) -> bool:
    """Whether this item, a row or a mapping, shows a digitization state."""
    return bool(item["owned"]) and item["media_type"] in MEDIA_TYPES


def label(stored: str | None) -> str:
    """The untranslated word for a stored state; NULL is "Not digitized"."""
    return STATES[stored] if stored else _TODO_WORD


def options() -> list[tuple[str, str]]:
    """(choice, untranslated word) for the four choices, in select order."""
    return [(TODO, _TODO_WORD), *STATES.items()]


def withheld(row, item, same_title: int, *, same_release: bool,
             different_release: bool, format_refused: bool) -> set[str]:
    """The columns an archive record must not write on the row it matched:
    none, the state and its note, or the `upc` as well.

    `row` is the stored row and `item` the record, its values already checked.
    `same_title` counts the library's items, Trash included, that the record's
    title and authors match, the row itself among them. `same_release` and
    `different_release` are `disc_format.release_match`'s answer, and
    `format_refused` says the record's disc format shows another edition.

    The state is a fact about one release. So only a record of the same
    release may replace it; a match by title alone may fill a row that has
    neither half, and only when nothing suggests another edition. The two are
    refused together, or a note would end up beside another item's state.

    A record whose pair is refused must not leave its barcode either, nor one
    with another barcode where the row holds a pair: the next run of the same
    archive would match on that barcode and replace the pair.
    """
    if same_release:
        return set()
    holds = any(row[c] for c in COLUMNS)
    if not (holds or different_release or format_refused) and same_title == 1:
        return set()
    offers = (parse_state(item.get("digitization"))
              or parse_note(item.get("digitization_note")))
    if offers or (holds and different_release):
        return {"upc", *COLUMNS}
    return set(COLUMNS)


def condition(value) -> tuple[str, list[str]] | None:
    """SQL and its parameters for a filter value, on an `items` alias `i`.

    Tests the item's own columns and joins nothing, so an item with two
    copies is found once. Any value that is not a choice is no filter: None.
    """
    if value == TODO:
        return f"({_IS_TRANSFERABLE} AND i.digitization IS NULL)", []
    if isinstance(value, str) and value in STATES:
        return f"({_IS_TRANSFERABLE} AND i.digitization = ?)", [value]
    return None
