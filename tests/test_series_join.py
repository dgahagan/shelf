"""A book that joins a series gets the tags of the series (#342).

"Joins" is a write that leaves the book in the series when it was not in it
before. Every path that can write `series_name` is here, through its real route
or service; the rule itself lives in `item_write`'s three funnels.
"""

import ast
import asyncio
import csv
import io
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx
import pytest
import respx

from app import features, household
from app.database import get_db
from app.services import (audiobookshelf, item_write, komga_records, provider_result,
                          romm_records, series_defaults, tags as tags_svc)
from app.services.archive import build_archive, merge_archive, read_archive
from tests.conftest import _insert_item, hardcover_bound

SAGA = "Dune Saga"
ISBN = "9780441013593"
APP = Path(__file__).resolve().parents[1] / "app"


@pytest.fixture
def saga(db):
    """The series with the tags Fantasy and Signed, and no book yet."""
    for name in ("Fantasy", "Signed"):
        series_defaults.add_tag(db, SAGA, name)
    db.commit()


@pytest.fixture
def kept_saga(db, saga):
    """The same, with a book in Trash that holds the series: its tags go with
    the last book, and these tests take the only live one out and in again."""
    item_write.trash_item(db, _insert_item(db, title="Held", isbn=None, series_name=SAGA))
    db.commit()


def _tags(item_id):
    with get_db() as db:
        return sorted(t["name"] for t in tags_svc.get_item_tags(db, item_id))


def _only_item():
    with get_db() as db:
        rows = db.execute("SELECT id, series_name FROM items_live").fetchall()
    assert len(rows) == 1
    assert rows[0]["series_name"] == SAGA
    return rows[0]["id"]


def _take_off(item_id, *names):
    with get_db() as db:
        assert tags_svc.detach_tags(db, item_id, tags_svc.tag_ids_for_names(db, names)) == len(names)


def _edit(client, item_id, series, **fields):
    resp = client.post(f"/api/items/{item_id}", data={"series_name": series, **fields},
                       follow_redirects=False)
    assert resp.status_code == 303, resp.text


# --- new books ----------------------------------------------------------------

META = {"title": "Dune", "authors": "Frank Herbert", "series_name": SAGA}


def _looked_up():
    return patch("app.routers.items_common._lookup_metadata",
                 new=AsyncMock(return_value=(dict(META), "openlibrary", {},
                                             provider_result.no_match("isbn-cascade"))))


def _no_cover():
    return patch("app.services.covers.download_cover", new=AsyncMock(return_value=None))


@pytest.mark.parametrize("path, data, own", [
    ("/api/scan", {"isbn": ISBN, "media_type": "book", "mode": "add"}, []),
    ("/api/scan", {"isbn": ISBN, "media_type": "book", "mode": "add", "tags": "Mine"}, ["Mine"]),
    ("/api/scan", {"isbn": ISBN, "media_type": "book", "mode": "wishlist"}, []),
    ("/api/books/add", {"isbn": ISBN, "media_type": "book"}, []),
    ("/api/items/manual", {"title": "Dune", "media_type": "book", "series_name": SAGA,
                           "tags": "Mine; signed"}, ["Mine"]),
])
def test_an_added_book_gets_its_own_tags_and_the_series_tags(editor_client, saga, path, data, own):
    with _looked_up(), _no_cover():
        assert editor_client.post(path, data=data).status_code == 200
    assert _tags(_only_item()) == sorted(["Fantasy", "Signed", *own])


def test_store_mode_adds(editor_client, saga):
    with _looked_up(), _no_cover():
        editor_client.post("/api/store/queue", json={"isbns": [ISBN]})
    assert _tags(_only_item()) == ["Fantasy", "Signed"]


