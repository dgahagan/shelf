"""Title-agreement guard for printed-ISBN lookups.

An OCR'd ISBN can survive its own check digit (some transpositions do), and a
checksum-valid wrong ISBN that exists in a catalogue names a *different book*.
Before intake trusts a cascade result keyed on a printed ISBN, it asks this
module whether the catalogue title agrees with the title on the row.

The **behaviour matrix in design plan section 3, step 4 is the specification**
(mirrored case-for-case in `tests/test_title_match.py`); the thresholds and
rules below are implementation constants and may change freely as long as
every matrix row still holds.

Two properties are fixed by the design and must not be relaxed:

- **Fail closed.** When the helper cannot tell, it rejects. A false reject
  costs one enrichment and lands the row exactly where today's weak path
  would; a false accept inserts the wrong book.
- **Titles only.** Subtitles are not consulted as a separate field and authors
  are never compared here — author matching lives in `app.services.authors`
  (G22). A subtitle inside both titles must agree by itself (`subtitles_differ`),
  or a long series name would outvote it.

`game_title_agrees` is the **UPC game-scan** guard. It compares whole titles,
with no prefix or similarity rule: a candidate agrees only when its key equals
the barcode title's first field, or when its platform-stripped form equals the
barcode's stripped form. Its two extra rules, `&` read as "and" and the
platform/"game only" strip, are justified by the #191 sample alone, which is
why `titles_match_exactly` is left untouched.

`film_title_agrees` is the **UPC film-scan** guard (#252), on the same key. A
TMDb candidate agrees only when its key equals the barcode's whole cleaned
title, or, when that title has no ": subtitle", when the candidate's text
before its first ":" does (retail listings drop subtitles). Never the shorter
ladder rung that found it: "The Matrix" is a rung of "The Matrix Reloaded".

`search_title_agrees` guards an answer of Open Library's **title search**
(`openlibrary.answers_for`), used by Photo Intake and the missing-cover job. It
asks for equality, not `titles_agree`: that search finds titles that contain
all the words it was given, so the wrong answer usually has *more* words, and
stripping decoration or allowing a near match would accept it ("Dune" for
*Dune: House Atreides*). It looks at every name of the record instead, and
fails closed.

`edition_agrees` goes on where that says no, for a name that only *adds* something:
the place in a series, an edition or a format, and for an edition of a work that is
known to be the row's also a subtitle. A volume or a word for another work
("Omnibus", "Study Guide") is refused.

`same_volume` keeps **volumes** apart where a caller drops the subtitle before
it compares titles: the Hardcover import and the format links. It looks only at
the numbers after the main title, and it can answer "cannot tell". A number
written as a word counts only beside a word for a volume ("Book Two"); see
`key_numbers`.

`same_book` asks `same_volume` first, for the same two callers, and then compares
the **words** of the subtitle, which keep two books of one series apart when the
main title is the name of the series ("The Lord of the Rings: The Two Towers").
Small words do not count, and an edition or a kind of book at the end ("A Novel")
does not either. When one side has all the words of the other, it cannot tell, and
`no_other_fits` says whether another known book of that title could be meant.

`another_of_the_series` puts the same question to two whole titles, for Fetch
synopsis, and `subtitles_differ` to two titles that may be misread or cut off, for
the photo tiles and for `titles_agree`. A title without a subtitle passes both.
The first one reads a subtitle that only gives a place in a series ("Book 1 of The
Wheel of Time") as its volume (`place_keys`).

`only_first_goes_on`, `named_like_its_series` and `name_one_volume` are for a printed
ISBN whose book has the shorter title ("Dune: House Atreides" beside *Dune*). The
titles alone cannot tell, so Photo Intake decides with these and with the authors.

`names_one_book` is the whole question for Fetch synopsis: whether a search answer
is the item's book, for a text that belongs to a **work** and not to an edition. So
it accepts more than `search_title_agrees`, whose answers also give an ISBN, and it
has three answers: yes, no and "cannot tell". The caller (`synopsis.usable_answers`)
prefers a yes.
"""

import difflib
import functools
import re
import unicodedata

from app.services import title_fractions, upcitemdb
from app.services.authors import STROKED

# A trailing "(...)" or a ": subtitle" tail — series/edition decoration that
# one side may carry and the other may not.
_PARENTHETICAL = re.compile(r"\s*\([^)]*\)\s*$")
_SUBTITLE = re.compile(r"^(.*?):\s.*$")

# The alternative-title tail: "The Hobbit, or There and Back Again",
# "Moby-Dick; or, The Whale". Back covers print the long form and catalogues
# store the short one, so without this a correctly-read printed ISBN is
# rejected purely because the cover omitted the colon _SUBTITLE wants.
# The tail must be **two or more words** so that ordinary titles built around
# the word "or" ("Do or Die", "Now or Never") keep their whole selves.
_ALT_TITLE = re.compile(r"^(.+?)[,;]?\s+or,?\s+(?:\S+\s+)+\S+$", re.IGNORECASE)

# Absorbs a one-character OCR slip. Well above the same-series pairs the
# matrix requires rejected (Frog and Toad ~0.70, Dune/Dune Messiah 0.50).
SIMILARITY = 0.90


def _strip_decoration(title: str) -> str:
    """Drop one trailing parenthetical, ': subtitle', or ' or ...' tail."""
    stripped = _PARENTHETICAL.sub("", title)
    if stripped != title:
        return stripped
    match = _SUBTITLE.match(title) or _ALT_TITLE.match(title)
    return match.group(1) if match else title


def has_subtitle(title: str) -> bool:
    """Whether `title` has a ': subtitle' tail, the one `titles_agree` ignores."""
    return bool(_SUBTITLE.match(title))


def _chars(*ranges: tuple[int, int]) -> frozenset[str]:
    return frozenset(chr(code) for first, last in ranges for code in range(first, last + 1))


# Applied before decomposing. A free-standing Japanese voicing mark becomes the
# combining one, because on its own it decomposes to a space plus a mark. The
# trademark signs go, because they decompose to the letters "TM" and "SM".
_BEFORE_DECOMPOSING = str.maketrans({
    "\u309b": "\u3099", "\u309c": "\u309a", "\u2122": None, "\u2120": None,
})

# Characters Unicode calls letters that a title uses as an apostrophe or a
# stress sign, and the stroke that stretches an Arabic word.
_NOT_LETTERS = _chars(
    (0x02B9, 0x02BF), (0x02C8, 0x02C8), (0x02CA, 0x02CB), (0x02EE, 0x02EE),
    (0x0640, 0x0640), (0x07F4, 0x07F5), (0xA78B, 0xA78C),
)

# Marks a title may carry or leave out, whatever letter they follow. The Arabic
# ranges leave out U+0653 to U+0655 (madda and hamza), which make another letter.
_OPTIONAL_MARKS = _chars(
    # Hebrew points and accents
    (0x0591, 0x05BD), (0x05BF, 0x05BF), (0x05C1, 0x05C2), (0x05C4, 0x05C5), (0x05C7, 0x05C7),
    # Arabic vowel and reading marks
    (0x0610, 0x061A), (0x064B, 0x0652), (0x0656, 0x065F), (0x0670, 0x0670),
    (0x06D6, 0x06DC), (0x06DF, 0x06E4), (0x06E7, 0x06E8), (0x06EA, 0x06ED),
    # Keycaps, and the selectors that pick an emoji or character variant
    (0x180B, 0x180D), (0x20D0, 0x20FF), (0xFE00, 0xFE0F), (0xE0100, 0xE01EF),
)

# Han with its extensions and compatibility block, the iteration mark and zero,
# kana, Bopomofo and Hangul.
_CJK = re.compile(
    "[\u1100-\u11ff\u3005-\u3007\u3021-\u3029\u3031-\u3035\u3038-\u303c"
    "\u3041-\u30ff\u3100-\u318f\u31a0-\u31bf\u31f0-\u31ff\u3400-\u4dbf"
    "\u4e00-\u9fff\ua960-\ua97f\uac00-\ud7ff\uf900-\ufaff"
    "\U0001aff0-\U0001b16f\U00020000-\U0003ffff]"
)


