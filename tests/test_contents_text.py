"""A pasted table of contents is read line by line (#312)."""

import time

import pytest

from app.services import contents_text, item_contents


def _one(line, order="title"):
    row, = contents_text.read(line, order)
    return row["title"], row["authors"], row["pages"]


@pytest.mark.parametrize("line, expected", [
    # The two lines of the issue, the second with the dots it ends on there.
    ("1. The Theology of St. Cyril of Alexandria - John Behr (pp. 145-172)",
     ("The Theology of St. Cyril of Alexandria", "John Behr", "145-172")),
    ("2. Christology in the Fifth Century - Susan Wesel (pp. 173-198) ...",
     ("Christology in the Fifth Century", "Susan Wesel", "173-198")),
    # Without a number, an author or pages.
    ("Only a title", ("Only a title", "", "")),
    ("Folding chairs - A. Smith", ("Folding chairs", "A. Smith", "")),
    ("Reviews (pp. 200–210).", ("Reviews", "", "200–210")),
    # Other ways to write it.
    ("12) Über Kant – Hans Müller (S. 3–9)", ("Über Kant", "Hans Müller", "3–9")),
    ("• Steps — Bob [pp 3, 5-7]", ("Steps", "Bob", "3, 5-7")),
    ("Foreword — The editors p. xi", ("Foreword", "The editors", "xi")),
    ("Foreword .......... 3", ("Foreword", "", "3")),
    ("Plan B - Eve (e12-e19)", ("Plan B", "Eve", "e12-e19")),
    ("Shelves - Bob, 12-14", ("Shelves", "Bob", "12-14")),
    # The sign between the text and its pages belongs to neither.
    ("Cyril - John Behr - 145-172", ("Cyril", "John Behr", "145-172")),
    ("Cyril | John Behr | 145-172", ("Cyril", "John Behr", "145-172")),
    ("Cyril / John Behr / pp. 145-172", ("Cyril", "John Behr", "145-172")),
    ("Cyril – John Behr — (pp. 145-172)", ("Cyril", "John Behr", "145-172")),
    ("Cyril – John Behr, - 145-172", ("Cyril", "John Behr", "145-172")),
    ("The Great War - 145-172", ("The Great War", "", "145-172")),
    ("The Great War ....... S. 199", ("The Great War", "", "199")),
    ("The Great War....... S. 199", ("The Great War", "", "199")),
    ("The Great War . . . . . S. 199", ("The Great War", "", "199")),
    # But what is part of the text stays.
    ("Pre- and post- S. 199", ("Pre- and post-", "", "199")),
    ("Cyril - John Behr Jr. pp. 1-2", ("Cyril", "John Behr Jr.", "1-2")),
    ("And then... p. 7", ("And then...", "", "7")),
    ("Smith-Jones - Eve Miller-Lee - 1-2", ("Smith-Jones", "Eve Miller-Lee", "1-2")),
    # Not sure, so it is left as it is.
    ("Stand by Me", ("Stand by Me", "", "")),
    ("John Behr, Cyril .... 145", ("John Behr, Cyril", "", "145")),
    ("145-172 Cyril - John Behr", ("145-172 Cyril", "John Behr", "")),
    # Japanese, with wide signs.
    ("１．キリル神学｜山田太郎（１４５－１７２頁）", ("キリル神学", "山田太郎", "145-172")),
    ("キリル神学（上） － 山田太郎（145-172ページ）", ("キリル神学（上）", "山田太郎", "145-172")),
    ("キリル神学／山田太郎／145-172", ("キリル神学", "山田太郎", "145-172")),
    ("歴史－その起源－", ("歴史－その起源－", "", "")),
    # A title keeps its own dash, and its own numbers.
    ("Rome - A history - Mary Beard", ("Rome - A history", "Mary Beard", "")),
    ("The Great War (1914-1918)", ("The Great War (1914-1918)", "", "")),
    ("1984 and after", ("1984 and after", "", "")),
    ("1.5 degrees of warming - X", ("1.5 degrees of warming", "X", "")),
    ("Trial, phase 2-3", ("Trial, phase 2-3", "", "")),
    ("Foo (2024)", ("Foo (2024)", "", "")),
    ("Vitamin C", ("Vitamin C", "", "")),
    ("3.", ("3.", "", "")),
    # From a spreadsheet.
    ("1\tThe Theology\tJohn Behr\t145-172", ("The Theology", "John Behr", "145-172")),
    ("The Theology\t145", ("The Theology", "", "145")),
    ("1\tThe Theology - John Behr (pp. 1-2)", ("The Theology", "John Behr", "1-2")),
])
def test_a_line(line, expected):
    assert _one(line) == expected


def test_the_author_can_come_first():
    assert _one("John Behr - Cyril - a study (pp. 1-2)", "author") == ("Cyril - a study", "John Behr", "1-2")
    assert _one("John Behr\tCyril\t1-2", "author") == ("Cyril", "John Behr", "1-2")


def test_every_line_gives_one_article_and_empty_lines_none():
    rows = contents_text.read("One - A\r\n\r\n   \nTwo\n\x0bThree\n")
    assert [r["title"] for r in rows] == ["One", "Two", "Three"]