def test_a_game_from_the_search_and_from_photo_intake(editor_client, saga, monkeypatch):
    game = {"title": "Dune II", "description": None, "publisher": None, "publish_year": None,
            "series_name": SAGA, "cover_url": None}
    monkeypatch.setattr("app.routers.items_catalog.get_setting", lambda db, key: "configured")
    monkeypatch.setattr("app.routers.items_catalog.igdb.lookup_game", AsyncMock(return_value=game))
    editor_client.post("/api/games/add", data={"igdb_id": "1"})
    first = _only_item()
    assert _tags(first) == ["Fantasy", "Signed"]
    with get_db() as db:
        item_write.trash_item(db, first)
    monkeypatch.setattr("app.routers.intake.title_lookup.lookup_by_title", AsyncMock(
        return_value=provider_result.found("igdb", {**game, "title": "Dune 2000"})))
    answer = editor_client.post("/api/intake/confirm", json={
        "books": [{"title": "Dune 2000", "media_type": "video_game"}]}).json()
    assert answer["ok"] is True
    assert _tags(_only_item()) == ["Fantasy", "Signed"]


def test_a_game_scanned_by_its_barcode(editor_client, saga):
    found = provider_result.found("igdb", {"title": "Dune II", "series_name": SAGA})
    with patch("app.services.upcitemdb.lookup", new=AsyncMock(
            return_value=provider_result.found("upcitemdb", {"title": "Dune II"}))), \
         patch("app.routers.items_common._first_hit", new=AsyncMock(return_value=(found, "Dune II"))), \
         _no_cover():
        with get_db() as db:
            for key in ("igdb_client_id", "igdb_client_secret"):
                db.execute("INSERT INTO settings (key, value) VALUES (?, 'x')", (key,))
        editor_client.post("/api/scan", data={
            "isbn": "0045496590420", "media_type": "video_game", "mode": "add"})
    assert _tags(_only_item()) == ["Fantasy", "Signed"]


def test_a_missing_volume_added_from_hardcover(editor_client, saga):
    resp = editor_client.post("/api/hardcover/add-to-shelf", json={
        "title": "Dune", "isbn": ISBN, "series_name": SAGA, "series_position": 1})
    assert resp.json()["ok"] is True
    assert _tags(_only_item()) == ["Fantasy", "Signed"]


def test_a_failed_tag_write_leaves_no_item(db, saga):
    """The item and its tags are one transaction (G118)."""
    with patch.object(series_defaults, "joined", side_effect=RuntimeError("boom")):
        with pytest.raises(RuntimeError), get_db() as conn:
            item_write.insert_item(conn, title="Dune", series_name=SAGA)
    assert db.execute("SELECT COUNT(*) FROM items").fetchone()[0] == 0


# --- edits by hand --------------------------------------------------------------

def test_the_edit_form_joins_once(editor_client, db, kept_saga):
    item = _insert_item(db, title="Dune")
    db.commit()
    _edit(editor_client, item, SAGA)
    assert _tags(item) == ["Fantasy", "Signed"]
    _take_off(item, "Signed")
    # The same series again, in another case, padded, or with a new number.
    for name in (SAGA, "DUNE saga", f"  {SAGA} "):
        _edit(editor_client, item, name, series_position="2")
        assert _tags(item) == ["Fantasy"], name
    # Out and in again by hand: a person asked, so every tag comes.
    _edit(editor_client, item, "")
    assert _tags(item) == ["Fantasy"]
    _edit(editor_client, item, SAGA)
    assert _tags(item) == ["Fantasy", "Signed"]


def test_an_accent_makes_another_series(editor_client, db):
    series_defaults.add_tag(db, "élan", "Small")
    item = _insert_item(db, title="A", series_name="Élan")
    db.commit()
    _edit(editor_client, item, "élan")
    assert _tags(item) == ["Small"]


def test_bulk_set_series_gives_tags_only_to_the_books_that_join(admin_client, db, saga):
    inside, outside, elsewhere, trashed = (
        _insert_item(db, title=t, isbn=None, series_name=s) for t, s in (
            ("In", " dune saga "), ("Out", None), ("Else", "Arrakis"), ("Trash", None)))
    item_write.trash_item(db, trashed)
    db.commit()
    body = admin_client.post("/api/items/bulk-update", json={
        "item_ids": [inside, outside, elsewhere, trashed], "updates": {"series_name": SAGA}}).json()
    assert body["ok"] is True
    assert _tags(inside) == []
    assert _tags(outside) == _tags(elsewhere) == ["Fantasy", "Signed"]
    # A book in Trash is written too, and a restore is no join: it has them now.
    assert _tags(trashed) == ["Fantasy", "Signed"]


