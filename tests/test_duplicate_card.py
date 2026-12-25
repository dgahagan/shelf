"""Every duplicate scan card carries `owned` and `on_wishlist`, and logs as it always did.

One request per family that renders the card, against an owned item and against
a wishlisted one. The wishlisted case sends `mode="wishlist"`, because Add mode
promotes a wishlisted item before the card is built (the card then reads
`promoted` and the row is owned). The catalogue adds send a mode only in
Wishlist mode, so their Add cases also cover a request with none.
"""

from unittest.mock import AsyncMock

import pytest

from app.routers import items_catalog
from app.services import item_copies, periodical_scan
from app.services import upc as upc_svc
from tests.conftest import _insert_item

ISBN = "9780441013593"
UPC_RAW = "0098707418228"
COPY_CODE = "SHF-000001"
PERIODICAL_EAN = "9770161737008"
PERIODICAL_RAW = PERIODICAL_EAN + "05"


def _last_log(db):
    row = db.execute("SELECT isbn, media_type, result, mode FROM scan_log ORDER BY id DESC LIMIT 1").fetchone()
    return tuple(row)


def _seed_isbn(db, **kw):
    return _insert_item(db, title="Dune", isbn=ISBN, media_type="book", **kw)


def _seed_upc(db, **kw):
    return _insert_item(db, title="Sap", isbn=None, media_type="dvd", upc=upc_svc.normalize_upc(UPC_RAW), **kw)


def _seed_copy_label(db, **kw):
    item_id = _insert_item(db, title="Dune", isbn=ISBN, media_type="book", **kw)
    item_copies.insert_copy(db, {"item_id": item_id, "copy_number": 1, "copy_barcode": COPY_CODE,
                                 "location_id": None, "is_primary": 1})
    return item_id


def _seed_game(db, **kw):
    return _insert_item(db, title="Test Game", isbn=None, media_type="video_game", **kw)


def _seed_dvd(db, **kw):
    return _insert_item(db, title="Test Film", isbn=None, media_type="dvd", **kw)


def _seed_periodical(db, **kw):
    item_id = _insert_item(db, title="Popular Science - March 2026", isbn=None, media_type="magazine", **kw)
    periodical_scan.attach_issue_identity(
        db, item_id=item_id,
        candidate={"publication_title": "Popular Science", "publisher": "Bonnier", "language": "en",
                   "issn": "0161-7370", "barcode_ean": PERIODICAL_EAN, "barcode_supplement": "05"},
        issue_number="3", volume="154", issue_date="2026-03-01", cover_date_label="March 2026")
    return item_id


def _post_isbn(client, mode):
    return client.post("/api/scan", data={"isbn": ISBN, "media_type": "book", "mode": mode})


def _post_upc(client, mode):
    return client.post("/api/scan", data={"isbn": UPC_RAW, "media_type": "dvd", "mode": mode})


def _post_manual(client, mode):
    return client.post("/api/items/manual", data={"isbn": ISBN, "media_type": "book", "title": "Dune", "mode": mode})


def _post_copy_label(client, mode):
    return client.post("/api/scan", data={"isbn": COPY_CODE, "media_type": "book", "mode": mode})


def _post_periodical(client, mode):
    return client.post("/api/scan", data={"isbn": PERIODICAL_RAW, "media_type": "magazine", "mode": mode})


def _with_mode(data, mode):
    return {**data, "mode": mode} if mode == "wishlist" else data


def _post_game(client, mode, monkeypatch):
    monkeypatch.setattr(items_catalog, "get_setting", lambda db, key: "configured")
    monkeypatch.setattr(items_catalog.igdb, "lookup_game", AsyncMock(return_value={
        "title": "Test Game", "description": None, "publisher": None,
        "publish_year": None, "series_name": None, "cover_url": None}))
    return client.post("/api/games/add", data=_with_mode({"igdb_id": "123", "platform": ""}, mode))


def _post_book(client, mode, monkeypatch):
    return client.post("/api/books/add", data=_with_mode({"isbn": ISBN, "media_type": "book"}, mode))


def _post_dvd(client, mode, monkeypatch):
    return client.post("/api/dvds/add", data=_with_mode({"title": "Test Film", "publish_year": "2024"}, mode))


# family -> (seed, poster, expected scan_log row for an owned item, poster takes monkeypatch
# - true for the catalogue adds)
FAMILIES = {
    "isbn-scan": (_seed_isbn, _post_isbn, (ISBN, "book", "duplicate", "add"), False),
    "upc-scan": (_seed_upc, _post_upc, (upc_svc.normalize_upc(UPC_RAW), "dvd", "duplicate", "add"), False),
    "manual": (_seed_isbn, _post_manual, (ISBN, "book", "duplicate", "add"), False),
    "copy-label": (_seed_copy_label, _post_copy_label, (COPY_CODE, "book", "duplicate", "add"), False),
    "periodical": (_seed_periodical, _post_periodical, (PERIODICAL_RAW, "magazine", "duplicate", "add"), False),
    "games-add": (_seed_game, _post_game, ("", "video_game", "duplicate", "add"), True),
    "books-add": (_seed_isbn, _post_book, (ISBN, "book", "duplicate", "add"), True),
    "dvds-add": (_seed_dvd, _post_dvd, ("", "dvd", "duplicate", "add"), True),
}
# The families that can meet a wishlisted item without buying it, and the catalogue adds.
WITH_MODES = list(FAMILIES)
CATALOGUE = [name for name, family in FAMILIES.items() if family[3]]


