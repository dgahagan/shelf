"""Tests for app.services.title_match — the printed-ISBN title-agreement guard.

The table below is the design plan's behaviour matrix (section 3, step 4),
carried verbatim: it is the *specification*, and `titles_agree` must satisfy
every row. The thresholds inside the helper are implementation constants and
may change; these rows may not.
"""

import pytest

from app.services import openlibrary
from app.services.title_match import (
    _CARDINAL_ROWS,
    _ORDINAL_ROWS,
    another_number,
    another_of_the_series,
    film_title_agrees,
    game_title_agrees,
    has_subtitle,
    key_numbers,
    name_one_volume,
    named_like_its_series,
    names_one_book,
    no_other_fits,
    only_first_goes_on,
    place_keys,
    plain_title,
    record_names_another_volume,
    same_book,
    same_volume,
    says_more,
    search_title_agrees,
    spaced_colon,
    subtitle_keys,
    subtitle_text,
    title_key,
    titles_agree,
    titles_match_exactly,
    volumes_differ,
)
from tests.test_title_scripts import DIFFERENT, LONG, VOLUMES_IN_WORDS


# Matrix row label -> (row title, catalog title, must accept).
MATRIX = [
    # --- accepts ---
    ("identical", "Dune", "Dune", True),
    (
        "punctuation-and-case-only",
        "Harry Potter and the Philosophers Stone",
        "Harry Potter and the Philosopher's Stone",
        True,
    ),
    (
        "catalog-series-decoration",
        "Dune",
        "Dune (Dune Chronicles, Book 1)",
        True,
    ),
    (
        "one-token-kids-title-catalog-decoration",
        "Corduroy",
        "Corduroy (Picture Puffin Books)",
        True,
    ),
    (
        "catalog-subtitle",
        "The Hobbit",
        "The Hobbit: Or There and Back Again",
        True,
    ),
    (
        "cover-decoration-catalog-bare",
        "Goodnight Moon (Board Book)",
        "Goodnight Moon",
        True,
    ),
    (
        "whitespace-and-typography-only",
        "Where the Wild Things Are",
        "Where  the  Wild  Things  Are’ ",
        True,
    ),
    (
        "whitespace-and-typography-only-heavier",
        "Where the Wild Things Are",
        "Where   the   Wild   Things   Are’ ",
        True,
    ),
    (
        "alt-title-tail-no-comma",
        "The Hobbit or There and Back Again",
        "The Hobbit",
        True,
    ),
    (
        "alt-title-tail-comma",
        "The Hobbit, or There and Back Again",
        "The Hobbit",
        True,
    ),
    (
        "alt-title-tail-semicolon-comma",
        "Moby-Dick; or, The Whale",
        "Moby Dick",
        True,
    ),
    (
        "one-sided-edition-subtitle",
        "Harry Potter and the Philosopher's Stone",
        "Harry Potter and the Philosopher's Stone: Illustrated Edition",
        True,
    ),
    # --- rejects ---
    ("empty-normalized-input", "東京", "Tokyo Story", False),
    ("trivial-short-substring", "It", "Little Fires Everywhere", False),
    ("same-series-no-numerics", "Dune", "Dune Messiah", False),
    (
        "same-series-high-similarity",
        "Frog and Toad Are Friends",
        "Frog and Toad Together",
        False,
    ),
    (
        "numeric-disagreement",
        "The Walking Dead Volume 1",
        "The Walking Dead Volume 2",
        False,
    ),
    ("unrelated", "Dune", "The Martian", False),
    (
        "bare-series-name",
        "Harry Potter",
        "Harry Potter and the Chamber of Secrets",
        False,
    ),
    (
        "both-subtitled-same-series-prefix",
        "Magic Tree House: Dinosaurs Before Dark",
        "Magic Tree House: The Knight at Dawn",
        False,
    ),
    (
        "both-subtitled-distinct-subtitles",
        "Star Wars: A New Hope",
        "Star Wars: The Last Jedi",
        False,
    ),
    (
        "both-parenthetical-distinct-volumes",
        "Dune (Book 2)",
        "Dune (Book 1)",
        False,
    ),
    (
        "both-subtitled-distinct-volume-numbers",
        "A History of Britain: Volume 2",
        "A History of Britain: Volume 1",
        False,
    ),
    (
        "both-decorated-mixed-kinds",
        "Dune (Dune Chronicles, Book 1)",
        "Dune: House Atreides",
        False,
    ),
    (
        "or-inside-an-ordinary-title",
        "Do or Die",
        "Die",
        False,
    ),
    (
        "or-inside-an-ordinary-title-longer",
        "Now or Never",
        "Now",
        False,
    ),
    (
        "both-alt-titled-distinct-books",
        "The Hobbit, or There and Back Again",
        "Frankenstein, or The Modern Prometheus",
        False,
    ),
    ("catalog-title-none", "Dune", None, False),
    ("catalog-title-empty", "Dune", "", False),
]


@pytest.mark.parametrize(
    "row_title,catalog_title,expected",
    [pytest.param(r, c, e, id=label) for label, r, c, e in MATRIX],
)
def test_matrix(row_title, catalog_title, expected):
    assert titles_agree(row_title, catalog_title) is expected


class TestFailsClosed:
    def test_non_string_row_title(self):
        assert titles_agree(None, "Dune") is False
        assert titles_agree(7, "Dune") is False

    def test_empty_row_title(self):
        assert titles_agree("", "Dune") is False


class TestTitlesMatchExactly:
    """`titles_match_exactly` is the strict retail guard (variant E' from
    the design's probe) — see its docstring for why it never calls
    `_strip_decoration`. The two false-accept pins below are the reason it
    exists; per GOTCHAS G31 both were hand-verified to turn red under the
    mutation that removes the property they pin (documented in the task
    report, not re-run here): inserting a `_strip_decoration` call reddens
    the Dune pin, and removing the roman-numeral mapping reddens the
    Modern-Warfare pin.
    """

    # --- the false-accept regression pins ---

    def test_dune_does_not_match_dune_part_two(self):
        assert titles_match_exactly("Dune", "Dune: Part Two") is False

    def test_alien_does_not_match_aliens(self):
        assert titles_match_exactly("ALIEN", "Aliens") is False

    # --- accepts across punctuation and case ---

    def test_mad_max_fury_road(self):
        assert titles_match_exactly("MAD MAX FURY ROAD", "Mad Max: Fury Road") is True

    def test_top_gun_maverick(self):
        assert titles_match_exactly("TOP GUN MAVERICK", "Top Gun: Maverick") is True

    def test_call_of_duty_modern_warfare_roman(self):
        assert (
            titles_match_exactly(
                "CALL OF DUTY MODERN WARFARE II", "Call of Duty: Modern Warfare II"
            )
            is True
        )

    # --- diacritic folding ---

    def test_diacritic_folding(self):
        assert titles_match_exactly("Pokémon", "Pokemon") is True

    # --- numeral equivalence (roman vs arabic) ---

    def test_roman_arabic_numeral_equivalence(self):
        assert titles_match_exactly("Modern Warfare II", "Modern Warfare 2") is True

    # --- documented residual false-rejects: franchise-prefix omission is
    # explicitly out of scope (a franchise prefix and a sequel suffix are
    # the same shape to a matcher; recovering one reopens the other) ---

    def test_franchise_prefix_omitted_no_way_home(self):
        assert titles_match_exactly("NO WAY HOME", "Spider-Man: No Way Home") is False

    def test_franchise_prefix_omitted_empire_strikes_back(self):
        assert (
            titles_match_exactly(
                "THE EMPIRE STRIKES BACK", "Star Wars: The Empire Strikes Back"
            )
            is False
        )

    # --- defensive: fail closed ---

    def test_none_catalog_title(self):
        assert titles_match_exactly("Dune", None) is False

    def test_empty_catalog_title(self):
        assert titles_match_exactly("Dune", "") is False

    def test_non_string_row_title(self):
        assert titles_match_exactly(7, "Dune") is False

    def test_cjk_only_title_normalizes_empty(self):
        assert titles_match_exactly("東京", "Tokyo Story") is False


class TestGameTitleAgrees:
    @pytest.mark.parametrize(
        "candidate, f1, stripped",
        [
            ("Grand Theft Auto: Vice City", "Grand Theft Auto Vice City", None),
            ("Call of Duty: Black Ops III", "Call of Duty: Black Ops 3", None),
            ("My Universe: Doctors & Nurses", "My Universe: Doctors and Nurses", None),
            ("Wii Fit Plus", "Wii Fit Plus", "Fit Plus"),
            ("Super Smash Bros. Brawl", "Nintendo Super Smash Bros Brawl", "Super Smash Bros Brawl"),
            # strip path: the candidate carries a platform word the barcode lacks
            ("Mario Kart Wii", "Nintendo Mario Kart - Racing", "Mario Kart"),
            # documented: a platform-suffixed sibling agrees; the caller's platform filter prevents it
            ("New Super Mario Bros.", "New Super Mario Bros", "New Super Mario Bros"),
        ],
    )
    def test_agrees(self, candidate, f1, stripped):
        assert game_title_agrees(candidate, f1, stripped) is True

    @pytest.mark.parametrize(
        "candidate, f1, stripped",
        [
            ("Grand Theft Auto V", "Grand Theft Auto Vice City", "Grand Theft Auto Vice City"),
            ("Grand Theft Auto", "Grand Theft Auto Vice City", "Grand Theft Auto Vice City"),
            ("Call of Duty", "Call of Duty: Black Ops III", "Call of Duty: Black Ops III"),
            ("Call of Duty: Black Ops", "Call of Duty: Black Ops III", "Call of Duty: Black Ops III"),
            (
                "Mario Kart 8 Deluxe + Super Mario Party Double Pack",
                "Mario Kart 8 Deluxe",
                "Mario Kart 8 Deluxe",
            ),
            ("Titanfall 2", "Titanfall", "Titanfall"),
        ],
    )
    def test_refuses_sibling_titles(self, candidate, f1, stripped):
        assert game_title_agrees(candidate, f1, stripped) is False

    @pytest.mark.parametrize("stripped", ["", None])
    def test_candidate_that_strips_empty_never_agrees(self, stripped):
        assert game_title_agrees("Wii", "Nintendo Wii Console", stripped) is False

    def test_empty_f1_fails_closed(self):
        assert game_title_agrees("Wii", "", "") is False
        assert game_title_agrees("Dune", "", None) is False
        assert game_title_agrees("Dune", "", "Dune") is False

    def test_empty_candidate_fails_closed(self):
        assert game_title_agrees("", "", "") is False
        assert game_title_agrees("", "Dune", "Dune") is False

    def test_non_str_input_fails_closed(self):
        assert game_title_agrees(None, "Dune", "Dune") is False
        assert game_title_agrees("Dune", None, "Dune") is False
        assert game_title_agrees("Dune", "Dune", 7) is False
        assert game_title_agrees(7, "Dune", None) is False

    def test_intake_guard_is_not_widened(self):
        assert titles_match_exactly("Doctors & Nurses", "Doctors and Nurses") is False


