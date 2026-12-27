"""Tests for ABS cross-linking (_auto_link_items author guard, detail badge)."""
import pytest

from app.services import audiobookshelf, title_match
from app.services.audiobookshelf import _authors_compatible, _auto_link_items, _normalize_title, auto_link
from tests.conftest import _insert_item
from tests.test_title_match import COLONS, NO_SUBTITLE, attached_pairs, book_pairs, repeated_pairs, volume_pairs


def _links(db):
    return db.execute("SELECT item_a_id, item_b_id FROM item_links").fetchall()


class TestAuthorsCompatible:
    def test_matching_first_author(self):
        assert _authors_compatible("Frank Herbert", "Frank Herbert") is True
        assert _authors_compatible("Frank Herbert, Kevin Anderson", "Frank Herbert") is True

    def test_case_insensitive(self):
        assert _authors_compatible("frank herbert", "FRANK HERBERT") is True

    def test_different_authors(self):
        assert _authors_compatible("Isaac Asimov", "Peter Ackroyd") is False

    def test_missing_side_allows(self):
        assert _authors_compatible(None, "Frank Herbert") is True
        assert _authors_compatible("Frank Herbert", "") is True


class TestAutoLink:
    def test_links_same_title_same_author(self, db):
        a = _insert_item(db, title="Dune", isbn=None, media_type="book", authors="Frank Herbert")
        b = _insert_item(db, title="Dune", isbn=None, media_type="audiobook",
                         authors="Frank Herbert", abs_id="li_abc")
        db.execute("COMMIT")
        _auto_link_items()
        assert (min(a, b), max(a, b)) in [tuple(r) for r in _links(db)]

    def test_rejects_same_title_different_author(self, db):
        _insert_item(db, title="Foundation", isbn=None, media_type="book", authors="Peter Ackroyd")
        _insert_item(db, title="Foundation", isbn=None, media_type="audiobook",
                     authors="Isaac Asimov", abs_id="li_abc")
        db.execute("COMMIT")
        _auto_link_items()
        assert _links(db) == []

    def test_isbn_match_ignores_authors(self, db):
        a = _insert_item(db, title="Dune", isbn="9780441172719", media_type="book", authors=None)
        b = _insert_item(db, title="Dune (Unabridged)", isbn="9780441172719",
                         media_type="audiobook", authors="Frank Herbert", abs_id="li_abc")
        db.execute("COMMIT")
        _auto_link_items()
        assert (min(a, b), max(a, b)) in [tuple(r) for r in _links(db)]

    def test_title_match_when_authors_missing(self, db):
        a = _insert_item(db, title="Dune", isbn=None, media_type="book", authors=None)
        b = _insert_item(db, title="Dune", isbn=None, media_type="audiobook",
                         authors="Frank Herbert", abs_id="li_abc")
        db.execute("COMMIT")
        _auto_link_items()
        assert (min(a, b), max(a, b)) in [tuple(r) for r in _links(db)]


class TestAutoLinkOrigins:
    def test_links_audiobook_origin_to_print_book(self, db):
        book = _insert_item(db, title="Dune", isbn=None, media_type="book", authors="Frank Herbert")
        audio = _insert_item(db, title="Dune", isbn=None, media_type="audiobook",
                             authors="Frank Herbert")
        db.execute("COMMIT")
        assert auto_link([audio]) == 1
        assert [tuple(r) for r in _links(db)] == [(min(book, audio), max(book, audio))]

    def test_two_audiobooks_with_one_title_are_not_linked(self, db):
        a = _insert_item(db, title="Dune", isbn=None, media_type="audiobook", authors="Frank Herbert")
        _insert_item(db, title="Dune", isbn=None, media_type="audiobook", authors="Frank Herbert")
        db.execute("COMMIT")
        assert auto_link([a]) == 0
        assert _links(db) == []

    def test_candidate_may_carry_an_abs_id(self, db):
        # "Not the origin", not "no abs_id": the origin links to an ABS ebook.
        audio = _insert_item(db, title="Dune", isbn=None, media_type="audiobook", authors="Frank Herbert")
        ebook = _insert_item(db, title="Dune", isbn=None, media_type="ebook",
                             authors="Frank Herbert", abs_id="li_ebook")
        db.execute("COMMIT")
        assert auto_link([audio]) == 1
        assert [tuple(r) for r in _links(db)] == [(min(audio, ebook), max(audio, ebook))]

    def test_empty_origin_set_does_nothing(self, db):
        assert auto_link([]) == 0


