"""Titles compared in every script, through each public check that compares them.

`DIFFERENT` and `SAME` hold for every check, both ways round. Decomposed text
and characters that look like another one are written as escapes, so an editor
cannot normalize them away.
"""

import pytest

from app.services import synopsis, title_match, vision
from app.services.title_match import key_numbers, keys_match, title_key


def _fold_equal(a, b):
    key = title_match.fold_title(a)
    return bool(key) and key == title_match.fold_title(b)


def _merge(a, b):
    tiles = [[{"title": a, "authors": None}], [{"title": b, "authors": None}]]
    return len(vision.merge_tile_books(tiles)) == 1


CHECKS = {
    "titles_agree": title_match.titles_agree,
    "titles_match_exactly": title_match.titles_match_exactly,
    "fold_title": _fold_equal,
    "film_title_agrees": title_match.film_title_agrees,
    "film_title_equal": title_match.film_title_equal,
    "game_title_agrees": lambda a, b: title_match.game_title_agrees(a, b, None),
    "merge_tile_books": _merge,
}

# Two volumes whose numbers are words, or the marks of Chinese and Japanese.
VOLUMES_IN_WORDS = [
    ("Mistborn: Book One", "Mistborn: Book Two"),
    ("Saga: Volume One", "Saga: Volume Two"),
    ("Saga: Volume One", "Saga: Volume 2"),
    ("Dune: Part One", "Dune: Part Two"),
    ("The Bad Beginning: Book the First", "The Bad Beginning: Book the Second"),
    ("Mistborn: The Graphic Edition, Volume One", "Mistborn: The Graphic Edition, Volume Two"),
    ("Dickens: The First Volume", "Dickens: The Second Volume"),
    ("Capital: Volume One Part Two", "Capital: Volume Two Part One"),
    ("The Walking Dead Compendium Volume One", "The Walking Dead Compendium Volume Two"),
    ("Collected Stories Volume One", "Collected Stories Volume Two"),
    ("My First Book of Animals", "My Second Book of Animals"),
    ("Der Zauberberg: Erster Band", "Der Zauberberg: Zweiter Band"),
    ("Krieg und Frieden: Band eins", "Krieg und Frieden: Band zwei"),
    ("Eragon: Das erste Buch", "Eragon: Das zweite Buch"),
    ("Les Misérables: Tome premier", "Les Misérables: Tome deuxième"),
    ("Les Misérables: Tome un", "Les Misérables: Tome deux"),
    ("Les Misérables: Première partie", "Les Misérables: Seconde partie"),
    ("I promessi sposi: Volume primo", "I promessi sposi: Volume secondo"),
    ("I promessi sposi: Parte prima", "I promessi sposi: Parte seconda"),
    ("De ontdekking van de hemel: Deel een", "De ontdekking van de hemel: Deel twee"),
    ("De ontdekking van de hemel: Eerste deel", "De ontdekking van de hemel: Tweede deel"),
    ("Chłopi: Tom pierwszy", "Chłopi: Tom drugi"),
    ("Chłopi: Część pierwsza", "Chłopi: Część druga"),
    ("Мёртвые души: Том первый", "Мёртвые души: Том второй"),
    ("Мёртвые души. Том первый", "Мёртвые души. Том второй"),
    ("Война и мир. Книга первая", "Война и мир. Книга вторая"),
    ("Тихий Дон: Книга третья", "Тихий Дон: Книга четвёртая"),
    ("Обломов: Часть первая", "Обломов: Часть вторая"),
    ("三体: 第一巻", "三体: 第二巻"),
    ("三体: 第十一卷", "三体: 第十二卷"),
    ("カラマーゾフの兄弟: 上", "カラマーゾフの兄弟: 下"),
    ("カラマーゾフの兄弟: 上巻", "カラマーゾフの兄弟: 下巻"),
    ("ロード・オブ・ザ・リング 前編", "ロード・オブ・ザ・リング 後編"),
    ("デスノート ザ・ラスト・ネーム 前編", "デスノート ザ・ラスト・ネーム 後編"),
    ("平凡的世界: 上册", "平凡的世界: 下册"),
    ("三体: 第二部 上巻", "三体: 第二部 下巻"),
    ("三体: 巻一", "三体: 巻二"),
    ("三体: 卷一", "三体: 卷二"),
]

