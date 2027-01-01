"""Whether a search answer may stand for the one volume that a row names.

`title_match` compares titles and lets an edition add something in brackets or as a
subtitle. For one volume of a series that addition may say that the book holds several:
"Rurouni Kenshin, Vol. 3 (VIZBIG Edition)" is volumes 7 to 9. `refuses` is asked about
every answer that the title rules accept, for the ISBN (`openlibrary.find_book`) and for
the synopsis (`synopsis.usable_answers`).

A row that names such an edition itself is not checked here: "Berserk Deluxe 1".
"""

import re

from app.services import title_forms, title_fractions
from app.services import title_match as tm

# A book with several volumes in it, whatever the series.
_SEVERAL = re.compile(
    r"\b(?:\d|two|three) ?-? ?in ?-? ?(?:1|one)\b|\bomnibus\b|\bviz ?big\b|\bcompendium\b|\bbox(?:ed)? ?set\b"
    r"|\b(?:vols|volumes|books)\b\.? ?#?(?:\d|[ivx]+\b)|\bsammelband\b|\bdoppelband\b|\bgesamtausgabe\b|\bschuber\b"
    r"|\bint[eé]grale\b|\bcoffret\b|\bmassiv\b|\bkanzenban\b|\b(?:colossal|treasury) edition\b"
    r"|\bultimate collection\b|\bcomplete (?:collection|series)\b|完全版|愛蔵版|文庫版")
# Not "Ranma 1/2, Vol. 3".
_RANGE = re.compile(
    r"(?P<before>[^\W\d]*)[.\s]*#?(?<!\d)(?P<first>\d{1,3})\s*(?:[-‐‑–—~&+]|,(?!\s*vol)|and|to|und|bis|et|y)\s*"
    r"(?:vols?\.?\s*)?#?(?P<last>\d{1,3})(?!\w)")
# What else is counted from one number to another.
_NO_VOLUMES = frozenset("issue issues chapter chapters episode episodes age ages grade grades page pages".split())


# A manga volume has about 200 pages, and hardly a light novel has 500.
_ONE_VOLUME = range(100, 300)
_TOO_THICK = 500


def _holds_several(name: str) -> bool:
    name = title_fractions.one_way(name).casefold()
    return bool(_SEVERAL.search(name)) or any(
        int(found["first"]) < int(found["last"]) and found["before"] not in _NO_VOLUMES
        for found in _RANGE.finditer(name))


def _may_be_a_novel(volume: title_forms.Volume) -> bool:
    """"Fahrenheit 451" and "Catch 22" are read as a volume too."""
    return volume.word is None and int(volume.number) >= 10


def contradicts_itself(title: str) -> bool:
    """Whether a title gives two places in one series: "Naruto, Vol. 1 (Naruto, #2)".
    Not for a part: the second part of a book is in the first place of its series."""
    bare, contents = title_forms._brackets(title)
    ours = title_forms.volume(bare, named=True)
    if not ours or ours.kind == "part" or _may_be_a_novel(ours):
        return False
    for content in contents:
        series, numbers = tm._series_with_a_place(content), title_forms.place_numbers(content, ours.series)
        if series and len(numbers) == 1 and numbers != [ours.number] \
                and tm.fold_title(series) == tm.fold_title(ours.series):
            return True
    return False


def _names(answer: dict) -> list[str]:
    """The name of the edition first, then those of the work."""
    names = [*(answer.get("isbn_titles") or [])[-1:], answer.get("work_title_with_subtitle"), answer.get("title")]
    return [name for name in names if isinstance(name, str) and name]


def _volumes(ours: title_forms.Volume, answer: dict) -> list[title_forms.Volume]:
    """What the names of `answer` say, as far as it is the volume `ours`."""
    return [found for name in _names(answer) if (found := title_forms.volume(name, named=True))
            and title_forms._one_series(ours, found)]


def _says_it_is_thick(ours: title_forms.Volume, answer: dict) -> bool:
    """Whether a name of `answer` says that it holds several volumes, or may do so. "Book
    One" may be one book of a series in several parts, so only its edition counts. So it
    does for a binding: the plain "Ranma ½, Vol. 3" is filed under "Vol. 3 [Deluxe Edition]"."""
    names = _names(answer)
    if any(map(_holds_several, names[:1] if ours.kind == "book" else names)):
        return True
    return not _may_be_a_novel(ours) and bool(names and title_forms.BOUND.search(names[0].casefold()))


def _only_bound_in_another_way(ours: title_forms.Volume, answer: dict, answers: list[dict]) -> bool:
    """Whether `answer` is a single volume in another binding, and there is no plain one.
    "Book 1 (Deluxe Edition)" is a novel, except by an author in Chinese, Japanese or
    Korean script. Of a comic only the pages can tell."""
    if any(map(_holds_several, _names(answer))) or any(
            _volumes(ours, other) and not _says_it_is_thick(ours, other) for other in answers):
        return False
    return (answer.get("page_count") in _ONE_VOLUME
            or ours.kind in ("book", "part") and not tm._CJK.search(answer.get("authors") or ""))


def _hides_that_it_is_thick(ours: title_forms.Volume, answer: dict) -> bool:
    """Whether the pages say what no name does: Open Library calls a VIZBIG book of 528
    pages "Dragon Ball Z, Vol. 1". Only for an author in Chinese, Japanese or Korean
    script, who may be one of manga. A "Book" or a "Part" may be a long novel."""
    return (ours.kind not in ("book", "part") and (answer.get("page_count") or 0) >= _TOO_THICK
            and bool(tm._CJK.search(answer.get("authors") or "")) and bool(_volumes(ours, answer))
            and not _says_it_is_thick(ours, answer))


def refuses(row_title: str, answer: dict, answers: list[dict]) -> bool:
    """Whether `answer` is not the one volume that `row_title` names. False for a row
    that names none. `answers` are all answers by the author.

    Refused are a book with several volumes, another binding of the series unless it is
    a single volume, a "Book 1" for a "Vol. 1", and every answer for a row that
    contradicts itself.

    A book may also have too many pages (`_hides_that_it_is_thick`). That may be a long
    novel, or the number is wrong. So a thin record beside it is only taken when two
    records have the pages of one volume, or when its own pages are not known.
    """
    if contradicts_itself(row_title):
        return True
    ours = title_forms.volume(row_title, named=True)
    if not ours or _holds_several(row_title) or title_forms.BOUND.search(row_title.casefold()):
        return False
    if _says_it_is_thick(ours, answer) and not _only_bound_in_another_way(ours, answer, answers):
        return True
    same = _volumes(ours, answer)
    kind = next((found.kind for found in same if found.kind), None)
    if ours.kind and kind and ours.kind != kind:
        return True
    if _hides_that_it_is_thick(ours, answer):
        return True
    if not (same and answer.get("page_count")) or not any(
            _hides_that_it_is_thick(ours, other) for other in answers):
        return False
    # One record may be there twice, from two questions.
    single = {other.get("work_key") or id(other) for other in answers
              if other.get("page_count") in _ONE_VOLUME and _volumes(ours, other)}
    return answer["page_count"] not in _ONE_VOLUME or len(single) < 2
