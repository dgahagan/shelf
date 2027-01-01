"""An automatic cover never overwrites what was saved while it was searched for.

`cover_fill` first, then every writer that uses it. The image request is
stubbed at `outbound.fetch_capped`, so each test sees the real file, and what a
person saves meanwhile is written inside that stub on its own connection (G223).
"""

import json
import logging
import sqlite3
from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest
import respx

import app.config
from app.database import get_db
from app.household import household_scope
from app.routers import hardcover as hardcover_router, items_board_games, items_common, music
from app.services import (audiobookshelf, bgg, cover_fill, cover_queue, covers, hardcover as hardcover_svc,
                          item_write, komga_sync, librarything, musicbrainz, outbound, provider_result,
                          romm_sync)
from tests.conftest import _insert_item
from tests.test_hardcover_account_integrity import _book, _events, _with_token
from tests.test_hardcover_session_ended import _delete_user

MINE = b"\xff\xd8\xff\xe0" + b"\x01" * 3000
FOUND = b"\xff\xd8\xff\xe0" + b"\x02" * 3000
OLD, TYPED, HIT = "9780441172719", "9780000000026", "9780306406157"
STAMP = "2020-01-01 00:00:00"
DROPPED = "was not stored: the item changed during the search"


def _item(db, **kw):
    """A cover-less item with an old `updated_at`, committed."""
    item_id = _insert_item(db, **{"title": "Dune", "authors": "Frank Herbert", "isbn": None,
                                  "updated_at": STAMP, **kw})
    db.commit()
    return item_id


def _sets(item_id, sql, *args):
    with get_db() as db:
        db.execute(f"UPDATE items SET {sql} WHERE id = ?", (*args, item_id))


def _saves_a_cover(item_id):
    """What picking a cover leaves: the file, the column and its edition."""
    path = covers.save_uploaded_cover(item_id, MINE)
    with get_db() as db:
        covers.set_item_cover(db, item_id, path, touch=False)
        db.execute("UPDATE items SET cover_edition_isbn = ?, cover_edition_language = 'en' WHERE id = ?",
                   (TYPED, item_id))


def _row(item_id):
    with get_db() as db:
        return dict(db.execute("SELECT * FROM items WHERE id = ?", (item_id,)).fetchone())


def _file(item_id):
    path = app.config.COVERS_DIR / f"{item_id}.jpg"
    return path.read_bytes() if path.exists() else None


def _files():
    return sorted(p.name for p in app.config.COVERS_DIR.iterdir())


def _assert_found_cover(item_id):
    assert (_row(item_id)["cover_path"], _file(item_id)) == (f"covers/{item_id}.jpg", FOUND)


def _assert_no_cover(item_id):
    assert (_row(item_id)["cover_path"], _files()) == (None, [])


def _assert_saved_cover(item_id):
    row = _row(item_id)
    assert _file(item_id) == MINE
    assert row["cover_path"] == f"covers/{item_id}.jpg"
    assert (row["cover_edition_isbn"], row["cover_edition_language"]) == (TYPED, "en")


@pytest.fixture
def log(client, caplog):
    """The INFO messages Shelf logged. `client` installs the handler."""
    caplog.set_level(logging.INFO, logger="app")

    def messages(part=DROPPED):
        with get_db() as db:
            return [r[0] for r in db.execute(
                "SELECT message FROM log_entries WHERE message LIKE ?", (f"%{part}%",))]

    return messages


# --- attach ----------------------------------------------------------------

ABS, HARDCOVER = ("abs_id",), ("hardcover_book_id", "media_type")
BGG, TYPE = ("bgg_id", "media_type"), ("media_type",)
CHANGES = {
    "isbn": f"isbn = '{TYPED}'", "asin": "asin = 'B00TYPED00'", "media_type": "media_type = 'ebook'",
    "title": "title = 'Emma'", "authors": "authors = 'Jane Austen'", "abs_id": "abs_id = 'li_2'",
    "hardcover_book_id": "hardcover_book_id = 99", "bgg_id": "bgg_id = 99",
}