def test_bulk_set_series_reads_and_writes_under_one_lock(admin_client, db, saga):
    """Without the lock another writer could put a book in the series between
    the read of who is new and the write (G18)."""
    item = _insert_item(db, title="Out", isbn=None)
    db.commit()
    seen = []
    real = series_defaults.joining

    def spy(conn, *args):
        seen.append(conn.in_transaction)
        return real(conn, *args)

    with patch.object(series_defaults, "joining", spy):
        admin_client.post("/api/items/bulk-update", json={
            "item_ids": [item], "updates": {"series_name": SAGA}})
    assert seen == [True]


def test_clearing_the_series_and_other_edits_give_nothing(admin_client, db, saga):
    item = _insert_item(db, title="In", isbn=None, series_name=SAGA)
    other = _insert_item(db, title="Out", isbn=None)
    db.commit()
    for updates in ({"language": "en"}, {"series_name": "__clear__"}):
        admin_client.post("/api/items/bulk-update", json={
            "item_ids": [item, other], "updates": updates})
    assert _tags(item) == _tags(other) == []


def test_a_restore_is_no_join(editor_client, db, saga):
    item = _insert_item(db, title="Dune", isbn=ISBN, series_name=SAGA)
    item_write.trash_item(db, item)
    db.commit()
    with _looked_up(), _no_cover():
        editor_client.post("/api/scan", data={"isbn": ISBN, "media_type": "book", "mode": "add"})
    assert _only_item() == item
    assert _tags(item) == []


def test_with_series_turned_off_a_join_gives_nothing(db, saga):
    features.set_feature_enabled(db, "series", False)
    db.commit()
    with get_db() as conn:
        new = item_write.insert_item(conn, title="New", series_name=SAGA)
        old = item_write.insert_item(conn, title="Old")
        item_write.update_item_fields(conn, old, {"series_name": SAGA}, joins=series_defaults.BY_HAND)
    assert _tags(new) == _tags(old) == []


def test_another_librarys_series_gives_nothing(db, saga):
    db.execute("INSERT INTO households (id, name) VALUES (2, 'Second')")
    db.commit()
    with household.household_scope(2), get_db() as conn:
        item = item_write.insert_item(conn, title="Theirs", series_name=SAGA)
        assert tags_svc.get_item_tags(conn, item) == []
    # And a write in library 2 never tags an item of library 1 it was handed.
    ours = _insert_item(db, title="Ours", isbn=None)
    db.commit()
    with household.household_scope(2), get_db() as conn:
        series_defaults.add_tag(conn, SAGA, "Foreign")
        item_write.update_item_fields(conn, ours, {"series_name": SAGA})
    assert db.execute("SELECT COUNT(*) FROM item_tags WHERE item_id = ?", (ours,)).fetchone()[0] == 0


# --- syncs and imports ------------------------------------------------------------

ABS = "http://abs.example:13378"


def _sync_abs(series):
    respx.get(f"{ABS}/api/libraries").mock(return_value=httpx.Response(200, json={"libraries": [
        {"id": "lib", "name": "Audiobooks", "mediaType": "book"}]}))
    respx.get(f"{ABS}/api/libraries/lib/items").mock(return_value=httpx.Response(200, json={"results": [
        {"id": "li_1", "media": {"metadata": {"title": "Dune", "seriesName": series},
                                 "numAudioFiles": 1, "duration": 3600}}]}))
    respx.get(f"{ABS}/api/items/li_1/cover").mock(return_value=httpx.Response(404))
    asyncio.run(audiobookshelf.sync(ABS, "token"))


def _fetch_missing_series(client):
    async def lookup(isbn, client, token=None):
        return provider_result.found("hardcover", {
            "title": "Dune", "series_name": SAGA, "series_position": 1})

    with patch("app.services.hardcover.lookup_by_isbn", new=lookup):
        assert client.get("/api/hardcover/series-backfill/stream").status_code == 200


def _komga(**fields):
    with get_db() as db:
        return komga_records.persist_candidate(db, {
            "komga_id": "book-1", "komga_library_id": "library-1", "komga_series_id": "series-1",
            "library_kind": "manga", "title": "Dune", "isbn": "9781974700523",
            "series_name": SAGA, "series_position": 1.0, **fields})["item_id"]