NORTH = "The Complete Illustrated Chronicles of the Northern Kingdom"
HITCHHIKER = "The Hitchhiker's Guide to the Galaxy Radio Scripts"
COVENANT = "The Chronicles of Thomas Covenant the Unbeliever"
# Two books of one series that a near match of the whole titles takes for one.
LOST_SUBTITLES = [
    ("The Walking Dead: Rise of the Governor", "The Walking Dead: The Fall of the Governor"),
    ("The Lord of the Rings: The Two Towers, Illustrated Edition",
     "The Lord of the Rings: The Return of the King (Illustrated Edition)"),
    ("The Hunger Games Official Companion: Mockingjay", "The Hunger Games Official Companion: Fire"),
    (f"{COVENANT}: The Illearth War", f"{COVENANT}: The Power That Preserves"),
    (f"{HITCHHIKER}: Primary Phase", f"{HITCHHIKER}: Tertiary Phase"),
    (f"{NORTH}: Fire", f"{NORTH}: Ice"),
]

DIFFERENT = [
    # Another title
    ("Война и мир", "Идиот"),
    ("Οδύσσεια", "Ιλιάδα"),
    ("三体", "流浪地球"),
    ("ノルウェイの森", "雪国"),
    ("토지", "태백산맥"),
    ("गोदान", "गबन"),
    ("الأيام", "كتاب"),
    ("Die Tür", "Der Turm"),
    ("Été", "Hiver"),
    ("Łódź", "Kraków"),
    # Another title with the same number
    ("Война 1", "Идиот 1"),
    ("Οδύσσεια 1", "Ιλιάδα 1"),
    ("三体 1", "流浪地球 1"),
    ("토지 1", "태백산맥 1"),
    ("गोदान 1", "गबन 1"),
    ("الأيام 1", "كتاب 1"),
    ("三体\uff12", "流浪地球\uff12"),
    # One mark or character apart
    ("ハハ", "パパ"),
    ("\uff8a\uff8a", "\uff8a\uff9f\uff8a\uff9f"),
    ("ハ\u309cハ\u309c", "ハハ"),
    ("राम", "रोम"),
    ("カラマーゾフの兄弟 上", "カラマーゾフの兄弟 下"),
    ("罪と罰\u32a4", "罪と罰\u32a6"),
    ("Ѓорѓи", "Горги"),
    ("Їжак", "Іжак"),
    ("Мой", "Мои"),
    ("سأل", "سال"),
    ("آن", "ان"),
    # Another volume
    ("ワンピース 1", "ワンピース 2"),
    ("三体 1", "三体 2"),
    ("進撃の巨人第12巻", "進撃の巨人第13巻"),
    ("Манга том \u0661", "Манга том \u0662"),
    ("The Walking Dead Volume 1", "The Walking Dead Volume 2"),
    ("The Walking Dead Volume 1 Part 2", "The Walking Dead Volume 2 Part 1"),
    ("Rocky II", "Rocky III"),
    # A mark between two digits separates two numbers
    ("三体 1.5", "三体 15"),
    ("三体 \uff11\uff0e\uff15", "三体 15"),
    ("三体 \u0661\u2013\u0662", "三体 12"),
    ("Naruto 1-2", "Naruto 12"),
    # Circled numbers above ten
    ("Коллекция том \u24eb", "Коллекция том \u24ec"),
    ("Том \u277e", "Том \u277f"),
    # A sign that would decompose to letters is no title
    ("\u2116", "No"),
    ("\u2116", "\u2116"),
    ("\u2121", "TEL"),
    # No letter or digit: nothing to compare, not even with itself
    ("???", "???"),
    ("★", "★"),
    ("???", "!!!"),
    *VOLUMES_IN_WORDS,
]

SAME = [
    ("Война и мир", "ВОЙНА И МИР"),
    ("Чёрный обелиск", "Черный обелиск"),
    ("Мастер и Маргари\u0301та", "Мастер и Маргарита"),
    ("Йод", "И\u0306од"),
    ("Οδύσσεια", "ΟΔΥΣΣΕΙΑ"),
    ("三体", "三体"),
    ("三体 \uff12", "三体 2"),
    ("\uf9dc", "\u9686"),
    ("葛\U000e0100城", "葛城"),
    ("ガガ", "カ\u3099カ\u3099"),
    ("パパ", "ハ\u309cハ\u309c"),
    ("パパ", "\uff8a\uff9f\uff8a\uff9f"),
    ("토지", "\u1110\u1169\u110c\u1175"),
    ("गोदान", "गोदान!"),
    ("كِتَاب", "كتاب"),
    ("كتـاب", "كتاب"),
    ("الأيام \u0662", "الأيام 2"),
    ("עִבְרִית", "עברית"),
    ("Die Tür", "Die Tu\u0308r"),
    ("Die Tür", "Die Tur"),
    ("Straße", "STRASSE"),
    ("Straße", "STRA\u1e9eE"),
    ("Été", "E\u0301te\u0301"),
    ("Été", "Ete"),
    ("Cœur", "Coeur"),
    ("Łódź", "Lodz"),
    ("\uff24\uff35\uff2e\uff25", "Dune"),
    ("Philosopher\u00b4s Stone", "Philosophers Stone"),
    ("Hawai\u02bbi", "Hawaii"),
    ("Lego\u2122 City", "Lego City"),
    ("Dune \u2776", "Dune 1"),
    ("Dune 1\ufe0f\u20e3", "Dune 1"),
    ("Naruto 1-2", "Naruto 1\u20132"),
    ("Naruto 1-2", "Naruto 1 - 2"),
    ("20,000 Leagues Under the Sea", "20000 Leagues Under the Sea"),
    ("Том \u24eb", "Том 11"),
    ("\u2116 44, The Mysterious Stranger", "No. 44, The Mysterious Stranger"),
]