class TestAttach:
    # The names are written out: taken from the constants, a name that leaves
    # one would take its own test with it.
    @pytest.mark.parametrize("same,name", [
        (same, name) for same, names in (
            (cover_fill.BY_EDITION, "isbn asin media_type"),
            (cover_fill.BY_TITLE, "isbn asin media_type title authors"),
            (ABS, "abs_id"), (HARDCOVER, "hardcover_book_id media_type"),
            (BGG, "bgg_id media_type"), (TYPE, "media_type"),
        ) for name in names.split()])
    def test_a_value_it_was_found_by_changed(self, db, log, same, name):
        item_id = _item(db)
        seen = cover_fill.read(item_id)
        _sets(item_id, CHANGES[name])
        assert cover_fill.attach(seen, FOUND, same=same, touch=True) is None
        _assert_no_cover(item_id)
        assert log() == [f"Cover found for item {item_id} {DROPPED}"]

    @pytest.mark.parametrize("same,name", [
        (cover_fill.BY_EDITION, "title"), (cover_fill.BY_EDITION, "authors"),
        (cover_fill.BY_TITLE, "abs_id"), (ABS, "isbn"), (ABS, "media_type"),
        (HARDCOVER, "isbn"), (BGG, "title"), (TYPE, "title")])
    def test_another_value_changed(self, db, log, same, name):
        item_id = _item(db)
        seen = cover_fill.read(item_id)
        _sets(item_id, CHANGES[name])
        assert cover_fill.attach(seen, FOUND, same=same, touch=True) == f"covers/{item_id}.jpg"
        _assert_found_cover(item_id)
        assert log() == []

    @pytest.mark.parametrize("sql", [
        "deleted_at = datetime('now')", "household_id = 2", "cover_review_dismissed = 1"])
    def test_trashed_moved_or_dismissed(self, db, log, sql):
        db.execute("INSERT INTO households (id, name) VALUES (2, 'Second')")
        item_id = _item(db)
        seen = cover_fill.read(item_id)
        _sets(item_id, sql)
        assert cover_fill.attach(seen, FOUND, same=TYPE, touch=True) is None
        _assert_no_cover(item_id)
        assert _row(item_id)["updated_at"] == STAMP
        assert len(log()) == 1

    def test_deleted(self, db, log):
        item_id = _item(db)
        seen = cover_fill.read(item_id)
        db.execute("DELETE FROM items WHERE id = ?", (item_id,))
        db.commit()
        assert cover_fill.attach(seen, FOUND, same=TYPE, touch=True) is None
        assert _files() == [] and len(log()) == 1

    def test_another_librarys_item(self, db):
        db.execute("INSERT INTO households (id, name) VALUES (2, 'Second')")
        item_id = _item(db, household_id=2)
        assert cover_fill.read(item_id) is None
        with household_scope(2):
            seen = cover_fill.read(item_id)
        assert cover_fill.attach(seen, FOUND, same=TYPE, touch=True) is None
        _assert_no_cover(item_id)

    def test_a_cover_was_saved(self, db, log):
        item_id = _item(db)
        seen = cover_fill.read(item_id)
        _saves_a_cover(item_id)
        assert cover_fill.attach(seen, FOUND, same=TYPE, touch=True) is None
        _assert_saved_cover(item_id)
        assert len(log()) == 1

    def test_the_column_was_set_and_the_file_is_the_same(self, db):
        item_id = _item(db)
        path = covers.save_uploaded_cover(item_id, MINE)
        seen = cover_fill.read(item_id)
        _sets(item_id, "cover_path = ?", path)
        assert cover_fill.attach(seen, FOUND, same=TYPE, touch=True) is None
        assert _file(item_id) == MINE

    @pytest.mark.parametrize("before", [None, FOUND])
    def test_the_file_was_replaced_and_the_column_is_still_empty(self, db, log, before):
        item_id = _item(db)
        if before:
            covers.save_uploaded_cover(item_id, before)
        seen = cover_fill.read(item_id)
        covers.save_uploaded_cover(item_id, MINE)
        assert cover_fill.attach(seen, FOUND, same=TYPE, touch=True) is None
        assert (_row(item_id)["cover_path"], _file(item_id)) == (None, MINE)
        assert len(log()) == 1

    def test_dismissed_before_the_search_or_a_leftover_file_is_no_reason(self, db):
        item_id = _item(db, cover_review_dismissed=1)
        covers.save_uploaded_cover(item_id, MINE)
        assert cover_fill.attach(cover_fill.read(item_id), FOUND, same=TYPE, touch=True)
        _assert_found_cover(item_id)

    @pytest.mark.parametrize("touch", [True, False])
    def test_touch_and_an_old_edition(self, db, touch):
        item_id = _item(db, cover_edition_isbn=OLD, cover_edition_language="en")
        cover_fill.attach(cover_fill.read(item_id), FOUND, same=TYPE, touch=touch)
        row = _row(item_id)
        assert (row["updated_at"] != STAMP) is touch
        assert (row["cover_edition_isbn"], row["cover_edition_language"]) == (None, None)

    def test_the_edition_is_stored_with_its_cover(self, db):
        item_id = _item(db)
        cover_fill.attach(cover_fill.read(item_id), FOUND, same=TYPE, touch=True,
                          edition={"edition_isbn": HIT, "edition_language": "en", "url": "x"})
        row = _row(item_id)
        assert (row["cover_edition_isbn"], row["cover_edition_language"]) == (HIT, "en")

    @pytest.mark.parametrize("content", [None, b""])
    def test_found_without_an_image(self, db, log, content):
        item_id = _item(db)
        assert cover_fill.attach(cover_fill.read(item_id), content, same=TYPE, touch=True) is None
        _assert_no_cover(item_id)
        assert log() == []

    def test_nobody_can_write_between_the_check_and_the_commit(self, db, monkeypatch):
        item_id = _item(db)
        seen = cover_fill.read(item_id)
        real, refused = covers.file_version, []

        def rival_then_real(i):
            rival = sqlite3.connect(app.config.DATABASE_PATH, timeout=0)
            try:
                rival.execute("UPDATE items SET title = 'Emma' WHERE id = ?", (i,))
                rival.commit()
            except sqlite3.OperationalError as e:
                refused.append(str(e))
            finally:
                rival.close()
            return real(i)

        monkeypatch.setattr(covers, "file_version", rival_then_real)
        assert cover_fill.attach(seen, FOUND, same=cover_fill.BY_TITLE, touch=True)
        assert refused == ["database is locked"]
        assert _row(item_id)["title"] == "Dune"

    def test_nobody_can_save_a_file_between_the_check_and_the_commit(self, db, monkeypatch):
        """An upload stores its file before it asks for the database."""
        item_id = _item(db)
        seen = cover_fill.read(item_id)
        real, saved = covers.file_version, []

        def upload():
            # Never waits, or a lock that holds would stop the test for good.
            if covers._publish_lock.acquire(blocking=False):
                try:
                    saved.append(covers.save_uploaded_cover(item_id, MINE))
                finally:
                    covers._publish_lock.release()

        def real_then_rival(i):
            version = real(i)
            with ThreadPoolExecutor(max_workers=1) as pool:
                pool.submit(upload).result()
            return version

        monkeypatch.setattr(covers, "file_version", real_then_rival)
        assert cover_fill.attach(seen, FOUND, same=TYPE, touch=True)
        assert saved == []
        _assert_found_cover(item_id)

    @pytest.mark.parametrize("before", [None, MINE])
    def test_a_commit_that_fails(self, db, monkeypatch, before):
        item_id = _item(db)
        if before:
            covers.save_uploaded_cover(item_id, before)
        seen = cover_fill.read(item_id)
        real = covers.store_cover

        def failing(name, content, *, commit, **kw):
            def commit_fails():
                raise sqlite3.OperationalError("disk I/O error")
            return real(name, content, commit=commit_fails, **kw)

        monkeypatch.setattr(covers, "store_cover", failing)
        with pytest.raises(sqlite3.OperationalError):
            cover_fill.attach(seen, FOUND, same=TYPE, touch=True)
        assert (_row(item_id)["cover_path"], _file(item_id)) == (None, before)
        assert _files() == ([f"{item_id}.jpg"] if before else [])

    @pytest.mark.parametrize("content", [b"<html>" + b"x" * 3000, b"\xff\xd8\xff" + b"x" * 150],
                             ids=["a page", "too small"])
    def test_an_image_that_is_refused(self, db, content):
        item_id = _item(db)
        covers.save_uploaded_cover(item_id, MINE)
        assert cover_fill.attach(cover_fill.read(item_id), content, same=TYPE, touch=True) is None
        assert _row(item_id)["cover_path"] is None and _row(item_id)["updated_at"] == STAMP
        assert (_file(item_id), _files()) == (MINE, [f"{item_id}.jpg"])

    def test_min_size_is_the_callers(self, db):
        item_id = _item(db)
        small = b"\xff\xd8\xff" + b"x" * 150
        assert cover_fill.attach(cover_fill.read(item_id), small, same=TYPE, touch=True,
                                 min_size=covers.MIN_COVER_SIZE)
        assert _file(item_id) == small

    def test_a_check_that_raises_stops_it(self, db):
        class Gone(Exception):
            pass

        def check(conn):
            assert conn.in_transaction
            raise Gone

        item_id = _item(db)
        with pytest.raises(Gone):
            cover_fill.attach(cover_fill.read(item_id), FOUND, same=TYPE, touch=True, check=check)
        # Before the second reading: a missing item does not hide it.
        with pytest.raises(Gone):
            cover_fill.attach({"id": 9999}, FOUND, same=TYPE, touch=True, check=check)
        _assert_no_cover(item_id)


# --- store_isbn ------------------------------------------------------------