class TestNonLatinTitles:
    """`_normalize_title` used to keep only a-z0-9, so CJK titles all became "" (or
    their digits) and matched each other; the author guard lets a missing author
    through, so one author-less book collected every such audiobook."""

    def test_normalize_keeps_letters_of_every_script(self):
        assert _normalize_title("三体") == "三体"
        assert _normalize_title("Война и мир") == "война и мир"
        assert _normalize_title("The Hobbit: There and Back Again") == "hobbit"
        assert _normalize_title("Philosopher\u2019s  Stone!") == "philosophers stone"
        assert _normalize_title("ＤＵＮＥ") == "dune"  # NFKC folds full-width letters

    def test_unrelated_cjk_titles_are_not_linked(self, db):
        _insert_item(db, title="变法与党争", isbn=None, media_type="book", authors=None)
        _insert_item(db, title="精读中国历史", isbn=None, media_type="audiobook",
                     authors="七言", abs_id="li_abc")
        db.execute("COMMIT")
        _auto_link_items()
        assert _links(db) == []

    def test_cjk_titles_sharing_only_a_digit_are_not_linked(self, db):
        _insert_item(db, title="罗马人的故事 8", isbn=None, media_type="book", authors="盐野七生")
        _insert_item(db, title="盗墓笔记全8部", isbn=None, media_type="audiobook",
                     authors=None, abs_id="li_abc")
        db.execute("COMMIT")
        _auto_link_items()
        assert _links(db) == []

    def test_same_cjk_title_same_author_links(self, db):
        a = _insert_item(db, title="张居正", isbn=None, media_type="book", authors="熊召政")
        b = _insert_item(db, title="张居正", isbn=None, media_type="audiobook",
                         authors="熊召政", abs_id="li_abc")
        db.execute("COMMIT")
        _auto_link_items()
        assert [tuple(r) for r in _links(db)] == [(min(a, b), max(a, b))]

    def test_punctuation_only_titles_never_title_match(self, db):
        _insert_item(db, title="???", isbn=None, media_type="book", authors=None)
        _insert_item(db, title="!!!", isbn=None, media_type="audiobook",
                     authors=None, abs_id="li_abc")
        db.execute("COMMIT")
        _auto_link_items()
        assert _links(db) == []


class TestEditionRowOpensAbs:
    def _seed_linked(self, db):
        book = _insert_item(db, title="Dune", isbn="9789000006014", media_type="book",
                            authors="Frank Herbert")
        audio = _insert_item(db, title="Dune", isbn="9789000006182", media_type="audiobook",
                             authors="Frank Herbert", abs_id="li_abc")
        db.execute(
            "INSERT INTO item_links (item_a_id, item_b_id) VALUES (?, ?)",
            (min(book, audio), max(book, audio)),
        )
        db.execute("INSERT INTO settings (key, value) VALUES ('abs_url', 'https://abs.example')")
        db.execute("COMMIT")
        return book, audio

    def test_physical_item_deep_links_to_abs(self, admin_client, db):
        book, _ = self._seed_linked(db)
        html = admin_client.get(f"/item/{book}").text
        assert html.count('data-testid="edition-open-audiobookshelf"') == 1
        assert 'href="https://abs.example/item/li_abc"' in html

    def test_abs_item_shows_listen_and_its_own_row_link(self, admin_client, db):
        _, audio = self._seed_linked(db)
        html = admin_client.get(f"/item/{audio}").text
        assert "Listen on Audiobookshelf" in html
        # The item is a row of its own list, so the same address shows twice.
        assert html.count('data-testid="edition-open-audiobookshelf"') == 1
        assert html.count('href="https://abs.example/item/li_abc"') == 2

    def test_no_link_without_abs_url_setting(self, admin_client, db):
        book = _insert_item(db, title="Dune", isbn="9789000006250", media_type="book")
        audio = _insert_item(db, title="Dune A", isbn="9789000006328",
                             media_type="audiobook", abs_id="li_abc")
        db.execute("INSERT INTO item_links (item_a_id, item_b_id) VALUES (?, ?)",
                   (min(book, audio), max(book, audio)))
        db.execute("COMMIT")
        html = admin_client.get(f"/item/{book}").text
        assert html.count('data-testid="edition-row"') == 2
        assert 'data-testid="edition-open-audiobookshelf"' not in html


