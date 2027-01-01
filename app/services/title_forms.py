"""Usual ways to write the title of one book that Open Library writes in another way.

`title_match` says whether two titles are equal, or equal but for an addition. This
module is asked only after that found nothing (`openlibrary.find_book`), and only for
a book whose author is known:

- a volume: "One Piece, Volume 1: Romance Dawn (One Piece, #1)" is "One Piece 1";
- a series in front: "The Lord of the Rings: The Fellowship of the Ring" is *The
  Fellowship of the Ring*, when something in the answers says that this is a series;
- the first book of a series with its own name, as Goodreads writes it: "The Hunger
  Games (The Hunger Games, #1)".

A wrong book is worse than none. So no list says what makes another book out of a
title ("Compendium", "Coloring Book", "Includes Vols. 1, 2 & 3"): it would never be
complete. Only what is known to be harmless may be added: a note about the series, the
format (`_HARMLESS`), and the name that the row gives the volume too.

`shorter` gives the question to ask when the whole title found nothing.
"""

import re
from typing import NamedTuple

from app.services import title_fractions
from app.services import title_match as tm

# What the word before a number says. In comics "Book 1" is often a thick book that
# holds "Vol. 1" to "Vol. 3", so the two are never the same. None is no word at all.
_KINDS = {"vol": "volume", "volume": "volume", "band": "volume", "bd": "volume", "tome": "volume",
          "tomo": "volume", "book": "book", "part": "part", "no": None, "nr": None, "number": None}
# A word for a volume that says in which language the edition is.
_LANGUAGES = {"band": ("de",), "bd": ("de",), "tome": ("fr",), "tomo": ("es", "it", "pt")}
# In a `title_key`: the series, the number, and the name of the volume. The name only
# after a word for the volume, or "Catch 22 a novel" would be a volume of "Catch".
_NUMBERED = re.compile(rf"(.+?) (?:({'|'.join(_KINDS)}) 0*([1-9][0-9]{{0,2}})(?: (.+))?|0*([1-9][0-9]{{0,2}}))")
_VOLUME_WORD = re.compile(
    rf"[\s,:]+(?:{'|'.join(_KINDS)})\.?\s*#?0*([1-9][0-9]{{0,2}})\s*$", re.IGNORECASE)
# Words of a format. "Deluxe", "Complete" and "Collector's" are not here: such an
# edition of a manga or a comic holds several volumes.
_HARMLESS = frozenset(
    "new edition ed paperback hardcover hardback softcover kindle ebook epub reprint reissue "
    "unabridged a an the".split())


# "ONE PIECE 1: Das Abenteuer beginnt", with no word before the number.
_NUMBER_AND_NAME = re.compile(r"(.+?)[\s,]+#?0*([1-9][0-9]{0,2})\s*(?::|\s[-–—])\s+(\S.*)")


# What the row may say behind the number instead of a name.
_SEVERAL = tm._ANOTHER_WORK | tm._DECORATION | frozenset(
    "compendium manual notebook coloring colouring activity".split())


# Another way to bind a series. Of a comic it mostly holds several volumes, of a novel one.
# "Premium", "Gold", "Big" and "Luxury" are not here: some of them are one volume with extras.
BOUND = re.compile(
    r"\bdeluxe\b|\bcollector['’]?s?['’]? edition\b"
    r"|\b(?:library|perfect|master|ultimate|eternal|black|diamond|double|absolute|definitive|complete) edition\b")


class Volume(NamedTuple):
    series: str
    word: str | None
    number: str
    name: str
    notes: frozenset[str]  # what brackets say: "light novel"

    @property
    def kind(self) -> str | None:
        return _KINDS.get(self.word or "no")


def _harmless(key: str) -> bool:
    return all(word in _HARMLESS for word in key.split())


def _brackets(title: str) -> tuple[str, list[str]]:
    """A title without the brackets at its end, and what stands in them."""
    contents = []
    before, content = tm._end_bracket(title)
    while content and tm.title_key(before):
        contents.append(content)
        title = before.rstrip(" :：,")
        before, content = tm._end_bracket(title)
    return title, contents