class TestStoreIsbn:
    @pytest.mark.parametrize("sql", [
        "title = 'Emma'", "authors = 'Jane Austen'", f"isbn = '{TYPED}'", "media_type = 'ebook'",
        "source = 'photo_intake'", "deleted_at = datetime('now')"])
    def test_the_item_changed(self, db, log, sql):
        item_id = _item(db)
        seen = cover_fill.read(item_id)
        _sets(item_id, sql)
        before = _row(item_id)
        assert cover_fill.store_isbn(seen, HIT) is False
        assert _row(item_id) == before and seen["isbn"] is None
        assert log() == [f"ISBN '{HIT}' found for item {item_id} {DROPPED}"]

    def test_stored(self, db, log):
        item_id = _item(db)
        seen = cover_fill.read(item_id)
        assert cover_fill.store_isbn(seen, "0306406152") is True  # an ISBN-10
        assert (_row(item_id)["isbn"], seen["isbn"]) == (HIT, HIT)
        # The job's own ISBN is no edit: the cover is still attached.
        assert cover_fill.attach(seen, FOUND, same=cover_fill.BY_TITLE, touch=True)
        assert log() == []

    @pytest.mark.parametrize("holder,isbn,line", [
        ({}, HIT, None),
        ({"deleted_at": "2026-01-01 00:00:00"}, HIT, "held by an item in Trash"),
        (None, "978030640615X", "not a valid ISBN")])
    def test_skipped_but_still_good_for_a_cover(self, db, log, holder, isbn, line):
        item_id = _item(db)
        if holder is not None:
            _item(db, isbn=HIT, title="Other", **holder)
        seen = cover_fill.read(item_id)
        assert cover_fill.store_isbn(seen, isbn) is True
        assert _row(item_id)["isbn"] is None and seen["isbn"] is None
        assert log() == []
        assert line is None or len(log(line)) == 1

    def test_nobody_can_write_between_the_check_and_the_write(self, db, monkeypatch):
        item_id = _item(db)
        seen = cover_fill.read(item_id)

        def rival(_):
            conn = sqlite3.connect(app.config.DATABASE_PATH, timeout=0)
            try:
                with pytest.raises(sqlite3.OperationalError, match="locked"):
                    conn.execute("UPDATE items SET title = 'Emma' WHERE id = ?", (item_id,))
            finally:
                conn.close()

        monkeypatch.setattr(covers, "file_version", rival)
        assert cover_fill.store_isbn(seen, HIT) is True


# --- the download with `into` ----------------------------------------------

def _answers(monkeypatch, answer):
    """Every image request is answered by `answer(url)`: bytes, or None for a 404."""
    asked = []

    async def fake(client, url, **kw):
        asked.append(str(url))
        body = answer(str(url))
        return httpx.Response(200 if body else 404, request=httpx.Request("GET", url)), body

    monkeypatch.setattr(outbound, "fetch_capped", fake)
    return asked


class TestStagedDownload:
    @pytest.mark.parametrize("staged", [covers.Staged(), None])
    async def test_a_page_that_is_no_image_goes_on_to_the_next_source(self, monkeypatch, staged):
        asked = _answers(monkeypatch, lambda url: FOUND if "amazon" in url else b"<html>" + b"x" * 3000)
        assert await covers.download_cover(7, OLD, None, None, None, into=staged) == "covers/7.jpg"
        assert len(asked) == 2
        if staged:
            assert (staged.content, _files()) == (FOUND, [])
        else:
            assert _file(7) == FOUND

    async def test_every_source_passes_it_on(self, monkeypatch):
        """All seven of `download_cover`, one at a time (G115)."""
        from app.services import porbase

        async def porbase_url(isbn, client):
            return "https://rnod.bnportugal.gov.pt/x.jpg"

        monkeypatch.setattr(porbase, "cover_url", porbase_url)
        for part, isbn in [("/b/id/5-L", None), ("/b/isbn/", OLD), ("hardcover.app", None),
                           ("portal.dnb.de", "9783161484100"), ("ssl-images-amazon", OLD),
                           ("books.google.com", None), ("bnportugal", "9789720046710")]:
            _answers(monkeypatch, lambda url: FOUND if part in url else None)
            staged = covers.Staged()
            assert await covers.download_cover(
                7, isbn, "https://books.google.com/x.jpg", 5, None,
                hardcover_cover_url="https://assets.hardcover.app/x.jpg", into=staged), part
            assert (staged.content, _files()) == (FOUND, []), part

    async def test_audnexus_and_librarything_pass_it_on(self, monkeypatch):
        from app.services import audnexus

        async def lookup(*a, **k):
            return provider_result.found("audnexus", {"cover_url": "https://m.media-amazon.com/x.jpg"})

        async def candidates(*a):
            yield provider_result.found("google", {"url": "https://books.google.com/x.jpg"})

        monkeypatch.setattr(audnexus, "lookup", lookup)
        monkeypatch.setattr(librarything, "_candidates", candidates)
        _answers(monkeypatch, lambda url: FOUND)
        for call in (lambda s: audnexus.cover_for_item(7, "B00", None, into=s),
                     lambda s: librarything.download_cover(7, OLD, "t", None, into=s)):
            staged = covers.Staged()
            assert await call(staged)
            assert (staged.content, _files()) == (FOUND, [])


class TestFileVersion:
    def test_missing_replaced_and_unreadable(self, monkeypatch):
        assert covers.file_version(7) is None
        covers.save_uploaded_cover(7, MINE)
        first = covers.file_version(7)
        covers.save_uploaded_cover(7, MINE)
        assert first and covers.file_version(7) != first

        def denied(*a, **k):
            raise PermissionError
        monkeypatch.setattr(covers.os, "stat", denied)
        with pytest.raises(PermissionError):
            covers.file_version(7)


# --- the cover job ----------------------------------------------------------

URL = "https://covers.openlibrary.org/b/id/1-L.jpg"
NO_COVER = "cover_review_dismissed = 1"


def _nothing(item_id):
    pass


def _writes_only_the_file(item_id):
    """The gap in `cover_select`: the file is saved, the column not yet."""
    covers.save_uploaded_cover(item_id, MINE)


def _fetches(monkeypatch, item_id, act=_nothing):
    """Every image request runs `act(item_id)` once, then answers FOUND."""
    asked = []

    async def fake(client, url, **kw):
        if not asked:
            act(item_id)
        asked.append(str(url))
        return httpx.Response(200, request=httpx.Request("GET", url)), FOUND

    monkeypatch.setattr(outbound, "fetch_capped", fake)
    return asked


def _searches(monkeypatch, item_id, act=_nothing, isbn=HIT, url=URL):
    """The title search runs `act(item_id)`, then answers `isbn` and `url`."""
    asked = []

    async def fake(title, authors, client, **_):
        asked.append(title)
        act(item_id)
        return isbn, url

    monkeypatch.setattr(items_common, "_search_isbn_for_item", fake)
    return asked


def _set(sql, *args):
    return lambda item_id: _sets(item_id, sql, *args)


class TestTheFoundIsbn:
    @pytest.mark.parametrize("sql,left", [
        (f"isbn = '{TYPED}'", TYPED), ("title = 'Emma'", None), ("authors = 'Jane Austen'", None),
        ("media_type = 'ebook'", None), ("source = 'photo_intake'", None)])
    async def test_the_item_changed_during_the_search(self, db, monkeypatch, sql, left):
        item_id = _item(db)
        _searches(monkeypatch, item_id, _set(sql), url=None)
        asked = _fetches(monkeypatch, item_id)
        assert await items_common.resolve_missing_cover(item_id, None) is None
        assert _row(item_id)["isbn"] == left
        assert asked == []  # the ISBN is not used to look for a cover either
        _assert_no_cover(item_id)

    @pytest.mark.parametrize("url", [URL, None])
    async def test_nothing_changed(self, db, monkeypatch, url):
        """The job accepts the ISBN it stored itself."""
        item_id = _item(db)
        _searches(monkeypatch, item_id, url=url)
        _fetches(monkeypatch, item_id)
        assert await items_common.resolve_missing_cover(item_id, None) == f"covers/{item_id}.jpg"
        row = _row(item_id)
        assert row["isbn"] == HIT and row["updated_at"] != STAMP
        _assert_found_cover(item_id)

    async def test_one_with_no_cover_costs_no_librarything_lookup(self, db, monkeypatch):
        db.execute("INSERT INTO settings (key, value) VALUES ('librarything_token', 't')")
        item_id = _item(db)
        _searches(monkeypatch, item_id, url=None)
        _answers(monkeypatch, lambda url: None)
        asked = []

        async def related(*args, **kwargs):
            asked.append(args)
            return None, None

        monkeypatch.setattr(librarything, "download_cover", related)
        assert await items_common.resolve_missing_cover(item_id, None) is None
        assert _row(item_id)["isbn"] == HIT
        assert asked == []


