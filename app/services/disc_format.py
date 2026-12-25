"""Which discs a film comes on: DVD, Blu-ray, 4K UHD, or a set of them.

The one owner of the vocabulary. `items.disc_format` holds NULL (unspecified)
or a comma-joined set of `KEYS`, always in that order, so a 4K combo pack is
`bluray,uhd`. `item_write.validate_item_fields` calls `parse` on every write,
so no other spelling reaches the table.

The value means something on `dvd` items only. An item whose type changes can
keep it (`edit_form` clears only one its form never showed), uncounted, which is
why `condition` tests the type too.

Pure functions only: no I/O and no DB. This module must not import
`item_write`, which imports it.
"""

import re

from app.services import detect
from app.services import upc as upc_svc

#: Every key, in stored order.
KEYS = ("dvd", "bluray", "uhd")

# Product names, so not marked for translation.
_NAMES = {"dvd": "DVD", "bluray": "Blu-ray", "uhd": "4K UHD"}

#: The seven sets, in the order a select offers them.
_SETS = (
    "dvd", "bluray", "uhd",
    "dvd,bluray", "bluray,uhd", "dvd,uhd", "dvd,bluray,uhd",
)

#: The `condition` value that finds films with no format recorded.
NONE = "none"

_BLURAY_SPELLINGS = ("bluray", "blu-ray", "blu ray", "bd")
_UHD_SPELLINGS = ("uhd", "4k", "ultra hd", "4k uhd", "4k ultra hd")

# What `parse` accepts for one format. "4K Ultra HD Blu-ray" is the 4K disc's
# own name, so a UHD spelling followed by a Blu-ray one is one format.
_SPELLINGS = {
    "dvd": "dvd",
    **{b: "bluray" for b in _BLURAY_SPELLINGS},
    **{u: "uhd" for u in _UHD_SPELLINGS},
    **{f"{u} {b}": "uhd" for u in _UHD_SPELLINGS for b in _BLURAY_SPELLINGS},
}

_SEPARATORS = re.compile(r"[,;+/]")

# What each retail-title marker says. The keys cover `detect._FORMAT_MARKERS`
# (a test pins that), plus "Ultra HD", which detection does not need.
_TITLE_MARKERS = {
    "[DVD]": "dvd",
    "DVD": "dvd",
    "Blu-ray": "bluray",
    "Bluray": "bluray",
    "4K Ultra HD": "uhd",
    "4K UHD": "uhd",
    "UHD": "uhd",
    "Ultra HD": "uhd",
}

# "Ultra-HD" and "4K-UHD" are the same words with a hyphen.
_UHD_HYPHEN = re.compile(r"(?<=\bultra)-(?=hd\b)|(?<=\b4k)-(?=u)", re.I)

# "Ultra HD Blu-ray" and its variants name one disc. Only spaces may join the
# words: "4K UHD/Blu-ray" and "4K UHD + Blu-ray" are two discs.
_UHD_BLURAY = re.compile(
    r"(?<![a-z0-9])(?:4k ultra hd|4k uhd|ultra hd|uhd|4k) blu-?ray(?![a-z0-9])", re.I
)

# "4K + Blu-ray" and "Blu-ray/4K" name two discs, with or without a DVD
# between them, so there a bare "4K" is a disc too. "Blu-ray, 4K Remaster" is
# one disc: the words after the 4K say it describes the picture.
_SEP = r" ?[+/&,] ?(?:dvd ?[+/&,] ?)?"
_4K_THEN_BLURAY = re.compile(
    rf"(?<![a-z0-9])4k(?={_SEP}blu-?ray(?![a-z0-9]))", re.I)
_BLURAY_THEN_4K = re.compile(
    rf"(?<![a-z0-9])(blu-?ray{_SEP})4k(?![a-z0-9])"
    r"(?![ -]?(?:digital|re-?stor|re-?master|master|scan|transfer))", re.I)

# HD DVD is a format of its own that Shelf does not record. "Ultra HD DVD" is
# a 4K disc and a DVD.
_HD_DVD = re.compile(r"(?<![a-z0-9])(?<!ultra )hd[ -]dvd(?![a-z0-9])", re.I)


def _canonical(found) -> str | None:
    """The stored form of a collection of keys; None for an empty one."""
    return ",".join(k for k in KEYS if k in found) or None


def parse(value) -> str | None:
    """The stored form of a value someone typed, imported or sent.

    None and blank text are unspecified. Raises `ValueError` when any part is
    not a known spelling, so half a set is never returned.
    """
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(f"not a disc format: {value!r}")
    if not value.strip():
        return None
    parts = [" ".join(p.split()).lower() for p in _SEPARATORS.split(value)]
    parts = [p for p in parts if p]
    if not parts or any(p not in _SPELLINGS for p in parts):
        raise ValueError(f"not a disc format: {value!r}")
    return _canonical({_SPELLINGS[p] for p in parts})