class TestFilmTitleAgrees:
    """#252: a TMDb film is accepted only when its title is the whole title."""

    @pytest.mark.parametrize(
        "candidate, query",
        [
            ("Appleseed", "Appleseed"),
            ("Fast & Furious", "Fast and Furious"),
            ("Rocky II", "Rocky 2"),
            ("Amélie", "Amelie"),
            # the query has no subtitle, so the candidate's subtitle is ignored
            ("Star Wars: A New Hope", "Star Wars"),
            # a listing that wrote the apostrophe as a space (test-drive Obs. 1)
            ("Big Momma's House", "Big Momma s House"),
            ("Ocean's Eleven", "Oceans Eleven"),
        ],
    )
    def test_agrees(self, candidate, query):
        assert film_title_agrees(candidate, query) is True

    @pytest.mark.parametrize(
        "candidate, query",
        [
            ("Aliens", "Alien"),
            ("Alien", "Alien: Covenant"),
            ("Alien: Covenant", "Alien: Resurrection"),
            ("The Matrix Reloaded", "The Matrix"),
        ],
    )
    def test_refuses(self, candidate, query):
        assert film_title_agrees(candidate, query) is False

    @pytest.mark.parametrize(
        "candidate, query",
        [("", ""), ("Alien", ""), ("", "Alien"), (None, "Alien"), ("Alien", None), (1, 2)],
    )
    def test_fails_closed(self, candidate, query):
        assert film_title_agrees(candidate, query) is False



def test_a_lone_s_joins_only_the_word_before_it():
    """The film key joins a lone "s" onto the token before it, nothing more."""
    from app.services import title_match
    assert title_match._film_key("Big Momma s House") == "big mommas house"
    assert title_match._film_key("s Club 7") == "s club 7"  # nothing before it
    assert not film_title_agrees("Big Mommas House", "Big Momma s")


REFUSED, DETAILS, WITH_ISBN = "refused", "details only", "with ISBN"
SAPIENS = "Sapiens: A Brief History of Humankind"

# (row title, names of the work, names of the edition, what the answer is good for)
SEARCH_ANSWERS = [
    ("ワンピース 1", ["ワンピース パーティー 1"], None, REFUSED),
    ("ワンピース 1", ["ワンピース"], ["ワンピース 1"], WITH_ISBN),
    ("ワンピース 1", ["ワンピース"], ["ワンピース 57"], REFUSED),
    ("ワンピース 1巻", ["ワンピース 1"], None, REFUSED),
    ("ノルウェイの森 上", ["ノルウェイの森 下"], None, REFUSED),
    ("三体", ["三体 II 黑暗森林"], None, REFUSED),
    ("1984", ["Nineteen Eighty-Four"], None, WITH_ISBN),
    ("Around the World in 80 Days", ["Around the World in Eighty Days"], None, WITH_ISBN),
    ("Odyssey", ["The Odyssey"], None, WITH_ISBN),
    (SAPIENS, ["Sapiens", SAPIENS], None, WITH_ISBN),
    (SAPIENS, ["Sapiens"], None, REFUSED),
    ("The Hobbit", ["The Hobbit, or There and Back Again"], None, REFUSED),
    ("Dune", ["Dune"], ["Dune (Dune Chronicles, Book 1)"], WITH_ISBN),
    ("Dune", ["Dune: House Atreides"], None, REFUSED),
    # The one wrong answer the rule accepts. The author check normally stops
    # it, and refusing a missing subtitle would lose "Sapiens" too.
    ("Dune", ["Dune", "Dune: House Atreides"], None, WITH_ISBN),
    ("Alien", ["Aliens"], None, REFUSED),
    ("A Brief History of Time", ["A Briefer History of Time"], None, REFUSED),
    ("Magic Tree House: Dinosaurs Before Dark", ["Magic Tree House"], None, REFUSED),
    ("One Piece", ["One Piece"], ["One Piece, Vol. 12"], DETAILS),
    ("One Piece, Vol. 1", ["One Piece, Volume 1"], None, REFUSED),
    ("Идиот 1", ["Война 1"], None, REFUSED),
    ("Война и мир", ["War and Peace"], ["Война и мир"], WITH_ISBN),
    ("Война и мир", ["Voina i mir"], None, REFUSED),
    ("Βίος και Πολιτεία του Αλέξη Ζορμπά", ["Zorba the Greek"],
     ["Βίος και πολιτεία του Αλέξη Ζορμπά"], WITH_ISBN),
    ("L'Étranger", ["The Stranger"], ["L'etranger"], WITH_ISBN),
    ("L'Étranger", ["The Stranger"], None, REFUSED),
]


class TestSearchTitleAgrees:
    """The guard on an Open Library title search answer."""

    @pytest.mark.parametrize("row,work,edition,expected", SEARCH_ANSWERS)
    def test_what_an_answer_is_good_for(self, row, work, edition, expected):
        answer = openlibrary.answer_for(row, {
            "titles": work + (edition or []), "isbn_titles": edition or work, "isbn": "x"})
        got = REFUSED if answer is None else WITH_ISBN if answer["isbn"] else DETAILS
        assert got == expected

    @pytest.mark.parametrize("words,digits", [
        ("Nineteen Eighty-Four", "1984"),
        ("Nineteen Eighty Four", "1984"),
        ("One Hundred Years of Solitude", "100 Years of Solitude"),
        ("Twenty Thousand Leagues Under the Sea", "20,000 Leagues Under the Sea"),
        ("One Thousand and One Nights", "1001 Nights"),
        ("Nineteen Hundred", "1900"),
        ("Two Hundred and Twenty-One Days", "221 Days"),
        ("Two Thousand One Hundred and Five", "2105"),
        ("The Twenty-One Balloons", "21 Balloons"),
        ("Part Four", "Part IV"),
    ])
    def test_number_words_are_digits(self, words, digits):
        assert search_title_agrees(words, [digits]) is True
        assert search_title_agrees(digits, [words]) is True

    @pytest.mark.parametrize("a,b", [
        ("One Two Three", "123"),            # three numbers, not one
        ("Hundred Days", "100 Days"),        # no number before it
        ("Five and Six", "11"), ("Five and Six", "56"),
        ("Second Foundation", "2 Foundation"),  # no ordinals
        ("Catch-22", "Catch 22"),            # its hyphen joins no number words
        ("Volume 1", "Volume 2"),
    ])
    def test_what_is_not_read_as_a_number(self, a, b):
        assert search_title_agrees(a, [b]) is False
        assert search_title_agrees(b, [a]) is False

    @pytest.mark.parametrize("title", ["???", "!!!", ""])
    def test_a_title_without_a_letter_or_digit_matches_nothing(self, title):
        assert search_title_agrees(title, ["???", "!!!", "", title]) is False
        assert search_title_agrees("Dune", [title]) is False

    @pytest.mark.parametrize("names", [None, 5, [], [None, 5, ["Dune"], {}], "Dune"])
    def test_odd_names_match_nothing(self, names):
        assert search_title_agrees("Dune", names) is False

    def test_an_odd_name_does_not_hide_a_good_one(self):
        assert search_title_agrees("Dune", [None, 5, "Dune"]) is True
        assert search_title_agrees(None, ["Dune"]) is False


NORTH = "The Complete Illustrated Chronicles of the Northern Kingdom, Saga"


@pytest.mark.parametrize("a,b,agree", [
    (f"{NORTH} Volume One", f"{NORTH}: Volume Two", False),
    (f"{NORTH} Volume 1", f"{NORTH}: Volume 2", False),
    (f"{NORTH} Volume 1", f"{NORTH} (Volume Two)", False),
    ("The Hitchhiker's Guide to the Galaxy Radio Scripts: Primary Phase",
     "The Hitchhiker's Guide to the Galaxy Radio Scripts: Tertiary Phase", False),
    # The same numbers in another place: the volume is 2 here, and the part is 1
    (f"{NORTH} Volume 1", f"{NORTH}: Volume 2, Part 1", False),
    (LONG * 2 + "Capital Volume One Part Two", LONG * 2 + "Capital: Volume Two Part One", False),
    # The number stands alone behind the decoration
    (f"{NORTH} Volume 1", f"{NORTH}: 2", False),
    (f"{NORTH} Volume 1", f"{NORTH}: #2", False),
    (f"{NORTH} Volume 1", f"{NORTH} (#2)", False),
    (f"{NORTH} Volume 1", f"{NORTH}: II", False),
    # Pins: the same volume, a number that names no volume, and more on one side
    (f"{NORTH} Volume 2", f"{NORTH}: #2", True),
    (f"{NORTH} Volume 2", f"{NORTH}: Volume 2, Part 1", True),
    (f"{NORTH} Volume One", f"{NORTH}: Volume One", True),
    (f"{NORTH} Volume 1", f"{NORTH}: Volume One", True),
    ("1984", "1984 (50th Anniversary Edition)", True),
    ("1984", "1984: Volume 2", True),
    (f"{NORTH} 2004", f"{NORTH} (50th Anniversary Edition)", True),
    ("300", "300: Volume 1", True),
    ("Fahrenheit 451", "Fahrenheit 451 (Book 2 of the Classics)", True),
    ("Catch-22", "Catch-22: 50th Anniversary Edition", True),
    ("Mistborn Book 1", "Mistborn Book 1 (Mistborn, 1)", True),
    ("Saga", "Saga: Volume Two", True),
    ("The Final Empire", "The Final Empire (Mistborn, Book One)", True),
    ("Saga Volume 1", "Saga Volume 1 (Book 3 of X)", True),
    ("第1巻 三体", "三体: 第2巻", False),
])
def test_what_stands_behind_the_decoration(a, b, agree):
    assert titles_agree(a, b) is agree
    assert titles_agree(b, a) is agree


@pytest.mark.parametrize("title,expected", [
    ("Foundation: Book Two", True), ("Foundation", False), ("Foundation:", False),
    ("Foundation (Book Two)", False), ("The Hobbit, or There and Back Again", False), ("3:10", False),
])
def test_a_subtitle_follows_a_colon_and_a_space(title, expected):
    assert has_subtitle(title) is expected


# --- volumes named after the main title --------------------------------------------