class TestWhichCoversAreKept:
    async def test_a_new_title_during_an_isbn_download(self, db, monkeypatch):
        item_id = _item(db, isbn=OLD)
        _fetches(monkeypatch, item_id, _set("title = 'Dune, corrected'"))
        assert await items_common.resolve_missing_cover(item_id, None)
        _assert_found_cover(item_id)

    @pytest.mark.parametrize("sql", ["title = 'Emma'", f"isbn = '{TYPED}'"])
    async def test_a_new_title_or_isbn_during_the_title_search(self, db, monkeypatch, sql):
        item_id = _item(db)
        _searches(monkeypatch, item_id, _set(sql))
        _fetches(monkeypatch, item_id)
        assert await items_common.resolve_missing_cover(item_id, None) is None
        _assert_no_cover(item_id)

    async def test_a_new_title_while_the_title_searchs_cover_loads(self, db, monkeypatch):
        item_id = _item(db, isbn=OLD)
        _searches(monkeypatch, item_id)
        rename = _set("title = 'Emma'")

        async def fake(client, url, **kw):
            if url == URL:
                rename(item_id)
            return httpx.Response(200 if url == URL else 404, request=httpx.Request("GET", url)), FOUND

        monkeypatch.setattr(outbound, "fetch_capped", fake)
        assert await items_common.resolve_missing_cover(item_id, None) is None
        _assert_no_cover(item_id)

    async def test_photo_intake_keeps_the_cover_and_not_the_isbn(self, db, monkeypatch):
        item_id = _item(db)
        _searches(monkeypatch, item_id, _set("source = 'photo_intake'"))
        _fetches(monkeypatch, item_id)
        assert await items_common.resolve_missing_cover(item_id, None)
        assert _row(item_id)["isbn"] is None
        _assert_found_cover(item_id)


class TestTheItemChangedDuringTheDownload:
    async def test_a_cover_was_saved(self, db, monkeypatch):
        item_id = _item(db, isbn=OLD)
        _fetches(monkeypatch, item_id, _saves_a_cover)
        assert await items_common.resolve_missing_cover(item_id, None) is None
        _assert_saved_cover(item_id)

    async def test_only_the_file_was_saved_yet(self, db, monkeypatch):
        item_id = _item(db, isbn=OLD)
        _fetches(monkeypatch, item_id, _writes_only_the_file)
        assert await items_common.resolve_missing_cover(item_id, None) is None
        assert (_row(item_id)["cover_path"], _file(item_id)) == (None, MINE)

    @pytest.mark.parametrize("sql", ["deleted_at = datetime('now')", NO_COVER])
    async def test_trashed_or_no_cover_said(self, db, monkeypatch, sql):
        item_id = _item(db, isbn=OLD)
        _fetches(monkeypatch, item_id, _set(sql))
        assert await items_common.resolve_missing_cover(item_id, None) is None
        _assert_no_cover(item_id)
        assert _row(item_id)["updated_at"] == STAMP

    async def test_deleted(self, db, monkeypatch):
        item_id = _item(db, isbn=OLD)

        def purge(i):
            with get_db() as conn:
                conn.execute("DELETE FROM items WHERE id = ?", (i,))

        _fetches(monkeypatch, item_id, purge)
        assert await items_common.resolve_missing_cover(item_id, None) is None
        assert _files() == []


class TestRetypedWhileItWaited:
    async def test_a_disc_is_never_searched_for_as_a_book(self, db, monkeypatch):
        """A sweep chose it as a book; it is a DVD by its turn (G29, G303)."""
        item_id = _item(db, upc="025192024825")
        _sets(item_id, "media_type = 'dvd'")
        searched, asked = _searches(monkeypatch, item_id), _fetches(monkeypatch, item_id)
        assert await items_common.resolve_missing_cover(item_id, None) is None
        assert (searched, asked) == ([], [])
        assert (_row(item_id)["isbn"], _row(item_id)["upc"]) == (None, "025192024825")
        _assert_no_cover(item_id)

    async def test_a_magazines_own_image_is_still_stored(self, db, monkeypatch):
        item_id = _item(db, media_type="magazine")
        _fetches(monkeypatch, item_id)
        assert await items_common.resolve_missing_cover(
            item_id, None, {"cover_url": URL, "skip_title_search": True})
        _assert_found_cover(item_id)


