"""Tests for ABS cross-linking (_auto_link_items author guard, detail badge)."""
from app.services.audiobookshelf import _authors_compatible, _auto_link_items, _normalize_title, auto_link
from tests.conftest import _insert_item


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