# (a, b, one book?), each side as (title, stored subtitle or None). The Hardcover
# import and the format links run every row, both ways round, and must agree.
# The last column is what the rule answers, so do not "correct" a row marked below.
VOLUME_PAIRS = [
    (("Saga: Volume 1", None), ("Saga: Volume 2", None), False),
    (("Saga: Volume I", None), ("Saga: Volume II", None), False),
    (("Saga - Vol. 1", None), ("Saga - Vol. 2", None), False),
    (("Мёртвые души: Том 1", None), ("Мёртвые души: Том 2", None), False),
    (("One Piece: Vol. 1: Romance Dawn", None), ("One Piece: Vol. 2: Buggy the Clown", None), False),
    (("Saga", None), ("Saga: Volume 2", None), False),
    (("One Piece", None), ("One Piece: Vol. 3: Don't Get Fooled Again", None), False),
    (("Saga", "Volume 1"), ("Saga", "Volume 2"), False),
    (("Guinness World Records: 2019", None), ("Guinness World Records: 2020", None), False),
    (("Capital: Volume 1 Part 2", None), ("Capital: Volume 2 Part 1", None), False),
    (("三体: 第1巻", None), ("三体: 第2巻", None), False),
    # The number is a word, or a mark for the first or the last volume.
    (("Mistborn: Book One", None), ("Mistborn: Book Two", None), False),
    (("Der Zauberberg: Erster Band", None), ("Der Zauberberg: Zweiter Band", None), False),
    (("Les Misérables: Tome premier", None), ("Les Misérables: Tome deuxième", None), False),
    (("I promessi sposi: Volume primo", None), ("I promessi sposi: Volume secondo", None), False),
    (("De ontdekking van de hemel: Deel een", None),
     ("De ontdekking van de hemel: Deel twee", None), False),
    (("Chłopi: Tom pierwszy", None), ("Chłopi: Tom drugi", None), False),
    (("Мёртвые души: Том первый", None), ("Мёртвые души: Том второй", None), False),
    (("三体: 第一巻", None), ("三体: 第二巻", None), False),
    (("カラマーゾフの兄弟: 上", None), ("カラマーゾフの兄弟: 下", None), False),
    (("Saga", "Volume One"), ("Saga", "Volume Two"), False),
    # The title names the same part, and the stored subtitles name two volumes.
    (("Saga: Part One", "Volume 1"), ("Saga: Part One", "Volume 2"), False),
    (("Saga: Part One", "Volume One"), ("Saga: Part One", "Volume Two"), False),
    (("Saga: Part 1", "Volume 1"), ("Saga: Part 1", "Volume 2"), False),
    (("三体: 第一部", "第1巻"), ("三体: 第一部", "第2巻"), False),
    (("Saga", "Volume 1"), ("Saga: Part One", "Volume 2"), False),
    # Two books that still match: nothing tells these from an edition or a series
    # place.
    (("Mistborn", None), ("Mistborn: The Graphic Edition, Volume 2", None), True),
    (("三体", None), ("三体: 第2巻", None), True),
    (("Saga", None), ("Saga: Volume Two", None), True),
    (("Saga", None), ("Saga", "Volume 2"), True),
    (("Dune", None), ("Dune: A Novel", None), True),
    (("Dune", None), ("Dune: 50th Anniversary Edition", None), True),
    (("Dune", None), ("Dune", "Volume 1"), True),
    (("Dune: A Novel", None), ("Dune: Deluxe Edition", None), True),
    (("Postwar", None), ("Postwar: A History of Europe Since 1945", None), True),
    (("Stalingrad", None), ("Stalingrad: The Fateful Siege: 1942-1943", None), True),
    (("Stalingrad", None), ("Stalingrad: 1942-1943", None), True),
    (("Campbell Biology", None), ("Campbell Biology: 9th Edition", None), True),
    (("The Guns of August", None),
     ("The Guns of August: The Outbreak of World War I", None), True),
    (("Wild", None), ("Wild: How I Found Myself", None), True),
    (("Saga: Volume 1", None), ("Saga: Vol. 1", None), True),
    (("Saga: Volume 1", None), ("Saga: Volume I", None), True),
    (("Saga: Volume 01", None), ("Saga", "Volume 1"), True),
    (("Saga: Volume 1", "1999 edition"), ("Saga: Volume 1", "2004 edition"), True),
    (("Saga: Part One", "Volume 1"), ("Saga: Part One", None), True),
    (("Saga: Volume One", None), ("Saga: Volume 1", None), True),
    (("Leviathan Wakes: Book One of the Expanse", None),
     ("Leviathan Wakes: The Expanse, Book 1", None), True),
    (("The Final Empire: Book One", None), ("The Final Empire", None), True),
    (("The Hobbit: There and Back Again", None), ("Hobbit", None), True),
    (("Leviathan Wakes", None), ("Leviathan Wakes: The Expanse, Book 1", None), True),
    (("The Eye of the World", None),
     ("The Eye of the World: Book One of The Wheel of Time", None), True),
    (("The Eye of the World", None),
     ("The Eye of the World", "Book 1 of The Wheel of Time"), True),
    # One book that no longer matches: its numbers look like a volume's.
    (("The Eye of the World", None),
     ("The Eye of the World: Book 1 of The Wheel of Time", None), False),
    (("Rework", None), ("Rework: 10 Years Later", None), False),
    (("Dune: 40th Anniversary Edition", None), ("Dune: 50th Anniversary Edition", None), False),
    (("Postwar: A History of Europe Since 1945", None), ("Postwar: 2nd Edition", None), False),
]


def volume_pairs(*, one_book):
    """The `VOLUME_PAIRS` with that answer, each both ways round."""
    return [pair for a, b, one in VOLUME_PAIRS if one is one_book for pair in ((a, b), (b, a))]


def _same_volume(a, b):
    """`same_volume` for two (dropped part, stored subtitle); one answer both ways."""
    ours, theirs = subtitle_keys(*a), subtitle_keys(*b)
    answer = same_volume(ours, theirs)
    assert same_volume(theirs, ours) is answer
    return answer


class TestSameVolume:
    @pytest.mark.parametrize("a,b,expected", [
        # the same numbers, or none
        ("Volume 1", "Vol. 1: The Beginning", True),
        ("", "", True),
        ("A Novel", "", True),
        ("Volume 01", "Volume 1", True),
        ("Volume 1", "Volume I", True),
        ("Volume 01", "Volume I", True),
        ("Volume One", "Volume 1", True),
        ("Book One of the Expanse", "The Expanse, Book 1", True),
        # other numbers, or in another order
        ("Volume 1", "Volume 2", False),
        ("Volume 1 Part 2", "Volume 2 Part 1", False),
        ("Volume 1", "Volume 1 Part 2", False),
    ])
    def test_numbers_on_both_sides_or_on_none(self, a, b, expected):
        assert _same_volume((a, None), (b, None)) is expected
        assert _same_volume(("", a), ("", b)) is expected

    @pytest.mark.parametrize("dropped", [
        "Volume 2", "Том 2", "Band 2", "2", "Volume I", "I", "Volume II", "Volume 999",
        "Volume 0999", "Vol. 3: Don't Get Fooled Again",
    ])
    def test_a_title_that_goes_on_with_a_volume_is_not_the_bare_one(self, dropped):
        assert _same_volume((dropped, None), ("", None)) is False
        assert _same_volume((dropped, None), ("A Novel", "A Story")) is False

    @pytest.mark.parametrize("dropped", [
        "Volume 1000", "1942-1943", "Since 1945", "50th Anniversary Edition", "9th Edition",
        "How I Found Myself", "I Am Alive", "The Graphic Edition, Volume 2", "第2巻",
        # In words it is often the place in a series, as in the second of these.
        "Volume One", "Book One of The Wheel of Time", "第二巻", "下",
    ])
    def test_another_number_on_one_side_cannot_tell(self, dropped):
        assert _same_volume((dropped, None), ("", None)) is None

    def test_a_stored_subtitle_on_one_side_cannot_tell(self):
        assert _same_volume(("", "Volume 2"), ("", None)) is None

    def test_the_title_is_read_before_the_stored_subtitle(self):
        assert _same_volume(("Volume 1", "Book 7"), ("Volume 1", None)) is True
        assert _same_volume(("Volume 1", "Book 7"), ("Volume 7", None)) is False
        assert _same_volume(("A Novel", "Volume 1"), ("Volume 1", None)) is True

    @pytest.mark.parametrize("a,b", [
        ("Volume 1", "Volume 2"), ("Volume One", "Volume Two"), ("Volume I", "Volume II"),
        ("2", "3"), ("The Graphic Edition, Volume 1", "The Graphic Edition, Volume 2"),
        ("The Graphic Edition, Volume One", "The Graphic Edition, Volume 2"),
        ("第1巻", "第2巻"), ("第一巻", "第2巻"), ("上", "下"), ("1巻", "2巻"), ("巻1", "巻2"),
    ])
    def test_two_volumes_stored_under_one_part(self, a, b):
        for part in ("Part 1", "Part One", "第一部"):
            assert _same_volume((part, a), (part, b)) is False
            assert _same_volume((part, a), (part, a)) is True

    @pytest.mark.parametrize("a,b", [
        ("1999 edition", "2004 edition"), ("2nd Edition", "3rd Edition"), ("第2版", "第3版"),
        ("Volume 1", "Volume One"), ("Volume 01", "Vol. 1"), ("Volume 1", "Volume 1, 2004 Edition"),
        ("Volume 1", "A Novel"), ("Volume 1", "2004 Edition"), ("Volume 1", None),
    ])
    def test_other_stored_numbers_do_not_part_a_volume(self, a, b):
        """A pin: the title has named the volume already."""
        assert _same_volume(("Volume 1", a), ("Volume 1", b)) is True

    def test_the_table_is_whole(self):
        assert [one for *_, one in VOLUME_PAIRS].count(True) == 26
        assert len(VOLUME_PAIRS) == 56

    @pytest.mark.parametrize("start", ["", "The Story Goes On, "])
    def test_every_way_to_write_a_volume_keeps_two_apart(self, start):
        pairs = [(a, b) for a, b in DIFFERENT
                 if key_numbers(title_key(a)) and key_numbers(title_key(b))
                 and key_numbers(title_key(a)) != key_numbers(title_key(b))]
        assert len(pairs) >= 52
        for a, b in pairs:
            assert _same_volume((start + a, None), (start + b, None)) is False, (a, b)


# --- two books under one series name ------------------------------------------------