def keys(stored: str | None) -> list[str]:
    """The keys in a stored value, in stored order; empty when unspecified."""
    held = (stored or "").split(",")
    return [k for k in KEYS if k in held]


def label(stored: str | None) -> str:
    """A stored value for a reader, best format first; "" when unspecified."""
    return " + ".join(_NAMES[k] for k in reversed(keys(stored)))


def options() -> list[tuple[str, str]]:
    """(stored value, label) for the seven sets, in select order.

    "Unspecified" is the template's own first option, because that word is
    translated and these names are not.
    """
    return [(s, label(s)) for s in _SETS]


def from_title(raw: str | None) -> str | None:
    """The formats a barcode's retail title states, or None.

    Takes the title as the provider sent it. A cleaned title or a shortened
    search query has already lost its format tags (G46).

    A bare "4K" is not a marker: "4K Remaster Blu-ray" is a Blu-ray. It is one
    only where a separator joins it to "Blu-ray".
    """
    text = _UHD_HYPHEN.sub(" ", " ".join((raw or "").split()))
    text = _BLURAY_THEN_4K.sub(r"\1UHD", _4K_THEN_BLURAY.sub("UHD", text))
    found = set()
    # Each step takes its words out, so "Blu-ray" inside "4K Blu-ray" is not
    # read a second time. The bar keeps the words on either side apart.
    text, named = _UHD_BLURAY.subn(" | ", text)
    if named:
        found.add("uhd")
    text = _HD_DVD.sub(" | ", text)
    found.update(key for marker, key in _TITLE_MARKERS.items()
                 if detect._contains_marker(text, marker))
    return _canonical(found)


def _identifier(value) -> str | None:
    """An identifier to compare, or None: blank text identifies nothing."""
    return str(value).strip() or None if value is not None else None


def _barcode(value) -> str | None:
    """A UPC in its stored form, so 12 and 13 digits of one code compare equal."""
    text = _identifier(value)
    return text and (upc_svc.normalize_upc(text) or text)


def release_match(row, item) -> tuple[bool, bool]:
    """Whether a stored row and an archive record name the same release, and
    whether they name two different ones: `(same, different)`.

    Both are false when nothing settles it. A shared ISBN is the same release
    whatever the barcodes say.
    """
    isbn, upc = _identifier(row["isbn"]), _barcode(row["upc"])
    item_upc = _barcode(item.get("upc"))
    same = bool((isbn and isbn == _identifier(item.get("isbn")))
                or (upc and upc == item_upc))
    return same, bool(not same and upc and item_upc)


def withheld(row, item, same_title: int, *, match=None) -> set[str]:
    """The columns an archive record must not write on the row it matched:
    none, `disc_format`, or `upc` as well.

    `row` is the stored row, with `isbn`, `upc` and `disc_format`. `item` is
    the record, with `media_type` and any of the same keys. `same_title`
    counts the library's items, Trash included, that the record's title and
    authors match, the row itself among them. `match` is `release_match`'s
    answer, for a caller that already has it.

    A match by title alone can be the film's other edition: a DVD and a
    Blu-ray share title and director. So only a shared ISBN or UPC lets a
    record replace a stored format; otherwise it may fill an empty one, and
    only when no other item has the title. Two different UPCs are two
    editions. Wherever a film refuses a different format it refuses the UPC
    too, or the next run of the same archive would match on the one this
    wrote.
    """
    same, different = match or release_match(row, item)
    if same:
        return set()
    if different:
        return {"upc", "disc_format"} if item["media_type"] == "dvd" else {"disc_format"}
    if not row["disc_format"] and same_title == 1:
        return set()
    if item["media_type"] == "dvd" and parse(item.get("disc_format")) not in (None, row["disc_format"]):
        return {"upc", "disc_format"}
    return {"disc_format"}


def condition(value) -> tuple[str, list[str]] | None:
    """SQL and its parameters for a filter value, on an `items` alias `i`.

    A key finds every film whose set holds it, so a combo pack is found under
    each of its formats. `NONE` finds films with no format recorded. Any other
    value is no filter: None.
    """
    if value == NONE:
        return "(i.media_type = 'dvd' AND i.disc_format IS NULL)", []
    if value in KEYS:
        return (
            "(i.media_type = 'dvd' AND ',' || i.disc_format || ',' LIKE ?)",
            [f"%,{value},%"],
        )
    return None