@pytest.mark.parametrize("check", CHECKS)
class TestEveryCheck:
    @pytest.mark.parametrize("a, b", DIFFERENT)
    def test_different_titles_do_not_match(self, check, a, b):
        assert not CHECKS[check](a, b)
        assert not CHECKS[check](b, a)

    @pytest.mark.parametrize("a, b", SAME)
    def test_one_title_written_two_ways_matches(self, check, a, b):
        assert CHECKS[check](a, b)
        assert CHECKS[check](b, a)


LONG = "A Long Story of the River and the City in Winter, "


@pytest.mark.parametrize("check", [
    title_match.titles_agree, _merge, synopsis._title_close_enough,
], ids=["titles_agree", "merge_tile_books", "synopsis"])
@pytest.mark.parametrize("a, b", VOLUMES_IN_WORDS)
def test_a_long_title_does_not_outvote_the_volume(check, a, b):
    """G302: these checks accept a near match or count shared words."""
    assert check(LONG + a, LONG + a)
    assert not check(LONG + a, LONG + b)
    assert not check(LONG + b, LONG + a)


def _in_a_series(title):
    """`title` with a ": subtitle"; one that has none gets a series name."""
    return title if ": " in title else f"Series: {title}"


class TestAnotherOfTheSeries:
    @pytest.mark.parametrize("start", ["", LONG], ids=["plain", "long"])
    @pytest.mark.parametrize("a, b", VOLUMES_IN_WORDS)
    def test_every_volume_is_refused(self, start, a, b):
        """G302, through the guard itself."""
        a, b = start + _in_a_series(a), start + _in_a_series(b)
        for ours, found in ((a, b), (b, a)):
            assert title_match.another_of_the_series(ours, found)

    @pytest.mark.parametrize("start", ["", LONG], ids=["plain", "long"])
    @pytest.mark.parametrize("a, b", VOLUMES_IN_WORDS)
    def test_every_volume_gives_no_synopsis_with_and_without_an_author(self, start, a, b):
        """G302, through the guard of **Fetch synopsis**."""
        for a, b in ((start + a, start + b), (start + _in_a_series(a), start + _in_a_series(b))):
            for ours, found in ((a, b), (b, a)):
                for author in ("A. Kumar", None):
                    right, wrong = ({"title": title, "authors": author} for title in (ours, found))
                    assert synopsis.usable_answers([wrong], ours, author) == []
                    assert synopsis.usable_answers([wrong, right], ours, author) == [right]

    @pytest.mark.parametrize("tail", ["", " of The Long Saga"], ids=["bare", "of-a-series"])
    @pytest.mark.parametrize("start", ["", LONG], ids=["plain", "long"])
    @pytest.mark.parametrize("a, b", VOLUMES_IN_WORDS)
    def test_every_volume_is_another_book(self, start, tail, a, b):
        """G302, through `names_one_book`. "Volume One of The Long Saga" is read as a
        place in a series, which must keep its volume."""
        for a, b in ((start + a + tail, start + b + tail),
                     (start + _in_a_series(a) + tail, start + _in_a_series(b) + tail)):
            for ours, found in ((a, b), (b, a)):
                assert title_match.names_one_book(ours, found) is False
                assert title_match.names_one_book(ours, ours) is True

    @pytest.mark.parametrize("a, b", LOST_SUBTITLES)
    def test_two_books(self, a, b):
        assert title_match.another_of_the_series(a, b)
        assert title_match.another_of_the_series(b, a)

    @pytest.mark.parametrize("a, b", [
        ("Dune", "Dune: House Atreides"),
        ("Dune: A Novel", "Dune: Deluxe Edition"),
        ("Emma: The Two Towers", "Dune: House Atreides"),
        ("The Hobbit: There and Back Again", "Hobbit: There and Back Agaln"),
        ("Quiet: The Power of Introverts", "Quiet: The Power of Introverts in a Noisy World"),
        ("???: Fire", "!!!: Ice"),
    ], ids=["bare", "editions", "another-title", "mistyped", "longer", "no-title"])
    def test_no_such_two(self, a, b):
        assert not title_match.another_of_the_series(a, b)
        assert not title_match.another_of_the_series(b, a)

    @pytest.mark.parametrize("a, b", [("Saga: Fire", "Saga: Firestorm"),
                                      ("三体：黒暗森林", "三体：黒暗森林外伝")])
    def test_a_subtitle_that_starts_with_the_other(self, a, b):
        """Two books here. The tiles and the ISBN check take it for a cut-off reading."""
        assert title_match.another_of_the_series(a, b)
        assert title_match.another_of_the_series(b, a)
        assert not title_match.subtitles_differ(a, b, title_match.SIMILARITY)

    def test_a_chinese_or_japanese_colon_starts_the_subtitle(self):
        assert title_match.another_of_the_series("三体：黒暗森林", "三体: 死神永生")
        assert not title_match.another_of_the_series("三体：黒暗森林", "三体: 黒暗森林")


