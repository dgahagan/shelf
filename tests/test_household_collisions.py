"""Another household's identifier is not this household's to see
(Households 1a, T12; decision 14).

13a keeps the global uniques, so household 2 adding an ISBN, UPC, ASIN or
copy barcode household 1 holds collides in the database. Every add path must
end in its existing duplicate or lost-race answer, never a 500, and no
response may carry household 1's title or id. Household 1's rows stay
byte-identical, and a trashed one stays trashed.
"""

import asyncio
import io
from unittest.mock import AsyncMock, patch

import httpx
import pytest
import respx

from app import household
from app.auth import create_token
from app.database import get_db
from tests.conftest import _create_user

LIVE = "9789000600014"
TRASHED = "9789000600021"
AUDIO = "9789000600038"
SECRET = "Secret One"


def _dump():
    with household.household_scope(None), get_db() as db:
        return [tuple(r) for r in db.execute(
            "SELECT * FROM items WHERE household_id = 1 ORDER BY id")]


@pytest.fixture
def seeded(db):
    db.execute("INSERT INTO households (id, name) VALUES (2, 'Second')")
    live = db.execute(
        "INSERT INTO items (title, isbn, hardcover_book_id) VALUES (?, ?, 777) RETURNING id",
        (f"{SECRET} live", LIVE),
    ).fetchone()[0]
    db.execute(
        "INSERT INTO item_copies (item_id, copy_number, is_primary, copy_barcode) "
        "VALUES (?, 1, 1, 'BC-SECRET-1')", (live,))
    db.execute(
        "INSERT INTO items (title, isbn, deleted_at, hardcover_book_id) "
        "VALUES (?, ?, datetime('now', '-400 days'), 778)",
        (f"{SECRET} trashed", TRASHED),
    )
    db.execute(
        "INSERT INTO items (title, isbn, media_type, abs_id) VALUES (?, ?, 'audiobook', 'li_1')",
        (f"{SECRET} audio", AUDIO),
    )
    db.commit()
    return live


@pytest.fixture
def h2_client(client, seeded):
    user = _create_user("second", "password123", "Second", "admin")
    with get_db() as db:
        db.execute("UPDATE household_members SET household_id = 2 WHERE user_id = ?", (user["id"],))
    client.cookies.set("access_token", create_token(
        user["id"], user["username"], user["role"], user["display_name"]))
    return client


def _no_leak(resp, live_id):
    assert resp.status_code < 500, (resp.request.url.path, resp.status_code, resp.text[:300])
    assert SECRET not in resp.text


def _meta():
    return AsyncMock(return_value=({"title": "Fresh Title", "authors": "A"}, "openlibrary", {}, False))


@pytest.mark.parametrize("isbn", [LIVE, TRASHED])
def test_scan_add(h2_client, seeded, isbn):
    before = _dump()
    with patch("app.routers.items_common._lookup_metadata", new=_meta()), \
         patch("app.services.covers.download_cover", new=AsyncMock(return_value=None)):
        resp = h2_client.post("/api/scan", data={"isbn": isbn, "mode": "add"})
    _no_leak(resp, seeded)
    assert _dump() == before


@pytest.mark.parametrize("isbn", [LIVE, TRASHED])
def test_manual_add(h2_client, seeded, isbn):
    before = _dump()
    resp = h2_client.post("/api/items/manual", data={
        "title": "Typed In", "isbn": isbn, "media_type": "book"})
    _no_leak(resp, seeded)
    assert _dump() == before


def test_csv_import(h2_client, seeded):
    before = _dump()
    csv = f"Title,ISBN\nOne,{LIVE}\nTwo,{TRASHED}\n".encode()
    resp = h2_client.post("/api/import/csv", files={"file": ("a.csv", io.BytesIO(csv), "text/csv")})
    _no_leak(resp, seeded)
    assert _dump() == before


@pytest.mark.parametrize("isbn", [LIVE, TRASHED])
def test_store_queue(h2_client, seeded, isbn):
    before = _dump()
    with patch("app.routers.items_common._lookup_metadata", new=_meta()), \
         patch("app.routers.store.covers.download_cover", new=AsyncMock(return_value=None)):
        resp = h2_client.post("/api/store/queue", json={"isbns": [isbn]})
    _no_leak(resp, seeded)
    assert resp.json()["results"][0]["status"] == "unavailable"
    assert _dump() == before


ABS = "http://abs.example:13378"


@respx.mock
def test_abs_sync_never_touches_another_households_row(seeded):
    from app.services.audiobookshelf import sync

    respx.get(f"{ABS}/api/libraries").mock(return_value=httpx.Response(200, json={
        "libraries": [{"id": "lib_audio", "name": "Audiobooks", "mediaType": "book"}]}))
    respx.get(f"{ABS}/api/libraries/lib_audio/items").mock(return_value=httpx.Response(200, json={
        "results": [{"id": "li_1", "media": {"metadata": {"title": "Synced", "isbn": AUDIO},
                                             "numAudioFiles": 1, "duration": 60}}]}))
    respx.get(f"{ABS}/api/items/li_1/cover").mock(return_value=httpx.Response(404))
    before = _dump()
    with household.household_scope(2):
        asyncio.run(sync(ABS, "token"))
    assert _dump() == before


def test_hardcover_matchers_see_only_their_household(seeded):
    from app.routers import hardcover

    with household.household_scope(2), get_db() as db:
        assert hardcover._find_existing_item(db, {"hardcover_book_id": 777, "isbn": LIVE}, {}) is None
        assert hardcover._trashed_by_hardcover_id(db, 778) is None
    with household.household_scope(1), get_db() as db:
        assert hardcover._trashed_by_hardcover_id(db, 778) is not None