def _mark_is_optional(mark: str, base: str) -> bool:
    """True when a title may be written with or without `mark` on `base`."""
    if mark in _OPTIONAL_MARKS:
        return True
    script = unicodedata.name(base, "")
    if script.startswith(("LATIN ", "GREEK ")):
        return True
    if mark == "\u0301":
        # The stress mark, except in the Macedonian letters built on these two.
        return script.startswith("CYRILLIC ") and base not in "\u0433\u0413\u043a\u041a"
    # The dots of the Russian yo, not those of the Ukrainian yi.
    return mark == "\u0308" and base in "\u0435\u0415"


# A thousands separator joins its digits ("20,000" is "20000"); any other mark
# between two digits separates two numbers ("1.5", "1-2").
_GROUPED = re.compile(r"(?<=\d)[.,'\u2019\u066c\uff0c\uff0e](?=\d{3}(?!\d))")
_BETWEEN_DIGITS = re.compile(r"(?<=\d)(?:[^\w\s]|_)+(?=\d)")


def _split_numbers(title: str) -> str:
    title = _GROUPED.sub("", title)
    return _BETWEEN_DIGITS.sub(
        lambda m: m[0] if any(unicodedata.category(c)[0] == "M" for c in m[0]) else " ",
        title)


def title_key(title: str) -> str:
    """The key titles are compared by, in every script. Never stored.

    Letters and digits stay, casefolded, with full-width and other
    compatibility forms unified and every digit written as 0-9. Punctuation
    and symbols vanish rather than split a word, so "Philosophers" ==
    "Philosopher's", and any run of whitespace is one space. Between two digits
    a mark is a space, so volume 1.5 is not volume 15. A thousands separator
    still vanishes. A fraction is one word, however it is written: "½" and "1/2"
    (`title_fractions`).

    An accent goes only where a title may be written without it: on Latin and
    Greek letters, Hebrew points, Arabic vowel marks, and in Cyrillic the
    stress mark and the dots of yo. Other marks make a different letter
    (Japanese voicing, Hindi vowel signs) and stay.

    A title with no letter or digit ("???", or only a sign such as the numero
    sign) has an empty key, which means "cannot tell": it must never match
    anything, another empty key included.
    """
    if not any(unicodedata.category(c)[0] in "LN" for c in title):
        return ""
    title = _split_numbers(title_fractions.as_words(title))
    if title.isascii():
        return " ".join(re.sub(r"[^a-z0-9\s]", "", title.casefold()).split())

    # A spacing accent typed as an apostrophe decomposes to a space plus a mark.
    text = "".join(
        c for c in title.translate(_BEFORE_DECOMPOSING) if unicodedata.category(c) != "Sk"
    )
    out: list[str] = []
    base = ""
    for c in unicodedata.normalize("NFKD", text):
        kind = unicodedata.category(c)[0]
        if c.isspace():
            out.append(" ")
            base = ""
        elif kind == "M":
            if base and not _mark_is_optional(c, base):
                out.append(c)
        elif kind in "LN" and c not in _NOT_LETTERS:
            digit = unicodedata.digit(c, None)
            if digit is None and unicodedata.category(c) == "No":
                # A circled 11 has a value but is no single digit. Only for "No":
                # the Chinese letter for three has a value too.
                value = unicodedata.numeric(c, None)
                digit = int(value) if value is not None and value == int(value) else None
            out.append(c if digit is None else str(digit))
            base = c
    folded = "".join(out).casefold().translate(STROKED)
    return " ".join(unicodedata.normalize("NFC", folded).split())


# --- numbers written as words -----------------------------------------------------
# Every word below is written as `title_key` writes it: in small letters, without
# Latin accents, and with the Russian yo as ye.
_VOLUME_NOUNS = frozenset(
    "volume vol book part "                       # English (volume: French, Italian too)
    "band buch teil "                             # German (band: Dutch too)
    "tome livre partie "                          # French
    "libro parte "                                # Italian
    "deel boek "                                  # Dutch
    "tom ksiega czesc "                           # Polish
    "том книга часть".split())                    # Russian


def _german(*stems: str) -> str:
    return " ".join("/".join(stem + end for end in ("e", "er", "es", "en")) for stem in stems)


# One row for each language, counting from one to twelve, where the roman numerals
# stop too. "/" joins the forms of one number.
_CARDINAL_ROWS = (
    "one two three four five six seven eight nine ten eleven twelve",
    "eins zwei drei vier funf sechs sieben acht neun zehn elf zwolf",
    "un deux trois quatre cinq six sept huit neuf dix onze douze",
    "uno due tre quattro cinque sei sette otto nove dieci undici dodici",
    "een twee drie vier vijf zes zeven acht negen tien elf twaalf",
    "jeden dwa trzy cztery piec szesc siedem osiem dziewiec dziesiec jedenascie dwanascie",
    "один два три четыре пять шесть семь восемь девять десять одиннадцать двенадцать",
)
_ORDINAL_ROWS = (
    "first second third fourth fifth sixth seventh eighth ninth tenth eleventh twelfth",
    _german("erst", "zweit", "dritt", "viert", "funft", "sechst", "siebt", "acht", "neunt",
            "zehnt", "elft", "zwolft"),
    "premier/premiere deuxieme/second/seconde troisieme quatrieme cinquieme sixieme septieme "
    "huitieme neuvieme dixieme onzieme douzieme",
    "primo/prima secondo/seconda terzo/terza quarto/quarta quinto/quinta sesto/sesta "
    "settimo/settima ottavo/ottava nono/nona decimo/decima undicesimo/undicesima "
    "dodicesimo/dodicesima",
    "eerste tweede derde vierde vijfde zesde zevende achtste negende tiende elfde twaalfde",
    "pierwszy/pierwsza drugi/druga trzeci/trzecia czwarty/czwarta piaty/piata szosty/szosta "
    "siodmy/siodma osmy/osma dziewiaty/dziewiata dziesiaty/dziesiata jedenasty/jedenasta "
    "dwunasty/dwunasta",
    "первый/первая второй/вторая третий/третья четвертый/четвертая пятый/пятая шестой/шестая "
    "седьмой/седьмая восьмой/восьмая девятый/девятая десятый/десятая "
    "одиннадцатый/одиннадцатая двенадцатый/двенадцатая",
)


def _values(rows: tuple[str, ...]) -> dict[str, str]:
    return {word: str(value) for row in rows
            for value, forms in enumerate(row.split(), start=1) for word in forms.split("/")}


_CARDINALS = _values(_CARDINAL_ROWS)
_ORDINALS = _values(_ORDINAL_ROWS)
_NUMBER_WORDS = _CARDINALS | _ORDINALS

_HAN = "一二三四五六七八九"
_HAN_NUMBER = f"[{_HAN}]?十[{_HAN}]?|[{_HAN}]"
# Digits; "第二巻" and "巻二"; and the first, middle or last volume: "上巻", "後編",
# or 上 alone. Chinese and Japanese write these without a space before them.
_NUMBER_IN_WORD = re.compile(
    f"(?P<digits>[0-9]+)|第(?P<nth>{_HAN_NUMBER})[巻卷冊册部集編编篇]"
    f"|^[巻卷](?P<roll>{_HAN_NUMBER})$"
    "|(?P<mark>[上中下](?=[巻卷冊册集]$)|[上下前後后](?=[編编篇]$)|^[上中下]$)")
_HAN_MARKS = {"上": "1", "前": "1", "中": "2", "下": "last", "後": "last", "后": "last"}


def _number_in_word(match: re.Match) -> str:
    """The number of one `_NUMBER_IN_WORD` match."""
    if digits := match["digits"]:
        return digits.lstrip("0") or "0"
    if mark := match["mark"]:
        return _HAN_MARKS[mark]
    tens, ten, units = (match["nth"] or match["roll"]).rpartition("十")
    value = _HAN.find(units) + 1 if units else 0
    if ten:
        value += 10 * (_HAN.find(tens) + 1 if tens else 1)
    return str(value)


def _word_number(words: list[str], at: int) -> str | None:
    """The number `words[at]` stands for beside a volume word, or None."""
    word = words[at]
    if word not in _NUMBER_WORDS:
        return None
    beside = words[max(at - 1, 0):at]              # "book one", "том первый"
    if word in _ORDINALS:
        beside += words[at + 1:at + 2]             # "first book"
        if at > 1 and words[at - 1] == "the":
            beside.append(words[at - 2])           # "book the first"
    return _NUMBER_WORDS[word] if _VOLUME_NOUNS.intersection(beside) else None


