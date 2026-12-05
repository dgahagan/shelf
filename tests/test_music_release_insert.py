"""`music.insert_release_item` — the release add sequence Explore → Music and
the UPC scan share (plan issue-251 T2).

It runs inside the caller's `get_db()` block, so these tests call it on the
`db` fixture's connection and read back what it wrote.
"""

from app.routers import music
from app.services import item_write
from app.services.lists import WISHLISTED_SQL
from app.services import upc as upc_svc

_UPC = upc_svc.normalize_upc("0098707418228")


def _release(release_id="11111111-1111-1111-1111-111111111111", **over):
    release = {
        "title": "Sap",
        "artist_credit": "Alice in Chains",
        "musicbrainz_release_id": release_id,
        "release_date": "1992-02-04",
        "first_release_date": "1991-01-01",
        "label": "Columbia",
        "format_summary": "CD",
        "barcode": "0098707418228",
        "media": [],
    }
    release.update(over)
    return release


def _insert(db, release, **over):
    kwargs = dict(media_type="cd", upc=_UPC, location_id=None, owned=True)
    kwargs.update(over)
    return music.insert_release_item(db, release, **kwargs)


def _release_rows(db, item_id):
    return db.execute(
        "SELECT musicbrainz_release_id FROM music_releases WHERE item_id = ?",
        (item_id,),
    ).fetchall()


def test_bind_writes_the_item_from_the_release_and_one_release_row(db):
    item_id = _insert(db, _release())

    row = db.execute("SELECT * FROM items_live WHERE id = ?", (item_id,)).fetchone()
    assert row["title"] == "Sap"
    assert row["authors"] == "Alice in Chains"
    assert row["publisher"] == "Columbia"
    assert row["publish_year"] == 1992
    assert row["source"] == "musicbrainz"
    assert row["upc"] == _UPC
    assert row["media_type"] == "cd"
    assert [r["musicbrainz_release_id"] for r in _release_rows(db, item_id)] == [
        "11111111-1111-1111-1111-111111111111"
    ]


def test_publish_year_falls_back_to_the_first_release_date(db):
    item_id = _insert(db, _release(release_date=None))
    row = db.execute("SELECT publish_year FROM items_live WHERE id = ?", (item_id,)).fetchone()
    assert row["publish_year"] == 1991


def test_bind_false_writes_the_item_and_no_release_row(db):
    item_id = _insert(db, _release(), bind=False)

    row = db.execute("SELECT title, source FROM items_live WHERE id = ?", (item_id,)).fetchone()
    assert (row["title"], row["source"]) == ("Sap", "musicbrainz")
    assert _release_rows(db, item_id) == []


def test_a_restore_through_the_barcode_keeps_its_stored_release_row(db):
    first = "11111111-1111-1111-1111-111111111111"
    second = "22222222-2222-2222-2222-222222222222"
    item_id = _insert(db, _release(first))
    assert item_write.trash_item(db, item_id)

    again = _insert(db, _release(second, title="Sap (reissue)"))

    assert item_write.was_restored(again)
    assert int(again) == int(item_id)
    assert [r["musicbrainz_release_id"] for r in _release_rows(db, item_id)] == [first]


def test_not_owned_files_a_wishlist_row(db):
    item_id = _insert(db, _release(), owned=False)

    row = db.execute(
        f"SELECT i.owned, {WISHLISTED_SQL} AS wishlisted FROM items_live i WHERE i.id = ?",
        (item_id,),
    ).fetchone()
    assert (row["owned"], row["wishlisted"]) == (0, 1)


def test_owned_files_an_owned_row_off_the_wishlist(db):
    item_id = _insert(db, _release(), owned=True)

    row = db.execute(
        f"SELECT i.owned, {WISHLISTED_SQL} AS wishlisted FROM items_live i WHERE i.id = ?",
        (item_id,),
    ).fetchone()
    assert (row["owned"], row["wishlisted"]) == (1, 0)
