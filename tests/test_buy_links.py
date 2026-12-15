"""app/services/buy_links.py: the affiliate link builder."""
from urllib.parse import parse_qs, urlsplit

import pytest

from app import features
from app.services import buy_links
from app.services.buy_links import BuyLinkConfig
from tests.conftest import _insert_item

ISBN13 = "9781250145260"


def _cfg(**kw):
    base = dict(bookshop_id="513", bookshop_host="bookshop.org",
                amazon_tag="shelf-20", amazon_host="www.amazon.com")
    base.update(kw)
    return BuyLinkConfig(**base)


def _set(db, key, value):
    db.execute(
        "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = ?",
        (key, value, value),
    )
    db.commit()


def _q(url):
    return parse_qs(urlsplit(url).query)


def test_978_book_with_both_tags(db):
    links = buy_links.for_book(_cfg(), title="Dune", authors="Frank Herbert", isbn13=ISBN13)
    assert [l.store for l in links] == ["bookshop", "amazon"]
    assert links[0].url == f"https://bookshop.org/a/513/{ISBN13}"
    assert links[1].url == "https://www.amazon.com/dp/1250145260?tag=shelf-20"
    assert all(l.deep for l in links)


def test_979_isbn_uses_amazon_search_on_the_isbn13():
    links = buy_links.for_book(_cfg(), title="T", authors="A", isbn13="9791032305690")
    assert links[0].url == "https://bookshop.org/a/513/9791032305690"
    assert links[1].url == "https://www.amazon.com/s?k=9791032305690&tag=shelf-20"
    assert links[1].deep is False


def test_no_isbn_uses_search_forms():
    links = buy_links.for_book(_cfg(), title="Dune", authors="Frank Herbert", isbn13=None)
    assert links[0].url == "https://bookshop.org/search?keywords=Dune"
    assert "513" not in links[0].url
    assert links[1].url == "https://www.amazon.com/s?k=Dune+Frank+Herbert&tag=shelf-20"


def test_only_one_tag_yields_only_that_store():
    only_amz = buy_links.for_book(_cfg(bookshop_id=None), title="D", authors="", isbn13=ISBN13)
    assert [l.store for l in only_amz] == ["amazon"]
    only_bs = buy_links.for_book(_cfg(amazon_tag=None), title="D", authors="", isbn13=ISBN13)
    assert [l.store for l in only_bs] == ["bookshop"]


def test_no_tag_yields_nothing(db):
    assert buy_links.configured(db) is None
    assert buy_links.for_book(buy_links.configured(db), title="D", authors="", isbn13=ISBN13) == []
    assert buy_links.for_book(None, title="D", authors="", isbn13=ISBN13) == []


def test_non_book_types_yield_nothing_from_for_item(db):
    _set(db, "buy_links_amazon_tag", "shelf-20")
    for mt in ("video_game", "vinyl"):
        iid = _insert_item(db, media_type=mt, isbn=ISBN13)
        db.commit()
        item = db.execute("SELECT * FROM items WHERE id = ?", (iid,)).fetchone()
        assert buy_links.for_item(db, item) == []
    iid = _insert_item(db, media_type="book", isbn=ISBN13, authors="Frank Herbert")
    db.commit()
    item = db.execute("SELECT * FROM items WHERE id = ?", (iid,)).fetchone()
    assert [l.url for l in buy_links.for_item(db, item)] == [
        "https://www.amazon.com/dp/1250145260?tag=shelf-20"]


def test_stored_tag_failing_charset_reads_as_absent(db):
    _set(db, "buy_links_amazon_tag", "bad tag&x=1")
    _set(db, "buy_links_bookshop_id", "12ab")
    assert buy_links.configured(db) is None
    _set(db, "buy_links_bookshop_id", "513")
    cfg = buy_links.configured(db)
    assert cfg.amazon_tag is None and cfg.bookshop_id == "513"


def test_stored_host_outside_allowlist_reads_as_default(db):
    _set(db, "buy_links_amazon_tag", "shelf-20")
    _set(db, "buy_links_amazon_host", "evil.example.com")
    _set(db, "buy_links_bookshop_host", "evil.example.com")
    cfg = buy_links.configured(db)
    assert cfg.amazon_host == "www.amazon.com"
    assert cfg.bookshop_host == "bookshop.org"
    _set(db, "buy_links_amazon_host", "www.amazon.de")
    assert buy_links.configured(db).amazon_host == "www.amazon.de"