# (a, b, one book?, shares a linked item?), each side as (title, stored subtitle or
# None). The Hardcover import and the format links run every row, both ways round.
# "One book" is the answer for an item with no Hardcover id, and for a link. The last
# column is the answer when the item is linked to another Hardcover book.
BOOK_PAIRS = [
    # Two books.
    (("The Lord of the Rings: The Fellowship of the Ring", None),
     ("The Lord of the Rings: The Two Towers", None), False, False),
    (("The Lord of the Rings: The Two Towers", None),
     ("The Lord of the Rings: The Return of the King", None), False, False),
    (("Star Wars: Heir to the Empire", None), ("Star Wars: Dark Force Rising", None), False, False),
    (("Star Wars: Thrawn: Alliances", None), ("Star Wars: Thrawn: Treason", None), False, False),
    (("Dune: House Atreides", None), ("Dune: House Harkonnen", None), False, False),
    (("The Walking Dead: Rise of the Governor", None),
     ("The Walking Dead: The Fall of the Governor", None), False, False),
    (("Discworld - Guards! Guards!", None), ("Discworld - Men at Arms", None), False, False),
    (("A Series of Unfortunate Events: The Bad Beginning", None),
     ("A Series of Unfortunate Events: The Reptile Room", None), False, False),
    (("Halo: The Fall of Reach", None), ("Halo: First Strike", None), False, False),
    (("Dungeons & Dragons: Player's Handbook", None),
     ("Dungeons & Dragons: Monster Manual", None), False, False),
    (("Batman: Volume 1: The Court of Owls", None),
     ("Batman: Volume 1: I Am Gotham", None), False, False),
    (("Sapiens: A Brief History of Humankind", None),
     ("Sapiens: A Graphic History: The Birth of Humankind", None), False, False),
    (("The Lord of the Rings", "The Fellowship of the Ring"),
     ("The Lord of the Rings", "The Two Towers"), False, False),
    (("The Lord of the Rings: The Fellowship of the Ring", None),
     ("The Lord of the Rings", "The Two Towers"), False, False),
    (("Star Wars: Thrawn", "Alliances"), ("Star Wars: Thrawn", "Treason"), False, False),
    (("The Lord of the Rings: The Two Towers, Illustrated Edition", None),
     ("The Lord of the Rings: The Return of the King (Illustrated Edition)", None), False, False),
    (("Dune: House Atreides: A Novel", None), ("Dune: House Corrino: A Novel", None), False, False),
    (("The Lord of the Rings: Boxed Set", None),
     ("The Lord of the Rings: The Two Towers", None), False, False),
    (("The Lord of the Rings: The Complete Trilogy", None),
     ("The Lord of the Rings: The Two Towers", None), False, False),
    (("The Lord of the Rings: The Fellowship of the Ring (The Lord of the Rings, #1)", None),
     ("The Lord of the Rings: The Two Towers (The Lord of the Rings, #2)", None), False, False),
    (("The Lord of the Rings: The Fellowship of the Ring (Tolkien Classics)", None),
     ("The Lord of the Rings: The Two Towers (Tolkien Classics)", None), False, False),
    (("Der Herr der Ringe: Die Gefährten", None),
     ("Der Herr der Ringe: Die zwei Türme", None), False, False),
    (("Die Zwerge: Der Krieg der Zwerge", None),
     ("Die Zwerge: Die Rache der Zwerge", None), False, False),
    (("Eberhofer: Winterkartoffelknödel. Kriminalroman", None),
     ("Eberhofer: Dampfnudelblues. Kriminalroman", None), False, False),
    (("Le Seigneur des anneaux : La Communauté de l'anneau", None),
     ("Le Seigneur des anneaux : Les Deux Tours", None), False, False),
    (("Fondation : Le Cycle de Fondation", None),
     ("Fondation : Terre et Fondation", None), False, False),
    (("Arsène Lupin - L'Aiguille creuse", None),
     ("Arsène Lupin - Le Bouchon de cristal", None), False, False),
    (("三体: 黒暗森林", None), ("三体: 死神永生", None), False, False),
    (("機動戦士ガンダム: 閃光のハサウェイ", None), ("機動戦士ガンダム: 逆襲のシャア", None), False, False),
    (("Метро 2033: Мраморный рай", None), ("Метро 2033: Путевые знаки", None), False, False),
    # Two books that still match: the bare name says nothing. Do not "correct" these.
    (("Star Wars: Thrawn", None), ("Star Wars: Thrawn: Alliances", None), True, False),
    (("The Lord of the Rings", None), ("The Lord of the Rings: The Two Towers", None), True, False),
    # One book.
    (("Dune", None), ("Dune: A Novel", None), True, True),
    (("Postwar", None), ("Postwar: A History of Europe Since 1945", None), True, False),
    (("The Hobbit", None), ("The Hobbit: There and Back Again", None), True, False),
    (("Sapiens", None), ("Sapiens", "A Brief History of Humankind"), True, False),
    (("Moby-Dick", None), ("Moby-Dick - The Whale", None), True, False),
    (("Educated: A Memoir", None), ("Educated", None), True, True),
    (("The Lord of the Rings: The Two Towers", None),
     ("The Lord of the Rings: The Two Towers", "Being the Second Part of The Lord of the Rings"),
     True, False),
    (("Sapiens: A Brief History of Humankind", None),
     ("Sapiens", "A Brief History of Humankind"), True, True),
    (("Postwar", "A History of Europe Since 1945"),
     ("Postwar: A History of Europe since 1945", None), True, True),
    (("Dune: A Novel", None), ("Dune: Deluxe Edition", None), True, True),
    (("Dune: 50th Anniversary Edition", None), ("Dune: A Novel", None), True, False),
    (("Sapiens: A Brief History of Humankind", None),
     ("Sapiens: Illustrated Edition", None), True, False),
    (("The Hobbit: There and Back Again", None),
     ("The Hobbit: Collector's Edition", None), True, False),
    (("The Lord of the Rings: The Two Towers", None),
     ("The Lord of the Rings: The Two Towers, Illustrated Edition", None), True, True),
    (("The Lord of the Rings: The Two Towers: A Novel", None),
     ("The Lord of the Rings: The Two Towers (Unabridged)", None), True, True),
    (("Dune: Penguin Classics Deluxe Edition", None), ("Dune: A Novel", None), True, False),
    (("The Martian: Movie Tie-In", None), ("The Martian: A Novel", None), True, False),
    (("Educated: A Memoir", None),
     ("Educated: The international bestselling memoir", None), True, True),
    (("Educated: A Memoir", None), ("Educated: The New York Times Bestseller", None), True, False),
    (("Quiet: The Power of Introverts", None),
     ("Quiet: The Power of Introverts in a World That Can't Stop Talking", None), True, False),
    (("Into Thin Air: A Personal Account of the Mt. Everest Disaster", None),
     ("Into Thin Air: A Personal Account of the Everest Disaster", None), True, False),
    (("Lab Girl: A Memoir", None),
     ("Lab Girl: A Story of Trees, Science and Love", None), True, False),
    (("The Tipping Point: How Little Things Can Make a Big Difference", None),
     ("The Tipping Point: How Little Things Make a Big Difference", None), True, False),
    (("The Lord of the Rings: The Two Towers", None),
     ("The Lord of the Rings: The Two Towers (The Lord of the Rings, #2)", None), True, False),
    (("Leviathan Wakes: The Expanse, Book 1", None),
     ("Leviathan Wakes: Book One of the Expanse", None), True, True),
    (("Dune: A Novel (Dune Chronicles)", None), ("Dune", None), True, False),
    (("One Piece: Vol. 1", None), ("One Piece: Vol. 1: Romance Dawn", None), True, False),
    (("Saga: Volume 1", None), ("Saga: Volume 1", "Book 1 of the Saga"), True, False),
    (("The Eye of the World: Book One of The Wheel of Time", None),
     ("The Eye of the World", "The Wheel of Time, Book 1"), True, True),
    (("Das Parfum: Roman", None), ("Das Parfum: Die Geschichte eines Mörders", None), True, False),
    (("Die Verwandlung: Erzählung", None), ("Die Verwandlung", None), True, False),
    (("Der Vorleser: Roman", None), ("Der Vorleser: Jubiläumsausgabe", None), True, True),
    (("Tschick: Roman", None), ("Tschick: Ungekürzte Ausgabe", None), True, True),
    (("L'Étranger : roman", None), ("L'Étranger : Édition intégrale", None), True, True),
    (("Candide", None), ("Candide : ou l'Optimisme", None), True, False),
    (("Sapiens: Eine kurze Geschichte der Menschheit", None), ("Sapiens", None), True, False),
    (("Momo: Ein Märchen-Roman", None), ("Momo: Roman", None), True, False),
    (("三体", None), ("三体: 新装版", None), True, True),
    (("三体: 完全版", None), ("三体: 新装版", None), True, True),
    # One book that no longer matches: its subtitles differ. Do not "correct" these.
    (("Dune: Penguin Classics Deluxe Edition", None),
     ("Dune: The Folio Society Edition", None), False, False),
    (("Outliers: The Story of Success", None),
     ("Outliers: Why Some People Succeed and Some Don't", None), False, False),
    (("Bad Science: The Colour of Truth", None),
     ("Bad Science: The Color of Truth", None), False, False),
    (("Sapiens: A Brief History of Humankind", None),
     ("Sapiens: Eine kurze Geschichte der Menschheit", None), False, False),
    # A Chinese or Japanese title starts its subtitle at a colon with no space.
    (("三体：黒暗森林", None), ("三体：死神永生", None), False, False),
    (("三体：第1巻", None), ("三体：第2巻", None), False, False),
    (("ノルウェイの森: 上巻", None), ("ノルウェイの森：上巻", None), True, True),
    (("三体：第1巻", None), ("三体: 第一巻", None), True, True),
    (("三体：死神永生", None), ("三体: 死神永生", None), True, True),
]


def book_pairs():
    """The `BOOK_PAIRS`, each both ways round."""
    return [(*pair, one, linked) for a, b, one, linked in BOOK_PAIRS for pair in ((a, b), (b, a))]


# A name written against its edition or its number, with no space between them. As
# `BOOK_PAIRS`, but the two sides are titles, and there is no linked case.
ATTACHED_PAIRS = [
    ("三体：黒暗森林（新装版）", "三体：死神永生（新装版）", False),
    ("三体：黒暗森林（新版）", "三体：死神永生（新版）", False),
    ("三体：黒暗森林", "三体：死神永生（新装版）", False),
    ("三体：黒暗森林（第3版）", "三体：死神永生（第3版）", False),
    ("三体：自費出版", "三体：海賊版", False),
    ("神探：1月物語", "神探：1日旅程", False),
    ("三体：1黑暗森林", "三体：1死神永生", False),
    ("三体：黒暗森林", "三体：黒暗森林（新装版）", True),
    ("三体：黒暗森林（完全版）", "三体：黒暗森林（新装版）", True),
    ("三体：1黑暗森林", "三体: 1 黑暗森林", True),
]


# Editions that stand behind a name with no space, in Japanese and Chinese writing
HAN_EDITIONS = (
    "限定版 特装版 豪華版 豪华版 普及版 記念版 紀念版 纪念版 増補版 增補版 增补版 增訂版 增订版 "
    "精装版 精裝版 愛藏版 爱藏版 决定版 珍藏本").split()
ATTACHED_PAIRS += [pair for edition in HAN_EDITIONS for pair in (
    ("三体：黒暗森林", f"三体：黒暗森林（{edition}）", True),
    (f"三体：黒暗森林{edition}", f"三体：死神永生{edition}", False))]
# A pin: "ウィキペディア日本語版" is a name, so a language is not taken off
ATTACHED_PAIRS.append(("百科：ウィキペディア", "百科：ウィキペディア日本語版", False))


# A stored subtitle that repeats the main title says nothing. As `BOOK_PAIRS`.
FARM = "Animal Farm"
REPEATED = [
    ((FARM, FARM), (f"{FARM}: A Fairy Story", None), True),
    ((FARM, "ANIMAL FARM!"), (f"{FARM}: A Fairy Story", None), True),
    ((FARM, FARM), (FARM, "A Fairy Story"), True),
    ((f"{FARM}: A Fairy Story", FARM), (FARM, None), True),
    (("The Gunslinger", "The Gunslinger"), ("The Gunslinger: Revised by the Author", None), True),
    (("The Gunslinger", "Gunslinger"), ("Gunslinger: Revised by the Author", None), True),
    (("1984", "1984"), ("1984: A Fable of Power", None), True),
    (("三体", "三体"), ("三体：黒暗森林", None), True),
    # Pins: another book, and a stored subtitle that says more than the main title
    ((f"{FARM}: A Fairy Story", FARM), (f"{FARM}: The Musical", None), False),
    ((FARM, "Animal Farm Revisited"), (f"{FARM}: A Fairy Story", None), False),
    (("Saga: Volume 1", "Saga"), ("Saga: Volume 2", "Saga"), False),
]


