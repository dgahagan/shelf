"""Browse search by words: every main word, in any order, and the "best" sort.

`_search` (`app/browse_filters.py`) keeps the condition that matches the typed
text as it is and adds this one beside it with `OR`, so a search never finds
less than the plain text does. `get_db()` registers the two SQL functions.
"""

import re
import sqlite3
import unicodedata
from functools import lru_cache

from app.i18n import current_locale

#: Words a search may leave out: "maple and willow" finds "Maple & Willow".
#: They still count in the ranking. Written as `fold` leaves them, so without
#: accents, and with the elided articles that `fold` splits off. A language
#: with no list here has no small words.
SMALL_WORDS = {
    "en": "a an and for in is of on or the to",
    "de": "am an auf das dem den der des die ein eine einem einen einer eines fur im in ist oder und vom von zu zum zur",
    "fr": "a au aux d dans de des du en et l la le les ou pour sur un une",
    "it": "a al alla d da dal dalla dei del della delle di e ed gli i il in l la le lo nel nella o per un una",
    "nl": "aan de een en het in is of op te van voor",
    "pl": "a do i lub na o od w we z za ze",
}
_SMALL = {locale: frozenset(words.split()) for locale, words in SMALL_WORDS.items()}

_COLUMNS = ("title", "subtitle", "authors", "original_title", "series_name", "narrator")
#: Everything the words are looked for in, folded. On alias `i`.
#: A line each, so that initials are not joined across two fields.
TEXT_SQL = "search_fold(" + " || char(10) || ".join(f"COALESCE(i.{c}, '')" for c in _COLUMNS) + ")"

# Letters that carry their stroke or ligature in the letter, so NFKD keeps them.
_LETTERS = str.maketrans({"ł": "l", "ø": "o", "đ": "d", "æ": "ae", "œ": "oe", "ı": "i"})
# The marks a search ignores: accents, Hebrew points, Arabic vowel signs, and the
# variation selectors behind an emoji. Every other mark is part of its word: か is
# not が, and Thai, Hindi, Burmese and Khmer write most vowels as marks.
_IGNORED_MARKS = re.compile(
    "[\u0300-\u036f\u0483-\u0489\u0591-\u05c7\u0610-\u061a\u064b-\u065f\u0670\u06d6-\u06ed"
    "\u1ab0-\u1aff\u1dc0-\u1dff\u20d0-\u20ff\ufe00-\ufe0f\ufe20-\ufe2f\U000e0100-\U000e01ef]")
# What a word is made of. `\w` alone leaves the marks out. Only the first plane:
# one character above it makes `re` test this class four times slower.
_WORD = r"\w" + "".join(
    c for c in map(chr, range(0x300, 0x10000))
    if unicodedata.category(c)[0] == "M" and not _IGNORED_MARKS.match(c))
# "&" and its full-width and small forms, which `fold` reads as "and".
_AMPERSANDS = str.maketrans("&\uff06\ufe60", "   ")
_APOSTROPHES = "'\u2019\u2018\u02bc`"
# "L'été" and "dell'arte" are two words; "Lilly's", "don't" and "O'Connor" are one.
_ELISION = re.compile(rf"\b(l|d|j|n|s|c|m|t|qu|un|all|dall|dell|nell|sull|quell)[{_APOSTROPHES}](?=\w)")
# "J. R. R." is one word, as "J.R.R." is.
_INITIALS = re.compile(r"\b([^\W\d_]\.)[^\S\n]+(?=[^\W\d_]\.)")
# So is "J R R", typed without the dots. Latin letters only: one-letter words are
# common in Russian or Greek.
_BARE_INITIALS = re.compile(r"(?<!\w)[a-z](?:[^\S\n]+[a-z](?![\w+#]))+")
_SMALL_LETTERS = frozenset(w for words in _SMALL.values() for w in words if len(w) == 1)
# With the two joiners that only shape the letters beside them.
_DROPPED = re.compile(rf"[{_APOSTROPHES}\"\u201c\u201d\u201e.\u200c\u200d]")
# Everything else ends a word, except "+" and "#" after one: "C++" is not "C".
_BREAKS = re.compile(rf"(?:[^{_WORD}+#]|_|(?<![{_WORD}+#])[+#]+|[+#]+(?=\w))+")
# Chinese and Japanese (and Thai, Lao, Khmer, Burmese) put no space between words.
_UNSPACED = re.compile("[\u0e00-\u0eff\u1000-\u109f\u1780-\u17ff\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\U00020000-\U0003ffff]")


