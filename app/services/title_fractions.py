"""Fractions in a title: "Ranma ½" and "Ranma 1/2" are one title, and "½" is no volume.

`title_match.title_key` turns each fraction into one word of its own (`as_words`), so that
no reader of volumes finds a 1, a 2 or a 12 in it. Code that compares or reads a title
without that key writes the fraction as its one character instead (`one_way`).
"""

import re
import unicodedata

_SLASH = "\u2044"
#: The characters such as "½", with their numerator and denominator. Not "⅟", which has
#: no denominator.
_CHARACTERS = {
    chr(code): parts for code in (*range(0xBC, 0xBF), *range(0x2150, 0x218C))
    if len(parts := tuple(unicodedata.normalize("NFKD", chr(code)).split(_SLASH))) == 2 and parts[1]}
_BY_PARTS = {parts: character for character, parts in _CHARACTERS.items()}
# With a common slash "4/5", "5/6" and "7/8" are more often two volumes in one book.
_TWO_VOLUMES = frozenset({("4", "5"), ("5", "6"), ("7", "8")})

# Not a part of a date ("11/22/63") or of a longer number. The slash may be the one that
# Unicode has for fractions, or a full-width one: "らんま１／２".
_WRITTEN = re.compile(
    r"(?<!\d)(?<!\d[/\u2044\uff0f.,\-–])([0-9０-９])([/\u2044\u2215\uff0f])([0-9０-９]{1,2})"
    r"(?!\d)(?![/\u2044\uff0f.,\-–]\d)")
_ANY = re.compile("[" + "".join(_CHARACTERS) + "]")
# After such a word "1/2" is the first part of two, or the volumes 1 and 2.
_COUNTED = re.compile(
    r"(?:\b(?:vols?|volumes?|books?|parts?|bd|band|bande|bände|buch|teile?|tom[eo]?s?|livres?|parties?"
    r"|libro|parte|deel|boek|część|księga|том|книга|часть|issues?|no|nr|number|heft|disc|disk|cd|dvd)"
    r"|[#№第巻卷])[.\s#]*$", re.IGNORECASE)

WORD = re.compile(r"([0-9]+)over([0-9]+)")


def _character(match: re.Match) -> str:
    """The character of a written fraction, or the text as it stands."""
    parts = tuple(unicodedata.normalize("NFKC", match[at]) for at in (1, 3))
    character = _BY_PARTS.get(parts)
    if not character:
        return match[0]
    if match[2] != _SLASH:
        before, after = match.string[:match.start()], match.string[match.end():]
        if (parts in _TWO_VOLUMES or _COUNTED.search(before)
                or before.endswith(("(", "[")) and after.startswith((")", "]"))):
            return match[0]
    return character


def one_way(title: str) -> str:
    """`title` with every fraction as one character, apart from the letters and digits
    beside it: "8 1/2" and "8½" are both "8 ½"."""
    title = _WRITTEN.sub(_character, title)
    return _ANY.sub(lambda m: (" " if title[:m.start()][-1:].isalnum() else "") + m[0]
                    + (" " if title[m.end():][:1].isalnum() else ""), title)


def as_words(title: str) -> str:
    """`title` with every fraction as a word (`WORD`) of a `title_key`."""
    return _ANY.sub(lambda m: " {}over{} ".format(*_CHARACTERS[m[0]]), _WRITTEN.sub(_character, title))


def number(word: str) -> str | None:
    """"1/2" for the word of a fraction, or None."""
    found = WORD.fullmatch(word)
    return f"{found[1]}/{found[2]}" if found else None