@pytest.mark.parametrize("a, b", [pair for pair in VOLUMES_IN_WORDS if ": " in pair[0]])
def test_a_volume_behind_a_colon_on_one_side_is_read(a, b):
    """G302: `titles_agree` drops the subtitle on the side that has one, and the
    volume with it."""
    for ours, theirs in ((a, b), (b, a)):
        plain = f"{NORTH} {ours.replace(': ', ' ')}"
        assert not title_match.titles_agree(plain, f"{NORTH} {theirs}")
        assert not title_match.titles_agree(f"{NORTH} {theirs}", plain)


class TestTitleKey:
    @pytest.mark.parametrize("title, key", [
        ("The Hobbit", "the hobbit"),
        ("  Philosopher's   Stone! ", "philosophers stone"),
        ("Catch-22", "catch22"),
        ("snake_case ^ `tick`", "snakecase tick"),
        ("Tab\tand\nline", "tab and line"),
        ("???", ""),
        ("", ""),
        # Recomposed, so one letter is one character to the near match
        ("ガガ", "ガガ"),
        ("토지", "토지"),
        ("Йод", "йод"),
        ("गोदान", "गोदान"),
        # Marks that make a letter of their own, and the grave, stay
        ("Ќ Ѓ Ї Ѝ", "ќ ѓ ї ѝ"),
        ("สี่แผ่นดิน", "สี่แผ่นดิน"),
        ("Tab\u00a0é\u3000三体", "tab e 三体"),
        ("\u01fe", "o"),
    ])
    def test_key(self, title, key):
        assert title_key(title) == key


class TestKeyNumbers:
    @pytest.mark.parametrize("key, numbers", [
        ("dune", []),
        ("volume 1 part 2", ["1", "2"]),
        ("volume 2 part 1", ["2", "1"]),
        ("進撃の巨人第012巻", ["12"]),
        ("volume 0", ["0"]),
        ("volume 000", ["0"]),
        ("rocky iii", ["3"]),
        ("civic", []),
        ("7 of 9 ix", ["7", "9", "9"]),
    ])
    def test_numbers(self, key, numbers):
        assert key_numbers(key) == numbers


class TestKeysMatch:
    @pytest.mark.parametrize("a, b", [
        ("surely youre joking", "surely youre jokinq"),
        ("мастер и маргарита", "мастер и маргорита"),
    ])
    def test_a_misread_letter_is_absorbed_in_an_alphabet(self, a, b):
        assert keys_match(a, b, 0.9) and keys_match(b, a, 0.9)

    @pytest.mark.parametrize("a, b", [
        ("銀河鉄道の夜と風の又三郎", "銀河鉄道の夜と風の叉三郎"),
        ("中国古代文学作品选读上", "中国古代文学作品选读下"),
        ("우리들의 일그러진 영웅", "우리들의 일그러진 영옹"),
    ])
    def test_only_equal_keys_match_in_chinese_japanese_and_korean(self, a, b):
        assert not keys_match(a, b, 0.85) and not keys_match(b, a, 0.85)
        assert keys_match(a, a, 0.85)

    def test_an_empty_key_matches_nothing(self):
        assert not keys_match("", "", 0.0)
        assert not keys_match("", "dune", 0.0)
        assert not keys_match("dune", "", 0.0)

    def test_the_threshold_is_the_callers(self):
        assert keys_match("abcd", "abce", 0.75)
        assert not keys_match("abcd", "abce", 0.76)