def repeated_pairs():
    """The `REPEATED`, each both ways round."""
    return [(*pair, one) for a, b, one in REPEATED for pair in ((a, b), (b, a))]


def attached_pairs():
    """The `ATTACHED_PAIRS`, each both ways round."""
    return [(*pair, one) for a, b, one in ATTACHED_PAIRS for pair in ((a, b), (b, a))]


def _import_keys(book):
    from app.routers.hardcover import _subtitle_key
    return _subtitle_key(*book)


def _words(dropped, stored=None):
    return set(subtitle_text(subtitle_keys(dropped, stored)))


def _same_book(a, b):
    """`same_book` for two (dropped part, stored subtitle); one answer both ways."""
    ours, theirs = subtitle_keys(*a), subtitle_keys(*b)
    answer = same_book(ours, theirs)
    assert same_book(theirs, ours) is answer
    return answer


class TestSubtitleText:
    @pytest.mark.parametrize("subtitle,words", [
        ("The Two Towers", {"two", "towers"}),
        ("The Two Towers, Illustrated Edition", {"two", "towers"}),
        ("The Two Towers (Unabridged)", {"two", "towers"}),
        ("A Novel", set()),
        ("A Novel of the", set()),
        ("A Novel of the Roman Empire", {"novel", "roman", "empire"}),
        ("Illustrated Edition of the Two Towers", {"illustrated", "edition", "two", "towers"}),
        # A number, and a volume word beside one
        ("Volume 1: Romance Dawn", {"romance", "dawn"}),
        ("Book One of the Expanse", {"expanse"}),
        ("Second Book", set()),
        ("Romance Dawn, Volume II", {"romance", "dawn"}),
        ("The Lost Book", {"lost", "book"}),
        ("50th Anniversary Edition", set()),
        ("I Am Gotham", {"am", "gotham"}),
        ("第1巻", set()), ("第一巻", set()), ("上巻", set()), ("巻二", set()), ("後編", set()), ("下", set()),
        ("第1巻 黒暗森林", {"黒暗森林"}), ("黒暗森林第二部", {"黒暗森林"}), ("地下", {"地下"}),
        # Only the edition or the number goes, and the name it is written against stays
        ("黒暗森林（新装版）", {"黒暗森林"}), ("黒暗森林版", {"黒暗森林"}), ("黒暗森林 新装版", {"黒暗森林"}),
        *((edition, set()) for edition in HAN_EDITIONS),
        ("自費出版", {"自費出"}), ("第3版", set()), ("第三版", set()), ("黒暗森林第3版", {"黒暗森林"}),
        ("1月物語", {"月物語"}), ("2001年宇宙の旅", {"年宇宙の旅"}), ("第二部隊", {"隊"}),
        ("1st 2nd 3rd 4th 2e 1er 1ste 2de Fire", {"fire"}), ("007", set()),
    ])
    def test_the_words_that_name_a_book(self, subtitle, words):
        assert _words(subtitle) == _words("", subtitle) == words

    # Typed out, not read from the module: a word that leaves a list fails here.
    @pytest.mark.parametrize("small", [
        "a an the of and in to for from by with on at",
        "der die das den dem des ein eine einer eines und von vom im zu zum zur für",
        "le la les un une du de et en", "il lo gli i uno una di e del della", "el los las y",
        "het een van", "w z i", "и в на",
    ], ids=["en", "de", "fr", "it", "es", "nl", "pl", "ru"])
    def test_small_words_count_nowhere(self, small):
        for word in small.split():
            assert _words(f"Zebra {word} Lion") == {"zebra", "lion"}, word

    @pytest.mark.parametrize("decoration", [
        "novel novella memoir thriller edition editions unabridged abridged illustrated annotated "
        "revised updated expanded complete deluxe special collector's limited anniversary paperback "
        "hardcover international bestselling bestseller",
        "Roman Kriminalroman Krimi Ausgabe Auflage ungekürzt ungekürzte Taschenbuch "
        "Jubiläumsausgabe Taschenbuchausgabe Neuauflage",
        "récit intégrale poche", "romanzo edizione", "editie uitgave", "powieść wydanie",
        "роман издание", "完全版 新装版 愛蔵版 決定版 改訂版 修订版 修訂版 典藏版 珍藏版 新版 文庫版 版",
    ], ids=["en", "de", "fr", "it", "nl", "pl", "ru", "cjk"])
    def test_an_edition_or_a_kind_of_book_counts_only_before_other_words(self, decoration):
        for word in decoration.split():
            assert _words(f"Zebra {word}") == {"zebra"}, word
            assert _words(f"Zebra {word} Lion") == {"zebra", title_key(word), "lion"}, word

    @pytest.mark.parametrize("word", ["Boxed", "Set", "Box", "Trilogy", "Collection", "Omnibus"])
    def test_a_box_is_no_decoration(self, word):
        assert _words(f"The {word}") == {word.lower()}

    def test_neither_field_hides_the_other(self):
        assert _words("The Two Towers", "Being the Second Part") == {"two", "towers", "being"}
        assert _words("Volume 1", "Fire") == {"fire"}


class TestSameBook:
    def test_the_table_is_whole(self):
        assert len(BOOK_PAIRS) == 80
        assert [one for *_, one, _linked in BOOK_PAIRS].count(True) == 44
        assert [linked for *_, linked in BOOK_PAIRS].count(True) == 18

    @pytest.mark.parametrize("a,b,one_book,_linked", BOOK_PAIRS)
    def test_every_row(self, a, b, one_book, _linked):
        ours, theirs = _import_keys(a), _import_keys(b)
        assert (same_book(ours, theirs) is not False) is one_book
        assert same_book(theirs, ours) is same_book(ours, theirs)

    @pytest.mark.parametrize("a,b,one_book", VOLUME_PAIRS)
    def test_every_volume_row_keeps_its_answer(self, a, b, one_book):
        """A pin. A row may go from True to None, and still match."""
        assert (same_book(_import_keys(a), _import_keys(b)) is not False) is one_book

    @pytest.mark.parametrize("start", ["", "The Story Goes On, "])
    def test_every_way_to_write_a_volume_keeps_two_apart(self, start):
        """A pin: what `same_volume` keeps apart stays apart."""
        for a, b in DIFFERENT:
            numbers = [key_numbers(title_key(t)) for t in (a, b)]
            if all(numbers) and numbers[0] != numbers[1]:
                assert _same_book((start + a, None), (start + b, None)) is False, (a, b)

    @pytest.mark.parametrize("a,b,expected", [
        # equal words, or none: what the numbers say
        (("The Two Towers", None), ("", "Two Towers"), True),
        (("A Novel", None), ("Deluxe Edition", None), True),
        (("A Novel", None), ("50th Anniversary Edition", None), None),
        (("", None), ("", None), True),
        # one is part of the other
        (("", None), ("The Two Towers", None), None),
        (("The Two Towers", None), ("The Two Towers", "Being the Second Part"), None),
        # each has a word the other lacks
        (("The Two Towers", None), ("The Return of the King", None), False),
        (("The Roman Empire", None), ("The Greek Empire", None), False),
        (("Volume 1", "Fire"), ("Volume 1", "Ice"), False),
        (("Boxed Set", None), ("The Two Towers", None), False),
        (("The Complete Trilogy", None), ("The Two Towers", None), False),
        # the same words, another volume
        (("Fire, Volume 1", None), ("Fire, Volume 2", None), False),
    ])
    def test_the_words_decide_after_the_numbers(self, a, b, expected):
        assert _same_book(a, b) is expected

    def test_a_subtitle_may_be_split_over_both_fields(self):
        assert _same_book(("Thrawn: Alliances", None), ("Thrawn", "Alliances")) is True
        assert _same_book(("Thrawn", "Alliances"), ("Thrawn", "Treason")) is False


class TestNoOtherFits:
    FELLOWSHIP, TOWERS, BARE = (
        subtitle_keys(s, None) for s in ("The Fellowship of the Ring", "The Two Towers", ""))
    BEING = subtitle_keys("The Two Towers", "Being the Second Part of The Lord of the Rings")

    def _both(self, a, b, known):
        answer = no_other_fits(a, b, known)
        assert no_other_fits(b, a, known) is answer
        return answer

    def test_a_bare_name_is_not_placed_among_two_books(self):
        assert self._both(self.BARE, self.TOWERS, [self.TOWERS, self.FELLOWSHIP]) is False
        assert self._both(self.BARE, self.TOWERS, [self.TOWERS, self.BARE]) is True

    def test_a_longer_subtitle_still_meets_its_book(self):
        assert self._both(self.TOWERS, self.BEING,
                          [self.FELLOWSHIP, self.TOWERS, self.BEING, self.BARE]) is True

    def test_two_books_of_equal_words_are_always_one(self):
        assert self._both(self.TOWERS, self.TOWERS, [self.FELLOWSHIP, self.BEING]) is True

    def test_only_books_with_the_same_numbers_count(self):
        one, dawn, clown, ice = (subtitle_keys(s, None) for s in (
            "Vol. 1", "Vol. 1: Romance Dawn", "Vol. 2: Buggy the Clown", "Vol. 1: Ice"))
        assert self._both(one, dawn, [one, dawn, clown]) is True
        assert self._both(one, dawn, [one, dawn, ice]) is False

    def test_a_second_volume_still_refuses(self):
        """A pin of `not_among_volumes`."""
        two, three = (subtitle_keys(f"The Graphic Edition, Volume {n}", None) for n in (2, 3))
        assert self._both(self.BARE, two, [three]) is False


# --- is a search answer the item's book? ----------------------------------------------

