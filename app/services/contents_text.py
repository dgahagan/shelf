"""Read a pasted table of contents, one article on a line (#312).

    1. The Theology of St. Cyril of Alexandria - John Behr (pp. 145-172)

The number, the author and the pages may be missing, and a row copied from a
spreadsheet has tabs. It is a guess, and a person sees and corrects it before
anything is stored, so a doubtful part stays in the title.

A line has a limit, and the patterns read only the short end of it, so the time
grows with the length of the text and nothing else.
"""

import re

from app import i18n
from app.services import item_contents

#: Characters in one paste, and in one line of it.
MAX_TEXT = 200_000
MAX_LINE = 2_000

#: Where the author stands.
TITLE_FIRST, AUTHOR_FIRST = "title", "author"

# "1. ", "12) ", "1.The". Not "1.5 degrees", and not "1984 and after".
_NUMBER = re.compile(r"(?:\d{1,3}[.)](?:\s+|(?=[^\W\d]))|[-*\u2022\u00b7\u2013\u2014]\s+)")
_SIGNS = "-\u2013\u2014/|"
# The wide bar and slash of a Japanese text need no spaces. A wide dash does: without them it
# often stands around a subtitle.
_SEPARATOR = re.compile(rf"\s[{_SIGNS}\uff0d]\s|\s?[\uff5c\uff0f]\s?")
# Wide signs and digits, each read as the usual one. One for one, so a place in the
# read line is the same place in the line itself, which keeps its signs.
_NARROW = str.maketrans("０１２３４５６７８９（）［］．，－", "0123456789()[].,-")
_LEAVES = r"(?:\u9801|\u9875|\u30da\u30fc\u30b8)"
# The other signs for "145 to 172": wave dashes, the hyphen of typesetters, the minus. And
# the Japanese commas. Only between two numbers, because a wave dash also stands around a
# Japanese subtitle.
_BETWEEN = r"(?<=[0-9A-Za-z\u9801\u9875\u30b8])(\s?)[%s](?=\s?[0-9A-Za-z])"
_TO = re.compile(_BETWEEN % r"\u301c\uff5e\u2010-\u2012\u2015\u2212")
_AND = re.compile(_BETWEEN % r"\u3001\u30fb")
_ONE = r"(?:[A-Za-z]{0,3}\d{1,5}[a-z]?|[ivxlc]{1,8})"
_RANGE = rf"{_ONE}(?:(?:\s?{_LEAVES})?\s?[-\u2013\u2014]\s?{_ONE})?"
_PAGES = rf"{_RANGE}(?:\s?[,;+]\s?{_RANGE}){{0,5}}"
_WORD = r"(?:pages?|pp?|seiten?|ss?|str)\b\.?\s?"
#: The end of a line that can hold pages, in characters.
_TAIL = 100
# "(pp. 145-172)", "pp. 145-172", and after a row of dots "..... 145".
_MARKED = re.compile(
    rf"(?:[(\[]\s?{_WORD}({_PAGES})\s?[)\]]|(?<![\w-]){_WORD}({_PAGES})|(?:\.\s?){{4,}}({_PAGES})"
    # "145-172 pages" in Japanese, with brackets and without
    rf"|[(\[]\s?({_PAGES})\s?{_LEAVES}\s?[)\]]|(?<![\w-])({_PAGES})\s?{_LEAVES})\.?$", re.I)
# "(145-172)" and "145-172", with nothing that says they are pages.
_BARE = re.compile(rf"(?:[(\[]\s?({_PAGES})\s?[)\]]|(?<![\w-])({_RANGE}))$", re.I)
_ONLY_PAGES = re.compile(rf"(?:{_WORD})?({_PAGES})(?:\s?{_LEAVES})?", re.I)


def _narrow(text: str) -> str:
    """`text` with the usual digits and signs, each in its old place."""
    return _AND.sub(r"\1,", _TO.sub(r"\1-", text.translate(_NARROW)))


def _take_pages(line: str) -> tuple[str, str]:
    """The line without its pages, and the pages."""
    bare = line.rstrip(" .\u2026")
    if bare.endswith((")", "]")):
        line = bare  # "(pp. 173-198) ..."
    head, tail = line[:-_TAIL], _narrow(line[-_TAIL:])
    found = _MARKED.search(tail)
    if not found:
        # A range needs an author before it, or "Phase 2-3" and "The Great War
        # (1914-1918)" would lose their end.
        found = _BARE.search(tail)
        if (not found or not re.search(r"\d", found[0]) or not re.search("[-\u2013\u2014]", found[0])
                or not _SEPARATOR.search(line[:len(head) + found.start()])):
            return line, ""
    pages = re.sub(_LEAVES, "", next(g for g in found.groups() if g))
    return _trim(line[:len(head) + found.start()]), pages


def _trim(text: str) -> str:
    """`text` without the signs that stood between it and the pages. A dash or a dot
    right behind a word is part of the text, but a row of dots is not."""
    while True:
        text = text.rstrip(" ,;:\u00b7\uff0c\u3001")
        bare = text.rstrip(_SIGNS + "\uff0d\uff0f\uff5c.\u2026")
        signs = text[len(bare):]
        wide = re.search("[\uff5c\uff0f]", signs)
        if wide:
            text = bare + signs[:wide.start()]
        elif signs and (bare[-1:] in ("", " ") or signs.endswith("....")):
            text = bare
        else:
            return text