class TestTheQueue:
    async def _run(self):
        return await cover_queue.process_one(None), cover_queue.stats()

    async def test_a_dropped_cover_is_not_tried_again(self, db, monkeypatch):
        item_id = _item(db, isbn=OLD)
        asked = _fetches(monkeypatch, item_id, _saves_a_cover)
        cover_queue.enqueue(item_id)
        assert await self._run() == (False, {"queued": 0, "failed": 0})
        assert len(asked) == 1
        _assert_saved_cover(item_id)

    async def test_a_database_error_is_tried_again(self, db, monkeypatch):
        item_id = _item(db, isbn=OLD)
        _fetches(monkeypatch, item_id)

        def busy(*args, **kwargs):
            raise sqlite3.OperationalError("database is locked")

        monkeypatch.setattr(cover_fill, "attach", busy)
        cover_queue.enqueue(item_id, {"cover_id": 5})
        assert await self._run() == (False, {"queued": 1, "failed": 0})
        assert cover_queue._get_queue().get_nowait().expected == {
            "isbn": OLD, "asin": None, "media_type": "book", "file": None, "cover_review_dismissed": 0}

    @pytest.mark.parametrize("hints", [{"cover_id": 5}, {"cover_url": URL}, {"hardcover_cover_url": URL}])
    async def test_the_isbn_was_corrected_while_a_hint_waited(self, db, monkeypatch, log, hints):
        item_id = _item(db, isbn=OLD)
        asked = _fetches(monkeypatch, item_id)
        cover_queue.enqueue(item_id, hints)
        _sets(item_id, "isbn = ?", HIT)
        assert await self._run() == (False, {"queued": 0, "failed": 0})
        assert asked == []
        _assert_no_cover(item_id)
        assert len(log("the item changed while it waited")) == 1

    @pytest.mark.parametrize("hints", [{"cover_id": 5}, None, {"cover_id": None, "cover_url": None}])
    async def test_a_new_title_or_a_job_without_a_hint_goes_on(self, db, monkeypatch, hints):
        item_id = _item(db, isbn=OLD)
        asked = _fetches(monkeypatch, item_id)
        cover_queue.enqueue(item_id, hints)
        _sets(item_id, "title = 'Dune, corrected'")
        if not (hints and hints["cover_id"]):
            _sets(item_id, "isbn = ?", HIT)  # looked up as it is now
        assert (await self._run())[0] is True
        assert hints and hints["cover_id"] or HIT in asked[0]
        _assert_found_cover(item_id)

    @pytest.mark.parametrize("act", [_set(NO_COVER), _writes_only_the_file], ids=["no cover said", "only its file yet"])
    @pytest.mark.parametrize("queue_it", [
        lambda item_id: cover_queue.enqueue(item_id),
        lambda item_id: cover_queue.enqueue(item_id, {"cover_id": 5}),
        lambda item_id: cover_queue.enqueue_many([item_id]),
        lambda item_id: cover_queue.requeue_recent_missing(),
    ], ids=["one", "with a hint", "many", "at startup"])
    async def test_an_answer_given_while_the_job_waited(self, db, monkeypatch, queue_it, act):
        item_id = _item(db, isbn=OLD)
        asked = _fetches(monkeypatch, item_id)
        queue_it(item_id)
        act(item_id)
        left = _file(item_id)
        assert await self._run() == (False, {"queued": 0, "failed": 0})
        assert (asked, _row(item_id)["cover_path"], _file(item_id)) == ([], None, left)

    @pytest.mark.parametrize("act", [_set(NO_COVER), _writes_only_the_file], ids=["no cover said", "only its file yet"])
    async def test_an_answer_given_during_an_attempt_that_failed(self, db, monkeypatch, act):
        """The retry must not take the answer for the item's starting state."""
        item_id = _item(db, isbn=OLD)
        asked = _fetches(monkeypatch, item_id, act)
        real, calls = cover_fill.attach, []

        def busy_once(*args, **kwargs):
            calls.append(args)
            if len(calls) == 1:
                raise sqlite3.OperationalError("database is locked")
            return real(*args, **kwargs)

        monkeypatch.setattr(cover_fill, "attach", busy_once)
        monkeypatch.setattr(cover_queue, "RETRY_BACKOFF", (0.0, 0.0))
        cover_queue.enqueue(item_id)
        assert await self._run() == (False, {"queued": 1, "failed": 0})
        left = _file(item_id)
        assert await self._run() == (False, {"queued": 0, "failed": 0})
        assert (len(asked), _row(item_id)["cover_path"], _file(item_id)) == (1, None, left)

    async def test_an_attempt_that_failed_is_still_tried_again(self, db, monkeypatch):
        """Control: a failed commit puts the old file back as it was."""
        item_id = _item(db, isbn=OLD)
        covers.save_uploaded_cover(item_id, MINE)  # a leftover file
        _fetches(monkeypatch, item_id)
        real, calls = covers.store_cover, []

        def fails_once(name, content, *, commit, **kwargs):
            calls.append(name)

            def commit_fails():
                raise sqlite3.OperationalError("disk I/O error")
            return real(name, content, commit=commit_fails if len(calls) == 1 else commit, **kwargs)

        monkeypatch.setattr(covers, "store_cover", fails_once)
        monkeypatch.setattr(cover_queue, "RETRY_BACKOFF", (0.0, 0.0))
        cover_queue.enqueue(item_id)
        assert (await self._run())[0] is False
        assert (await self._run())[0] is True
        _assert_found_cover(item_id)

    async def test_a_covers_folder_that_cannot_be_read_still_queues(self, db, monkeypatch):
        item_id = _item(db, isbn=OLD)

        def denied(i):
            raise PermissionError("covers")

        with monkeypatch.context() as m:
            m.setattr(covers, "file_version", denied)
            assert cover_queue.enqueue_many([item_id]) == 1
        _fetches(monkeypatch, item_id)
        assert (await self._run())[0] is True

    def test_a_batch_is_read_in_one_connection(self, db, monkeypatch):
        ids = [_item(db, isbn=None, title=f"T{n}") for n in range(3)]
        opened = []

        def counted(*args, **kwargs):
            opened.append(1)
            return get_db(*args, **kwargs)

        monkeypatch.setattr(cover_queue, "get_db", counted)
        assert cover_queue.enqueue_many(ids) == 3
        assert len(opened) == 1


# --- Retry cover, and the sweeps ---------------------------------------------

DISC = {"isbn": "025192024825", "media_type": "dvd"}


class TestRetryCover:
    @pytest.mark.parametrize("kind", [{"isbn": OLD}, DISC], ids=["book", "dvd"])
    def test_a_cover_saved_meanwhile_is_the_answer(self, editor_client, db, monkeypatch, kind):
        item_id = _item(db, **kind)
        _fetches(monkeypatch, item_id, _saves_a_cover)
        r = editor_client.post(f"/api/items/{item_id}/retry-cover")
        assert r.json() == {"ok": True, "cover_path": f"covers/{item_id}.jpg"}
        _assert_saved_cover(item_id)

    def test_a_disc_with_nothing_saved(self, editor_client, db, monkeypatch):
        item_id = _item(db, **DISC)
        _fetches(monkeypatch, item_id)
        r = editor_client.post(f"/api/items/{item_id}/retry-cover")
        assert r.json() == {"ok": True, "cover_path": f"covers/{item_id}.jpg"}
        _assert_found_cover(item_id)
        assert _row(item_id)["updated_at"] != STAMP

    @pytest.mark.parametrize("kind", [{"isbn": OLD}, DISC], ids=["book", "dvd"])
    def test_an_item_marked_as_having_none_earlier(self, editor_client, db, monkeypatch, kind):
        item_id = _item(db, cover_review_dismissed=1, **kind)
        _fetches(monkeypatch, item_id)
        assert editor_client.post(f"/api/items/{item_id}/retry-cover").json()["ok"] is True
        _assert_found_cover(item_id)

    @pytest.mark.parametrize("kind", [{"isbn": OLD}, DISC], ids=["book", "dvd"])
    def test_a_cover_dropped_because_the_item_changed_is_told(self, editor_client, db, monkeypatch, kind):
        item_id = _item(db, **kind)
        _fetches(monkeypatch, item_id, _set(NO_COVER))
        r = editor_client.post(f"/api/items/{item_id}/retry-cover")
        assert r.json()["message"].startswith("The item was changed during the search")
        _assert_no_cover(item_id)

    @pytest.mark.parametrize("kind", [{"isbn": OLD}, DISC], ids=["book", "dvd"])
    def test_a_full_disk_is_no_cover(self, editor_client, db, monkeypatch, kind):
        item_id = _item(db, **kind)
        _fetches(monkeypatch, item_id)

        def full(*args, **kwargs):
            raise OSError("No space left on device")

        monkeypatch.setattr(covers, "store_cover", full)
        r = editor_client.post(f"/api/items/{item_id}/retry-cover")
        assert (r.status_code, r.json()) == (200, {"ok": False, "message": "No cover found"})
        _assert_no_cover(item_id)


def _sweep(client):
    """The stream's words in item order, and its totals."""
    text = client.get("/api/covers/bulk-retry/stream").text
    *lines, done = [json.loads(x[6:]) for x in text.splitlines() if x.startswith("data: ")]
    return [x["status"] for x in lines], (done["success"], done["failed"])


def _title_search(monkeypatch, answers=lambda title: None):
    """The title search answers `answers(title)` as the cover URL; returns the titles asked."""
    asked = []

    async def search(title, authors, client, **_):
        asked.append(title)
        return None, answers(title)

    monkeypatch.setattr(items_common, "_search_isbn_for_item", search)
    return asked


def test_both_sweeps_count_a_dropped_cover_as_failed(admin_client, db, monkeypatch):
    item_id = _item(db, isbn=OLD)
    trash = _set(NO_COVER)
    _fetches(monkeypatch, item_id, trash)
    assert admin_client.post("/api/covers/bulk-retry").json() == {"success": 0, "failed": 1, "total": 1}
    _sets(item_id, "cover_review_dismissed = 0")
    _fetches(monkeypatch, item_id, trash)
    assert _sweep(admin_client) == (["skipped"], (0, 1))
    _assert_no_cover(item_id)