# One vowel sign apart, and two different titles: Ram and Rom.
RAM, ROM = "\u0930\u093e\u092e", "\u0930\u094b\u092e"


def _pair(db, book, audio, *, book_author="A. Kumar", audio_author="A. Kumar"):
    """A book and an audiobook with no ISBN, so only the titles can link them."""
    book_id = _insert_item(db, title=book, isbn=None, media_type="book", authors=book_author)
    audio_id = _insert_item(db, title=audio, isbn=None, media_type="audiobook",
                            authors=audio_author)
    db.commit()
    return book_id, audio_id


class TestTitlesInEveryScript:
    @pytest.mark.parametrize("book,audio", [(RAM, ROM), (ROM, RAM)])
    @pytest.mark.parametrize("authors", [
        {}, {"book_author": None}, {"audio_author": None},
    ], ids=["one-author", "book-without", "audiobook-without"])
    def test_one_vowel_sign_apart_is_another_title(self, db, book, audio, authors):
        _, audio_id = _pair(db, book, audio, **authors)
        assert auto_link([audio_id]) == 0
        assert _links(db) == []

    @pytest.mark.parametrize("a,b", [
        ("\u00c9t\u00e9", "Ete"),
        # A free-standing voicing mark is the combining one typed on its own.
        ("\u30d1\u30d1", "\u30cf\u309c\u30cf\u309c"),
        ("\u30ac\u30ac", "\u30ab\u309b\u30ab\u309b"),
    ])
    @pytest.mark.parametrize("swap", [False, True])
    def test_one_title_written_two_ways_links(self, db, a, b, swap):
        book_id, audio_id = _pair(db, *((b, a) if swap else (a, b)))
        assert auto_link([audio_id]) == 1
        assert [tuple(r) for r in _links(db)] == [(book_id, audio_id)]

    def test_a_voicing_mark_still_makes_another_title(self, db):
        _, audio_id = _pair(db, "\u30cf\u30cf", "\u30cf\u309c\u30cf\u309c")
        assert auto_link([audio_id]) == 0

    def _seed_link(self, db):
        book_id, audio_id = _pair(db, RAM, ROM)
        db.execute("INSERT INTO item_links (item_a_id, item_b_id) VALUES (?, ?)",
                   (book_id, audio_id))
        db.commit()
        return book_id, audio_id

    def test_a_removed_wrong_link_does_not_come_back(self, db):
        a, b = self._seed_link(db)
        db.execute("DELETE FROM item_links WHERE ((item_a_id = ? AND item_b_id = ?) "
                   "OR (item_a_id = ? AND item_b_id = ?))", (a, b, b, a))
        db.commit()
        assert auto_link([b]) == 0
        assert _links(db) == []

    def test_an_old_link_is_left_alone(self, db):
        a, b = self._seed_link(db)
        assert auto_link([b]) == 0
        assert [tuple(r) for r in _links(db)] == [(a, b)]

    def test_each_title_is_read_once_in_a_run(self, db, monkeypatch):
        for title in ("Dune", "Dune", "Emma"):
            _insert_item(db, title=title, isbn=None, media_type="book", authors=None)
        origins = [_insert_item(db, title=title, isbn=None, media_type="audiobook", authors=None)
                   for title in ("Dune", "Ulysses")]
        db.commit()
        seen = []

        def counting(title):
            seen.append(title)
            return _normalize_title(title)

        monkeypatch.setattr(audiobookshelf, "_normalize_title", counting)
        assert auto_link(origins) == 2
        assert sorted(seen) == ["Dune", "Emma", "Ulysses"]


GRAPHIC = "Mistborn: The Graphic Edition, Volume {}"
# A title that names a part, in words and in digits, over a stored volume.
PARTS = ("Saga: Part One", "Saga: The Graphic Edition, Part 1")


def _seed(db, media_type, *titles, authors="A. Kumar"):
    """Items with no ISBN; a title is text or `(title, stored subtitle)`. Their ids."""
    ids = []
    for title in titles:
        title, subtitle = (title, None) if isinstance(title, str) else title
        ids.append(_insert_item(db, title=title, subtitle=subtitle, isbn=None,
                                media_type=media_type, authors=authors))
    db.commit()
    return ids


def _linked(db):
    return sorted(tuple(r) for r in _links(db))