def _split(line: str, order: str) -> tuple[str, str]:
    """Title and author. A title can hold a dash too, so the one next to the
    author counts: the last, or the first when the author comes first."""
    dashes = list(_SEPARATOR.finditer(line))
    if not dashes:
        return line, ""
    dash = dashes[0] if order == AUTHOR_FIRST else dashes[-1]
    before, after = line[:dash.start()].strip(), line[dash.end():].strip()
    if not before or not after:
        return before or after, ""
    return (after, before) if order == AUTHOR_FIRST else (before, after)


def _only_pages(cell: str) -> re.Match | None:
    return _ONLY_PAGES.fullmatch(_narrow(cell)) if len(cell) <= _TAIL else None


def _wide_columns(line: str) -> str:
    """Title, author and pages parted by nothing but wide spaces, as a Japanese list has
    them, with tabs in their place. Only with pages at the end: without them the second
    part may be a subtitle, and a wide space can also stand inside a name."""
    if "\t" in line or "\u3000" not in line:
        return line
    line = line.strip()
    number = _NUMBER.match(line.translate(_NARROW))
    parts = re.split("\u3000+", line[number.end():] if number else line)
    pages = _only_pages(parts[-1].strip())
    if len(parts) != 3 or not pages or not re.search(r"\d", pages[1]) or _SEPARATOR.search("\u3000".join(parts[:2])):
        return line
    return "\t".join(parts)


def _filled(line: str) -> list[str]:
    return [c for c in map(item_contents.clean, line.split("\t")) if c]


def _first_and_last(line: str) -> tuple[int, int] | None:
    """The numbers in the last two cells, when a title stands before them."""
    cells = _filled(line)
    if len(cells) < 3 or not all(re.fullmatch(r"\d{1,5}", c) for c in cells[-2:]):
        return None
    return int(cells[-2]), int(cells[-1])


def _two_page_columns(lines: list[str], heading: list[str]) -> bool:
    """Whether the last two columns are the first page and the last one. They can also be
    a page and a year, or a number and a page. So the heading has to say it, or without
    a heading all rows together: at least three, each article ends where it begins or later, and the next one
    does not begin before that. Not when the first column counts 1, 2, 3."""
    if heading:
        return len(heading) > 2 and heading[-2] in _START_WORDS and heading[-1] in _END_WORDS
    rows = [_first_and_last(line[:MAX_LINE]) for line in lines]
    if len(rows) < 3 or None in rows:
        return False
    follow = list(zip(rows, rows[1:]))
    return (all(first <= last for first, last in rows)
            and all(after[0] >= before[1] for before, after in follow)
            and any(after[0] - before[0] != 1 for before, after in follow))


def _cells(line: str, order: str, two: bool = False) -> dict:
    """A line with tabs, as a spreadsheet gives it. `two`: it ends with two page columns."""
    span = _first_and_last(line) if two else None
    cells = _filled(line)
    if len(cells) > 1 and re.fullmatch(r"\d{1,3}[.)]?", cells[0]):
        cells = cells[1:]
    if len(cells) < 2:
        return _line(cells[0], order)
    found = _only_pages(cells[-1])
    pages = re.sub(_LEAVES, "", found[1]) if found and (len(cells) > 2 or re.search(r"\d", cells[-1])) else ""
    if pages:
        cells = cells[:-1]
        if span and len(cells) > 1 and span[0] <= span[1]:
            cells.pop()
            pages = str(span[0]) if span[0] == span[1] else f"{span[0]}-{span[1]}"
    if len(cells) == 1:
        title, authors = _split(cells[0], order)
    elif order == AUTHOR_FIRST:
        title, authors = " ".join(cells[1:]), cells[0]
    else:
        title, authors = cells[0], ", ".join(cells[1:])
    return {"title": title, "authors": authors, "pages": pages}


# What a spreadsheet calls its columns, in the languages of Shelf and a few more.
_TITLE_WORDS = {"title", "titles", "article", "articles", "titel", "artikel", "aufsatz", "beitrag", "titre", "titolo",
                "articolo", "tytu\u0142", "artyku\u0142", "t\u00edtulo", "\u6807\u9898", "\u6a19\u984c", "\u984c\u540d", "\u30bf\u30a4\u30c8\u30eb"}
_START_WORDS = {"start page", "first page", "startseite", "start", "from", "von", "\u958b\u59cb\u30da\u30fc\u30b8", "\u958b\u59cb\u9801"}
_END_WORDS = {"end page", "last page", "endseite", "end", "to", "bis", "\u7d42\u4e86\u30da\u30fc\u30b8", "\u7d42\u4e86\u9801"}
_COLUMN_WORDS = _TITLE_WORDS | _START_WORDS | _END_WORDS | {
    "#", "no", "nr", "number", "nummer", "num\u00e9ro", "numero",
    "author", "authors", "author(s)", "autor", "autoren", "autor(en)", "verfasser", "auteur", "auteurs", "autore",
    "autori", "autorzy", "\u4f5c\u8005", "\u8457\u8005",
    "page", "pages", "pp", "p", "page(s)", "seite", "seiten", "seite(n)", "s", "pagina", "pagina's", "pagine",
    "strona", "strony", "\u9875\u7801", "\u9801", "\u30da\u30fc\u30b8"}