@pytest.mark.parametrize("change", [
    "deleted_at = datetime('now')", "media_type = 'dvd'", "cover_path = 'covers/mine.jpg'",
], ids=["trashed", "retyped", "covered"])
def test_the_sweep_skips_an_item_changed_before_its_turn(admin_client, db, monkeypatch, change):
    first, second = _item(db), _item(db, title="Emma")
    _fetches(monkeypatch, first)

    def changes_the_next(title):
        _sets(second, change)
        return URL

    searched = _title_search(monkeypatch, changes_the_next)

    assert _sweep(admin_client) == (["found", "skipped"], (1, 1))
    assert searched == ["Dune"] and _file(second) is None


@pytest.mark.parametrize("change", ["title = 'Emma'", "deleted_at = datetime('now')"], ids=["renamed", "trashed"])
def test_the_sweep_skips_an_item_changed_while_its_isbn_was_searched(admin_client, db, monkeypatch, change):
    item_id = _item(db)
    _searches(monkeypatch, item_id, _set(change), url=None)

    assert _sweep(admin_client) == (["skipped"], (0, 1))
    assert db.execute("SELECT isbn FROM items WHERE id = ?", (item_id,)).fetchone()["isbn"] is None
    _assert_no_cover(item_id)


def test_the_sweep_says_not_found_for_an_empty_answer(admin_client, db, monkeypatch):
    item_id = _item(db)
    searched = _title_search(monkeypatch)

    assert _sweep(admin_client) == (["not found"], (0, 1))
    assert searched == ["Dune"]
    _assert_no_cover(item_id)


# --- Audiobookshelf ------------------------------------------------------------

ABS_URL = "http://abs.example:13378"


async def _abs_sync(item_id, act=_nothing):
    """One library with this one item, whose cover request runs `act`."""
    def cover(request):
        act(item_id)
        return httpx.Response(200, content=FOUND)

    record = {"id": "li_1", "media": {"metadata": {"title": "Dune"}, "duration": None, "numAudioFiles": 1}}
    with respx.mock(assert_all_called=False) as router:
        router.get(f"{ABS_URL}/api/libraries").mock(return_value=httpx.Response(
            200, json={"libraries": [{"id": "l", "name": "A", "mediaType": "book"}]}))
        router.get(f"{ABS_URL}/api/libraries/l/items").mock(
            return_value=httpx.Response(200, json={"results": [record]}))
        asked = router.get(f"{ABS_URL}/api/items/li_1/cover").mock(side_effect=cover)
        await audiobookshelf.sync(ABS_URL, "t")
    return asked.call_count


class TestAudiobookshelf:
    @pytest.mark.parametrize("act,check", [
        (_saves_a_cover, _assert_saved_cover), (_set(NO_COVER), _assert_no_cover),
        (_set("abs_id = 'li_2'"), _assert_no_cover), (_set("deleted_at = datetime('now')"), _assert_no_cover),
    ], ids=["cover saved", "no cover said", "unlinked", "trashed"])
    async def test_the_item_changed_during_the_download(self, db, act, check):
        item_id = _item(db, media_type="audiobook", abs_id="li_1")
        assert await _abs_sync(item_id, act) == 1
        check(item_id)

    async def test_nothing_changed_that_matters(self, db):
        item_id = _item(db, media_type="audiobook", abs_id="li_1")

        def rename(i):
            _sets(i, "title = 'Dune, corrected', updated_at = ?", STAMP)

        assert await _abs_sync(item_id, rename) == 1
        _assert_found_cover(item_id)
        assert _row(item_id)["updated_at"] == STAMP

    async def test_a_cover_saved_before_the_download_costs_no_request(self, db, monkeypatch):
        item_id = _item(db, media_type="audiobook", abs_id="li_1")
        real = audiobookshelf._sync_item

        def then_saved(**kwargs):
            outcome = real(**kwargs)
            _saves_a_cover(item_id)
            return outcome

        monkeypatch.setattr(audiobookshelf, "_sync_item", then_saved)
        assert await _abs_sync(item_id) == 0
        _assert_saved_cover(item_id)


# --- Komga, RomM and music artwork ----------------------------------------------

SYNCED = {"komga": "comic", "romm": "video_game", "music": "cd"}


async def _ingests(monkeypatch, which, item_id, act=_nothing, body=FOUND):
    """The one cover step of each; its image request runs `act`."""
    def answer(request):
        act(item_id)
        return httpx.Response(200, content=body)

    if which != "music":
        async with httpx.AsyncClient(transport=httpx.MockTransport(answer)) as client:
            if which == "komga":
                return await komga_sync._ingest_cover(client, "http://k.example", "k", item_id, "x")
            return await romm_sync._ingest_cover(client, "http://r.example", "k", item_id, "/assets/c.jpg")

    async def art(*args):
        return provider_result.found("coverartarchive", [
            {"url": "https://coverartarchive.org/release/x/1.jpg", "front": True}])

    monkeypatch.setattr(musicbrainz, "cover_art", art)
    _fetches(monkeypatch, item_id, act)
    await music._apply_release_artwork(item_id, "x")


@pytest.mark.parametrize("which", SYNCED)
class TestTheOtherAutomaticCovers:
    @pytest.mark.parametrize("act,check", [
        (_saves_a_cover, _assert_saved_cover), (_set("media_type = 'dvd'"), _assert_no_cover),
        (_set(NO_COVER), _assert_no_cover), (_set("deleted_at = datetime('now')"), _assert_no_cover),
    ], ids=["cover saved", "retyped", "no cover said", "trashed"])
    async def test_the_item_changed_during_the_download(self, db, monkeypatch, which, act, check):
        item_id = _item(db, media_type=SYNCED[which], upc="025192024825")
        assert not await _ingests(monkeypatch, which, item_id, act)
        check(item_id)

    async def test_a_new_title_does_not_matter(self, db, monkeypatch, which):
        item_id = _item(db, media_type=SYNCED[which])
        stored = await _ingests(monkeypatch, which, item_id, _set("title = 'Dune, corrected'"))
        assert stored is (None if which == "music" else True)
        _assert_found_cover(item_id)
        assert _row(item_id)["updated_at"] != STAMP

    async def test_an_item_with_a_cover_is_left_alone(self, db, monkeypatch, which):
        item_id = _item(db, media_type=SYNCED[which])
        _saves_a_cover(item_id)
        asked = []
        await _ingests(monkeypatch, which, item_id, asked.append)
        assert asked == []
        _assert_saved_cover(item_id)


async def test_komga_keeps_a_small_thumbnail(db, monkeypatch):
    item_id = _item(db, media_type="comic")
    small = b"\xff\xd8\xff" + b"x" * 150
    assert await _ingests(monkeypatch, "komga", item_id, body=small) is True
    assert _file(item_id) == small


@pytest.mark.parametrize("name", ["store_cover", "file_version"])
async def test_a_file_error_does_not_undo_a_filed_release(db, monkeypatch, name):
    item_id = _item(db, media_type="cd")

    def denied(*args, **kwargs):
        raise PermissionError("covers")

    monkeypatch.setattr(covers, name, denied)
    await _ingests(monkeypatch, "music", item_id)
    assert _row(item_id)["cover_path"] is None


# --- Update from BGG ------------------------------------------------------------

BGG_COVER = "https://cf.geekdo-images.com/a.jpg"
GAME = {"title": "CATAN", "publisher": "KOSMOS", "publish_year": 1995, "bgg_id": 13, "cover_url": BGG_COVER}