def _drive(client, post, mode, uses_mp, monkeypatch):
    return post(client, mode, monkeypatch) if uses_mp else post(client, mode)


@pytest.mark.parametrize("family", FAMILIES)
def test_an_owned_duplicate_is_owned(family, editor_client, db, monkeypatch):
    seed, post, expected_log, uses_mp = FAMILIES[family]
    seed(db)
    db.commit()

    resp = _drive(editor_client, post, "add", uses_mp, monkeypatch)

    assert resp.context["status"] == "duplicate"
    assert resp.context["owned"] is True
    assert resp.context["on_wishlist"] is False
    assert _last_log(db) == expected_log


@pytest.mark.parametrize("family", WITH_MODES)
def test_a_wishlisted_duplicate_is_not_owned(family, editor_client, db, monkeypatch):
    seed, post, expected_log, uses_mp = FAMILIES[family]
    seed(db, owned=0, wishlisted=True)
    db.commit()

    resp = _drive(editor_client, post, "wishlist", uses_mp, monkeypatch)

    assert resp.context["status"] == "duplicate"
    assert resp.context["owned"] is False
    assert resp.context["on_wishlist"] is True
    assert _last_log(db) == (*expected_log[:3], "wishlist")


@pytest.mark.parametrize("family", CATALOGUE)
def test_a_catalogue_add_over_a_wish_reads_as_promoted(family, editor_client, db, monkeypatch):
    seed, post, expected_log, uses_mp = FAMILIES[family]
    seed(db, owned=0, wishlisted=True)
    db.commit()

    resp = _drive(editor_client, post, "add", uses_mp, monkeypatch)

    assert resp.context["status"] == "promoted"
    assert resp.context["owned"] is True
    assert resp.context["on_wishlist"] is False
    assert _last_log(db) == (*expected_log[:2], "promoted", "add")


def test_a_promoted_duplicate_reads_as_owned(editor_client, db):
    """Add mode buys the wishlisted item before the card is built."""
    _seed_isbn(db, owned=0, wishlisted=True)
    db.commit()

    resp = _post_isbn(editor_client, "add")

    assert resp.context["status"] == "promoted"
    assert resp.context["owned"] is True
    assert resp.context["on_wishlist"] is False


def test_the_periodical_card_keeps_its_message(editor_client, db):
    _seed_periodical(db)
    db.commit()

    resp = _post_periodical(editor_client, "add")

    assert resp.context["message"] == "This periodical issue is already in the collection"


@pytest.mark.parametrize("initial_owned", [True, False])
def test_the_card_reads_ownership_and_wishlist_as_one_snapshot(initial_owned, editor_client, db, monkeypatch):
    """A rival flip between the card's reads cannot compose a forbidden pair.

    The rival commits right after the card's first SELECT that reads either
    fact (`items_live` or `list_items`), so the pin holds however the read is
    written: one read sees the pre-flip state whole; two reads see half of
    each (codex-D1, G18).
    """
    from contextlib import contextmanager

    from app.database import get_db as real_get_db
    from app.routers import items_common
    from app.services.item_write import update_item_fields

    item_id = _seed_isbn(db, owned=int(initial_owned), wishlisted=not initial_owned)
    db.commit()
    state = {"armed": False, "fired": False}

    def rival_flip():
        state["fired"] = True
        with real_get_db() as rival:
            update_item_fields(rival, item_id, {"owned": int(not initial_owned), "wishlisted": initial_owned})

    class _Tripwire:
        def __init__(self, conn):
            self._conn = conn

        def __getattr__(self, name):
            return getattr(self._conn, name)

        def execute(self, sql, *args):
            cur = self._conn.execute(sql, *args)
            reads_a_fact = "items_live" in sql or "list_items" in sql
            if state["armed"] and not state["fired"] and sql.lstrip().upper().startswith("SELECT") and reads_a_fact:
                rows = cur.fetchall()
                rival_flip()
                return _Rows(rows)
            return cur

    class _Rows:
        def __init__(self, rows):
            self._rows = rows

        def fetchone(self):
            return self._rows[0] if self._rows else None

        def fetchall(self):
            return self._rows

        def __iter__(self):
            return iter(self._rows)

    @contextmanager
    def tripwire_db(*a, **kw):
        with real_get_db(*a, **kw) as conn:
            yield _Tripwire(conn)

    real_card = items_common._duplicate_card

    def armed_card(*a, **kw):
        state["armed"] = True
        try:
            return real_card(*a, **kw)
        finally:
            state["armed"] = False

    monkeypatch.setattr(items_common, "get_db", tripwire_db)
    monkeypatch.setattr(items_common, "_duplicate_card", armed_card)

    resp = _post_isbn(editor_client, "wishlist")

    assert state["fired"], "the rival never committed inside the card's read"
    assert resp.context["status"] == "duplicate"
    # The pre-flip state, whole: owned XOR wishlisted, never both or neither.
    assert (resp.context["owned"], resp.context["on_wishlist"]) == (initial_owned, not initial_owned)