@respx.mock
def test_audiobookshelf_joins_and_a_second_sync_adds_nothing(db, saga):
    _sync_abs("Other #1")
    with get_db() as conn:
        item = conn.execute("SELECT id FROM items_live").fetchone()["id"]
    assert _tags(item) == []
    _sync_abs(f"{SAGA} #1")  # an existing book whose series is matched later
    assert _tags(_only_item()) == ["Fantasy", "Signed"]
    _take_off(item, "Signed")
    _sync_abs(f"{SAGA} #2")  # a write, but the same series
    assert _tags(item) == ["Fantasy"]


@respx.mock
def test_a_new_audiobook_joins(db, saga):
    _sync_abs(f"{SAGA} #1")
    assert _tags(_only_item()) == ["Fantasy", "Signed"]


@respx.mock
def test_a_sync_does_not_bring_a_removed_tag_back(editor_client, kept_saga):
    _sync_abs(f"{SAGA} #1")
    item = _only_item()
    _take_off(item, "Signed", "Fantasy")
    with get_db() as db:
        tags_svc.attach_tags(db, item, ["Mine"])
        series_defaults.add_tag(db, SAGA, "Later")
    _edit(editor_client, item, "")
    _sync_abs(f"{SAGA} #1")
    assert _only_item() == item
    # Only the tag that nobody took off comes.
    assert _tags(item) == ["Later", "Mine"]


def test_fetch_missing_series_does_not_bring_a_removed_tag_back(admin_client, db, kept_saga):
    db.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('hardcover_token', 'tok')")
    item = _insert_item(db, title="Dune", isbn=ISBN)
    db.commit()
    _fetch_missing_series(admin_client)
    assert _tags(_only_item()) == ["Fantasy", "Signed"]
    _take_off(item, "Signed")
    _edit(admin_client, item, "")
    _fetch_missing_series(admin_client)
    assert _tags(_only_item()) == ["Fantasy"]
    # By hand it comes back.
    _edit(admin_client, item, "")
    _edit(admin_client, item, SAGA)
    assert _tags(item) == ["Fantasy", "Signed"]


@pytest.mark.parametrize("held", [None, "manual", "komga"])
def test_komga_joins(db, saga, held):
    """A new record, a book of the library it adopts, and one it made before."""
    if held == "manual":
        with get_db() as conn:
            item_write.insert_item(conn, title="Mine", isbn="9781974700523", media_type="manga")
    elif held == "komga":
        assert _tags(_komga(series_name="Other")) == []
    item = _komga()
    assert _only_item() == item
    assert _tags(item) == ["Fantasy", "Signed"]
    _take_off(item, "Signed")
    _komga(series_position=2.0)
    assert _tags(item) == ["Fantasy"]


def test_romm_sends_no_series(db, saga):
    """If it ever does, the funnel gives the tags and this test says so."""
    with get_db() as conn:
        item = romm_records.persist_candidate(conn, {
            "romm_id": "1", "romm_platform_id": "1", "title": "Dune II", "platform": "snes",
            "platform_name": "SNES", "series_name": SAGA})["item_id"]
        assert conn.execute("SELECT series_name FROM items WHERE id = ?", (item,)).fetchone()[0] is None
    assert _tags(item) == []


@pytest.mark.parametrize("held", [False, True])
def test_a_hardcover_import_joins(reader, db, saga, held):
    from app.routers import hardcover as hc_router

    if held:
        _insert_item(db, title="Dune", isbn=ISBN)
    db.commit()
    bound = hardcover_bound(reader["id"])
    with household.user_scope(reader["id"]):
        hc_router._import_single_book_metadata(
            {"title": "Dune", "isbn_13": ISBN, "isbn": ISBN, "hardcover_book_id": 7,
             "series_name": SAGA, "series_position": 1},
            False, hc_router._build_title_index(), **bound)
    assert _tags(_only_item()) == ["Fantasy", "Signed"]