@pytest.fixture
def bgg_answers(monkeypatch):
    """`bgg_answers(item_id, act)`: the BGG lookup runs `act`, then answers GAME."""
    def stub(item_id, act=_nothing, game=GAME):
        async def look(*args, **kwargs):
            act(item_id)
            return provider_result.found("bgg", dict(game))

        async def search(*args, **kwargs):
            act(item_id)
            return provider_result.found("bgg", [dict(game)])

        monkeypatch.setattr(bgg, "lookup_game", look)
        monkeypatch.setattr(bgg, "search_games", search)
        monkeypatch.setattr(items_board_games, "_credentials", lambda: ("t", None))
    return stub


def _game(db, **kw):
    return _item(db, **{"title": "Placeholder", "authors": None, "media_type": "board_game", "bgg_id": 13, **kw})


def _update(client, item_id):
    return client.post(f"/api/board-games/{item_id}/refresh")


class TestUpdateFromBgg:
    def test_a_publisher_and_a_title_typed_meanwhile_stay(self, editor_client, db, monkeypatch, bgg_answers):
        item_id = _game(db)
        bgg_answers(item_id, _set("publisher = 'Typed', title = 'Siedler'"))
        _fetches(monkeypatch, item_id)
        assert _update(editor_client, item_id).headers["HX-Redirect"] == f"/item/{item_id}"
        row = _row(item_id)
        assert (row["publisher"], row["title"], row["publish_year"]) == ("Typed", "Siedler", 1995)
        _assert_found_cover(item_id)

    @pytest.mark.parametrize("act,title", [
        (_set("title = 'Catan'"), "Catan"), (_nothing, "Die Siedler von Catan")], ids=["corrected", "unchanged"])
    def test_a_title_corrected_to_bggs_name_is_not_translated(
            self, editor_client, db, monkeypatch, bgg_answers, act, title):
        item_id = _game(db, title="Placeholder" if title == "Catan" else "Catan")
        bgg_answers(item_id, act)
        _fetches(monkeypatch, item_id)
        monkeypatch.setattr(bgg, "localize", lambda meta, locale: {
            **meta, "title": "Die Siedler von Catan", "original_title": "CATAN"})
        _update(editor_client, item_id)
        row = _row(item_id)
        assert (row["title"], row["publisher"], row["original_title"]) == (title, "KOSMOS", "CATAN")

    @pytest.mark.parametrize("sql", [
        "deleted_at = datetime('now')", "media_type = 'dvd'", "bgg_id = 99", "bgg_id = NULL"])
    def test_no_longer_that_game(self, editor_client, db, monkeypatch, bgg_answers, sql):
        item_id = _game(db, upc="4002051693602")
        bgg_answers(item_id, _set(sql))
        asked = _fetches(monkeypatch, item_id)
        assert _update(editor_client, item_id).status_code == 404
        row = _row(item_id)
        assert (row["publisher"], row["updated_at"], asked) == (None, STAMP, [])
        _assert_no_cover(item_id)

    def test_a_game_without_an_id_gets_the_id_and_its_cover(self, editor_client, db, monkeypatch, bgg_answers):
        item_id = _game(db, title="Catan", bgg_id=None)
        bgg_answers(item_id)
        _fetches(monkeypatch, item_id)
        _update(editor_client, item_id)
        assert _row(item_id)["bgg_id"] == 13
        _assert_found_cover(item_id)

    def test_a_game_without_an_id_renamed_meanwhile_is_not_that_game(
            self, editor_client, db, monkeypatch, bgg_answers):
        """It was found by its title, so nothing found belongs to the new one."""
        item_id = _game(db, title="Catan", bgg_id=None)
        bgg_answers(item_id, _set("title = 'Chess'"))
        asked = _fetches(monkeypatch, item_id)
        assert _update(editor_client, item_id).status_code == 404
        row = _row(item_id)
        assert (row["title"], row["bgg_id"], row["publisher"], row["updated_at"], asked) == (
            "Chess", None, None, STAMP, [])
        _assert_no_cover(item_id)

    def test_a_game_without_an_id_whose_title_only_changed_case(self, editor_client, db, monkeypatch, bgg_answers):
        item_id = _game(db, title="Catan", bgg_id=None)
        bgg_answers(item_id, _set("title = 'CATAN '"))
        _fetches(monkeypatch, item_id)
        _update(editor_client, item_id)
        assert _row(item_id)["bgg_id"] == 13
        _assert_found_cover(item_id)

    @pytest.mark.parametrize("act,check", [
        (_saves_a_cover, _assert_saved_cover), (_set(NO_COVER), _assert_no_cover),
        (_set("bgg_id = 99"), _assert_no_cover)], ids=["cover saved", "no cover said", "another game"])
    def test_the_item_changed_during_the_download(self, editor_client, db, monkeypatch, bgg_answers, act, check):
        item_id = _game(db)
        bgg_answers(item_id)
        _fetches(monkeypatch, item_id, act)
        assert "HX-Redirect" in _update(editor_client, item_id).headers
        check(item_id)

    @pytest.mark.parametrize("act", [_saves_a_cover, _writes_only_the_file, _set(NO_COVER)],
                             ids=["cover saved", "only its file yet", "no cover said"])
    def test_an_answer_about_the_cover_during_the_lookup(self, editor_client, db, monkeypatch, bgg_answers, act):
        """Read before the lookup, or "no cover" would look like an old answer."""
        item_id = _game(db)
        bgg_answers(item_id, act)
        asked = _fetches(monkeypatch, item_id)
        _update(editor_client, item_id)
        assert _row(item_id)["publisher"] == "KOSMOS"
        assert (asked, _file(item_id)) == ([], None if act not in (_saves_a_cover, _writes_only_the_file) else MINE)

    def test_the_cover_alone_does_not_touch(self, editor_client, db, monkeypatch, bgg_answers):
        item_id = _game(db)
        bgg_answers(item_id, game={"title": "CATAN", "bgg_id": 13, "cover_url": BGG_COVER})
        _fetches(monkeypatch, item_id)
        _update(editor_client, item_id)
        _assert_found_cover(item_id)
        assert _row(item_id)["updated_at"] == STAMP

    @pytest.mark.parametrize("name", ["store_cover", "file_version"])
    def test_a_file_error_keeps_the_details(self, editor_client, db, monkeypatch, bgg_answers, name):
        item_id = _game(db)
        bgg_answers(item_id)
        _fetches(monkeypatch, item_id)

        def denied(*args, **kwargs):
            raise PermissionError("covers")

        monkeypatch.setattr(covers, name, denied)
        assert "HX-Redirect" in _update(editor_client, item_id).headers
        assert (_row(item_id)["publisher"], _row(item_id)["cover_path"]) == ("KOSMOS", None)

    def test_nobody_can_write_between_the_check_and_the_fields(self, editor_client, db, monkeypatch, bgg_answers):
        item_id = _game(db)
        bgg_answers(item_id)
        _fetches(monkeypatch, item_id)
        real, refused = item_write.update_item_fields, []

        def rival_then_real(conn, i, fields):
            rival = sqlite3.connect(app.config.DATABASE_PATH, timeout=0)
            try:
                rival.execute("UPDATE items SET publisher = 'Typed' WHERE id = ?", (i,))
                rival.commit()
            except sqlite3.OperationalError as e:
                refused.append(str(e))
            finally:
                rival.close()
            real(conn, i, fields)

        monkeypatch.setattr(item_write, "update_item_fields", rival_then_real)
        _update(editor_client, item_id)
        assert refused == ["database is locked"]


# --- the Hardcover import ---------------------------------------------------------