def place_numbers(content: str, series: str) -> list[str]:
    """The numbers in a note, without a fraction that `series` has too: 3 for "Ranma ½, #3"."""
    known = series.split()
    return tm.key_numbers(" ".join(word for word in tm.title_key(content).split()
                                   if word not in known or not title_fractions.number(word)))


def volume(title: str, *, named: bool = False) -> Volume | None:
    """The volume a title names, or None: no number, several volumes, or a bracket
    with another number. With `named` a name may follow a number without a word for the
    volume: "One Piece 1: Romance Dawn", but "Catch-22: A Novel" too."""
    bare, contents = _brackets(title)
    if match := _NUMBERED.fullmatch(tm.title_key(bare)):
        series, word, number, name = match[1], match[2], match[3] or match[5], match[4] or ""
    elif named and (match := _NUMBER_AND_NAME.fullmatch(bare)) and tm.title_key(match[1]):
        series, word, number, name = tm.title_key(match[1]), None, match[2], tm.title_key(match[3])
    else:
        return None
    notes = set()
    for content in contents:
        key = tm.title_key(content)
        if series_noted := tm._series_with_a_place(content):
            if place_numbers(content, series) != [number]:
                return None  # "Naruto, Vol. 1 (Naruto, #2)"
            key = series_noted
            if tm.fold_title(key).split()[:1] == tm.fold_title(series).split()[:1]:
                continue
        if tm.fold_title(key) != tm.fold_title(series) and not _harmless(key):
            notes.add(key)
    return Volume(series, word, number, "" if _harmless(name) else name, frozenset(notes))


def _one_series(a: Volume, b: Volume) -> bool:
    return a.number == b.number and bool(tm._search_forms(a.series) & tm._search_forms(b.series))


def _one_name(a: str, b: str) -> bool:
    """Whether two names of a volume are one: the same words, or nearly."""
    if re.findall(r"\d+", a) != re.findall(r"\d+", b):
        return False
    return (tm.subtitle_text((a, "")) == tm.subtitle_text((b, "")) != frozenset()
            or tm.keys_match(a, b, tm.SIMILARITY))


def speaks_another_language(name: str, lang: str) -> bool:
    """Whether the word for the volume in `name` is not of the language `lang`."""
    found = volume(name)
    return bool(found) and lang not in _LANGUAGES.get(found.word or "", (lang,))


def _fullest(answer: dict) -> str:
    return (answer.get("isbn_titles") or [""])[-1]


def _latin(text: str) -> bool:
    return text.isascii()


def _is_the_volume(ours: Volume, answer: dict, others: list[dict]) -> bool:
    theirs = volume(_fullest(answer), named=True)
    if not theirs or not _one_series(ours, theirs) or None not in (ours.kind, theirs.kind) \
            and ours.kind != theirs.kind:
        return False
    work_name = answer.get("work_title_with_subtitle") or answer.get("title") or ""
    work = volume(work_name, named=True)
    if work and (work.number != ours.number or _latin(work.series) and not _one_series(work, ours)):
        return False
    # "(light novel)" may stand in the name of the work alone.
    notes = {tm.title_key(content) for content in _brackets(work_name)[1]} if work is None else work.notes
    notes = {note for note in notes if not _harmless(note) and _latin(note)}
    # A plain edition may be filed under another binding: "Ranma ½, Vol. 3" under "Vol. 3
    # [Deluxe Edition]". `volume_check.refuses` looks at the edition and its pages.
    if ours.notes not in (theirs.notes | notes,
                          theirs.notes | {note for note in notes if not BOUND.search(note)}):
        return False
    def records(answers: list[dict]) -> list[Volume]:
        return [found for other in answers for name in (_fullest(other), other.get("title") or "")
                if (found := volume(name, named=True)) and _one_series(ours, found)]

    # A number alone is a "Vol." or a "Book". With both there, nothing says which.
    if None in (ours.kind, theirs.kind) and len({found.kind for found in records([answer, *others])} - {None}) > 1:
        return False
    name = theirs.name or (work.name if work and _latin(work.name) else "")
    if not ours.name:
        return not theirs.name
    if name:
        return _one_name(ours.name, name)
    # The record does not say the name. There may be two series with this title, so it
    # has to be the only volume of this number. And the row has to hold one volume: not
    # "Vol. 1-3", "Vol. 1, Part 2" or "Vol. 1 Box Set".
    return not (_SEVERAL.intersection(ours.name.split()) or re.search(r"\d", ours.name) or records(others))