class TestTileMerge:
    @pytest.mark.parametrize("a, b", [
        # A number on one side only
        ("The Walking Dead Volume 1", "The Walking Dead Volume"),
        ("進撃の巨人第12巻", "進撃の巨人"),
        ("Rocky Balboa II", "Rocky Balboa"),
        # The digits of other scripts, with and without a space
        ("Собрание сочинений том\u0661", "Собрание сочинений том\u0662"),
        ("Collected Stories \uff11", "Collected Stories \uff12"),
        ("進撃の巨人\uff11\uff12", "進撃の巨人\uff11\uff13"),
        # Two number words, with no volume word beside them
        ("Ready Player One", "Ready Player Two"),
    ])
    def test_volumes_stay_apart(self, a, b):
        assert not _merge(a, b)
        assert not _merge(b, a)

    @pytest.mark.parametrize("a, b", [
        ("Surely You're Joking", "Surely You're Jokinq"),
        ("Мастер и Маргарита", "Мастер и Маргорита"),
        ("Collected Stories 2", "Colected Stories 02"),
        ("Surely You're Joking, Book One", "Surely You're Jokinq, Book One"),
    ])
    def test_a_misread_letter_still_merges(self, a, b):
        assert _merge(a, b)
        assert _merge(b, a)

    def test_a_volume_in_words_and_in_digits_is_one_row(self):
        assert _merge("Saga: Volume One", "Saga: Volume 1")
        assert _merge("Saga: Volume 1", "Saga: Volume One")

    @pytest.mark.parametrize("a, b", LOST_SUBTITLES)
    def test_two_books_of_one_series_are_two_rows(self, a, b):
        """A long series name outvotes a short subtitle, or a long decoration does."""
        assert not _merge(a, b)
        assert not _merge(b, a)
        # Without the colon there is no subtitle to compare: this is why they merged.
        assert _merge(a.replace(":", ""), b.replace(":", ""))

    @pytest.mark.parametrize("a, b", [
        ("The Lord of the Rings: The Two Towers", "The Lord of the Rings: The Two Tovers"),
        ("The Hobbit: There and Back Again", "The Hobbit: There and Back Agaln"),
        ("The Hobbit: There and Back Again", "The Hobbit: There and Back"),
        ("The Hunger Games Official Companion: Mockingjay",
         "The Hunger Games Official Companion: Mockngjay"),
        ("Postwar: A History of Europe Since 1945", "Postwar: A Hstory of Europe Since 1945"),
        ("A Series of Unfortunate Events: The Bad Beginning",
         "A Series of Unfortunate Evnts: The Bad Beginning"),
        ("Warriors The Prophecies Begin: Fire and Ice", "Warriors The Prophecies Begin: Fire and lce"),
    ])
    def test_a_misread_or_cut_off_subtitle_stays_one_row(self, a, b):
        """A pin."""
        assert _merge(a, b)
        assert _merge(b, a)

    def test_a_misread_letter_in_a_short_subtitle_makes_a_second_row(self):
        """The cost: "Fine" may be a misread "Fire" or another book."""
        assert not _merge(f"{NORTH}: Fire", f"{NORTH}: Fine")

    def test_a_third_copy_is_compared_with_the_copy_that_was_kept(self):
        merged = vision.merge_tile_books([
            [{"title": "Volume 2 of Colected Stories", "authors": None}],
            [{"title": "Volume 2 of Collected Stories", "authors": "A. Author"}],
            [{"title": "Volume 2 of Collected Stories", "authors": None},
             {"title": "Volume 3 of Collected Stories", "authors": None}],
        ])
        assert [b["title"] for b in merged] == [
            "Volume 2 of Collected Stories", "Volume 3 of Collected Stories"]

    def test_the_kept_copy_brings_its_own_key(self):
        """The third is near enough to the second, and not to the first."""
        merged = vision.merge_tile_books([
            [{"title": "abcdefg", "authors": None}],
            [{"title": "abcdefh", "authors": "A. Author"}],
            [{"title": "abcdeih", "authors": None}],
        ])
        assert [b["title"] for b in merged] == ["abcdefh"]

    def test_the_merge_accepts_more_than_the_isbn_check(self):
        assert _merge("Солярис", "Соларис")
        assert not title_match.titles_agree("Солярис", "Соларис")
        assert not _merge("abcdef", "abcdeg")