class TestVolumesInTheSubtitle:
    @pytest.mark.parametrize("ours,theirs", volume_pairs(one_book=False))
    def test_another_volume_is_not_linked(self, db, ours, theirs):
        _seed(db, "book", ours)
        assert auto_link(_seed(db, "audiobook", theirs)) == 0
        assert _links(db) == []

    @pytest.mark.parametrize("ours,theirs", volume_pairs(one_book=True))
    def test_a_subtitle_that_names_no_other_volume_still_links(self, db, ours, theirs):
        """A pin: these were linked before the volumes were read."""
        [book] = _seed(db, "book", ours)
        [audio] = _seed(db, "audiobook", theirs)
        assert auto_link([audio]) == 1
        assert _linked(db) == [(book, audio)]

    def test_each_volume_is_linked_to_its_own(self, db):
        books = _seed(db, "book", "Saga: Volume 1", "Saga: Volume 2")
        audios = _seed(db, "audiobook", "Saga: Vol. 1", "Saga: Vol. 2")
        assert auto_link(audios) == 2
        assert _linked(db) == list(zip(books, audios))

    def test_each_volume_in_words_is_linked_to_its_own(self, db):
        books = _seed(db, "book", "Saga: Volume One", "Saga: Volume Two")
        audios = _seed(db, "audiobook", "Saga: Vol. One", "Saga: Vol. 2")
        assert auto_link(audios) == 2
        assert _linked(db) == list(zip(books, audios))

    def test_a_bare_title_is_linked_to_the_only_volume_in_words(self, db):
        """A pin: with a second volume it is linked to neither, see below."""
        [book] = _seed(db, "book", "Saga")
        [audio] = _seed(db, "audiobook", "Saga: Volume One")
        assert auto_link([audio]) == 1
        assert _linked(db) == [(book, audio)]

    @pytest.mark.parametrize("bare,volumes", [
        ("Saga", ["Saga: Volume 1", "Saga: Volume 2"]),
        ("Saga", ["Saga: Volume One", "Saga: Volume Two"]),
        ("Saga", [("Saga", "Volume 1"), ("Saga", "Volume 2")]),
        ("Mistborn", [GRAPHIC.format(1), GRAPHIC.format(2)]),
    ], ids=["volume-first", "in-words", "stored-subtitle", "late-number"])
    @pytest.mark.parametrize("bare_type,type_of_volumes", [("book", "audiobook"), ("audiobook", "book")])
    def test_a_bare_title_is_linked_to_neither_of_two_volumes(
            self, db, bare, volumes, bare_type, type_of_volumes):
        ids = {bare_type: _seed(db, bare_type, bare),
               type_of_volumes: _seed(db, type_of_volumes, *volumes)}
        assert auto_link(ids["audiobook"]) == 0
        assert _links(db) == []

    def test_a_volume_of_the_origins_own_type_counts_too(self, db):
        """Only volume 1 could be linked, but volume 2 shows the title has volumes."""
        _seed(db, "book", "Mistborn")
        first, _second = _seed(db, "audiobook", GRAPHIC.format(1), GRAPHIC.format(2))
        assert auto_link([first]) == 0
        assert _links(db) == []

    @pytest.mark.parametrize("without", ["book", "audiobook"])
    @pytest.mark.parametrize("a,b", [("Saga: Volume 1", "Saga: Volume 2"), ("Saga", "Saga: Volume 2")])
    def test_a_missing_author_does_not_join_two_volumes(self, db, a, b, without):
        _seed(db, "book", a, authors=None if without == "book" else "A. Kumar")
        audio = _seed(db, "audiobook", b, authors=None if without == "audiobook" else "A. Kumar")
        assert auto_link(audio) == 0
        assert _links(db) == []

    @pytest.mark.parametrize("bare,volumes", [
        ("Saga", [("Saga", "Volume 1"), ("Saga", "Volume 2")]),
        ("Mistborn", [GRAPHIC.format(1), GRAPHIC.format(2)]),
    ], ids=["stored-subtitle", "late-number"])
    @pytest.mark.parametrize("bare_type,type_of_volumes", [("book", "audiobook"), ("audiobook", "book")])
    def test_a_bare_title_without_an_author_joins_no_two_volumes(
            self, db, bare, volumes, bare_type, type_of_volumes):
        """The two spellings do not fit each other, so neither volume sees the
        other. The bare title fits both."""
        ids = {bare_type: _seed(db, bare_type, bare, authors=None), type_of_volumes: [
            *_seed(db, type_of_volumes, volumes[0], authors="A. Kumar"),
            *_seed(db, type_of_volumes, volumes[1], authors="Anil Kumar")]}
        for _ in range(2):
            assert auto_link(ids["audiobook"]) == 0
            assert _links(db) == []

    def test_a_bare_title_without_an_author_is_linked_to_its_only_volume(self, db):
        """A pin: another author's volume 2 of another title does not count."""
        [book] = _seed(db, "book", "Saga", authors=None)
        _seed(db, "book", ("Emma", "Volume 2"), authors="Anil Kumar")
        [audio] = _seed(db, "audiobook", ("Saga", "Volume 1"))
        assert auto_link([audio]) == 1
        assert _linked(db) == [(book, audio)]

    @pytest.mark.parametrize("part", PARTS, ids=["words", "digits"])
    @pytest.mark.parametrize("bare", ["Saga", "part"])
    @pytest.mark.parametrize("authors", [("A. Kumar", "A. Kumar", "A. Kumar"),
                                         (None, "A. Kumar", "Anil Kumar")],
                             ids=["one-author", "no-author"])
    @pytest.mark.parametrize("bare_type,type_of_volumes", [("book", "audiobook"), ("audiobook", "book")])
    def test_a_title_without_the_stored_volume_is_linked_to_neither(
            self, db, part, bare, authors, bare_type, type_of_volumes):
        ids = {bare_type: _seed(db, bare_type, part if bare == "part" else bare, authors=authors[0]),
               type_of_volumes: [
                   *_seed(db, type_of_volumes, (part, "Volume 1"), authors=authors[1]),
                   *_seed(db, type_of_volumes, (part, "Volume 2"), authors=authors[2])]}
        for _ in range(2):
            assert auto_link(ids["audiobook"]) == 0
            assert _links(db) == []

    @pytest.mark.parametrize("part", PARTS, ids=["words", "digits"])
    def test_a_shared_part_hides_no_stored_volume(self, db, part):
        """Each volume finds its own, and a wrong link stays removed."""
        books = _seed(db, "book", (part, "Volume 1"), (part, "Volume 2"))
        audios = _seed(db, "audiobook", (part, "Vol. One"), (part, "Vol. 2"))
        assert auto_link(audios) == 2
        assert _linked(db) == list(zip(books, audios))
        wrong = (books[0], audios[1])
        db.execute("INSERT INTO item_links (item_a_id, item_b_id) VALUES (?, ?)", wrong)
        db.execute("DELETE FROM item_links WHERE item_a_id = ? AND item_b_id = ?", wrong)
        db.commit()
        assert auto_link(audios) == 0
        assert _linked(db) == list(zip(books, audios))

    @pytest.mark.parametrize("part", PARTS, ids=["words", "digits"])
    @pytest.mark.parametrize("bare", ["Saga", "part"])
    def test_a_title_without_the_stored_volume_is_linked_to_the_only_one(self, db, part, bare):
        """A pin."""
        [book] = _seed(db, "book", part if bare == "part" else bare, authors=None)
        _seed(db, "book", ("Emma: Part One", "Volume 2"), authors="Anil Kumar")
        [audio] = _seed(db, "audiobook", (part, "Volume 1"))
        assert auto_link([audio]) == 1
        assert _linked(db) == [(book, audio)]

    def test_the_series_place_of_another_volume_does_not_count(self, db):
        """A pin: the title says which volume it is, whatever volume 2 has stored."""
        book, _second = _seed(db, "book", "Saga: Volume 1", ("Saga: Volume 2", "Book 2 of the Saga"))
        [audio] = _seed(db, "audiobook", ("Saga: Volume 1", "Book 1 of the Saga"))
        assert auto_link([audio]) == 1
        assert _linked(db) == [(book, audio)]

    def test_a_full_width_colon_starts_the_volume_too(self, db):
        _seed(db, "book", "Saga\uff1a Volume 1")
        assert auto_link(_seed(db, "audiobook", "Saga\uff1a Volume 2")) == 0
        assert auto_link(_seed(db, "audiobook", "Saga: Vol. 1")) == 1

    def test_one_audiobook_is_still_linked_to_two_formats(self, db):
        """A pin."""
        [book] = _seed(db, "book", "Dune: A Novel")
        [ebook] = _seed(db, "ebook", "Dune")
        [audio] = _seed(db, "audiobook", "Dune")
        assert auto_link([audio]) == 2
        assert _linked(db) == [(book, audio), (ebook, audio)]

    def test_a_shared_isbn_links_whatever_the_volume(self, db):
        """A pin."""
        for media_type, title in (("book", "Saga: Volume 1"), ("audiobook", "Saga: Volume 2")):
            audio = _insert_item(db, title=title, isbn="9780441172719", media_type=media_type,
                                 authors="A. Kumar")
        db.commit()
        assert auto_link([audio]) == 1

    @pytest.mark.parametrize("swap", [False, True], ids=["low-high", "high-low"])
    def test_an_old_link_stays_until_someone_removes_it(self, db, swap):
        [book] = _seed(db, "book", "Saga: Volume 1")
        [audio] = _seed(db, "audiobook", "Saga: Volume 2")
        pair = (audio, book) if swap else (book, audio)
        db.execute("INSERT INTO item_links (item_a_id, item_b_id) VALUES (?, ?)", pair)
        db.commit()
        auto_link([audio])
        assert pair in _linked(db)
        db.execute("DELETE FROM item_links WHERE ((item_a_id = ? AND item_b_id = ?) "
                   "OR (item_a_id = ? AND item_b_id = ?))", (book, audio, audio, book))
        db.commit()
        assert auto_link([audio]) == 0
        assert _links(db) == []