def _join_initials(match: re.Match) -> str:
    """"j k" as "jk", but not a run of small words only, such as "i w"."""
    letters = match[0].split()
    return match[0] if _SMALL_LETTERS.issuperset(letters) else "".join(letters)


@lru_cache(maxsize=65536)
def fold(text: str | None) -> str:
    """`text` as the search compares it: no case, accents or punctuation, "&"
    as "and", and one space around each word, so `" w"` means "a word starts
    with w".

    `item_contents.search_text` stores the answer. A change here needs a migration
    that folds those rows again."""
    text = unicodedata.normalize("NFKD", (text or "").casefold()).translate(_LETTERS)
    text = unicodedata.normalize("NFC", _IGNORED_MARKS.sub("", text))
    text = _DROPPED.sub("", _INITIALS.sub(r"\1", _ELISION.sub(r"\1 ", text)))
    text = _BARE_INITIALS.sub(_join_initials, text)
    return " " + _BREAKS.sub(" ", text.replace("&", " and ")).strip() + " "


def main_words(q: str) -> list[str]:
    """The words an item must have, or all of them when every one is small. The
    small words are those of the viewer's language, and "&" is one in each. None
    for "&" alone, which would find every word that starts with "and"."""
    small = _SMALL.get(current_locale.get(), frozenset())
    words = fold(q.translate(_AMPERSANDS)).split()
    return list(dict.fromkeys([w for w in words if w not in small] or words))


def like(word: str) -> str:
    """The LIKE pattern of one main word on a folded text."""
    return f"%{word}%" if _UNSPACED.search(word) else f"% {word}%"


def condition(q: str) -> tuple[str, list] | None:
    """Every main word starts a word of the item (or is anywhere in it, in a
    script without spaces). None when `q` has no letter or digit."""
    words = main_words(q)
    if not words:
        return None
    # No ESCAPE: `fold` leaves no `%` or `_`.
    return " AND ".join([f"{TEXT_SQL} LIKE ?"] * len(words)), [like(w) for w in words]


def near_condition(q: str) -> tuple[str, list] | None:
    """At least half of the main words, rounded up, each found as `condition` does.
    None when `q` has fewer than two: half of one word is that word."""
    words = main_words(q)
    if len(words) < 2:
        return None
    hits = " + ".join([f"({TEXT_SQL} LIKE ?)"] * len(words))
    return f"({hits}) >= ?", [*map(like, words), (len(words) + 1) // 2]


def _rank(title: str | None, text: str, q: str, words: str) -> int:
    """How well an item fits, higher first: main words found, then the exact
    title, the typed phrase in it, its share of whole words, a short title."""
    title, phrase = fold(title), fold(q)
    found = sum(like(w)[1:-1] in text for w in words.split())
    whole = sum(f" {w} " in title for w in phrase.split())
    return (found * 10**7 + (title == phrase) * 10**6 + (phrase.rstrip() in title) * 10**5
            + min(whole, 99) * 10**3 + max(0, 999 - len(title)))


def order(q: str) -> tuple[str, list] | None:
    """The ORDER BY body of the "best" sort and its params. None when `q` has
    nothing to rank by."""
    words = main_words(q)
    if not words:
        return None
    return (f"search_rank(i.title, {TEXT_SQL}, ?, ?) DESC, i.title COLLATE NOCASE, i.id",
            [q, " ".join(words)])


def register(conn: sqlite3.Connection) -> None:
    """For `get_db()`. Never use either function in a view, index or other
    schema object: a backup opened without `get_db()` would not have it."""
    conn.create_function("search_fold", 1, fold, deterministic=True)
    conn.create_function("search_rank", 4, _rank, deterministic=True)