# (the item's fullest title, the answer's, one book?). True and None are used for a
# synopsis, None only when no answer is a yes.
ONE_BOOK_OR_NOT = [
    # One book.
    ("Dune", "Dune", True),
    ("The Hobbit", "Hobbit", True),
    ("The Hobbit", "The Hobbit, or There and Back Again", None),
    ("The Hobbit", "The Hobbit: There and Back Again", None),
    ("Moby-Dick; or, The Whale", "Moby Dick", None),
    ("Sapiens", "Sapiens: A Brief History of Humankind", None),
    ("1984", "Nineteen Eighty-Four", True),
    ("Around the World in 80 Days", "Around the World in Eighty Days", True),
    ("Dune (Dune Chronicles, #1)", "Dune", None),
    ("Dune: A Novel", "Dune", True),
    ("Dune: A Novel", "Dune: Deluxe Edition", True),
    ("Dune Deluxe Edition", "Dune", True),
    ("Dune (Unabridged)", "Dune", True),
    ("Project Hail Mary: A Novel", "Project Hail Mary", True),
    ("The Lord of the Rings: The Two Towers", "The Two Towers", True),
    ("Mistborn: The Final Empire", "The Final Empire", True),
    ("Mistborn: The Final Empire", "Mistborn", None),
    ("The Two Towers (The Lord of the Rings, #2)", "The Two Towers", None),
    ("The Two Towers: The Lord of the Rings, Book 2", "The Two Towers", None),
    ("Harry Potter and the Chamber of Secrets, Book 2",
     "Harry Potter and the Chamber of Secrets", None),
    ("Guards! Guards!", "Guards! Guards!: A Discworld Novel", None),
    ("Guards! Guards!: Discworld, Book 8", "Guards! Guards!", None),
    ("The Fellowship of teh Ring", "The Fellowship of the Ring", None),
    ("Foundation (Foundation, #1)", "Foundation", None),
    ("Eragon, Book 1", "Eragon", None),
    ("One Piece, Vol. 1", "One Piece, Volume 1", True),
    ("Quiet", "Quiet: The Power of Introverts in a World That Can't Stop Talking", None),
    ("Der Prozess", "Der Prozeß", True),
    ("Die Verwandlung: Erzählung", "Die Verwandlung", None),
    ("Война и мир", "ВОЙНА И МИР", True),
    ("Мастер и Маргарита: Роман", "Мастер и Маргарита", True),
    ("Чёрный обелиск", "Черный обелиск", True),
    ("三体", "三体", True),
    ("ノルウェイの森 上巻", "ノルウェイの森 上", True),
    ("الأيام", "الأيّام", True),
    ("Οδύσσεια", "ΟΔΥΣΣΕΙΑ", True),
    ("गोदान", "गोदान!", True),
    # A number in the main title, and another one in an edition.
    ("Fahrenheit 451", "Fahrenheit 451: 60th Anniversary Edition", None),
    ("Catch-22", "Catch-22: 50th Anniversary Edition", None),
    # One book that is refused, a known cost. Only its ISBN or another name in the
    # answer proves it (`synopsis.usable_answers`). Do not "correct" these.
    ("L'Étranger", "The Stranger", False),
    ("Война и мир", "Voina i mir", False),
    ("三体", "The Three-Body Problem", False),
    ("Harry Potter and the Sorcerer's Stone", "Harry Potter and the Philosopher's Stone", False),
    ("Der Prozeß", "The Trial", False),
    ("Il nome della rosa", "The Name of the Rose", False),
    ("Outliers: The Story of Success", "Outliers: Why Some People Succeed and Some Don't", False),
    ("The Complete Sherlock Holmes", "Sherlock Holmes: The Complete Novels and Stories", False),
    ("One Piece, Vol. 1", "One Piece: Vol. 1: Romance Dawn", False),
    # The same words in another order, or one of them twice.
    ("Fire and Blood", "Blood and Fire", None),
    ("Guards! Guards!", "Guards", None),
    # Two books that may be taken for one, a known limit. Do not "correct" these.
    ("Alien", "Aliens", None),
    ("A Brief History of Time", "A Briefer History of Time", None),
    ("The Lord of the Rings: The Two Towers", "The Lord of the Rings", None),
    ("Dune: House Atreides", "Dune", None),
    ("Thrawn: Alliances", "Thrawn", None),
    # Two books.
    ("Dune", "Dune Messiah", False),
    ("Dune", "Children of Dune", False),
    ("Dune", "The Dosadi Experiment", False),
    ("Dune: House Atreides", "Dune: House Harkonnen", False),
    ("Foundation", "Foundation and Empire", False),
    ("The Hobbit", "The Silmarillion", False),
    ("Emma", "Persuasion", False),
    ("It", "Carrie", False),
    ("It", "The Stand", False),
    ("The Shining", "The Stand", False),
    ("Harry Potter and the Chamber of Secrets", "Harry Potter and the Goblet of Fire", False),
    ("The Two Towers", "The Lord of the Rings: The Return of the King", False),
    ("The Two Towers", "The Lord of the Rings", False),
    ("The Lord of the Rings: The Two Towers", "The Fellowship of the Ring", False),
    ("Sapiens: A Brief History of Humankind", "Homo Deus: A Brief History of Tomorrow", False),
    ("Sapiens: A Brief History of Humankind", "Sapiens: A Graphic History", False),
    ("1984", "Animal Farm", False),
    ("1984", "Homage to Catalonia", False),
    ("300", "Sin City", False),
    ("Eragon, Book 1", "Eragon, Book 2", False),
    ("One Piece, Vol. 1", "One Piece, Vol. 2", False),
    ("One Piece 1", "One Piece 2", False),
    ("The Walking Dead Volume 1", "The Walking Dead Volume 2", False),
    ("Saga: Volume One", "Saga: Volume Two", False),
    ("Saga: Volume 1", "Saga: Volume 1 Part 2", False),
    ("Ready Player One", "Ready Player Two", False),
    ("Collected Stories", "Collected Poems", False),
    ("The Complete Sherlock Holmes", "The Return of Sherlock Holmes", False),
    ("Die Verwandlung", "In der Strafkolonie", False),
    ("Der Herr der Ringe: Die zwei Türme", "Der Herr der Ringe: Die Gefährten", False),
    ("L'Étranger", "La Peste", False),
    ("Les Misérables: Tome 1", "Les Misérables: Tome 2", False),
    ("Идиот", "Бесы", False),
    ("Война и мир", "Анна Каренина", False),
    ("Идиот 1", "Война 1", False),
    ("Мёртвые души. Том 1", "Мёртвые души. Том 2", False),
    ("Метро 2033", "Метро 2034", False),
    ("ワンピース 1", "ワンピース 2", False),
    ("ワンピース 1", "ワンピース パーティー 1", False),
    ("ノルウェイの森 上", "ノルウェイの森 下", False),
    ("ノルウェイの森", "海辺のカフカ", False),
    ("三体", "流浪地球", False),
    ("三体", "三体 II 黑暗森林", False),
    ("三体: 黒暗森林", "三体: 死神永生", False),
    ("채식주의자", "소년이 온다", False),
    ("الأيام", "دعاء الكروان", False),
    ("Ιλιάδα", "Οδύσσεια", False),
    ("गोदान", "गबन", False),
]

EYE, WHEEL = "The Eye of the World", "The Wheel of Time"
# A subtitle that only gives the place in the series: (volume 1, volume 2, seen as
# such without the series name?).
PLACES = [
    ("Book 1 of The Wheel of Time", "Book 2 of The Wheel of Time", True),
    ("Book One of The Wheel of Time", "Book Two of The Wheel of Time", True),
    ("First Book of The Wheel of Time", "Second Book of The Wheel of Time", True),
    ("Vol. 1 of The Wheel of Time", "Vol. 2 of The Wheel of Time", True),
    ("Band 1 aus The Wheel of Time", "Band 2 aus The Wheel of Time", True),
    ("The Wheel of Time, Book 1", "The Wheel of Time, Book 2", False),
    ("The Wheel of Time #1", "The Wheel of Time #2", False),
    ("Wheel of Time 1", "Wheel of Time 2", False),
    ("Book 1, The Wheel of Time", "Book 2, The Wheel of Time", False),
    ("#1 in the Wheel of Time", "#2 in the Wheel of Time", False),
]


def _one_book(ours, found, series=None):
    """`names_one_book`, which answers the same both ways round."""
    answer = names_one_book(ours, found, series)
    assert names_one_book(found, ours, series) is answer
    return answer


def test_a_volume_in_both_fields_of_a_record_is_one_volume():
    for subtitle in (None, "Volume 1", "Volume One"):
        assert record_names_another_volume("Saga: Volume 1, Part 2", "Saga: Volume 1", subtitle) is False
    assert record_names_another_volume("Saga: Volume 2, Part 1", "Saga: Volume 1", "Volume 1") is True


@pytest.mark.parametrize("title,series,plain", [
    ("Dune", None, "Dune"), ("Dune (Unabridged)", None, "Dune"), ("Dune [Kindle Edition]", None, "Dune"),
    ("Dune (Second Edition)", None, "Dune"), ("Dune (50th Anniversary Edition) (Unabridged)", None, "Dune"),
    ("Dune (Unabridged): A Novel", None, "Dune: A Novel"), ("三体：黒暗森林（新装版）", None, "三体: 黒暗森林"),
    ("Dune (Dune Chronicles, #1)", "Dune Chronicles", "Dune: (Dune Chronicles, #1)"),
    ("Dune (Dune Chronicles: Book 1): A Novel", "Dune Chronicles", "Dune: A Novel (Dune Chronicles: Book 1)"),
    *((f"Dune ({text})", None, "Dune") for text in (
        "Mass Market Paperback", "Mass-Market Paperback", "Large Print", "Large Print Edition",
        "Trade Paperback", "Movie Tie-In", "TV Tie In Edition", "Signed", "Signed Copy")),
    # These stay: a volume, a number alone, other words, another series, nothing before it.
    *((title, "Dune Chronicles", title) for title in (
        "Dune (Volume 2)", "Dune (2)", "Dune (Novel 2)", "Dune (1965)", "Dune (The Graphic Novel)",
        "Dune (Edited)", "Dune (The)", "Dune (Mass)", "Dune (Print)", "Dune (Movie)", "Dune ()",
        "Dune (Dune Chronicles)", "Dune (Foundation, #1)",
        "Dune (Edition 2, Volume 3)", "(Unabridged)", "(Unabridged) Dune", "???")),
])
def test_what_a_bracket_at_the_end_adds(title, series, plain):
    assert plain_title(title, series) == plain
    assert plain_title(plain, series) == plain


class TestNamesOneBook:
    @pytest.mark.parametrize("ours,found,answer", ONE_BOOK_OR_NOT)
    def test_every_row(self, ours, found, answer):
        assert _one_book(ours, found) is answer

    @pytest.mark.parametrize("title", ["", " ", "???", "★"])
    def test_a_title_without_a_letter_or_digit_is_no_book(self, title):
        for other in ("Dune", "", "???", "Dune: ???", title):
            assert _one_book(title, other) is False

    def test_a_subtitle_of_small_words_is_not_the_title(self):
        """ "Dune: A Novel" is not the book called "A Novel"."""
        assert _one_book("Dune: A Novel", "A Novel") is False

    @pytest.mark.parametrize("series", [None, WHEEL], ids=["no-series", "series"])
    @pytest.mark.parametrize("one,two,seen", PLACES)
    def test_a_subtitle_that_only_gives_the_place_in_a_series(self, one, two, seen, series):
        ours = f"{EYE}: {one}"
        assert _one_book(ours, EYE, series) is None
        assert _one_book(ours, ours, series) is True
        assert _one_book(ours, f"{EYE}: {two}", series) is False
        assert _one_book(ours, "The Great Hunt", series) is False
        assert _one_book(ours, f"The Great Hunt: {two}", series) is False
        assert place_keys(one, series)[0] == "" or not (seen or series)
        if seen or series:
            assert _one_book(ours, f"{EYE}: A Novel", series) is None

    @pytest.mark.parametrize("series", [None, WHEEL], ids=["no-series", "series"])
    def test_a_place_in_a_series_is_not_a_title(self, series):
        place = "Book 1 of The Wheel of Time"
        assert _one_book(f"{EYE}: {place}", place, series) is False
        assert _one_book(f"{WHEEL}: {EYE}", EYE, series) is True

    def test_the_series_may_hold_a_number(self):
        assert place_keys("The 39 Clues, Book 1", "The 39 Clues") == ("", "book 1")

    @pytest.mark.parametrize("subtitle", [
        "Volume 1: Fire and Blood", "Volume 1 The Beginning", "Volume One", "A Novel", "",
        "Fire and Blood", "Volume 1 of Capital, Part 2", "Book 1, The Wheel of Time",
    ])
    def test_what_is_no_such_phrase(self, subtitle):
        assert place_keys(subtitle) == subtitle_keys(subtitle, None)
        assert place_keys(subtitle, "Saga") == subtitle_keys(subtitle, None)

    def test_a_second_volume_behind_the_phrase_is_read(self):
        assert _one_book("Marx: Volume 1 of Capital, Part 1",
                         "Marx: Volume 1 of Capital, Part 2") is False

    def test_a_volume_that_is_no_such_phrase_still_refuses(self):
        assert another_of_the_series("Saga: Volume 1", "Saga: A Novel")
        assert another_of_the_series("Saga: A Novel", "Saga: Volume 1")
        assert _one_book("Saga: Volume 1", "Saga: A Novel") is not True


