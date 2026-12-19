"""A film picked from the scan's choice card is filed with its barcode (#252).

`POST /api/dvds/add` with a `upc` (and Shelf Fill's `/api/shelf-fill/film-pick`)
files through `items_film_scan.pick_film`: deduped on the barcode, tags and
reading status applied, director and runtime fetched server-side from
`tmdb.movie_details`, and no `HX-Trigger` (G62). Without a `upc` the route is
the title-search add it always was, now also storing details.
"""

import pytest

from app.services import locations as location_svc
from app.services import provider_result, tmdb, upcitemdb
from app.services import upc as upc_svc
from tests.conftest import _insert_item, personal_state
from tests.test_scan_upc_enrichment import DVD_UPC, _product, _set_tmdb_key, _stub_tmdb_search

KEY = upc_svc.normalize_upc(DVD_UPC)
OTHER_UPC = "012345678905"  # valid check digit
OTHER_KEY = upc_svc.normalize_upc(OTHER_UPC)
DETAILS = {"tmdb_id": 769, "title": "Goodfellas", "description": "Henry Hill.",
           "publish_year": 1990, "cover_url": None, "duration_mins": 145, "directors": "Director A"}


def _pick(client, url="/api/dvds/add", **over):
    data = {"tmdb_id": "769", "title": "Posted Title", "description": "d", "publish_year": "1990",
            "cover_url": "", "upc": DVD_UPC, "mode": "add", "tags": "", "reading_status": ""}
    data.update(over)
    return client.post(url, data=data)


def _row(db, key=KEY):
    return db.execute("SELECT * FROM items WHERE upc = ?", (key,)).fetchone()


def _count(db):
    return db.execute("SELECT COUNT(*) FROM items").fetchone()[0]


@pytest.fixture
def details(monkeypatch):
    """A key plus details answering `found`; returns the recorded tmdb_ids."""
    _set_tmdb_key(monkeypatch)
    calls = []

    async def _stub(tmdb_id, api_key, client, **kwargs):
        calls.append(tmdb_id)
        return provider_result.found("tmdb", DETAILS)

    monkeypatch.setattr(tmdb, "movie_details", _stub)
    return calls


# 1
def test_a_pick_files_the_film_with_barcode_location_tags_status_and_details(editor_client, db, details):
    shelf = location_svc.create_location(db, "Shelf")
    db.commit()

    resp = _pick(editor_client, location_id=shelf, tags="Noir; Gift", reading_status="want_to_read")

    assert resp.status_code == 200
    assert 'data-scan-status="added"' in resp.text
    assert "HX-Trigger" not in resp.headers
    row = _row(db)
    assert row["title"] == "Goodfellas"  # from details, not the posted title
    assert row["source"] == "tmdb"
    assert row["location_id"] == shelf
    assert row["authors"] == "Director A"
    assert row["duration_mins"] == 145
    tags = {r["name"] for r in db.execute(
        "SELECT t.name FROM item_tags it JOIN tags t ON t.id = it.tag_id WHERE it.item_id = ?", (row["id"],))}
    assert tags == {"Noir", "Gift"}
    assert personal_state(db, row["id"])["reading_status"] == "want_to_read"
    assert details == [769]


# 2
def test_a_details_failure_files_the_posted_fields(editor_client, db, details, monkeypatch):
    async def _fail(tmdb_id, api_key, client, **kwargs):
        return provider_result.transport_failed("tmdb")

    monkeypatch.setattr(tmdb, "movie_details", _fail)

    resp = _pick(editor_client, publish_year="not-a-year")

    assert resp.status_code == 200
    row = _row(db)
    assert row["title"] == "Posted Title"
    assert row["publish_year"] is None
    assert row["authors"] is None


# 3
def test_file_without_details_files_the_cleaned_title_from_the_upc(editor_client, db, tmdb_details_calls):
    resp = _pick(editor_client, tmdb_id="0", title="Goodfellas")

    assert resp.status_code == 200
    assert "HX-Trigger" not in resp.headers
    row = _row(db)
    assert row["title"] == "Goodfellas"
    assert row["source"] == "upc"
    assert tmdb_details_calls == []


# 4
def test_same_title_different_barcodes_are_two_films_and_one_barcode_is_one(editor_client, db, details):
    assert 'data-scan-status="added"' in _pick(editor_client, title="Appleseed").text
    assert 'data-scan-status="added"' in _pick(editor_client, title="Appleseed", upc=OTHER_UPC).text
    assert _count(db) == 2

    again = _pick(editor_client, title="Appleseed")

    assert 'data-scan-status="duplicate"' in again.text
    assert _count(db) == 2


# 5
def test_a_wishlisted_barcode_is_promoted_and_wishlist_mode_files_unowned(editor_client, db, details):
    item_id = _insert_item(db, title="Wished", isbn=None, media_type="dvd", upc=KEY, owned=0, wishlisted=True)
    db.commit()

    resp = _pick(editor_client)

    assert 'data-scan-status="promoted"' in resp.text
    assert db.execute("SELECT owned FROM items WHERE id = ?", (item_id,)).fetchone()["owned"] == 1
    assert _count(db) == 1

    wished = _pick(editor_client, upc=OTHER_UPC, mode="wishlist")

    assert 'data-scan-status="wishlisted"' in wished.text
    assert _row(db, OTHER_KEY)["owned"] == 0


