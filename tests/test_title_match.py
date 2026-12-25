"""Tests for app.services.title_match — the printed-ISBN title-agreement guard.

The table below is the design plan's behaviour matrix (section 3, step 4),
carried verbatim: it is the *specification*, and `titles_agree` must satisfy
every row. The thresholds inside the helper are implementation constants and
may change; these rows may not.
"""

import pytest

from app.services import openlibrary
from app.services.title_match import (
    film_title_agrees,
    game_title_agrees,
    has_subtitle,
    key_numbers,
    same_volume,
    search_title_agrees,
    subtitle_keys,
    title_key,
    titles_agree,
    titles_match_exactly,
)
from tests.test_title_scripts import DIFFERENT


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
    ("Dune", ["Dune"], ["Dune (Dune Chronicles, Book 1)"], DETAILS),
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
    # Two books that still match: nothing tells these from an edition or a series
    # place, or the number is a word.
    (("Mistborn", None), ("Mistborn: The Graphic Edition, Volume 2", None), True),
    (("Mistborn: Book One", None), ("Mistborn: Book Two", None), True),
    (("三体", None), ("三体: 第2巻", None), True),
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
    ])
    def test_another_number_on_one_side_cannot_tell(self, dropped):
        assert _same_volume((dropped, None), ("", None)) is None

    def test_a_stored_subtitle_on_one_side_cannot_tell(self):
        assert _same_volume(("", "Volume 2"), ("", None)) is None

    def test_the_title_is_read_before_the_stored_subtitle(self):
        assert _same_volume(("Volume 1", "Book 7"), ("Volume 1", None)) is True
        assert _same_volume(("Volume 1", "Book 7"), ("Volume 7", None)) is False
        assert _same_volume(("A Novel", "Volume 1"), ("Volume 1", None)) is True

    def test_the_table_is_whole(self):
        assert [one for *_, one in VOLUME_PAIRS].count(True) == 21
        assert len(VOLUME_PAIRS) == 36

    @pytest.mark.parametrize("start", ["", "The Story Goes On, "])
    def test_every_way_to_write_a_volume_keeps_two_apart(self, start):
        pairs = [(a, b) for a, b in DIFFERENT
                 if key_numbers(title_key(a)) and key_numbers(title_key(b))
                 and key_numbers(title_key(a)) != key_numbers(title_key(b))]
        assert len(pairs) >= 13
        for a, b in pairs:
            assert _same_volume((start + a, None), (start + b, None)) is False, (a, b)