def test_a_copy_barcode_resolves_to_nothing_in_another_household(seeded):
    from app.services import barcode_resolve

    with household.household_scope(2):
        assert barcode_resolve.resolve("BC-SECRET-1") is None
    with household.household_scope(1):
        assert barcode_resolve.resolve("BC-SECRET-1") is not None


def test_a_taken_copy_barcode_is_refused_without_naming_the_holder(h2_client, seeded):
    with household.household_scope(2), get_db() as db:
        mine = db.execute(
            "INSERT INTO items (title, household_id) VALUES ('Mine', 2) RETURNING id"
        ).fetchone()[0]
    resp = h2_client.post(f"/api/items/{mine}/copies", data={"copy_barcode": "BC-SECRET-1"})
    _no_leak(resp, seeded)


def test_the_trash_count_is_per_household_in_one_process(seeded):
    from app.services import trash

    with household.household_scope(1):
        assert trash.expired_count() == 1
    with household.household_scope(2):
        assert trash.expired_count() == 0
    with household.household_scope(1):
        assert trash.expired_count() == 1


def test_an_edit_onto_another_households_isbn_is_refused_by_name(h2_client, seeded):
    with household.household_scope(2), get_db() as db:
        mine = db.execute(
            "INSERT INTO items (title, household_id) VALUES ('Mine', 2) RETURNING id"
        ).fetchone()[0]
    before = _dump()
    resp = h2_client.post(f"/api/items/{mine}", data={
        "title": "Mine", "isbn": LIVE, "media_type": "book"}, follow_redirects=False)
    assert resp.status_code == 303
    assert "error=identifier_elsewhere" in resp.headers["location"]
    page = h2_client.get(resp.headers["location"])
    _no_leak(page, seeded)
    assert "another library" in page.text
    assert _dump() == before


# --- diff review fixes -------------------------------------------------------

def test_scan_with_a_foreign_default_tag_is_refused_not_a_500(h2_client, seeded):
    """M1: TagNameTaken is an ItemValueError the scan route answers."""
    with household.household_scope(None), get_db() as db:
        db.execute("INSERT INTO tags (name, household_id) VALUES ('SecretTag', 1)")
    with patch("app.routers.items_common._lookup_metadata", new=_meta()), \
         patch("app.services.covers.download_cover", new=AsyncMock(return_value=None)):
        resp = h2_client.post("/api/scan", data={"isbn": "9780441172719", "mode": "add", "tags": "SecretTag"})
    assert resp.status_code < 500
    with household.household_scope(None), get_db() as db:
        assert db.execute("SELECT COUNT(*) FROM items WHERE isbn = '9780441172719'").fetchone()[0] == 0


def test_music_add_of_another_households_release_names_nothing(h2_client, seeded):
    """B3: a MusicBrainz release id another household holds is refused,
    without redirecting to (and so naming) its item."""
    with household.household_scope(None), get_db() as db:
        db.execute("INSERT INTO music_releases (item_id, musicbrainz_release_id) VALUES (?, 'mb-secret-1')",
                   (seeded,))
    resp = h2_client.post("/api/music/add", data={"release_id": "mb-secret-1", "media_type": "vinyl"},
                          follow_redirects=False)
    assert resp.status_code == 400
    assert str(seeded) not in resp.headers.get("location", "")
    assert SECRET not in resp.text


@pytest.mark.parametrize("name", ["9223372036854775808.jpg", "1" * 30 + ".jpg"])
def test_a_cover_id_beyond_sqlites_range_is_404(admin_client, name):
    """DR2: an id SQLite cannot hold is a miss, not a 500."""
    assert admin_client.get(f"/covers/{name}").status_code == 404
    assert admin_client.head(f"/covers/{name}").status_code == 404


def test_a_series_rename_onto_another_households_name_is_refused(h2_client, seeded):
    """DR4: the global name would make the move a no-op and the cleanup would
    delete this household's own watch."""
    with household.household_scope(None), get_db() as db:
        db.execute("INSERT INTO items (title, series_name, household_id) VALUES ('Mine', 'MySeries', 2)")
        watch = db.execute("INSERT INTO release_watches (series_name, household_id) "
                           "VALUES ('MySeries', 2) RETURNING id").fetchone()[0]
        db.execute("INSERT INTO upcoming_releases (watch_id, hc_book_id, title) VALUES (?, 1, 'Next')", (watch,))
        db.execute("INSERT INTO series_meta (name, household_id) VALUES ('TheirSeries', 1)")
    resp = h2_client.post("/api/series/MySeries/rename", data={"new_name": "TheirSeries"})
    assert resp.json()["ok"] is False
    with household.household_scope(None), get_db() as db:
        assert db.execute("SELECT COUNT(*) FROM release_watches WHERE id = ?", (watch,)).fetchone()[0] == 1
        assert db.execute("SELECT COUNT(*) FROM upcoming_releases WHERE watch_id = ?", (watch,)).fetchone()[0] == 1
        assert db.execute("SELECT series_name FROM items WHERE title = 'Mine'").fetchone()[0] == "MySeries"


def test_unlinking_another_households_pair_changes_nothing(seeded):
    """m1: media_groups.unlink_items is household-scoped at the service."""
    from app.services import media_groups

    with household.household_scope(None), get_db() as db:
        other = db.execute("INSERT INTO items (title, household_id) VALUES ('Other', 1) RETURNING id").fetchone()[0]
        a, b = sorted((seeded, other))
        db.execute("INSERT INTO item_links (item_a_id, item_b_id) VALUES (?, ?)", (a, b))
    with household.household_scope(2), get_db() as db:
        assert media_groups.unlink_items(db, a, b) is False
    with household.household_scope(None), get_db() as db:
        assert db.execute("SELECT COUNT(*) FROM item_links").fetchone()[0] == 1