class TestSubtitleFromAFile:
    """A subtitle an import read for an item that stores none."""

    @pytest.mark.parametrize("said,links", [("Volume 2", False), ("Volume 1", True)])
    def test_the_files_volume_decides_for_a_bare_audiobook(self, db, said, links):
        [book] = _seed(db, "book", ("Saga", "Volume 1"))
        [audio] = _seed(db, "audiobook", "Saga")
        assert auto_link([audio], {audio: said}) == int(links)
        assert _linked(db) == ([(book, audio)] if links else [])

    def test_a_blank_stored_subtitle_says_nothing(self, db):
        _seed(db, "book", ("Saga", "Volume 1"))
        [audio] = _seed(db, "audiobook", ("Saga", "  "))
        assert auto_link([audio], {audio: "Volume 2"}) == 0

    def test_a_stored_subtitle_wins(self, db):
        [book] = _seed(db, "book", ("Saga", "Volume 1"))
        [audio] = _seed(db, "audiobook", ("Saga", "Volume 1"))
        assert auto_link([audio], {audio: "Volume 2"}) == 1
        assert _linked(db) == [(book, audio)]

    def test_a_shared_isbn_links_whatever_the_file_says(self, db):
        book, audio = (_insert_item(db, title="Saga", subtitle=subtitle, isbn="9780441172719",
                                    media_type=media_type, authors="A. Kumar")
                       for media_type, subtitle in (("book", "Volume 1"), ("audiobook", None)))
        db.commit()
        assert auto_link([audio], {audio: "Volume 2"}) == 1
        assert _linked(db) == [(book, audio)]

    def test_without_the_file_both_audiobooks_are_linked(self, db):
        _seed(db, "book", "Saga")
        audios = _seed(db, "audiobook", "Saga", "Saga")
        assert auto_link(audios) == 2

    @pytest.mark.parametrize("origins", [2, 1], ids=["both", "one"])
    def test_the_files_volume_of_one_counts_for_the_other(self, db, origins):
        _seed(db, "book", "Saga")
        first, second = _seed(db, "audiobook", "Saga", "Saga")
        said = {first: "Volume 1", second: "Volume 2"}
        assert auto_link([first, second][:origins], said) == 0
        assert _links(db) == []