CHRONICLES = "Dune Chronicles"
JAPANESE = "三体"


class TestOnlyTheFirstTitleGoesOn:
    @pytest.mark.parametrize("a,b,series", [
        ("Dune: House Atreides", "Dune", None),
        ("Dune: House Atreides", "Dune", CHRONICLES),
        ("Dune: House Atreides", "Dune: A Novel", "Dune"),
        ("Dune: House Atreides, Deluxe Edition", "Dune", None),
        ("Outliers: The Story of Success", "Outliers", None),
        ("One Piece: Volume Two: Buggy the Clown", "One Piece: Volume Two", "One Piece"),
        ("The Bad Beginning: Book the First: Orphans", "The Bad Beginning", None),
        ("三体: 黒暗森林", JAPANESE, JAPANESE),
        ("三体：黒暗森林（新装版）", JAPANESE, JAPANESE),
        ("三体: 1月物語", JAPANESE, JAPANESE),
        # Without its series, a phrase with no linking word is not seen as a place.
        ("Dune: Dune Chronicles, Book 1", "Dune", None),
        ("Dune: House Atreides, Second Edition", "Dune", CHRONICLES),
        ("Dune: Second Edition, House Atreides", "Dune", CHRONICLES),
        ("Dune: House Atreides", "Dune: Second Edition", CHRONICLES),
        ("Dune: Book the First, House Atreides", "Dune", CHRONICLES),
        ("Dune: The Second Foundation", "Dune", CHRONICLES),
        ("Dune (House Atreides)", "Dune", None),
        ("Dune (House Atreides)", "Dune", CHRONICLES),
        ("Dune [House Atreides]", "Dune", None),
        ("Dune (House Atreides) (Deluxe Edition)", "Dune", None),
        ("Dune (House Atreides)", "Dune: A Novel", None),
        ("Dune (House Atreides)", "Dune (Hardcover)", None),
        ("三体（黒暗森林）", JAPANESE, JAPANESE),
    ])
    def test_a_book_is_named_behind_it(self, a, b, series):
        assert only_first_goes_on(a, b, series) is True
        assert only_first_goes_on(b, a, series) is False
        assert only_first_goes_on(a, a, series) is False

    @pytest.mark.parametrize("a,b,series", [
        ("Dune", "Dune", None),
        ("Dune: Deluxe Edition", "Dune", None),
        ("Dune: A Novel", "Dune", None),
        ("Dune: Unabridged", "Dune", None),
        ("Dune: Dune Chronicles, Book 1", "Dune", CHRONICLES),
        ("Dune: Book 1 of the Dune Chronicles", "Dune", None),
        ("Saga: Volume Two", "Saga", "Saga"),
        ("三体: 新装版", JAPANESE, JAPANESE),
        ("三体: 第2巻", JAPANESE, JAPANESE),
        ("Dune: House Atreides", "Dune: House Harkonnen", None),
        ("Mistborn: Book the First", "Mistborn", "Mistborn"),
        ("Mistborn: Book the 1st", "Mistborn", None),
        ("Mistborn: Part the Second", "Mistborn", None),
        ("Mistborn: Volume the Twelfth", "Mistborn", None),
        ("Mistborn: Book the First: Deluxe Edition", "Mistborn", None),
        ("Mistborn: A Novel, Book the First", "Mistborn", None),
        ("Dune: Second Edition", "Dune", CHRONICLES),
        ("Dune: Third Edition", "Dune", None),
        ("Dune: Tenth Anniversary Edition", "Dune", None),
        ("Dune: Dune Chronicles, Book the First", "Dune", CHRONICLES),
        ("Dune: Book the First of the Dune Chronicles", "Dune", CHRONICLES),
        ("Dune (Hardcover)", "Dune", CHRONICLES),
        ("Dune (Paperback)", "Dune", CHRONICLES),
        ("Dune (Deluxe Edition)", "Dune", CHRONICLES),
        ("Dune (2nd ed.)", "Dune", CHRONICLES),
        ("Dune (2. Aufl.)", "Dune", CHRONICLES),
        ("Dune (Second Edition)", "Dune", CHRONICLES),
        ("Dune (Illustrated)", "Dune", CHRONICLES),
        ("Dune (Taschenbuch)", "Dune", CHRONICLES),
        ("Dune (2. Auflage)", "Dune", CHRONICLES),
        ("Dune (édition intégrale)", "Dune", CHRONICLES),
        ("三体（新装版）", JAPANESE, JAPANESE),
        ("Dune (Dune Chronicles, Book 1)", "Dune", CHRONICLES),
        ("Dune (Book 1)", "Dune", CHRONICLES),
        ("Dune (House Atreides)", "Dune: House Atreides", None),
    ])
    def test_no_book_is_named_behind_it(self, a, b, series):
        assert only_first_goes_on(a, b, series) is False
        assert only_first_goes_on(b, a, series) is False

    @pytest.mark.parametrize("start", ["", LONG], ids=["plain", "long"])
    @pytest.mark.parametrize("a,b", [
        pair for pair in VOLUMES_IN_WORDS if ": " in pair[0] and "Graphic" not in pair[0]])
    def test_a_volume_in_words_names_no_book(self, start, a, b):
        """G302. The bare title is the one that sees a volume word left behind."""
        for title in (a, b):
            assert only_first_goes_on(start + title, start + a.split(": ")[0]) is False


@pytest.mark.parametrize("a,b,one", [
    ("One Piece: Volume Two: Buggy the Clown", "One Piece: Volume Two", True),
    ("One Piece: Volume 2: Buggy the Clown", "One Piece: Volume Two", True),
    ("One Piece: Book the Second: Buggy the Clown", "One Piece: Volume Two", True),
    ("One Piece: Volume Two: Buggy the Clown", "One Piece: One Piece, Vol. 2", True),
    ("One Piece: Volume Two: Buggy the Clown", "One Piece: Volume Three", False),
    ("One Piece: Volume Two: Buggy the Clown", "One Piece", False),
    ("One Piece: Buggy the Clown", "One Piece", False),
    ("One Piece: Buggy the Clown, 2nd Edition", "One Piece: 2nd Edition", False),
    ("One Piece: Buggy, 50th Anniversary Edition", "One Piece: 50th Anniversary Edition", False),
    ("One Piece: Volume Two: Buggy the Clown", "One Piece: 2nd Edition", False),
])
def test_whether_two_titles_name_one_volume(a, b, one):
    assert name_one_volume(a, b, "One Piece") is one
    assert name_one_volume(b, a, "One Piece") is one


@pytest.mark.parametrize("start", ["", LONG], ids=["plain", "long"])
@pytest.mark.parametrize("a,b", [pair for pair in VOLUMES_IN_WORDS if ": " in pair[0]])
def test_two_volumes_in_words_are_not_one(start, a, b):
    """G302, through the guard itself."""
    assert name_one_volume(start + a, start + a) is True
    assert name_one_volume(start + a, start + b) is False
    assert name_one_volume(start + b, start + a) is False


@pytest.mark.parametrize("title,series,alike", [
    ("Dune", "Dune", True),
    ("Dune", CHRONICLES, True),
    ("Dune", "The Dune Chronicles", True),
    ("The Hobbit", "Hobbit", True),
    ("Dune: A Novel", "Dune", True),
    (JAPANESE, JAPANESE, True),
    ("Dune", "Dunefall", False),
    ("Dune Messiah", "Dune", False),
    ("Dune", "Chronicles of Dune", False),
    ("Dune", None, False),
    ("Dune", "", False),
    ("???", "???", False),
    ("???", None, False),
])
def test_whether_a_book_is_named_like_its_series(title, series, alike):
    assert named_like_its_series(title, series) is alike


@pytest.mark.parametrize("a,b,another", [
    ("ワンピース 1", "ワンピース 2", True),
    ("One Piece, Vol. 1", "One Piece, Volume 2", True),
    ("Метро 2033", "Метро 2034", True),
    ("Capital: Volume One Part Two", "Capital: Volume Two Part One", True),
    ("Catch-22", "Catch-22: 50th Anniversary Edition", False),
    ("One Piece 1", "One Piece 1", False),
    ("One Piece", "One Piece 2", False),
    ("One Piece 1", "Naruto 2", False),
    ("1984", "2001", False),  # no words to compare
    ("", "", False),
])
def test_the_same_words_with_another_number(a, b, another):
    assert another_number(a, b) is another
    assert another_number(b, a) is another


@pytest.mark.parametrize("a,b,differ", [
    ("Saga: Volume One", "Saga: Volume Two", True),
    ("三体: 上巻", "三体: 下巻", True),
    ("Die Zwerge: Band 1", "Die Zwerge: Band 2", True),
    ("Мёртвые души: Том 1", "Мёртвые души: Том 2", True),
    ("Saga: Part Two", "Saga: Volume 1", True),
    ("Saga: Volume One", "Saga: Volume One", False),
    ("The Eye of the World", "The Eye of the World: Book One of The Wheel of Time", False),
    ("Fahrenheit 451", "Fahrenheit 451: Book 2 of the Classics", False),
    ("1984", "1984: 50th Anniversary Edition", False),
    ("Outliers: The Story of Success", "Outliers: Why Some People Succeed", False),
    ("Dune: House Atreides", "Dune: House Harkonnen", False),
    ("Saga: Volume 1", "Saga: Volume 1 Part 2", False),
])
def test_whether_two_titles_name_different_volumes(a, b, differ):
    assert volumes_differ(a, b) is differ
    assert volumes_differ(b, a) is differ


# A subtitle colon with no space, in each form: (title, with the space).
COLONS = [
    ("三体：第1巻", "三体: 第1巻"), ("三体:第1巻", "三体: 第1巻"),
    ("三体： 第1巻", "三体: 第1巻"), ("三体:\u3000第1巻", "三体: 第1巻"),
    ("三体：\u3000第1巻", "三体: 第1巻"), ("ガンダム：閃光", "ガンダム: 閃光"),
    ("채식주의자：소설", "채식주의자: 소설"),
    ("ｶﾞﾝﾀﾞﾑ：第1巻", "ｶﾞﾝﾀﾞﾑ: 第1巻"), ("三体：黒暗：森林", "三体: 黒暗: 森林"),
]
NO_SUBTITLE = ["Re：ゼロから始める異世界生活", "12：30", "3：10 to Yuma", "三体：", "三体： "]