HC_A, HC_B = "https://assets.hardcover.app/a.jpg", "https://assets.hardcover.app/b.jpg"


@pytest.fixture
def imports(admin_client, admin_user, monkeypatch):
    """`imports(books, answer, query)`: run the import. `answer(url)` gives each
    image's bytes, or None. Returns the frames and the addresses asked for."""
    _with_token(admin_user["id"])

    def run(books, answer=lambda url: FOUND, query=""):
        async def me(token):
            return 1

        async def shelf(token, user_id, status_ids=None, client=None):
            return books

        monkeypatch.setattr(hardcover_svc, "get_user_id", me)
        monkeypatch.setattr(hardcover_svc, "get_user_books", shelf)
        asked = _answers(monkeypatch, answer)
        return _events(admin_client.get("/api/hardcover/import/stream" + query)), asked

    return run


def _numbered(n):
    return f"https://assets.hardcover.app/{n}.jpg"


def _hc_book(book_id, url=HC_A, **kw):
    return {**_book(book_id, 100 + book_id), "cover_url": url, **kw}


def _linked(db, book_id=11, **kw):
    return _item(db, hardcover_book_id=book_id, **kw)


class TestHardcoverImport:
    @pytest.mark.parametrize("act,check", [
        (_saves_a_cover, _assert_saved_cover), (_set(NO_COVER), _assert_no_cover),
        (_set("hardcover_book_id = 99"), _assert_no_cover), (_nothing, _assert_found_cover),
    ], ids=["cover saved", "no cover said", "another book", "unchanged"])
    def test_the_item_changed_during_the_download(self, db, imports, act, check):
        item_id = _linked(db)

        def answer(url):
            act(item_id)
            return FOUND

        events, _ = imports([_hc_book(11)], answer)
        assert events[-1]["type"] == "done"
        check(item_id)

    def test_a_cover_saved_between_the_two_phases_costs_no_request(self, db, imports, monkeypatch):
        item_id = _linked(db)
        real = hardcover_router._import_single_book_metadata

        def then_saved(*args, **kwargs):
            result = real(*args, **kwargs)
            _saves_a_cover(item_id)
            return result

        monkeypatch.setattr(hardcover_router, "_import_single_book_metadata", then_saved)
        assert imports([_hc_book(11)])[1] == []
        _assert_saved_cover(item_id)

    def test_an_import_set_to_overwrite_still_replaces_a_cover(self, db, imports):
        item_id = _linked(db)
        _saves_a_cover(item_id)
        imports([_hc_book(11)], query="?overwrite=true")
        _assert_found_cover(item_id)

    def test_the_same_book_twice_stores_the_first_cover(self, db, imports):
        item_id = _linked(db)
        imports([_hc_book(11, HC_A), _hc_book(11, HC_B)], lambda url: FOUND if url == HC_A else MINE)
        _assert_found_cover(item_id)

    def test_two_books_for_one_item_store_the_linked_ones_cover(self, db, imports):
        """Both match by ISBN; the second leaves its id on the item."""
        item_id = _item(db, isbn=OLD)
        events, asked = imports([_hc_book(11, HC_A, isbn=OLD), _hc_book(12, HC_B, isbn=OLD)],
                                lambda url: {HC_A: MINE, HC_B: FOUND}.get(url))
        assert _row(item_id)["hardcover_book_id"] == 12
        assert HC_A not in asked
        _assert_found_cover(item_id)

    @pytest.mark.parametrize("name", ["store_cover", "file_version"])
    def test_a_file_error_on_one_cover_leaves_the_others(self, db, imports, monkeypatch, name):
        bad, good = _linked(db), _linked(db, 12)
        real = getattr(covers, name)

        def denied(key, *args, **kwargs):
            if str(key) in (str(bad), f"{bad}.jpg"):
                raise PermissionError("covers")
            return real(key, *args, **kwargs)

        monkeypatch.setattr(covers, name, denied)
        events, _ = imports([_hc_book(11), _hc_book(12)])
        assert (events[-1]["type"], events[-1]["errors"]) == ("done", 0)
        assert _row(bad)["cover_path"] is None
        _assert_found_cover(good)

    @pytest.mark.parametrize("error,last", [
        (PermissionError("covers"), "done"), (sqlite3.OperationalError("database is locked"), "error")])
    def test_an_error_on_the_reading_before_the_download(self, db, imports, monkeypatch, error, last):
        """A file error costs that cover; a database error is reported."""
        item_id = _linked(db)
        real, calls = cover_fill.read, []

        def fails_the_second_time(i):
            calls.append(i)
            if len(calls) == 2:
                raise error
            return real(i)

        monkeypatch.setattr(cover_fill, "read", fails_the_second_time)
        events, asked = imports([_hc_book(11)])
        assert (events[-1]["type"], len(calls), asked) == (last, 2, [])
        _assert_no_cover(item_id)

    @pytest.mark.parametrize("act", [
        _set(NO_COVER), _set("media_type = 'dvd'"), _writes_only_the_file, _saves_a_cover,
    ], ids=["no cover said", "retyped", "only its file yet", "cover saved"])
    def test_an_item_changed_while_an_earlier_batch_loads(self, db, imports, act):
        """Covers load five at a time; the sixth item waits its turn."""
        ids = [_linked(db, 11 + n, upc=f"02519202482{n}") for n in range(6)]
        left = []

        def answer(url):
            if url == _numbered(0):
                act(ids[5])
                left.append((_row(ids[5]), _file(ids[5])))
            return FOUND

        events, asked = imports([_hc_book(11 + n, _numbered(n)) for n in range(6)], answer)
        assert events[-1]["type"] == "done"
        assert _numbered(5) not in asked
        assert (_row(ids[5]), _file(ids[5])) == left[0]
        _assert_found_cover(ids[4])

    def test_a_reader_deleted_during_the_download(self, db, imports, admin_user):
        def answer(url):
            _delete_user(admin_user["id"])
            return FOUND

        item_id = _linked(db)
        events, _ = imports([_hc_book(11)], answer)
        assert events[-1] == {"type": "session_ended"}
        _assert_no_cover(item_id)

    @pytest.mark.parametrize("image", [FOUND, None], ids=["found", "none found"])
    def test_a_deleted_readers_run_ends_at_that_batch(self, db, imports, admin_user, image):
        for n in range(6):
            _linked(db, 11 + n)

        def answer(url):
            if url == _numbered(0):
                _delete_user(admin_user["id"])
            return image

        events, asked = imports([_hc_book(11 + n, _numbered(n)) for n in range(6)], answer)
        assert events[-1] == {"type": "session_ended"}
        assert _numbered(0) in asked and _numbered(5) not in asked
        assert _files() == []


@pytest.mark.parametrize("stream", [True, False], ids=["stream", "post"])
def test_a_sweep_gives_a_retyped_item_no_cover_by_its_books_isbn(admin_client, db, monkeypatch, stream):
    """The ISBN is asked before any type check, so the sweep compares the type first."""
    first, second = _item(db), _item(db, title="Emma", isbn=OLD)
    asked = _fetches(monkeypatch, first)

    def retypes_the_next(title):
        _sets(second, "media_type = 'dvd'")
        return URL

    _title_search(monkeypatch, retypes_the_next)

    if stream:
        assert _sweep(admin_client) == (["found", "skipped"], (1, 1))
    else:
        assert admin_client.post("/api/covers/bulk-retry").json() == {"success": 1, "failed": 1, "total": 2}
    assert asked == [URL] and _file(second) is None