RINGS = "The Lord of the Rings"
FELLOWSHIP, TOWERS = f"{RINGS}: The Fellowship of the Ring", f"{RINGS}: The Two Towers"


class TestTwoBooksOfOneSeries:
    @pytest.mark.parametrize("ours,theirs,one_book,_shared", book_pairs())
    def test_a_subtitle_tells_two_books_apart(self, db, ours, theirs, one_book, _shared):
        """Every row that is one book was linked before: those are pins, except the
        three with a colon and no space."""
        [book] = _seed(db, "book", ours)
        [audio] = _seed(db, "audiobook", theirs)
        assert auto_link([audio]) == int(one_book)
        assert _linked(db) == ([(book, audio)] if one_book else [])

    @pytest.mark.parametrize("origins", ["audiobook", "book"])
    def test_each_book_is_linked_to_its_own_audiobook(self, db, origins):
        ids = {"book": _seed(db, "book", FELLOWSHIP, TOWERS),
               "audiobook": _seed(db, "audiobook", FELLOWSHIP, TOWERS)}
        assert auto_link(ids[origins]) == 2
        assert _linked(db) == list(zip(ids["book"], ids["audiobook"]))

    @pytest.mark.parametrize("bare_type,type_of_books", [("book", "audiobook"), ("audiobook", "book")])
    @pytest.mark.parametrize("authors", [("A. Kumar", "A. Kumar", "A. Kumar"),
                                         (None, "A. Kumar", "Anil Kumar")],
                             ids=["one-author", "no-author"])
    @pytest.mark.parametrize("origins", ["audiobook", "book"])
    def test_the_series_name_is_linked_to_neither_of_two_books(
            self, db, bare_type, type_of_books, authors, origins):
        """With no author it fits both books, which do not fit each other."""
        ids = {bare_type: _seed(db, bare_type, RINGS, authors=authors[0]),
               type_of_books: [*_seed(db, type_of_books, FELLOWSHIP, authors=authors[1]),
                               *_seed(db, type_of_books, TOWERS, authors=authors[2])]}
        for _ in range(2):
            assert auto_link(ids[origins]) == 0
            assert _links(db) == []

    def test_a_longer_subtitle_is_linked_to_its_own_book(self, db):
        _first, towers = _seed(db, "book", FELLOWSHIP, TOWERS)
        [audio] = _seed(db, "audiobook", (TOWERS, "Being the Second Part of The Lord of the Rings"))
        assert auto_link([audio]) == 1
        assert _linked(db) == [(towers, audio)]

    @pytest.mark.parametrize("ours,theirs,one_book", repeated_pairs())
    def test_a_stored_subtitle_that_repeats_the_title_says_nothing(
            self, db, ours, theirs, one_book):
        [book] = _seed(db, "book", ours)
        [audio] = _seed(db, "audiobook", theirs)
        assert auto_link([audio]) == int(one_book)
        assert _linked(db) == ([(book, audio)] if one_book else [])

    @pytest.mark.parametrize("ours,theirs,one_book", attached_pairs())
    def test_a_name_written_against_its_edition_or_number_counts(self, db, ours, theirs, one_book):
        [book] = _seed(db, "book", ours)
        [audio] = _seed(db, "audiobook", theirs)
        assert auto_link([audio]) == int(one_book)
        assert _linked(db) == ([(book, audio)] if one_book else [])

    @pytest.mark.parametrize("swap", [False, True], ids=["low-high", "high-low"])
    @pytest.mark.parametrize("ours,theirs", [
        (FELLOWSHIP, TOWERS), ("三体：黒暗森林（新装版）", "三体：死神永生（新装版）")],
        ids=["words", "attached-edition"])
    def test_a_wrong_link_stays_until_someone_removes_it(self, db, ours, theirs, swap):
        [book] = _seed(db, "book", ours)
        [audio] = _seed(db, "audiobook", theirs)
        pair = (audio, book) if swap else (book, audio)
        db.execute("INSERT INTO item_links (item_a_id, item_b_id) VALUES (?, ?)", pair)
        db.commit()
        assert auto_link([audio]) == 0
        assert _linked(db) == [pair]
        db.execute("DELETE FROM item_links WHERE ((item_a_id = ? AND item_b_id = ?) "
                   "OR (item_a_id = ? AND item_b_id = ?))", (book, audio, audio, book))
        db.commit()
        assert auto_link([audio]) == 0
        assert _links(db) == []

    def test_a_shared_isbn_links_whatever_the_subtitle(self, db):
        """A pin."""
        for media_type, title in (("book", FELLOWSHIP), ("audiobook", TOWERS)):
            audio = _insert_item(db, title=title, isbn="9780441172719", media_type=media_type,
                                 authors="A. Kumar")
        db.commit()
        assert auto_link([audio]) == 1

    def test_a_chinese_or_japanese_colon_starts_the_subtitle(self):
        for title, spaced in COLONS:
            assert _normalize_title(title) == _normalize_title(spaced.split(":")[0]), title
        for title in NO_SUBTITLE:
            assert _normalize_title(title) == title_match.title_key(title), title
        assert _normalize_title("Saga： Volume 1") == "saga"