def key_numbers(key: str) -> list[str]:
    """The numbers in a `title_key`, in order, without leading zeros.

    A whole word that is a roman numeral counts, and so do digits inside a
    word, because a script without spaces has no separate word for them. The
    order matters: "Volume 1 Part 2" is not "Volume 2 Part 1".

    A number written as a word counts up to twelve, in the languages of the
    tables above, and only beside a volume word: right after it ("Book One"),
    and for an ordinal also right before it ("First Book") or after it and
    "the" ("Book the First"). A cardinal before one is a count ("Three Book
    Collection") and is not read.

    In Chinese and Japanese, 第一巻 and 巻一 are 1, and so are the marks 上 and
    前; 中 is 2. 下, 後 and 后 give "last": the last volume may be the second or
    the third, so it equals only another last volume.

    A fraction is a number of its own, "1/2".
    """
    numbers: list[str] = []
    words = key.split()
    for at, word in enumerate(words):
        if word in _ROMAN:
            numbers.append(_ROMAN[word])
        elif fraction := title_fractions.number(word):
            numbers.append(fraction)
        elif number := _word_number(words, at):
            numbers.append(number)
        else:
            numbers.extend(_number_in_word(m) for m in _NUMBER_IN_WORD.finditer(word))
    return numbers


def _is_volume_number(words: list[str], at: int) -> bool:
    """Whether `words[at]` is a number of at most three digits or a roman numeral.
    "i" counts only as the last word: "volume i", not "how i found myself"."""
    word = words[at]
    if word == "i":
        return at == len(words) - 1
    return word in _ROMAN or (word.isdigit() and len(word.lstrip("0")) <= 3)


def _starts_with_volume(subtitle: str) -> bool:
    """True when a subtitle key starts with a volume number: one of its first
    two words is a number of at most three digits, or a roman numeral.

    So "volume 2", "band 2" and "2" do, in any language. A year has four
    digits, and in "50th anniversary" the number does not stand alone.
    """
    words = subtitle.split()
    return any(_is_volume_number(words, at) for at in range(min(2, len(words))))


# A volume in Chinese or Japanese with its number in digits: "第1巻", "1巻", "巻1".
_DIGITS_WITH_COUNTER = re.compile(
    "第[0-9]+[巻卷冊册部集编編篇]|[0-9]+[巻卷冊册]|^[巻卷][0-9]+$")


def _volume_numbers(key: str) -> tuple[str, ...]:
    """The numbers in a `title_key` that name a volume, not a year or an edition:
    those that start it (`_starts_with_volume`), those after a volume word, those
    in words, and those Chinese and Japanese write with a counter or a mark.
    A fraction counts only as a part of such a number ("Vol. 7½") or behind a volume
    word: the one in "Ranma ½" is no volume."""
    numbers: list[str] = []
    words = key.split()
    counted = -1  # where the last number stands
    for at, word in enumerate(words):
        if fraction := title_fractions.number(word):
            if at and (counted == at - 1 or words[at - 1] in _VOLUME_NOUNS):
                numbers.append(fraction)
            continue
        before = len(numbers)
        if number := _word_number(words, at):
            numbers.append(number)
        elif _is_volume_number(words, at) and (at < 2 or words[at - 1] in _VOLUME_NOUNS):
            numbers.extend(key_numbers(word))
        elif _DIGITS_WITH_COUNTER.search(word) or any(
                m.lastgroup != "digits" for m in _NUMBER_IN_WORD.finditer(word)):
            numbers.extend(key_numbers(word))
        if len(numbers) > before:
            counted = at
    return tuple(numbers)


_LEADING_ARTICLE = re.compile("^(?:the|a|an) ")


def subtitle_keys(dropped: str, stored: str | None, main: str = "") -> tuple[str, str]:
    """What `same_volume` compares: the `title_key` of the part of the title the
    caller dropped, and that of the item's stored subtitle.

    A caller that has a stored subtitle also gives `main`, what is left of the title.
    A subtitle that only repeats it ("Animal Farm", with or without an English
    article) says nothing and counts as none.
    """
    subtitle = title_key(stored or "")
    if _LEADING_ARTICLE.sub("", subtitle) == _LEADING_ARTICLE.sub("", title_key(main)):
        subtitle = ""
    return title_key(dropped), subtitle


@functools.lru_cache(maxsize=4096)
def subtitle_numbers(keys: tuple[str, str]) -> tuple[str, ...]:
    """The numbers of the dropped part, or of the stored subtitle if it has none.

    They are not all that tells volumes apart: "Saga: Part One" may have "Volume 1"
    or "Volume 2" stored. `same_volume` and `one_volume` read that too.
    """
    dropped, stored = keys
    return tuple(key_numbers(dropped) or key_numbers(stored))


@functools.lru_cache(maxsize=4096)
def stored_volume(keys: tuple[str, str]) -> tuple[str, ...]:
    """The volume the stored subtitle names, or () if it names none."""
    return _volume_numbers(keys[1])


def same_volume(a: tuple[str, str], b: tuple[str, str]) -> bool | None:
    """Whether two books are one volume, by the `subtitle_keys` of each.

    The caller has already found that they have the same main title.

    The numbers are those of `subtitle_numbers`. When they are equal, the volumes
    that both stored subtitles name must be equal too.

    - True: both have the same numbers in the same order, or neither has any.
    - False: both have numbers and they differ, or both stored subtitles name a
      volume and those differ ("Saga: Part One" with "Volume 1" and "Volume 2"),
      or only one has numbers and its title goes on with a volume number ("Saga"
      and "Saga: Volume 2").
    - None, cannot tell: only one has numbers, and they may be a year, an
      edition or a place in a series. A number that is only in the stored
      subtitle is always this case, because providers store "Book 1 of The
      Wheel of Time" there for an ordinary book. A volume in words or in
      Chinese or Japanese signs on one side only is this case too.
    """
    ours, theirs = subtitle_numbers(a), subtitle_numbers(b)
    if ours == theirs:
        stored = {stored_volume(a), stored_volume(b)} - {()}
        return len(stored) < 2
    if ours and theirs:
        return False
    dropped = (a if ours else b)[0]
    return False if _starts_with_volume(dropped) else None


def one_volume(books) -> bool:
    """Whether `books`, the `subtitle_keys` of each, name one volume at most."""
    return all(len({numbers(keys) for keys in books} - {()}) < 2
               for numbers in (subtitle_numbers, stored_volume))


def not_among_volumes(a: tuple[str, str], b: tuple[str, str], known) -> bool:
    """For two books `same_volume` does not keep apart: whether `known`, the other
    books of that title, leave no second volume that one of the two could be.

    - It cannot tell: `known` and the two must name one volume.
    - It answers True, and one side alone stores a volume ("Saga: Part One", with
      and without "Volume 1"): so must those of `known` that have the same numbers.
    - It answers True and that is all there is to know: always.
    """
    if same_volume(a, b):
        if stored_volume(a) == stored_volume(b):
            return True
        known = [keys for keys in known if subtitle_numbers(keys) == subtitle_numbers(a)]
    return one_volume([a, b, *known])


# --- the words of a subtitle --------------------------------------------------------
# Every word below is written as `title_key` writes it, as in the number tables.
# Small words tell no two books apart, wherever they stand.
_SMALL_WORDS = frozenset(
    "a an the of and in to for from by with on at "                              # English
    "der die das den dem des ein eine einer eines und von vom im zu zum zur fur "  # German
    "le la les un une du de et en "                                              # French
    "il lo gli i uno una di e del della "                                        # Italian
    "el los las y "                                                              # Spanish
    "het een van "                                                               # Dutch
    "w z "                                                                       # Polish
    "и в на".split())                                                            # Russian