# 6
def test_without_a_barcode_the_title_guard_stands_and_details_are_stored(editor_client, db, details):
    first = editor_client.post("/api/dvds/add", data={
        "tmdb_id": "769", "title": "Goodfellas", "description": "d", "publish_year": "1990"})

    assert 'data-scan-status="added"' in first.text
    assert "HX-Trigger" in first.headers
    row = db.execute("SELECT * FROM items WHERE title = 'Goodfellas'").fetchone()
    assert row["authors"] == "Director A"
    assert row["duration_mins"] == 145
    assert row["upc"] is None

    second = editor_client.post("/api/dvds/add", data={"tmdb_id": "769", "title": "Goodfellas"})

    assert 'data-scan-status="duplicate"' in second.text
    assert _count(db) == 1


# 7
def test_a_bad_reading_status_is_an_error_card_and_files_nothing(editor_client, db, details):
    resp = _pick(editor_client, reading_status="not-a-status")

    assert 'data-scan-status="error"' in resp.text
    assert _count(db) == 0


def test_a_viewer_is_refused(viewer_client, db, details):
    assert _pick(viewer_client).status_code == 403
    assert _count(db) == 0


def test_an_empty_title_with_no_details_is_an_error_card(editor_client, db, tmdb_details_calls):
    resp = _pick(editor_client, tmdb_id="0", title="  ")

    assert 'data-scan-status="error"' in resp.text
    assert _count(db) == 0


# 8
def test_shelf_fill_renders_the_card_against_its_pick_route_and_places_the_pick(
        editor_client, db, monkeypatch, details):
    room = location_svc.create_location(db, "Room")
    shelf = location_svc.create_location(db, "Shelf 3", parent_id=room)
    db.commit()

    async def _lookup(code, client):
        return provider_result.found("upcitemdb", _product("Appleseed [DVD]"))

    async def _search(query, key, client):
        return provider_result.found("tmdb", [
            {"tmdb_id": 1, "title": "Appleseed", "description": "a", "publish_year": 1988, "cover_url": None},
            {"tmdb_id": 2, "title": "Appleseed", "description": "b", "publish_year": 2004, "cover_url": None}])

    monkeypatch.setattr(upcitemdb, "lookup", _lookup)
    _stub_tmdb_search(monkeypatch, _search)

    card = editor_client.post("/api/shelf-fill/scan",
                              data={"isbn": DVD_UPC, "location_id": shelf, "media_type": "dvd"})

    assert 'data-scan-status="film_choice"' in card.text
    assert 'hx-post="/api/shelf-fill/film-pick"' in card.text
    assert _count(db) == 0

    resp = _pick(editor_client, url="/api/shelf-fill/film-pick", location_id=shelf)

    assert resp.status_code == 200
    assert 'data-scan-status="moved"' in resp.text
    assert "HX-Trigger" not in resp.headers
    placed = db.execute("SELECT location_id, is_primary, position_order FROM item_copies WHERE item_id = ?",
                        (_row(db)["id"],)).fetchall()
    assert [(c["location_id"], c["is_primary"]) for c in placed] == [(shelf, 1)]
    assert placed[0]["position_order"] is not None


@pytest.mark.parametrize("upc", ["", "  ", "123", "9780306406157"])
def test_shelf_fill_pick_without_a_usable_upc_files_nothing(
        editor_client, db, details, tmdb_details_calls, upc):
    room = location_svc.create_location(db, "Room")
    shelf = location_svc.create_location(db, "Shelf 3", parent_id=room)
    db.commit()
    resp = _pick(editor_client, url="/api/shelf-fill/film-pick", location_id=shelf, upc=upc)

    assert resp.status_code == 200
    assert 'data-scan-status="error"' in resp.text
    assert _count(db) == 0
    assert tmdb_details_calls == []


# 9 (rev 2, R7)
@pytest.mark.parametrize("location_id", [0, 9999])
def test_shelf_fill_pick_with_an_unknown_location_files_nothing(
        editor_client, db, details, tmdb_details_calls, location_id):
    resp = _pick(editor_client, url="/api/shelf-fill/film-pick", location_id=location_id)

    assert resp.status_code == 200
    assert 'data-scan-status="error"' in resp.text
    assert _count(db) == 0
    assert tmdb_details_calls == []
    assert details == []


@pytest.mark.parametrize("url", ["/api/dvds/add", "/api/shelf-fill/film-pick"])
@pytest.mark.parametrize("posted", ["laserdisc", "bluray,laserdisc", "<b>", ",",
                                    pytest.param("bluray" * 500, id="long")])
def test_an_unknown_disc_format_is_dropped_and_the_film_is_filed(
        editor_client, db, details, url, posted):
    """The hidden field is not something the person choosing a film can see."""
    shelf = location_svc.create_location(db, "Shelf")
    db.commit()

    resp = _pick(editor_client, url=url, location_id=shelf, disc_format=posted)

    assert resp.status_code == 200
    assert 'data-scan-status="error"' not in resp.text
    assert _row(db)["title"] == "Goodfellas"
    assert _row(db)["disc_format"] is None
    assert "data-scan-format" not in resp.text


def test_a_title_search_add_ignores_a_posted_disc_format(editor_client, db, details):
    resp = _pick(editor_client, upc="", disc_format="bluray")

    assert 'data-scan-status="added"' in resp.text
    row = db.execute("SELECT upc, disc_format FROM items").fetchone()
    assert (row["upc"], row["disc_format"]) == (None, None)
    assert "data-scan-format" not in resp.text