def _csv(client, rows, mode="skip"):
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=list(rows[0]))
    writer.writeheader()
    writer.writerows(rows)
    resp = client.post("/api/import/csv", data={"mode": mode},
                       files={"file": ("a.csv", io.BytesIO(out.getvalue().encode()), "text/csv")})
    assert resp.status_code == 200 and resp.json()["errors"] == [], resp.text


def test_a_csv_import_joins_and_adds_its_own_tags(admin_client, saga):
    row = {"title": "Dune", "isbn": ISBN, "media_type": "book", "series_name": "", "tags": "Mine"}
    _csv(admin_client, [row])
    _csv(admin_client, [{**row, "series_name": SAGA}], mode="update")
    item = _only_item()
    assert _tags(item) == ["Fantasy", "Mine", "Signed"]
    _csv(admin_client, [{**row, "title": "Messiah", "isbn": "9780593098233", "series_name": SAGA}])
    with get_db() as db:
        other = db.execute("SELECT id FROM items_live WHERE title = 'Messiah'").fetchone()["id"]
    assert _tags(other) == ["Fantasy", "Mine", "Signed"]


# --- not a join ---------------------------------------------------------------------

@pytest.mark.parametrize("held", [False, True])
def test_an_archive_import_adds_no_series_tag(admin_user, db, held):
    """A record brings its own tags, new or refreshed."""
    source = _insert_item(db, title="Dune", isbn=ISBN, series_name=SAGA)
    tags_svc.attach_tags(db, source, ["Mine"])
    db.commit()
    path = build_archive(db)
    if held:
        db.execute("UPDATE items SET series_name = NULL")
    else:
        db.execute("DELETE FROM items")
    series_defaults.add_tag(db, SAGA, "Fantasy")
    db.commit()
    with read_archive(path) as reader:
        merge_archive(db, reader, mode="update")
    db.commit()
    assert _tags(_only_item()) == ["Mine"]


def test_merging_duplicates_is_no_join(admin_client, db, saga):
    keep = _insert_item(db, title="Dune", isbn=None)
    gone = _insert_item(db, title="Dune", isbn=None, series_name=SAGA)
    tags_svc.attach_tags(db, gone, ["Mine"])
    db.commit()
    assert admin_client.post("/api/items/merge", json={
        "keep_id": keep, "merge_ids": [gone]}).json()["ok"] is True
    assert _only_item() == keep
    assert _tags(keep) == ["Mine"]


# --- who says what they are ------------------------------------------------------------

def test_the_callers_that_are_not_automatic():
    """A writer that passes `joins=` made a decision; a new one belongs here.
    Every other caller is `AUTO`, which cannot bring a removed tag back. A server
    whose records are files says `SYNC`, so its books get no location."""
    found = []
    for path in APP.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.Attribute) and node.attr in ("BY_HAND", "NOT_A_JOIN", "SYNC"):
                found.append((str(path.relative_to(APP)), node.attr))
    assert sorted(found) == [
        ("routers/items.py", "BY_HAND"),        # bulk Set series
        ("routers/items.py", "BY_HAND"),        # the edit form
        ("routers/series.py", "BY_HAND"),       # a rename onto a series with tags
        ("services/archive_apply.py", "NOT_A_JOIN"),  # a record refreshed
        ("services/archive_apply.py", "NOT_A_JOIN"),  # a record created
        ("services/archive_apply.py", "NOT_A_JOIN"),  # a record out of Trash
        ("services/audiobookshelf.py", "SYNC"),
        ("services/audiobookshelf.py", "SYNC"),
        ("services/item_copies.py", "NOT_A_JOIN"),  # a copy that left comes back
        ("services/item_merge.py", "NOT_A_JOIN"),
        ("services/kavita_records.py", "SYNC"),
        ("services/kavita_records.py", "SYNC"),
        ("services/kavita_records.py", "SYNC"),
        ("services/komga_records.py", "SYNC"),
        ("services/komga_records.py", "SYNC"),
        ("services/komga_records.py", "SYNC"),
        ("services/periodical_issues.py", "NOT_A_JOIN"),  # an issue's title and dates
        ("services/periodical_issues.py", "NOT_A_JOIN"),
        ("services/periodical_issues.py", "NOT_A_JOIN"),
        ("services/romm_records.py", "SYNC"),
        ("services/romm_records.py", "SYNC"),
    ]