# Words for an edition or a kind of book. They count unless they end the subtitle:
# "The Roman Empire" is not "The Greek Empire". A word for a box ("Boxed Set",
# "Trilogy") is not here, because a box is not one of its books.
_DECORATION = frozenset(
    "novel novella memoir thriller edition editions unabridged abridged illustrated annotated "
    "revised updated expanded complete deluxe special collectors limited anniversary paperback "
    "hardcover international bestselling bestseller "
    "roman kriminalroman krimi ausgabe auflage ungekurzt ungekurzte taschenbuch "  # German
    "recit integrale poche "                                                     # French
    "romanzo edizione "                                                          # Italian
    "editie uitgave "                                                            # Dutch
    "powiesc wydanie "                                                           # Polish
    "роман издание".split())                                                     # Russian
_DECORATION_ENDINGS = ("ausgabe", "auflage")  # "Jubiläumsausgabe"
# A bracket at the end of a title, and what it may hold beside `_DECORATION` to name
# only an edition or a format (`plain_title`).
_END_BRACKET = re.compile(r"\s*(?:\(([^()]*)\)|\[([^][]*)\]|（([^（）]*)）)\s*$")
_BRACKET_BEFORE_COLON = re.compile(r"([^(]*\([^()]*\)):\s+(.+)$")
_FORMATS = frozenset("audiobook ebook epub pdf kindle hardback softcover horbuch ed aufl".split())
# The same in several words, as they stand in a `title_key`. One of them alone may be a
# name ("Mass", "Print"), so only the whole phrase counts.
_FORMAT_PHRASES = re.compile(
    r"(?<!\S)(?:mass ?market|trade paperback|large print|(?:movie|film|tv|media) tie ?in"
    r"|signed(?: copy)?)(?!\S)")
_EDITION_NOUNS = frozenset(
    "edition ed ausgabe auflage aufl edizione editie uitgave wydanie издание".split())
_ORDINAL = re.compile("[0-9]+(?:st|nd|rd|th|e|er|ste|de)?|first|second|third|fourth|fifth|sixth"
                      "|seventh|eighth|ninth|tenth")
# An edition in Chinese or Japanese. The name of the book may stand before it with no
# space ("黒暗森林（新装版）"), so only the edition itself is taken off a word. A
# language is not here: "ウィキペディア日本語版" is a name.
_HAN_EDITION = re.compile(
    "(?:新装|完全|愛蔵|愛藏|爱藏|決定|决定|改訂|修订|修訂|典藏|珍藏|新|文庫|限定|特装|豪華|豪华"
    "|普及|記念|紀念|纪念|増補|增補|增补|增訂|增订|精装|精裝"
    f"|第(?:{_HAN_NUMBER}|[0-9]+))?版$|珍藏本$")
# The number a word starts with, alone ("1", "2nd", "3e") or before a name ("1月物語").
_LEADING_NUMBER = re.compile("^[0-9]+(?:(?:st|nd|rd|th|e|er|ste|de)$)?")
# A volume in Chinese or Japanese, which may stand in a word with no space around it.
_HAN_VOLUME = re.compile(
    f"第(?:{_HAN_NUMBER}|[0-9]+)[巻卷冊册部集編编篇]|[0-9]+[巻卷冊册]"
    f"|^[巻卷](?:{_HAN_NUMBER}|[0-9]+)$|^[上中下][巻卷冊册集]?$|^[上下前後后][編编篇]$")


def _ordered_text_words(key: str) -> list[str]:
    """The words of one `title_key` that name a book, in their order.

    Left out are the numbers and a volume word beside one, which `same_volume`
    judges, the small words, and an edition or a kind of book at the end. Text that
    is written against one of these, with no space, stays.
    """
    words = [word for word in (_HAN_VOLUME.sub("", word) for word in key.split()) if word]
    rest = [_LEADING_NUMBER.sub("", word) for word in words]
    number = [bool(word in _ROMAN or not rest[at] or _word_number(words, at))
              for at, word in enumerate(words)]
    kept = [rest[at] for at, word in enumerate(words)
            if not number[at]
            and not (word in _VOLUME_NOUNS and any(number[max(at - 1, 0):at + 2]))]
    while kept:
        word = kept.pop()
        if (word in _DECORATION or word in _SMALL_WORDS
                or word.endswith(_DECORATION_ENDINGS)):
            continue
        if name := _HAN_EDITION.sub("", word):
            kept.append(name)
            break
    return [word for word in kept if word not in _SMALL_WORDS]


def _text_words(key: str) -> frozenset[str]:
    """`_ordered_text_words` for a comparison in which neither order nor number counts."""
    return frozenset(_ordered_text_words(key))


@functools.lru_cache(maxsize=4096)
def subtitle_text(keys: tuple[str, str]) -> frozenset[str]:
    """The words that name the book in the dropped part and in the stored subtitle.

    Both are read, so that neither hides the other: "Star Wars: Thrawn" may have
    "Alliances" or "Treason" stored.
    """
    return _text_words(keys[0]) | _text_words(keys[1])


def same_book(a: tuple[str, str], b: tuple[str, str]) -> bool | None:
    """Whether two books are one, by the numbers and then the words after the main
    title, from the `subtitle_keys` of each.

    The caller has already found that they have the same main title.

    - What `same_volume` says, when both have the same words or neither has any.
    - False: it says False, or each has a word the other lacks ("The Two Towers"
      and "The Return of the King").
    - None, cannot tell: one has all the words of the other and more. A side with
      no words is always this case: "Dune" may be "Dune: House Atreides".
    """
    volume = same_volume(a, b)
    if volume is False:
        return False
    ours, theirs = subtitle_text(a), subtitle_text(b)
    if ours == theirs:
        return volume
    return None if ours < theirs or theirs < ours else False


def says_more(a: tuple[str, str], b: tuple[str, str]) -> bool:
    """For two books `same_book` does not keep apart: whether `a` names a number, a
    stored volume or words that `b` does not."""
    return bool((subtitle_numbers(a) and not subtitle_numbers(b))
                or (stored_volume(a) and not stored_volume(b))
                or subtitle_text(a) > subtitle_text(b))


def no_other_fits(a: tuple[str, str], b: tuple[str, str], known) -> bool:
    """For two books `same_book` does not keep apart: whether `known`, the other
    books of that title, leave no second book that the one with fewer words could be.

    `not_among_volumes` must agree first. Then a known book refuses the pair when it
    has all the words of the smaller side, but is not part of the larger side and
    does not contain it: "The Lord of the Rings" is not placed when *Fellowship* and
    *Towers* are both known. When the two have the same numbers, only the known books
    with those numbers count.
    """
    if not not_among_volumes(a, b, known):
        return False
    if subtitle_numbers(a) == subtitle_numbers(b):
        known = [keys for keys in known if subtitle_numbers(keys) == subtitle_numbers(a)]
    less, more = sorted((subtitle_text(a), subtitle_text(b)), key=len)
    return all(text <= more or more <= text or not less <= text
               for text in map(subtitle_text, known))


# A colon after a character of `_CJK` or after half-width katakana, with any space
# that follows it. Before "Re:Zero", "12:30" and "3:10 to Yuma" stands no such character.
_CJK_COLON = re.compile(f"(?<={_CJK.pattern[:-1]}\uff66-\uff9f])[:\uff1a]\\s*(?=\\S)")


def spaced_colon(title: str) -> str:
    """`title` with ": " for a colon, full or half width, that follows a Chinese,
    Japanese or Korean character. It starts a subtitle there without a space
    ("三体：第1巻"). A colon at the end stays."""
    return _CJK_COLON.sub(": ", title)


def split_subtitle(title: str) -> tuple[str, str]:
    """The main title and the subtitle, split at the first ": " (`spaced_colon`)."""
    title = spaced_colon(title)
    match = _SUBTITLE.match(title)
    return (match[1], title[match.end(1) + 1:]) if match else (title, "")


def names(title: str, subtitle: str | None) -> list[str]:
    """What a record is called: its title, alone and with its separate subtitle.

    Only the title, when it ends with that subtitle already ("Saga: Volume 1" with
    "Volume 1") or is that subtitle but for an English article, or when its own
    subtitle has the same numbers and words ("Volume One"): joined again, the numbers
    would stand there twice.
    """
    if not subtitle:
        return [title]
    own, stored = title_key(split_subtitle(title)[1]), title_key(subtitle)
    if f" {title_key(title)}".endswith(f" {stored}") or fold_title(title) == fold_title(subtitle) or (
            own and key_numbers(own) == key_numbers(stored)
            and _text_words(own) == _text_words(stored)):
        return [title]
    return [title, f"{title}: {subtitle}"]