@pytest.mark.parametrize("title,spaced", [
    *COLONS, *((title, title) for title in NO_SUBTITLE), ("Saga： Volume 1", "Saga： Volume 1"),
    ("三体: 第1巻", "三体: 第1巻"), ("", ""),
])
def test_a_colon_after_a_chinese_or_japanese_character_gets_a_space(title, spaced):
    assert spaced_colon(title) == spaced


@pytest.mark.parametrize("a,b,more", [
    (("The Two Towers", None), ("", None), True),
    (("The Graphic Edition, Volume 2", None), ("The Graphic Edition", None), True),
    (("Part One", "Volume 1"), ("Part One", None), True),
    (("", None), ("", None), False),
    (("A Novel", None), ("", None), False),
    (("Volume 1", None), ("Vol. 1", None), False),
])
def test_which_of_two_books_says_more(a, b, more):
    ours, theirs = subtitle_keys(*a), subtitle_keys(*b)
    assert says_more(ours, theirs) is more
    assert says_more(theirs, ours) is False


# --- numbers written as words -----------------------------------------------------

# For each row of the two tables: a volume word an ordinal and a cardinal follow.
NOUN_OF_ROW = ("Book", "Band", "Tome", "Libro", "Deel", "Tom", "Том")


def _forms(rows):
    """(volume word, number word, number) for every word of `rows`."""
    return [(noun, word, str(number)) for noun, row in zip(NOUN_OF_ROW, rows, strict=True)
            for number, forms in enumerate(row.split(), start=1) for word in forms.split("/")]


def _numbers(title):
    return key_numbers(title_key(title))


def _han(number):
    """1 to 99 as Chinese and Japanese write it: 十, 十二, 二十, 二十一."""
    digits = "〇一二三四五六七八九"
    tens, units = divmod(number, 10)
    return (((digits[tens] if tens > 1 else "") + "十") if tens else "") + (
        digits[units] if units else "")


# The words as they are printed, typed out by number: (cardinals, ordinals), each
# English, German, French, Italian, Dutch, Polish, Russian. Not built from the tables,
# so that a word under the wrong number there fails here.
PRINTED = {
    "1": ("one eins un uno een jeden один",
          "first erste erster erstes ersten premier première primo prima eerste "
          "pierwszy pierwsza первый первая"),
    "2": ("two zwei deux due twee dwa два",
          "second zweite zweiter zweites zweiten deuxième second seconde secondo seconda tweede "
          "drugi druga второй вторая"),
    "3": ("three drei trois tre drie trzy три",
          "third dritte dritter drittes dritten troisième terzo terza derde "
          "trzeci trzecia третий третья"),
    "4": ("four vier quatre quattro vier cztery четыре",
          "fourth vierte vierter viertes vierten quatrième quarto quarta vierde "
          "czwarty czwarta четвёртый четвёртая"),
    "5": ("five fünf cinq cinque vijf pięć пять",
          "fifth fünfte fünfter fünftes fünften cinquième quinto quinta vijfde "
          "piąty piąta пятый пятая"),
    "6": ("six sechs six sei zes sześć шесть",
          "sixth sechste sechster sechstes sechsten sixième sesto sesta zesde "
          "szósty szósta шестой шестая"),
    "7": ("seven sieben sept sette zeven siedem семь",
          "seventh siebte siebter siebtes siebten septième settimo settima zevende "
          "siódmy siódma седьмой седьмая"),
    "8": ("eight acht huit otto acht osiem восемь",
          "eighth achte achter achtes achten huitième ottavo ottava achtste "
          "ósmy ósma восьмой восьмая"),
    "9": ("nine neun neuf nove negen dziewięć девять",
          "ninth neunte neunter neuntes neunten neuvième nono nona negende "
          "dziewiąty dziewiąta девятый девятая"),
    "10": ("ten zehn dix dieci tien dziesięć десять",
           "tenth zehnte zehnter zehntes zehnten dixième decimo decima tiende "
           "dziesiąty dziesiąta десятый десятая"),
    "11": ("eleven elf onze undici elf jedenaście одиннадцать",
           "eleventh elfte elfter elftes elften onzième undicesimo undicesima elfde "
           "jedenasty jedenasta одиннадцатый одиннадцатая"),
    "12": ("twelve zwölf douze dodici twaalf dwanaście двенадцать",
           "twelfth zwölfte zwölfter zwölftes zwölften douzième dodicesimo dodicesima twaalfde "
           "dwunasty dwunasta двенадцатый двенадцатая"),
}


class TestNumbersInWords:
    @pytest.mark.parametrize("number", PRINTED)
    def test_the_printed_words(self, number):
        cardinals, ordinals = (words.split() for words in PRINTED[number])
        for word in cardinals + ordinals:
            assert _numbers(f"Saga: Volume {word}") == [number], word
        for word in ordinals:
            assert _numbers(f"Saga: {word} Volume") == [number], word
        for word in cardinals:
            assert _numbers(f"Saga: {word} Volume Edition") == [], word

    @pytest.mark.parametrize("rows,at", [(_CARDINAL_ROWS, 0), (_ORDINAL_ROWS, 1)],
                             ids=["cardinals", "ordinals"])
    def test_every_word_of_the_tables_is_among_the_printed_ones(self, rows, at):
        printed = {title_key(word) for words in PRINTED.values() for word in words[at].split()}
        assert printed == {word for _noun, word, _number in _forms(rows)}

    @pytest.mark.parametrize("rows", [_CARDINAL_ROWS, _ORDINAL_ROWS], ids=["cardinals", "ordinals"])
    def test_a_number_word_after_a_volume_word(self, rows):
        for noun, word, number in _forms(rows):
            assert _numbers(f"Saga: {noun} {word}") == [number], (noun, word)

    def test_an_ordinal_before_a_volume_word(self):
        for noun, word, number in _forms(_ORDINAL_ROWS):
            assert _numbers(f"Saga: {word} {noun}") == [number], (word, noun)

    @pytest.mark.parametrize("noun", [
        "volume", "vol", "book", "part", "band", "buch", "teil", "tome", "livre", "partie",
        "libro", "parte", "deel", "boek", "tom", "księga", "część", "том", "книга", "часть",
    ])
    def test_every_volume_word(self, noun):
        assert _numbers(f"Saga: {noun} two") == _numbers(f"Saga: second {noun}") == ["2"]

    def test_the_tables_are_whole(self):
        """Read from the rows: in the finished tables a second value would be hidden."""
        rows = _CARDINAL_ROWS + _ORDINAL_ROWS
        assert len(rows) == 14
        assert all(len(row.split()) == 12 for row in rows)
        values = {}
        for _noun, word, number in _forms(_CARDINAL_ROWS) + _forms(_ORDINAL_ROWS):
            assert title_key(word) == word
            assert values.setdefault(word, number) == number, word
        assert len(values) == 238

    @pytest.mark.parametrize("title,numbers", [
        ("ZWÖLFTER BAND", ["12"]),
        ("Fünfter Teil", ["5"]),
        ("Deuxième partie", ["2"]),
        ("Część dziewiąta", ["9"]),
        ("Księga szósta", ["6"]),
        ("КНИГА ЧЕТВЁРТАЯ", ["4"]),
        ("Volume One Part Two", ["1", "2"]),
        ("Volume Two Part One", ["2", "1"]),
        ("Volume 3, Part Two", ["3", "2"]),
        ("Book the First", ["1"]),
        ("The Bad Beginning: Book the Twelfth", ["12"]),
        ("First, the Dead Book Two", ["2"]),
        ("The Jungle Book (Second Edition)", ["2"]),
    ])
    def test_as_a_title_prints_them(self, title, numbers):
        assert _numbers(title) == numbers

    def test_a_word_a_digit_and_a_roman_numeral_are_one_number(self):
        assert _numbers("Book One") == _numbers("Book 1") == _numbers("Book I") == ["1"]

    @pytest.mark.parametrize("title", [
        # A cardinal before a volume word is a count
        "Three Book Collection", "One Volume Edition", "One Part Woman",
        # Above twelve
        "Volume Thirteen", "Volume Twenty",
        # No volume word beside the number
        "First the Good Book Club", "Book the One", "The Book of Two Ways", "The Sign of the Four",
        "One Hundred Years of Solitude", "Second Foundation", "Ready Player One", "World War One",
    ])
    def test_not_a_volume(self, title):
        assert _numbers(title) == []


class TestChineseAndJapaneseVolumes:
    def test_every_number_to_ninety_nine(self):
        for number in range(1, 100):
            assert _numbers(f"三体 第{_han(number)}巻") == [str(number)], number
            assert _numbers(f"三体第{_han(number)}巻") == [str(number)], number
            assert _numbers(f"三体 巻{_han(number)}") == [str(number)], number

    @pytest.mark.parametrize("title,numbers", [
        ("第十巻", ["10"]), ("第十二巻", ["12"]), ("第二十巻", ["20"]), ("第二十一巻", ["21"]),
        ("巻一", ["1"]), ("卷二", ["2"]),
        ("第二部上巻", ["2", "1"]), ("第二部 下巻", ["2", "last"]),
        ("第2部上巻", ["2", "1"]),
    ])
    def test_as_a_title_prints_them(self, title, numbers):
        assert _numbers(title) == numbers

    @pytest.mark.parametrize("counter", "巻卷冊册部集編编篇")
    def test_every_counter(self, counter):
        assert _numbers(f"三体 第三{counter}") == ["3"]

    @pytest.mark.parametrize("marks,suffixes", [
        ({"上": "1", "中": "2", "下": "last"}, ["巻", "卷", "冊", "册", "集"]),
        ({"上": "1", "前": "1", "下": "last", "後": "last", "后": "last"}, ["編", "编", "篇"]),
    ], ids=["volumes", "parts"])
    def test_every_mark(self, marks, suffixes):
        for mark, number in marks.items():
            for suffix in suffixes:
                assert _numbers(f"三体 {mark}{suffix}") == [number], mark + suffix
                assert _numbers(f"三体{mark}{suffix}") == [number], mark + suffix

    @pytest.mark.parametrize("mark,number", [("上", "1"), ("中", "2"), ("下", "last")])
    def test_a_mark_alone(self, mark, number):
        assert _numbers(f"三体 {mark}") == [number]

    def test_the_last_volume_is_only_the_last_volume(self):
        assert _numbers("三体 下") == _numbers("三体 下巻") == _numbers("三体 後編")
        assert _numbers("三体 下") != _numbers("三体 第2巻")
        assert _same_volume(("下", None), ("第2巻", None)) is False

    @pytest.mark.parametrize("title", [
        "三部作", "三体", "第二次世界大戦", "第二の性", "天下", "地下鉄", "村上春樹", "中編", "中篇",
        "三国志", "十二国記", "上海", "前夜", "三体 前", "三体上",
    ])
    def test_not_a_volume(self, title):
        assert _numbers(title) == []