def _only_adds_the_series(title: str, fullest: str, series: str) -> bool:
    """Whether `fullest` is `title`, and what it adds only tells its place in `series`:
    "Being the first part of The Lord of the Rings", "(Star Wars)"."""
    bare, contents = _brackets(fullest)
    main, tail = tm.split_subtitle(bare)
    if not tm.search_title_agrees(title, [main]):
        return False
    known = {*tm.title_key(series).split(), *_HARMLESS, *_KINDS, *"being first second third of novel".split()}
    return all(word in known or word.isdigit()
               for part in (tail, *contents) for word in tm.title_key(part).split())


def _holds_its_parts(title: str, others: list[dict]) -> bool:
    """Whether another answer says that it is a part of `title`, or its first book. Then
    the book with this title is the whole: *The Lord of the Rings*."""
    name = tm.fold_title(title)
    for other in others:
        for key in map(tm.title_key, other.get("titles") or ()):
            if re.search(rf"(?<!\S)(?:part (?:\w+ )?of|(?:first|1st) (?:book|volume) (?:of|in)) (?:the )?"
                         rf"{re.escape(name)}(?!\S)", key):
                return True
        if any(tm.key_numbers(tm.title_key(content)) == ["1"]
               and tm.fold_title(tm._series_with_a_place(content) or "") == name
               for found in other.get("titles") or () for content in _brackets(found)[1]):
            return True
    return False


def is_form_of(row_title: str, answer: dict, others: list[dict]) -> bool:
    """Whether a search answer and its edition are the book `row_title` in another form.

    The caller has checked the author. `others` are the other answers by that author.
    Only the fullest name of the edition counts: "Naruto" with the subtitle "3-in-1
    edition, Vol 20" is not *Naruto*.
    """
    fullest, title = _fullest(answer), answer.get("title") or ""
    if not fullest:
        return False
    if ours := volume(row_title):
        return _is_the_volume(ours, answer, others)
    bare, contents = _brackets(row_title)
    if not all(tm._series_with_a_place(content) for content in contents):
        return False
    series, alone = tm.split_subtitle(bare)
    if alone:
        # The name behind the series says which book it is, so a note adds nothing.
        if contents and tm.search_title_agrees(bare, [fullest]):
            return True
        known = f" {tm.fold_title(series)} "
        return (tm.names_a_book_of_its_own(bare) and tm.search_title_agrees(alone, [title])
                and (any(known in f" {tm.title_key(name)} " for name in answer.get("titles") or ())
                     or tm.search_title_agrees(series, [other.get("title") for other in others]))
                and _only_adds_the_series(alone, fullest, series))
    main, (_, place), name = tm._main_and_tail(row_title)
    return (bool(name) and tm._volume_numbers(place) == ("1",)
            and tm.fold_title(name) == tm.fold_title(main)
            and tm.search_title_agrees(main, [title]) and tm.search_title_agrees(main, [fullest])
            and not _holds_its_parts(main, others))


def shorter(title: str) -> str | None:
    """The question for a title whose whole text found nothing, or None when it has
    nothing to leave out.

    Open Library wants every word of the question in one record. Notes in brackets
    are in few of them, and the name of a volume neither. A title that is only a
    series and a volume is asked with the number alone: "Vol. 1" does not find
    "Volume 1", and "1" finds both. "Band 1" and "Tome 1" find next to nothing, so
    they become a number behind the name of a volume too.
    """
    bare, _ = _brackets(title)
    main, name = tm.split_subtitle(bare)
    if name and (found := volume(main)):
        bare = _VOLUME_WORD.sub(r" \1", main) if found.word in _LANGUAGES else main
    elif bare == title and volume(title):
        bare = _VOLUME_WORD.sub(r" \1", title)
    return bare if tm.title_key(bare) != tm.title_key(title) else None
