"""A write token and private items, by every route that reaches one.

Each scenario runs twice. With the item public it is a control: the scan must
reach the item and act, which proves the test drives the path it claims to.
With the item private, nothing about it may change or be said.
"""

from unittest.mock import AsyncMock, patch

import pytest

from app.services import music_catalog, provider_result
from tests.conftest import _insert_borrower, _insert_item, _insert_location
from tests.test_api_v1_write import _token
from tests.test_legacy_book_scan import KRISTY_ISBN13, KRISTY_UPC5, _found
from tests.test_scan_music import MBID, _release, _summary, CODE, mb, upc  # noqa: F401

TITLE = "Secret Diary"


@pytest.fixture
def writer(client, editor_user, db):
    client.cookies.clear()
    return _token(db, editor_user, can_write=True)


@pytest.fixture
def providers(monkeypatch):
    """One of the UPC+5 barcode's two candidate ISBNs is a real book."""
    async def lookup(isbn, hc_token, client, *, google_api_key=None):
        if isbn == KRISTY_ISBN13:
            return _found(isbn, TITLE)
        return None, "manual", {}, provider_result.no_match("openlibrary")

    monkeypatch.setattr("app.routers.items_common._lookup_metadata", AsyncMock(side_effect=lookup))
    with patch("app.routers.items.cover_queue.enqueue"):
        yield


def _state(db, item_id):
    row = db.execute("SELECT * FROM items WHERE id = ?", (item_id,)).fetchone()
    loans = db.execute("SELECT id, checked_in FROM checkouts WHERE item_id = ?", (item_id,)).fetchall()
    return dict(row), [tuple(x) for x in loans]


def _private(db, item_id, private):
    if private:
        db.execute("UPDATE items SET visibility = 'private' WHERE id = ?", (item_id,))
    db.commit()


def _check(db, client, headers, item_id, private, *, acts, **body):
    """Scan, then say what leaked. `acts` is whether a public item would change."""
    before = _state(db, item_id)
    client.cookies.clear()
    resp = client.post("/api/v1/scan", json=body, headers=headers)
    assert resp.status_code == 200, resp.text
    changed = _state(db, item_id) != before
    answer = resp.json()
    if not private:
        assert changed == acts and (answer["item_id"] == item_id or changed), ("control", answer)
        return
    leaks = []
    if changed:
        leaks.append("the private item was changed")
    if TITLE in resp.text:
        leaks.append("its title was returned")
    if answer["item_id"] == item_id:
        leaks.append("its id was returned")
    assert not leaks, f"{', '.join(leaks)}: {answer}"
    # Asked to move or lend or return, and did not: an app must not see success.
    if body["mode"] in ("move", "lend", "return"):
        assert (answer["ok"], answer["status"]) == (False, "not_changed"), answer


BOTH = pytest.mark.parametrize("private", [False, True], ids=["public-control", "private"])


# 1. An older UPC + 5 barcode with no confirmed mapping.
@BOTH
@pytest.mark.parametrize("mode,acts", [("move", True), ("add", True), ("lookup", False)])
def test_upc5_live_book(client, db, writer, providers, private, mode, acts):
    shelf = _insert_location(db, name="Hall")
    item_id = _insert_item(db, title=TITLE, isbn=KRISTY_ISBN13, owned=0 if mode == "add" else 1,
                           wishlisted=mode == "add")
    _private(db, item_id, private)
    _check(db, client, writer, item_id, private, acts=acts,
           code=KRISTY_UPC5, mode=mode, location_id=shelf)


# 2. The same book, in Trash.
@BOTH
@pytest.mark.parametrize("mode,acts", [("lookup", False), ("add", True)])
def test_upc5_book_in_trash(client, db, writer, providers, private, mode, acts):
    item_id = _insert_item(db, title=TITLE, isbn=KRISTY_ISBN13)
    db.execute("UPDATE items SET deleted_at = datetime('now') WHERE id = ?", (item_id,))
    _private(db, item_id, private)
    if not private and not acts:
        pytest.skip("a public item in Trash is only reported, with no id to check")
    _check(db, client, writer, item_id, private, acts=acts, code=KRISTY_UPC5, mode=mode)


# A private item of another type does not stand in the way of this one: the Scan
# page files the paper book beside a private ebook, and so does a token.
@pytest.mark.parametrize("mode,status", [("add", "added"), ("wishlist", "wishlisted")])
def test_a_private_ebook_does_not_block_the_paper_book(client, db, writer, providers, mode, status):
    item_id = _insert_item(db, title="Hidden ebook", isbn=KRISTY_ISBN13, media_type="ebook")
    _private(db, item_id, True)
    before = _state(db, item_id)
    client.cookies.clear()
    resp = client.post("/api/v1/scan", headers=writer,
                       json={"code": KRISTY_ISBN13, "mode": mode, "media_type": "book"})
    answer = resp.json()
    assert (answer["ok"], answer["status"]) == (True, status), answer
    assert answer["item_id"] not in (None, item_id)
    assert "Hidden" not in resp.text
    assert _state(db, item_id) == before


# 3. Two records on one ISBN: a public audiobook and a private wished-for book.
@BOTH
def test_two_records_on_one_isbn(client, db, writer, providers, private):
    _insert_item(db, title="Public audiobook", isbn=KRISTY_ISBN13, media_type="audiobook")
    item_id = _insert_item(db, title=TITLE, isbn=KRISTY_ISBN13, owned=0, wishlisted=True)
    _private(db, item_id, private)
    _check(db, client, writer, item_id, private, acts=True, code=KRISTY_ISBN13, mode="add")


# 4. A CD found through MusicBrainz, not by the barcode on its row.
@BOTH
def test_cd_matched_by_its_release(client, db, writer, mb, upc, private):  # noqa: F811
    mb["search"] = provider_result.found("musicbrainz", [_summary(title=TITLE)])
    mb["lookup"] = provider_result.found("musicbrainz", _release(title=TITLE))
    item_id = _insert_item(db, title=TITLE, isbn=None, media_type="cd", owned=0, wishlisted=True)
    music_catalog.save_release(db, item_id, _release(title=TITLE))
    _private(db, item_id, private)
    _check(db, client, writer, item_id, private, acts=True, code=CODE, mode="add", media_type="cd")


# 5. Lending: the UPC + 5 barcode can open or close a loan.
@BOTH
@pytest.mark.parametrize("mode,out", [("lend", False), ("lend", True), ("return", True)],
                         ids=["lend", "lend-already-out", "return"])
def test_upc5_loan(client, db, writer, providers, private, mode, out):
    borrower = _insert_borrower(db, name="Sam")
    item_id = _insert_item(db, title=TITLE, isbn=KRISTY_ISBN13)
    if out:
        db.execute("INSERT INTO checkouts (item_id, borrower_id) VALUES (?, ?)", (item_id, borrower))
    _private(db, item_id, private)
    _check(db, client, writer, item_id, private, acts=not (mode == "lend" and out),
           code=KRISTY_UPC5, mode=mode, borrower_id=borrower)