def test_awkward_title_round_trips_through_the_query():
    title = 'Cats & "Dogs" #1'
    links = buy_links.for_book(_cfg(), title=title, authors="", isbn13=None)
    assert _q(links[0].url)["keywords"] == [title]
    assert _q(links[1].url)["k"] == [title]
    assert "#" not in links[0].url and '"' not in links[0].url


def test_fullmatch_rejects_trailing_newline(db):
    assert buy_links.AMAZON_TAG_RE.fullmatch("shelf-20\n") is None
    _set(db, "buy_links_amazon_tag", "shelf-20\n")
    # stripped on read, so a stray newline cannot reach a URL either way
    cfg = buy_links.configured(db)
    assert cfg is None or "\n" not in cfg.amazon_tag
    _set(db, "buy_links_amazon_tag", "shel\nf")
    assert buy_links.configured(db) is None


# --- Open Library -----------------------------------------------------------

def _ol(**kw):
    """Open Library on, both tags off, unless a test says otherwise."""
    return _cfg(bookshop_id=None, amazon_tag=None, open_library=True, **kw)


def test_the_checkbox_alone_yields_one_open_library_link(db):
    _set(db, "buy_links_open_library", "1")
    cfg = buy_links.configured(db)
    assert cfg is not None and cfg.bookshop_id is None and cfg.amazon_tag is None
    links = buy_links.for_book(cfg, title="Dune", authors="Frank Herbert", isbn13=ISBN13)
    assert [(l.store, l.label) for l in links] == [("openlibrary", "Open Library")]


def test_an_isbn_gives_an_isbn_search_not_the_isbn_page():
    # /isbn/<n> is a 404 for an edition Open Library lacks (test drive, 2 of 5).
    (link,) = buy_links.for_book(_ol(), title="Dune", authors="", isbn13=ISBN13)
    assert link.url == f"https://openlibrary.org/search?q=isbn%3A{ISBN13}"
    assert link.deep is False


def test_no_isbn_gives_a_search_link_through_urlencode():
    (link,) = buy_links.for_book(_ol(), title='Cats & "Dogs"', authors="A B", isbn13=None)
    assert link.url == "https://openlibrary.org/search?q=Cats+%26+%22Dogs%22+A+B"
    assert link.deep is False


def test_a_title_alone_searches_on_the_title():
    (link,) = buy_links.for_book(_ol(), title="Dune", authors="", isbn13=None)
    assert link.url == "https://openlibrary.org/search?q=Dune"


def test_an_empty_title_and_author_with_no_isbn_give_no_link():
    assert buy_links.for_book(_ol(), title="", authors="  ", isbn13=None) == []


def test_order_is_open_library_then_bookshop_then_amazon():
    links = buy_links.for_book(_cfg(open_library=True), title="D", authors="", isbn13=ISBN13)
    assert [l.store for l in links] == ["openlibrary", "bookshop", "amazon"]


def test_a_config_built_without_the_flag_reads_off():
    links = buy_links.for_book(_cfg(), title="D", authors="", isbn13=ISBN13)
    assert [l.store for l in links] == ["bookshop", "amazon"]


@pytest.mark.parametrize("stored", ["0", "yes", "1 x", "11", "true", ""])
def test_a_stored_value_other_than_one_reads_off(db, stored):
    _set(db, "buy_links_open_library", stored)
    assert buy_links.configured(db) is None


def test_a_stored_one_with_whitespace_reads_on(db):
    _set(db, "buy_links_open_library", "1\n")
    assert buy_links.configured(db).open_library is True


def test_all_three_off_is_not_configured(db):
    _set(db, "buy_links_open_library", "")
    assert buy_links.configured(db) is None


def test_a_tag_alone_leaves_open_library_off(db):
    _set(db, "buy_links_amazon_tag", "shelf-20")
    assert buy_links.configured(db).open_library is False


def test_for_item_gives_the_open_library_link_for_a_book(db):
    _set(db, "buy_links_open_library", "1")
    iid = _insert_item(db, media_type="book", isbn=ISBN13, authors="Frank Herbert")
    db.commit()
    item = db.execute("SELECT * FROM items WHERE id = ?", (iid,)).fetchone()
    assert [l.url for l in buy_links.for_item(db, item)] == [f"https://openlibrary.org/search?q=isbn%3A{ISBN13}"]


def test_the_feature_counts_as_configured_with_only_the_checkbox(db):
    assert features._buy_links_configured() is False
    _set(db, "buy_links_open_library", "1")
    assert features._buy_links_configured() is True


@pytest.mark.parametrize("stored", ["0", "yes", ""])
def test_the_feature_ignores_a_checkbox_value_that_is_not_one(db, stored):
    _set(db, "buy_links_open_library", stored)
    assert features._buy_links_configured() is False