def _heading(line: str) -> list[str]:
    """The names of the columns, or nothing when the line does not name them."""
    cells = [c for c in (item_contents.clean(c).casefold().rstrip(".:") for c in re.split(r"[\t|]", line)) if c]
    names = len(cells) > 1 and set(cells) <= _COLUMN_WORDS and not _TITLE_WORDS.isdisjoint(cells)
    return cells if names else []


def _lines(text: str) -> tuple[list[str], list[str]]:
    """The lines with something on them, and the heading row that was left out."""
    lines = [line for line in text.splitlines() if item_contents.clean(line)]
    heading = _heading(lines[0]) if len(lines) > 1 else []
    if heading and "|" in lines[0]:
        lines = [line.replace("|", "\t") for line in lines]  # so the bars part columns
    return lines[bool(heading):], heading


def has_heading(text: str) -> bool:
    """Whether `read` leaves out the first row, because it names the columns."""
    return bool(_lines(text)[1])


_PAGE_FIRST = re.compile(r"(\d{1,4})(?:\s?[-\u2013\u2014]\s?(\d{1,4}))?(?:\s+(?=[^\s\d])|$)")


def _front(line: str) -> tuple[re.Match, str] | None:
    """The number or range a line begins with, and the rest. In a row with tabs it is a
    cell of its own, and the rest keeps its cells."""
    if "\t" in line:
        first, *cells = _filled(line)
        found = _PAGE_FIRST.fullmatch(_narrow(first))
        rest = "\t".join(cells)
    else:
        line = item_contents.clean(line)
        found = _PAGE_FIRST.match(_narrow(line))
        rest = line[found.end():] if found else ""
    return (found, rest) if found and rest else None


def _pages_in_front(lines: list[str], order: str) -> list | None:
    """What `_front` says for each line, when the numbers there are pages, as a printed
    contents page has them. One line cannot tell ("12 Angry Men"), so it takes at least
    three, with numbers that go up. Not when they count 1, 2, 3, not when all can be
    years, and not when a line has its pages at the end. In ten lines one may have no
    number, such as a heading."""
    fronts = [_front(line[:MAX_LINE]) for line in lines]
    found = [f[0] for f in fronts if f]
    if len(found) < 3 or len(lines) - len(found) > len(lines) // 10:
        return None
    starts = [int(m[1]) for m in found]
    steps = [b - a for a, b in zip(starts, starts[1:])]
    pages = (min(steps) >= 0 and max(steps) > 0
             and all(int(m[2] or m[1]) >= int(m[1]) for m in found)
             and (any(m[2] for m in found) or any(step != 1 for step in steps))
             and not all(1000 <= n <= 2100 for n in starts)
             and not any(_line(f[1] if f else line, order)["pages"] for f, line in zip(fronts, lines)))
    return fronts if pages else None


def _line(line: str, order: str, two: bool = False) -> dict:
    line = _wide_columns(line)
    if "\t" in line:
        return _cells(line, order, two)
    line = item_contents.clean(line)
    number = _NUMBER.match(line.translate(_NARROW))
    if number and number.end() < len(line):
        line = line[number.end():]
    rest, pages = _take_pages(line)
    if not rest:
        rest, pages = line, ""
    title, authors = _split(rest, order)
    return {"title": title, "authors": authors, "pages": pages}


def read(text: str, order: str = TITLE_FIRST, *, room: int = item_contents.MAX_ARTICLES) -> list[dict]:
    """The articles of a pasted text: `{title, authors, pages}`, all text, in order, and
    `front` where the pages are a guess from the number at the front of the line.
    Raises `Refused` when the text is empty or too long. The only line it drops is a
    first row that names the columns (`has_heading`)."""
    if len(text) > MAX_TEXT:
        raise item_contents.Refused(
            i18n.gettext("This text is longer than %(limit)s characters.") % {"limit": MAX_TEXT})
    lines, heading = _lines(text)
    if not lines:
        raise item_contents.Refused(i18n.gettext("There is no text to read."))
    if len(lines) > room:
        raise item_contents.Refused(
            i18n.gettext("This text has %(count)s lines, and there is room for %(room)s more articles.")
            % {"count": len(lines), "room": room})
    if any(len(line) > MAX_LINE for line in lines):
        raise item_contents.Refused(
            i18n.gettext("One line is longer than %(limit)s characters. Put each article on its own line.")
            % {"limit": MAX_LINE})
    fronts = _pages_in_front(lines, order) or [None] * len(lines)
    two = _two_page_columns(lines, heading)
    return [{**_line(front[1], order), "pages": front[0][0].strip(), "front": True} if front
            else _line(line, order, two) for front, line in zip(fronts, lines)]
