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
    "fr": "a au aux d dans de des du en est et l la le les ou pour sur un une",
    "it": "a al alla d da dal dalla dei del della delle di e ed gli i il in l la le lo nel nella o per un una uno",
    "nl": "aan de een en het in is of op te van voor",
    "pl": "a do i lub na o od w we z za ze",
}
_SMALL = {locale: frozenset(words.split()) for locale, words in SMALL_WORDS.items()}

_COLUMNS = ("title", "subtitle", "authors", "original_title", "series_name", "narrator")
#: Everything the words are looked for in, folded. On alias `i`.
_TEXT_SQL = "search_fold(" + " || ' ' || ".join(f"COALESCE(i.{c}, '')" for c in _COLUMNS) + ")"

# Letters that carry their stroke or ligature in the letter, so NFKD keeps them.
_LETTERS = str.maketrans({"ł": "l", "ø": "o", "đ": "d", "æ": "ae", "œ": "oe", "ı": "i"})
# The sound marks of kana are Mn like an accent, but が is not か.
_KEPT_MARKS = "\u3099\u309a"
_APOSTROPHES = "'\u2019\u2018\u02bc`"
# "L'été" and "dell'arte" are two words; "Lilly's", "don't" and "O'Connor" are one.
_ELISION = re.compile(rf"\b(l|d|j|n|s|c|m|t|qu|un|all|dall|dell|nell|sull|quell)[{_APOSTROPHES}](?=\w)")
_DROPPED = re.compile(rf"[{_APOSTROPHES}\"\u201c\u201d\u201e.]")
# Everything else ends a word, except "+" and "#" after one: "C++" is not "C".
_BREAKS = re.compile(r"(?:[^\w+#]|_|(?<![\w+#])[+#]+|[+#]+(?=\w))+")
# Chinese and Japanese (and Thai, Lao, Khmer, Burmese) put no space between words.
_UNSPACED = re.compile("[\u0e00-\u0eff\u1000-\u109f\u1780-\u17ff\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\U00020000-\U0003ffff]")


@lru_cache(maxsize=65536)
def fold(text: str | None) -> str:
    """`text` as the search compares it: no case, accents or punctuation, "&"
    as "and", and one space around each word, so `" w"` means "a word starts
    with w"."""
    text = unicodedata.normalize("NFKD", (text or "").casefold()).translate(_LETTERS)
    text = "".join(c for c in text if c in _KEPT_MARKS or not unicodedata.combining(c))
    text = _DROPPED.sub("", _ELISION.sub(r"\1 ", unicodedata.normalize("NFC", text)))
    return " " + _BREAKS.sub(" ", text.replace("&", " and ")).strip() + " "


def main_words(q: str) -> list[str]:
    """The words an item must have, or all of them when every one is small. The
    small words are those of the viewer's language, and "&" is one in each."""
    small = _SMALL.get(current_locale.get(), frozenset())
    words = [w for w in fold(q.replace("&", " ")).split() if w not in small]
    return list(dict.fromkeys(words or fold(q).split()))


def _like(word: str) -> str:
    return f"%{word}%" if _UNSPACED.search(word) else f"% {word}%"


def condition(q: str) -> tuple[str, list] | None:
    """Every main word starts a word of the item (or is anywhere in it, in a
    script without spaces). None when `q` has no letter or digit."""
    words = main_words(q)
    if not words:
        return None
    # No ESCAPE: `fold` leaves no `%` or `_`.
    return " AND ".join([f"{_TEXT_SQL} LIKE ?"] * len(words)), [_like(w) for w in words]


def _rank(title: str | None, text: str, q: str, words: str) -> int:
    """How well an item fits, higher first: main words found, then the exact
    title, the typed phrase in it, its share of whole words, a short title."""
    title, phrase = fold(title), fold(q)
    found = sum(_like(w)[1:-1] in text for w in words.split())
    whole = sum(f" {w} " in title for w in phrase.split())
    return (found * 10**7 + (title == phrase) * 10**6 + (phrase.rstrip() in title) * 10**5
            + min(whole, 99) * 10**3 + max(0, 999 - len(title)))


def order(q: str) -> tuple[str, list] | None:
    """The ORDER BY body of the "best" sort and its params. None when `q` has
    nothing to rank by."""
    words = main_words(q)
    if not words:
        return None
    return (f"search_rank(i.title, {_TEXT_SQL}, ?, ?) DESC, i.title COLLATE NOCASE, i.id",
            [q, " ".join(words)])


def register(conn: sqlite3.Connection) -> None:
    """For `get_db()`. Never use either function in a view, index or other
    schema object: a backup opened without `get_db()` would not have it."""
    conn.create_function("search_fold", 1, fold, deterministic=True)
    conn.create_function("search_rank", 4, _rank, deterministic=True)