# The words that lead from a volume to its series ("Book 1 of ..."), as `title_key`
# writes them. No article: "Volume 1 The Beginning" names a book, not a series.
_SERIES_LINKS = frozenset("of in from von aus de du des di del della van z w из".split())
# Two words and a third with only spaces, a point or "#" between them.
_FIRST_THREE_WORDS = re.compile(r"\s*#?\w+[.\s]+#?\w+\s+(\w+)\s")


def _volume_places(words: list[str]) -> list[tuple[int, int]]:
    """The first and the last word of each volume: a number, and a volume word beside it."""
    places = []
    for at in range(len(words)):
        if _is_volume_number(words, at) or _word_number(words, at):
            noun = next((i for i in (at - 1, at + 1)
                         if 0 <= i < len(words) and words[i] in _VOLUME_NOUNS), at)
            places.append((min(at, noun), max(at, noun)))
    return places


def _place_in_series(text: str, series: str | None) -> str:
    """The volume in `text`, when the rest of it is the name of the series, with or
    without a linking word in front; else ""."""
    words, name = title_key(text).split(), fold_title(series or "")
    for first, last in _volume_places(words) if name else ():
        rest = words[:first] + words[last + 1:]
        linked = rest[1:] if rest and rest[0] in _SERIES_LINKS else rest
        if name in (fold_title(" ".join(rest)), fold_title(" ".join(linked))):
            return " ".join(words[first:last + 1])
    return ""


def _end_bracket(text: str) -> tuple[str, str]:
    """What stands before the bracket at the end of `text`, and in it."""
    match = _END_BRACKET.search(text)
    return (text[:match.start()], next(filter(None, match.groups()), "")) if match else (text, "")


def _names_an_edition(text: str) -> bool:
    """Whether `text` holds only the name of an edition or a format. A number counts
    as one only beside a word like "edition": "2nd Edition", but not "Novel 2"."""
    words = _FORMAT_PHRASES.sub("paperback", title_key(text)).split()
    numbered = any(word in _EDITION_NOUNS or word.endswith(_DECORATION_ENDINGS) for word in words)
    rest = [word for word in words if not (numbered and _ORDINAL.fullmatch(word))
            and word not in _DECORATION | _FORMATS and not word.endswith(_DECORATION_ENDINGS)
            and _HAN_EDITION.sub("", word)]
    return len(rest) < len(words) and all(word in _SMALL_WORDS for word in rest)


def plain_title(title: str, series: str | None = None) -> str:
    """`title` without what brackets at the end say about the edition, so that its
    main title can be compared: "Sapiens (Unabridged)" is "Sapiens".

    The end of the main title and that of the subtitle are read. A bracket with the
    place in `series`, the item's own, goes behind the subtitle, where `place_keys`
    reads its volume: "Eragon (Inheritance, #1)" is "Eragon: (Inheritance, #1)". Any
    other bracket stays, and one that names a volume is among them ("Saga (Volume 2)").
    """
    place = ""

    def strip(part: str) -> str:
        nonlocal place
        before, content = _end_bracket(part)
        while title_key(before) and content:
            if not _names_an_edition(content):
                if place or not _place_in_series(content, series):
                    break
                place = f"({content})"
            part = before.rstrip(" :：")
            before, content = _end_bracket(part)
        return part

    # The whole first, because a bracket may hold a colon, also one before a subtitle.
    whole = strip(title)
    inside = _BRACKET_BEFORE_COLON.match(whole)
    main, subtitle = map(strip, (inside[1], inside[2]) if inside else split_subtitle(whole))
    subtitle = " ".join(filter(None, (subtitle.strip(), place)))
    return f"{main}: {subtitle}" if subtitle else main


def place_keys(subtitle: str, series: str | None = None) -> tuple[str, str]:
    """The `subtitle_keys` of a subtitle, where one that only gives the place in a
    series keeps its volume and loses its words.

    Such a phrase says which volume a book is and nothing else about it, so the
    volume is read as a *stored* one: "cannot tell" beside a book without a number.
    It is a volume number, with or without a volume word beside it, and more words:

    - those of `series`, with or without a linking word in front ("The Wheel of
      Time, Book 1"), or
    - any, when the subtitle starts "volume word, number, linking word" or "number,
      volume word, linking word" ("Book 1 of The Wheel of Time"), and no second
      volume follows ("Volume 1 of Capital, Part 2").

    Behind other words a bracket like the first kind gives the volume too ("A Novel
    (The Wheel of Time, #1)").
    """
    before, content = _end_bracket(subtitle)
    if title_key(before) and (place := _place_in_series(content, series)):
        dropped, stored = place_keys(before, series)
        return dropped, stored or place
    if place := _place_in_series(subtitle, series):
        return "", place
    words = title_key(subtitle).split()
    places = _volume_places(words)
    if [place for place in places if place[0] < place[1]] == [(0, 1)]:
        start = _FIRST_THREE_WORDS.match(subtitle)
        if start and title_key(start[1]) in _SERIES_LINKS:
            return "", " ".join(words[:2])
    return subtitle_keys(subtitle, None)


def another_of_the_series(a: str, b: str, series: str | None = None) -> bool:
    """Whether two titles have one main title and go on as two books.

    Both must have a subtitle. The volumes differ (`same_volume`), or the words do
    (`same_book`) and the subtitles are not nearly equal, so a mistyped title is
    still its own book. One that starts with the other is not nearly equal
    ("Fire", "Firestorm"): no title here was cut off by a photo. `series`, the name
    of the item's series if it is known, helps to see a subtitle that only gives the
    place in it (`place_keys`).
    """
    (main_a, sub_a), (main_b, sub_b) = split_subtitle(a), split_subtitle(b)
    if not (sub_a and sub_b) or not fold_title(main_a) or fold_title(main_a) != fold_title(main_b):
        return False
    ours, theirs = place_keys(sub_a, series), place_keys(sub_b, series)
    return same_volume(ours, theirs) is False or (
        same_book(ours, theirs) is False
        and not keys_match(title_key(sub_a), title_key(sub_b), SIMILARITY))


_AN_ORDINAL = f"(?:{_ORDINAL.pattern}|{'|'.join(_ORDINALS)})"
_VOLUME_WORD = f"(?:{'|'.join(_VOLUME_NOUNS)})"
_THE_OF_A_VOLUME = re.compile(rf"(?<!\w)({_VOLUME_WORD}) the (?={_AN_ORDINAL}(?!\w))", re.IGNORECASE)
# "book first", "second edition" and "tenth anniversary edition" in a `title_key`. The
# volume comes first: in "book first deluxe edition" the "first" belongs to the book.
_VOLUME_OR_EDITION = re.compile(
    rf"(?<!\S)(?:{_VOLUME_WORD} {_AN_ORDINAL}"
    rf"|{_AN_ORDINAL} (?:(?:{'|'.join(map(re.escape, _DECORATION))}) )*(?:{'|'.join(_EDITION_NOUNS)}))(?!\S)")


def _subtitle_place_keys(title: str, series: str | None) -> tuple[str, str]:
    """The `place_keys` of a title's subtitle, with "Book the First" read as "Book First"."""
    return place_keys(_THE_OF_A_VOLUME.sub(r"\1 ", split_subtitle(title)[1]), series)


def _names_a_book(keys: tuple[str, str]) -> bool:
    """Whether `subtitle_text` has a word for `keys` when an ordinal in words beside
    "edition" is left out too. By itself it keeps the "second" of "Second Edition"."""
    dropped, stored = (_VOLUME_OR_EDITION.sub("", key) for key in keys)
    return bool(subtitle_text((dropped, stored)))


def _bracket_as_subtitle(title: str, series: str | None) -> str:
    """`plain_title`, with a bracket that is left behind the main title written as a
    subtitle: "Dune (House Atreides)" is "Dune: House Atreides"."""
    main, subtitle = split_subtitle(plain_title(title, series))
    before, content = _end_bracket(main)
    if not content or not title_key(before):
        return f"{main}: {subtitle}" if subtitle else main
    return f"{before}: {' '.join(filter(None, (content, subtitle)))}"


