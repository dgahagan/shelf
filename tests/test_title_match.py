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
    search_title_agrees,
    titles_agree,
    titles_match_exactly,
)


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