@pytest.mark.parametrize("text, expected", [
    ("3 Editorial\n5-17 Cyril - John Behr\n18-40 The War", [("Editorial", "", "3"), ("Cyril", "John Behr", "5-17"),
                                                          ("The War", "", "18-40")]),
    ("3 Editorial\n5 Cyril\n145 The War", [("Editorial", "", "3"), ("Cyril", "", "5"), ("The War", "", "145")]),
    # Numbers of the list, years, too few lines, pages at the end, a line without: no pages in front.
    ("1 One\n2 Two\n3 Three", None),
    ("1914 and after\n1918 and after\n1939 again", None),
    ("12 Angry Men\n40 Days", None),
    ("3 One (pp. 1-2)\n5 Two (pp. 3-4)\n9 Three (pp. 5-6)", None),
    ("3 One\n5 Two\nThree", None), ("9 One\n5 Two\n12 Three", None),
])
def test_pages_in_front_count_only_when_every_line_has_them(text, expected):
    rows = [(r["title"], r["authors"], r["pages"]) for r in contents_text.read(text)]
    if expected:
        assert rows == expected
    else:
        assert [t for t, _a, _p in rows] == [line.split(" (")[0] for line in text.split("\n")]


@pytest.mark.parametrize("numbers, last, pages", [
    ((1, 21, 40), "", ["1", "21", "40"]), ((1, 2, 3), "", [""] * 3), ((1, 2, 4), "", ["1", "2", "4"]),
    ((1, 21, 40), "7-9", ["7-9"] * 3), ((1, 2, 3), "7-9", ["7-9"] * 3), ((1, 2, 4), "7-9", ["7-9"] * 3),
    ((1, 2, 4), "145", ["145"] * 3), (("1-20", "21-39", "40-52"), "", ["1-20", "21-39", "40-52"]),
])
@pytest.mark.parametrize("order", ["title", "author"])
def test_a_spreadsheet_keeps_its_columns(numbers, last, pages, order):
    cells = ["Of Cyril", "John Behr"] if order == "title" else ["John Behr", "Of Cyril"]
    rows = contents_text.read("\n".join("\t".join([str(n), *cells, *([last] if last else [])]) for n in numbers), order)
    assert [(r["title"], r["authors"], r["pages"]) for r in rows] == [("Of Cyril", "John Behr", p) for p in pages]


def test_one_line_in_ten_may_have_no_page_in_front():
    lines = [f"{n * 7} Title {n}" for n in range(1, 10)]
    rows = contents_text.read("\n".join(["v Foreword", *lines]))
    assert [r["pages"] for r in rows] == ["", *(str(n * 7) for n in range(1, 10))]
    assert rows[0]["title"] == "v Foreword" and [r.get("front") for r in rows] == [None] + [True] * 9
    assert not any(r["pages"] for r in contents_text.read("\n".join(["v Foreword", *lines[1:]])))
    assert not any(r["pages"] for r in contents_text.read("\n".join(["v Foreword", "BOOK REVIEWS", *lines])))


def test_the_bars_of_a_table_part_its_columns():
    text = "Title | Author | Start page\nCyril - a study | John Behr | 145\nAn end | | 7"
    assert contents_text.has_heading(text)
    assert contents_text.read(text) == [{"title": "Cyril - a study", "authors": "John Behr", "pages": "145"},
                                        {"title": "An end", "authors": "", "pages": "7"}]


@pytest.mark.parametrize("first, heading", [
    ("No.\tTitle\tAuthor\tPages", True), ("Titel\tAutor(en)\tSeiten", True), ("題名\t著者\tページ", True),
    ("Title\tJohn Behr", False), ("Title", False), ("Pages\tAuthor", False), ("Title, Author, Pages", False),
])
def test_a_row_that_names_the_columns_is_left_out(first, heading):
    text = f"{first}\nCyril\tJohn Behr\t1-2"
    assert contents_text.has_heading(text) is heading
    rows = contents_text.read(text, room=1 if heading else 2)
    assert len(rows) == (1 if heading else 2) and rows[-1]["title"] == "Cyril"
    assert not contents_text.has_heading(first) and len(contents_text.read(first)) == 1, "alone it is an article"


@pytest.mark.parametrize("text, room, words", [
    ("", 500, "no text"), (" \n\t\n", 500, "no text"),
    ("a\nb\nc", 2, "3 lines"),
    ("x" * 2001, 500, "One line is longer"),
    ("x\n" * 100_001, 500, "longer than 200000"),
])
def test_a_text_that_does_not_fit_is_refused_whole(text, room, words):
    with pytest.raises(item_contents.Refused, match=words):
        contents_text.read(text, room=room)


@pytest.mark.parametrize("piece", ["(", "1-", "1,", " - ", ".", ". ", "\t", "i", "pp ", "1 - ", "i-", "(pp. 1", "1. ", " -", "｜", ".｜", "／", ".／", "- ."])
def test_hostile_text_takes_no_time(piece):
    start = time.perf_counter()
    for end in ("", " p. 7"):
        line = "x" + (piece * 2000)[:1990] + end
        assert len(contents_text.read("\n".join([line] * 99))) == 99
    assert time.perf_counter() - start < 3  # measured at under 0.1 s