def ends_in_a_name(title: str, series: str | None = None) -> bool:
    """Whether a bracket behind the main title names a book: "Dune (House Atreides)".
    An edition, a format, a volume and the place in `series` name none."""
    before, content = _end_bracket(split_subtitle(plain_title(title, series))[0])
    return bool(content and title_key(before)) and _names_a_book(
        _subtitle_place_keys(f"{before}: {content}", series))


def only_first_goes_on(a: str, b: str, series: str | None = None) -> bool:
    """Whether `a` has words after the main title that name a book, and `b` has none.

    The caller has already found that the main titles agree. A number, an edition, a
    kind of book and the place in `series` are no such words (`place_keys`). A bracket
    behind the main title counts as a subtitle ("Dune (House Atreides)"), unless it
    only names an edition or a format (`plain_title`). One of `b` does not hide what
    `a` says, except when it says the same.
    """
    ours, theirs, bracketed = (
        _subtitle_place_keys(title, series)
        for title in (_bracket_as_subtitle(a, series), b, _bracket_as_subtitle(b, series)))
    return (_names_a_book(ours) and not _names_a_book(theirs)
            and subtitle_text(ours) != subtitle_text(bracketed))


def name_one_volume(a: str, b: str, series: str | None = None) -> bool:
    """Whether the subtitles of two titles both name a volume, and the same one. The
    number of an edition is no volume ("2nd Edition").

    The caller has already found that the main titles agree.
    """
    ours, theirs = (_volume_numbers(dropped) or _volume_numbers(stored)
                    for dropped, stored in (_subtitle_place_keys(title, series) for title in (a, b)))
    return bool(ours) and ours == theirs


def named_like_its_series(title: str, series: str | None) -> bool:
    """Whether the main title of `title` is the name of its series or the start of
    it, in whole words: "Dune" in *Dune* or in *The Dune Chronicles*. Another book of
    the series may then have this title and a subtitle."""
    main = fold_title(split_subtitle(title)[0])
    return bool(main) and f"{fold_title(series or '')} ".startswith(f"{main} ")


def subtitles_differ(a: str, b: str, threshold: float) -> bool:
    """Whether two titles both have a subtitle and the two are not alike.

    Alike are subtitles with the same words (`same_book`), one that is the start of
    the other, as a cut-off reading is, and two that `keys_match` accepts. Numbers
    are not compared: each caller has its own rule for them.
    """
    a, b = title_key(split_subtitle(a)[1]), title_key(split_subtitle(b)[1])
    if not a or not b or _text_words(a) == _text_words(b):
        return False
    return not (a.startswith(b) or b.startswith(a) or keys_match(a, b, threshold))


def keys_match(a: str, b: str, threshold: float) -> bool:
    """True when two `title_key`s are equal, or nearly equal in an alphabet.

    A near match absorbs a misread letter. In Chinese, Japanese and Korean one
    character can be the whole difference between two volumes, so there only
    equal keys match. An empty key matches nothing.

    Two different number words at the same position are not one word misread
    ("Ready Player One", "Ready Player Two"), so they never match. No other
    number is looked at: each caller has its own rule for them (`key_numbers`).
    """
    if not a or not b:
        return False
    if a == b:
        return True
    if _CJK.search(a) or _CJK.search(b):
        return False
    if difflib.SequenceMatcher(None, a, b).ratio() < threshold:
        return False
    return not any(
        x in _NUMBER_WORDS and y in _NUMBER_WORDS and _NUMBER_WORDS[x] != _NUMBER_WORDS[y]
        for x, y in zip(a.split(), b.split()))


def contained_in_order(part, whole) -> bool:
    """Whether the numbers of `part` all stand in `whole`, in the same order."""
    rest = iter(whole)
    return all(number in rest for number in part)


def another_number(a: str, b: str) -> bool:
    """Whether two whole titles have the same words and other numbers, as two
    volumes of one series do ("ワンピース 1", "ワンピース 2").

    One title may have more numbers than the other: "Catch-22: 50th Anniversary
    Edition" is still "Catch-22".
    """
    a, b = title_key(a), title_key(b)
    ours, theirs = key_numbers(a), key_numbers(b)
    return bool(ours and theirs and _text_words(a) and _text_words(a) == _text_words(b)
                and not contained_in_order(ours, theirs) and not contained_in_order(theirs, ours))


def _volumes_of_title(title: str) -> tuple[str, ...]:
    """The `_volume_numbers` of a whole title, or else of its decoration: behind a
    long title, a number that stands alone ("Saga: #2") starts only that part."""
    return (_volume_numbers(title_key(title))
            or _volume_numbers(title_key(title[len(_strip_decoration(title)):])))


def volumes_differ(a: str, b: str) -> bool:
    """Whether two whole titles name two volumes: their volume numbers are not the
    same in the same order (`_volumes_of_title`).

    One title may go on with more numbers, or name none. No words are read, and a
    year or an edition is no volume.
    """
    return any(x != y for x, y in zip(_volumes_of_title(a), _volumes_of_title(b)))


def record_names_another_volume(title: str, record_title: str, record_subtitle: str | None) -> bool:
    """Whether a catalogue record, which may keep its subtitle apart, is another
    volume than `title` says.

    The whole titles are compared, and then the subtitles alone, because a number in
    the main title hides one that stands by itself: "The 39 Clues: 1" beside "2".
    """
    if volumes_differ(title, names(record_title, record_subtitle)[-1]):
        return True
    ours = _volume_numbers(title_key(split_subtitle(title)[1]))
    return any(x != y for tail in (split_subtitle(record_title)[1], record_subtitle or "")
               for x, y in zip(ours, _volume_numbers(title_key(tail))))


def titles_agree(row_title: str, catalog_title: str | None) -> bool:
    """True when the catalogue title plausibly names the book on the row.

    Decoration is ignored only when **exactly one** side carries it: two
    decorated titles are compared whole, because two titles that agree only
    on a shared prefix are two books in one series and must reject.

    Two checks read the whole titles, decoration included, because a long shared
    prefix outvotes the end. The volume numbers must be the same in the same order
    (`volumes_differ`): "Saga Volume 1" is neither "Saga: Volume 2" nor "Saga:
    Volume 2, Part 1". One side may go on with more ("Fahrenheit 451 (Book 2 of the
    Classics)") or name none, and other numbers do not count ("1984 (50th
    Anniversary Edition)"). Two subtitles must not differ
    (`subtitles_differ`).
    """
    try:
        if not isinstance(row_title, str) or not isinstance(catalog_title, str):
            return False

        row, catalog = row_title, catalog_title
        row_bare, catalog_bare = _strip_decoration(row), _strip_decoration(catalog)
        row_decorated = row_bare != row
        catalog_decorated = catalog_bare != catalog
        if row_decorated != catalog_decorated:
            row, catalog = row_bare, catalog_bare

        a, b = title_key(row), title_key(catalog)
        a_nums, b_nums = key_numbers(a), key_numbers(b)
        if a != b and a_nums and b_nums and a_nums != b_nums:
            return False
        if volumes_differ(row_title, catalog_title):
            return False
        if subtitles_differ(row_title, catalog_title, SIMILARITY):
            return False
        return keys_match(a, b, SIMILARITY)
    except Exception:  # pragma: no cover - fail closed on anything unexpected
        return False


# Roman numerals up to xii, mapped to their arabic form so "Modern Warfare II"
# and "Modern Warfare 2" normalize identically. Whole-token only.
_ROMAN = {
    "i": "1", "ii": "2", "iii": "3", "iv": "4", "v": "5", "vi": "6",
    "vii": "7", "viii": "8", "ix": "9", "x": "10", "xi": "11", "xii": "12",
}


_LEADING_ARTICLES = frozenset({"the", "a", "an"})


def fold_title(title: str) -> str:
    """The duplicate finder's title key: folded, with one leading article dropped.

    The key every check here uses, so "Café" and "Cafe" fold alike. One
    leading "the"/"a"/"an" is dropped only when another token follows, the
    shape imports produce ("The Hobbit" vs "Hobbit"); "The" alone stays.

    An empty result means "cannot tell" and must never group: every title with
    no letter or digit ("???") folds to "", and those are not one title.
    """
    tokens = title_key(title).split()
    if len(tokens) > 1 and tokens[0] in _LEADING_ARTICLES:
        tokens = tokens[1:]
    return " ".join(tokens)


def exact_key(title: str) -> str:
    """The key `titles_match_exactly` compares: the whole title, a roman numeral
    as its number. An empty key means "cannot tell" and matches nothing."""
    return " ".join(_ROMAN.get(tok, tok) for tok in title_key(title).split())


def titles_match_exactly(row_title: str, catalog_title: str | None) -> bool:
    """True when the catalogue title is the row title, exactly, after folding.

    This is the **retail** guard for the TMDb/IGDB lookups intake runs on
    rows typed as DVD or Video Game — it is variant E' from the design's
    probe, measured against 31 retail pairs. It deliberately does **not**
    call `_strip_decoration`: every relaxation that keeps that strip also
    keeps the two false accepts the guard exists to prevent — 'Dune' reads
    as a match for *Dune: Part Two* once decoration is stripped (raw ratio
    0.47), and 'ALIEN' matches *Aliens* at 0.91, over threshold. Both must
    stay rejected, so this compares titles whole: casefolded, punctuation
    and diacritics dropped, and roman numerals mapped to arabic, but with
    no notion of a "bare" title underneath the decorated one.

    `titles_agree` above is the **book** guard and is deliberately left
    untouched — it still strips decoration, because a printed-ISBN lookup's
    failure mode (a false reject) is cheaper than intake's (a wrong film
    accepted into a bulk-confirmed batch with no per-row card to catch it).
    """
    try:
        if not isinstance(row_title, str) or not isinstance(catalog_title, str):
            return False

        a, b = exact_key(row_title), exact_key(catalog_title)
        return bool(a) and bool(b) and a == b
    except Exception:  # pragma: no cover - fail closed on anything unexpected
        return False


_UNITS = {word: value for value, word in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve thirteen "
    "fourteen fifteen sixteen seventeen eighteen nineteen".split())}
_TENS = {word: value * 10 for value, word in enumerate(
    "twenty thirty forty fifty sixty seventy eighty ninety".split(), start=2)}
_NUMBER_WORD = "|".join([*_UNITS, *_TENS, "hundred", "thousand"])
# "Eighty-Four" must be two words before folding, which drops the hyphen.
_NUMBER_HYPHEN = re.compile(
    rf"\b({_NUMBER_WORD})[-\u2010\u2011](?=(?:{_NUMBER_WORD})\b)", re.IGNORECASE)


def _number_words_as_digits(words: list[str]) -> list[str]:
    """`words` with each run of English number words as one number in digits.

    "and" belongs to a number only after "hundred" or "thousand" and before
    another number word. Two two-digit numbers in a row are a year: "nineteen
    eighty four" is 1984. "hundred" or "thousand" with no number before it
    stays a word, and so do ordinals.
    """
    def word(at: int) -> str:
        return words[at] if at < len(words) else ""

    def below_hundred(at: int) -> tuple[int | None, int]:
        if word(at) in _TENS:
            unit = _UNITS.get(word(at + 1), 0)
            if 1 <= unit <= 9:
                return _TENS[word(at)] + unit, at + 2
            return _TENS[word(at)], at + 1
        if word(at) in _UNITS:
            return _UNITS[word(at)], at + 1
        return None, at

    def rest(at: int, read) -> tuple[int, int]:
        """What follows "hundred" or "thousand", with or without an "and"."""
        value, end = read(at + 1 if word(at) == "and" else at)
        return (0, at) if value is None else (value, end)

    def below_thousand(at: int) -> tuple[int | None, int]:
        value, end = below_hundred(at)
        if value and word(end) == "hundred":
            more, end = rest(end + 1, below_hundred)
            value = value * 100 + more
        return value, end

    out: list[str] = []
    at = 0
    while at < len(words):
        value, end = below_thousand(at)
        if value is None:
            out.append(words[at])
            at += 1
            continue
        if value and word(end) == "thousand":
            more, end = rest(end + 1, below_thousand)
            value = value * 1000 + more
        elif 10 <= value <= 99:
            second, second_end = below_hundred(end)
            if second is not None and second >= 10:
                value, end = value * 100 + second, second_end
        out.append(str(value))
        at = end
    return out


def _search_forms(title: str) -> set[str]:
    """The keys a title may be found under; empty when it has no key."""
    words = fold_title(title).split()
    split = fold_title(_NUMBER_HYPHEN.sub(r"\1 ", title)).split()
    forms = (words, _number_words_as_digits(split))
    return {" ".join(_ROMAN.get(w, w) for w in form) for form in forms} - {""}


def search_title_agrees(row_title: str, names) -> bool:
    """True when one of a search answer's `names` is the row's title, whole.

    Both sides are compared as `fold_title` keys with roman numerals as
    digits, and again with English number words as digits, so "1984" is
    "Nineteen Eighty-Four". Nothing is stripped and nothing is nearly equal
    (see the module docstring). Volume words are not read: "Vol. 1" is not
    "Volume 1". Fails closed: an empty key, or a name that is not text,
    matches nothing.
    """
    try:
        if not isinstance(row_title, str) or isinstance(names, str):
            return False
        wanted = _search_forms(row_title)
        return any(wanted & _search_forms(name) for name in names if isinstance(name, str))
    except Exception:  # fail closed: `names` may be anything a caller was handed
        return False


# Words that make another work out of a title: a box, or a book about the book.
_BOXES = frozenset("omnibus boxed box set boxset bundle schuber sammelband coffret cofanetto".split())
_ANOTHER_WORK = _BOXES | frozenset(
    "trilogy trilogie tetralogy quartet collection collected books volumes novels "
    "study guide studyguide reader readers summary analysis notes sparknotes cliffsnotes companion "
    "workbook commentary criticism critical interpretation interpretationen lekturehilfe "
    "lekturehilfen lernhilfe zusammenfassung resume graphic comic manga adaptation adapted "
    "screenplay dramatized dramatised sequel".split())


def _series_with_a_place(text: str) -> str | None:
    """The name beside the one volume in `text` ("Dune Chronicles, Book 3"), or None
    when it names no volume, several, nothing else, or a box."""
    words = title_key(text).split()
    places = _volume_places(words)
    if len(places) != 1:
        return None
    (first, last), = places
    rest = words[:first] + words[last + 1:]
    if rest and rest[0] in _SERIES_LINKS:
        rest = rest[1:]
    return " ".join(rest) if rest and not _BOXES.intersection(rest) else None


def _main_and_tail(title: str) -> tuple[str, tuple[str, str], str | None]:
    """A title without an edition or a format in brackets: its main title, the
    `place_keys` of what follows, and the series when it gives a place in one."""
    title = plain_title(title)
    before, content = _end_bracket(title)
    series = _series_with_a_place(content) if title_key(before) else None
    if series is None and title_key(before) and content:
        words = title_key(content).split()
        if words[-1:] and words[-1] in _EDITION_NOUNS and not _ANOTHER_WORK.intersection(words) \
                and not _volume_numbers(" ".join(words)):
            title = plain_title(before)  # "(French Edition)"
    main, tail = split_subtitle(_bracket_as_subtitle(title, series))
    keys = place_keys(_THE_OF_A_VOLUME.sub(r"\1 ", tail), series)
    if series is None and keys[1] and not keys[0]:
        series = _series_with_a_place(tail)  # "Book 1 of The Wheel of Time"
    return main, keys, series


def edition_agrees(row_title: str, name: str, *, known_work: bool = False, others=()) -> bool:
    """Whether `name`, the fullest name of a search answer, is `row_title` with more
    said, or with less. It is asked where `search_title_agrees` says no.

    The main titles must be equal by that rule. What only one side adds may be:

    - an edition or a format in brackets (`plain_title`, "(French Edition)");
    - the place in a series with a name of its own: "Children of Dune (Dune
      Chronicles, Book 3)". In a series that is named like the book, a number may be
      that of another book: "Saga (Saga, Book 2)". Only the first of a series with a
      longer name is taken ("Dune (Dune Chronicles, Book 1)");
    - a subtitle, only with `known_work`: the caller found that the work has the
      row's title and its author, so this is a name of one of its editions. Not when
      it is the title of another answer (`others`): "The Lord of the Rings: The Two
      Towers" beside *The Two Towers*.

    A volume without the name of a series, two different volumes, two different
    subtitles, a box and a book about the book are refused. Fails closed.
    """
    try:
        if volumes_differ(row_title, name):
            return False
        (main, ours, our_series), (found, theirs, their_series) = map(_main_and_tail, (row_title, name))
        if not _search_forms(main) & _search_forms(found):
            return False
        volume, their_volume = (_volume_numbers(k[0]) or _volume_numbers(k[1]) for k in (ours, theirs))
        if volume and their_volume:
            if volume != their_volume:
                return False
        elif volume or their_volume:
            series = our_series if volume else their_series
            if not series:
                return False
            if named_like_its_series(main, series) and (
                    fold_title(series) == fold_title(main) or (volume or their_volume) != ("1",)):
                return False
        our_words, their_words = subtitle_text(ours), subtitle_text(theirs)
        if our_words == their_words or not (_names_a_book(ours) or _names_a_book(theirs)):
            return True
        if (our_words and their_words) or not known_work:
            return False
        tail = ours[0] if our_words else theirs[0]
        return not (_ANOTHER_WORK.intersection(tail.split()) or search_title_agrees(tail, others))
    except Exception:  # fail closed, as `search_title_agrees`
        return False


def names_a_book_of_its_own(title: str) -> bool:
    """Whether `title` goes on after its main title: a subtitle that names a book, or
    a volume. Not for an edition, a kind of book ("A Novel") or an empty tail."""
    _, keys, _ = _main_and_tail(title)
    return _names_a_book(keys) or any(map(_volume_numbers, keys))


def subtitles_contradict(a: str, b: str, *, same_language: bool = True) -> bool:
    """Whether two names with one main title go on as two books: "Dune: House Corrino"
    and "Dune: House Atreides". Two volumes do, and two subtitles that name a book and
    are not nearly equal.

    Without `same_language` one subtitle may be the translation of the other, so they
    only contradict each other when they have a word in common. False when one of the
    names does not go on, and for a book about the book ("Sapiens: A Graphic History").
    """
    (main, ours, _), (other_main, theirs, _) = map(_main_and_tail, (a, b))
    if not _search_forms(main) & _search_forms(other_main):
        return False
    if any(_ANOTHER_WORK.intersection(" ".join(keys).split()) for keys in (ours, theirs)):
        return False
    if same_volume(ours, theirs) is False:
        return True
    if not (_names_a_book(ours) and _names_a_book(theirs)) or same_book(ours, theirs) is not False:
        return False
    if not same_language and not subtitle_text(ours) & subtitle_text(theirs):
        return False
    return not keys_match(" ".join(filter(None, ours)), " ".join(filter(None, theirs)), SIMILARITY)


def names_one_book(ours: str, found: str, series: str | None = None) -> bool | None:
    """Whether a search answer called `found` is the book called `ours`, for a text
    that belongs to a work. Give each its fullest title; `series` as `place_keys`.

    - True: the same title (`search_title_agrees`); or one is the other's subtitle,
      with the series in front ("The Two Towers"); or they differ only in small
      words, an edition or a kind of book.
    - None, cannot tell: the same main title, and only one side goes on or names a
      volume ("Sapiens"); or the same words in another order ("Blood and Fire"); or
      nearly the same spelling (`titles_agree`).
    - False: anything else, and a title without a letter or digit. A subtitle that
      only gives the place in a series (`place_keys`) is no title either.
    """
    if search_title_agrees(ours, [found]):
        return True
    (main, sub), (found_main, found_sub) = split_subtitle(ours), split_subtitle(found)
    if any(subtitle_text(place_keys(part, series)) and search_title_agrees(part, [whole])
           for part, whole in ((sub, found), (found_sub, ours))):
        return True
    a, b = title_key(ours), title_key(found)
    if _text_words(a) and _text_words(a) == _text_words(b):
        volume = same_volume((a, ""), (b, ""))
        # A no may come from a number in the main title beside one of an edition
        # ("Fahrenheit 451: 60th Anniversary Edition"): the subtitles decide.
        if volume is not False:
            return volume if _ordered_text_words(a) == _ordered_text_words(b) else None
    if fold_title(main) and fold_title(main) == fold_title(found_main):
        answer = same_book(place_keys(sub, series), place_keys(found_sub, series))
        if answer is not False:
            return answer
    return None if titles_agree(ours, found) else False


def _game_key(title: str) -> str:
    """`titles_match_exactly`'s key with `&` read as " and " first."""
    normalized = title_key(title.replace("&", " and "))
    return " ".join(_ROMAN.get(tok, tok) for tok in normalized.split())


def game_title_agrees(candidate: str, f1: str, stripped: str | None) -> bool:
    """True when an IGDB candidate's title is the barcode's title, whole.

    Agrees when `candidate` keys equal to `f1`, or when `stripped` is given
    and `candidate` with its platform words stripped
    (`upcitemdb.strip_game_words`) keys equal to `stripped`. An empty key on
    either side never agrees, so a candidate that strips to nothing ("Wii")
    cannot match an empty `stripped`, and an empty `f1` refuses outright. Non-str input is a refusal.

    Note the strip path also admits "New Super Mario Bros." for a barcode
    titled "New Super Mario Bros"; keeping a Wii scan off that title needs a
    platform filter outside this function (`title_lookup.game_attempts`,
    which never falls back to an unfiltered search); this one compares
    titles only.
    """
    try:
        if not isinstance(candidate, str) or not isinstance(f1, str):
            return False
        if stripped is not None and not isinstance(stripped, str):
            return False

        cand = _game_key(candidate)
        if not cand:
            return False
        want = _game_key(f1)
        if not want:
            return False
        if cand == want:
            return True
        if stripped:
            want_stripped = _game_key(stripped)
            cand_stripped = _game_key(upcitemdb.strip_game_words(candidate))
            return bool(want_stripped) and bool(cand_stripped) and cand_stripped == want_stripped
        return False
    except Exception:  # pragma: no cover - fail closed on anything unexpected
        return False


def _film_key(title: str) -> str:
    """`_game_key`, with a lone "s" joined onto the word before it.

    Retail listings often write a dropped apostrophe as a space ("Big Momma s
    House"); TMDb's "Big Momma's House" keys to "big mommas house". Films only:
    the game and ISBN guards keep their own keys.
    """
    out: list[str] = []
    for tok in _game_key(title).split():
        if tok == "s" and out:
            out[-1] += "s"
        else:
            out.append(tok)
    return " ".join(out)


def film_title_equal(candidate: str, query: str) -> bool:
    """`film_title_agrees` without the subtitle allowance: the keys are equal.

    `select_film` prefers these, so a bare "Goodfellas" files *GoodFellas*
    rather than tying with *GoodFellas: Behind Closed Doors*. Fails closed.
    """
    try:
        if not isinstance(candidate, str) or not isinstance(query, str):
            return False
        want = _film_key(query)
        return bool(want) and _film_key(candidate) == want
    except Exception:  # pragma: no cover - fail closed on anything unexpected
        return False


def film_title_agrees(candidate: str, query: str) -> bool:
    """True when a TMDb film's title is the barcode's whole cleaned title (#252).

    `query` is always the **whole** cleaned title (`queries[0]`), never the
    shortened rung that happened to answer: a short rung that equals another
    film's whole title ("Tom & Jerry", "The Matrix") must not file it.

    Agrees when the two keys (`_game_key`: fold, `&` as "and", roman
    numerals) are equal. When `query` has no ":", the candidate's part before
    its first ":" may also equal it, so a bare "Star Wars" reaches "Star Wars:
    A New Hope". Equality, not a similarity score, on purpose: a threshold
    that admits "Aliens" for "Alien" scores both above any usable cutoff.
    Fails closed: an empty key or non-str input is a refusal.
    """
    try:
        if not isinstance(candidate, str) or not isinstance(query, str):
            return False
        want = _film_key(query)
        if not want:
            return False
        if _film_key(candidate) == want:
            return True
        if ":" not in query and ":" in candidate:
            return _film_key(candidate.split(":", 1)[0]) == want
        return False
    except Exception:  # pragma: no cover - fail closed on anything unexpected
        return False
