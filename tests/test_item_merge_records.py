"""A merge moves the Komga, RomM and Kavita records of the item that goes.

Left behind, they die with it: the button is gone, and the next sync finds no
record and makes the merged-away item again.
"""
import pytest

from app.database import get_db
from app.services import item_write, komga_records, komga_sync, romm_records, romm_sync


def _komga(db, **more):
    return komga_records.persist_candidate(db, {
        "komga_id": "book-1", "komga_library_id": "lib", "library_kind": "comic", "title": "Tide", **more})


def _romm(db, **more):
    return romm_records.persist_candidate(db, {
        "romm_id": "rom-1", "romm_platform_id": "7", "platform": "snes", "platform_name": "SNES",
        "title": "Tide", **more})


SERVICES = {
    "komga": (_komga, komga_records, {"media_type": "comic"}),
    "romm": (_romm, romm_records, {"media_type": "video_game"}),
}


def _merge(client, keep, other):
    body = client.post("/api/items/merge", json={"keep_id": keep, "merge_ids": [other]}).json()
    assert body == {"ok": True, "merged": 1}


def _live(db):
    return [row["id"] for row in db.execute("SELECT id FROM items_live ORDER BY id")]


@pytest.mark.parametrize("service", SERVICES)
def test_the_next_sync_does_not_make_the_merged_item_again(admin_client, service):
    sync, records, fields = SERVICES[service]
    with get_db() as db:
        keep = item_write.insert_item(db, title="Tide by hand", **fields)
        synced = sync(db)["item_id"]
    _merge(admin_client, keep, synced)

    with get_db() as db:
        assert len(records.records_for_item(db, keep)) == 1
        sync(db)
        assert _live(db) == [keep]
        assert db.execute("SELECT title FROM items WHERE id = ?", (keep,)).fetchone()[0] == "Tide by hand"


@pytest.mark.parametrize("service", SERVICES)
def test_the_kept_items_own_record_stays_beside_the_moved_one(admin_client, service):
    sync, records, fields = SERVICES[service]
    table, column = f"{service}_records", f"{service}_id"
    with get_db() as db:
        synced = sync(db)["item_id"]
        keep = item_write.insert_item(db, title="Second", source=service, **fields)
        extra = {"komga": ("library_id, kind", "'lib', 'comic'"), "romm": ("platform_id", "'7'")}[service]
        db.execute(f"INSERT INTO {table} ({column}, item_id, {extra[0]}) VALUES ('own', ?, {extra[1]})", (keep,))
    _merge(admin_client, keep, synced)
    with get_db() as db:
        assert {r[column] for r in records.records_for_item(db, keep)} == {
            "own", "book-1" if service == "komga" else "rom-1"}
        sync(db)
        assert _live(db) == [keep]


def _row(item_id):
    with get_db() as db:
        return dict(db.execute("SELECT * FROM items WHERE id = ?", (item_id,)).fetchone())


@pytest.mark.parametrize("service", SERVICES)
@pytest.mark.parametrize("kept_first", [True, False])
def test_the_kept_item_stays_itself_at_the_next_sync(admin_client, service, kept_first):
    """The merged-away one writes no detail; the item's own record still does."""
    sync, records, _fields = SERVICES[service]
    name = f"{service}_id"
    landing = {name: "one", "title": "Landing", "description": "The first", "series_name": "Ships",
               "series_position": 1.0}
    other = {name: "three", "title": "Return", "description": "The last", "series_name": "Ships",
             "series_position": 3.0}
    with get_db() as db:
        for one in ([landing, other] if kept_first else [other, landing]):
            sync(db, **one)
        ids = {row["title"]: row["id"] for row in db.execute("SELECT id, title FROM items_live")}
    keep = ids["Landing"]
    _merge(admin_client, keep, ids["Return"])
    before = _row(keep)
    for order in ([landing, other], [other, landing]):
        with get_db() as db:
            actions = {one["title"]: sync(db, **one)["action"] for one in order}
        assert actions == {"Landing": "updated", "Return": "unchanged"}
        assert {**_row(keep), "updated_at": None} == {**before, "updated_at": None}
    with get_db() as db:
        sync(db, **{**landing, "title": "Landing, corrected"})
        assert _live(db) == [keep] and len(records.records_for_item(db, keep)) == 2
    assert _row(keep)["title"] == "Landing, corrected"


def test_the_kept_item_stays_itself_after_a_second_merge(admin_client):
    with get_db() as db:
        ids = [_komga(db, komga_id=name, title=name)["item_id"] for name in ("a", "b", "c")]
    _merge(admin_client, ids[1], ids[2])
    _merge(admin_client, ids[0], ids[1])
    for name in ("a", "b", "c"):
        with get_db() as db:
            _komga(db, komga_id=name, title=name)
    assert _row(ids[0])["title"] == "a"


def test_a_manga_merged_into_a_comic_changes_no_type(admin_client):
    manga = {"komga_id": "m", "library_kind": "manga", "title": "Drawn"}
    with get_db() as db:
        komga_made = _komga(db)["item_id"]
        by_hand = item_write.insert_item(db, title="By hand", media_type="comic")
        first, second = (_komga(db, **{**manga, "komga_id": name})["item_id"] for name in ("m", "n"))
    _merge(admin_client, komga_made, first)
    _merge(admin_client, by_hand, second)
    with get_db() as db:
        assert _komga(db, **manga)["action"] == "unchanged"
        assert _komga(db, **{**manga, "komga_id": "n"}) == {"item_id": by_hand, "action": "unchanged"}
    assert {_row(item)["media_type"] for item in (komga_made, by_hand)} == {"comic"}
    assert _row(by_hand)["title"] == "By hand"


@pytest.mark.parametrize("service", SERVICES)
async def test_the_sync_counts_a_merged_one_as_unchanged(admin_client, monkeypatch, caplog, service):
    """No error, no traceback, and no cover of the one that was merged away."""
    sync, _records, fields = SERVICES[service]
    module = {"komga": komga_sync, "romm": romm_sync}[service]
    with get_db() as db:
        keep = sync(db, **{f"{service}_id": "own"})["item_id"] if service == "komga" else item_write.insert_item(
            db, title="By hand", platform="snes", **fields)
        other = sync(db)["item_id"]
    _merge(admin_client, keep, other)

    covers, steps = [], []

    async def cover(*args):
        covers.append(args)

    async def on_progress(*step):
        steps.append(step[3])

    monkeypatch.setattr(module, "_ingest_cover", cover)
    candidate = {"title": "Tide", f"{service}_id": "book-1" if service == "komga" else "rom-1"}
    if service == "komga":
        candidate.update(komga_library_id="lib", library_kind="comic")
        monkeypatch.setattr(module, "configuration", lambda: {
            "url": "http://komga.example", "api_key": "k", "kinds": {}, "excluded": set()})

        async def libraries(*args, **kwargs):
            return [{"id": "lib", "name": "Strips", "kind": "comic"}]

        async def books(*args, **kwargs):
            return [candidate]

        monkeypatch.setattr(module.komga_libraries, "fetch_libraries", libraries)
        monkeypatch.setattr(module.komga_books, "fetch_library_candidates", books)
    else:
        candidate.update(romm_platform_id="7", platform="snes", platform_name="SNES")
        monkeypatch.setattr(module, "configuration", lambda: {
            "url": "http://romm.example", "token": "k", "excluded": set()})

        async def platforms(*args, **kwargs):
            return [{"id": "7", "rom_count": 1}]

        async def roms(*args, **kwargs):
            yield candidate

        monkeypatch.setattr(module.romm_client, "fetch_platforms", platforms)
        monkeypatch.setattr(module.romm_client, "iter_rom_candidates", roms)
    stats = await module.sync(on_progress)
    assert {name: n for name, n in stats.items() if n} == {"unchanged": 1}
    assert (steps, covers) == (["unchanged"], [])
    assert "unsafe" not in caplog.text and "Traceback" not in caplog.text


def _age(service):
    """Every record so far is from another day."""
    with get_db() as db:
        db.execute(f"UPDATE {service}_records SET created_at = '2026-01-01 00:00:00'")


@pytest.mark.parametrize("same_second", [True, False])
def test_a_komga_book_with_a_new_id_is_still_updated(same_second):
    """Without a merge: the record of the old id stays, and takes nothing from the new one."""
    book = {"title": "Landing", "isbn": "9781974700523"}
    with get_db() as db:
        item_id = _komga(db, komga_id="old", **book)["item_id"]
    if not same_second:
        _age("komga")
    with get_db() as db:
        assert _komga(db, komga_id="new", **book)["action"] == "adopted"
    with get_db() as db:
        assert _komga(db, komga_id="new", **{**book, "title": "Landing, corrected"})["action"] == "updated"
    assert _row(item_id)["title"] == "Landing, corrected"


@pytest.mark.parametrize("same_second", [True, False])
def test_of_two_komga_books_with_one_isbn_the_last_one_wins(same_second):
    books = [{"komga_id": name, "title": name, "isbn": "9781974700523"} for name in ("one", "two")]
    for one in books:
        with get_db() as db:
            item_id = _komga(db, **one)["item_id"]
        if one is books[0] and not same_second:
            _age("komga")
    for order in (books, books[::-1]):
        for one in order:
            with get_db() as db:
                assert _komga(db, **one)["action"] == "updated"
        assert _row(item_id)["title"] == order[-1]["title"]


@pytest.mark.parametrize("service", SERVICES)
@pytest.mark.parametrize("own_first", [True, False])
def test_an_imported_item_takes_only_its_own_file_from_a_merge(admin_client, service, own_first):
    """An archive holds no records, so the next sync adds every file once more. The
    kept item gets its own file back; the other one is a link and nothing more."""
    sync, _records, fields = SERVICES[service]
    name = f"{service}_id"
    crater, landing = {name: "c", "title": "Crater"}, {name: "l", "title": "Landing"}
    more = {"platform": "snes"} if service == "romm" else {}
    with get_db() as db:
        keep = item_write.insert_item(db, title="Crater", source=service, **more, **fields)
        ids = {one["title"]: sync(db, **one)["item_id"] for one in (crater, landing)}
    assert keep not in ids.values()
    for title in (("Crater", "Landing") if own_first else ("Landing", "Crater")):
        _merge(admin_client, keep, ids[title])
    for order in ((crater, landing), (landing, crater)):
        with get_db() as db:
            assert {one["title"]: sync(db, **one)["action"] for one in order} == {
                "Crater": "updated", "Landing": "unchanged"}
        assert _row(keep)["title"] == "Crater"
    with get_db() as db:
        sync(db, **{**crater, "title": "Crater, corrected"})
    assert _row(keep)["title"] == "Crater, corrected"


@pytest.mark.parametrize("service, difference", [
    ("komga", {"series_name": "Ships", "series_position": 2.0}), ("romm", {"platform": "gba"})])
def test_the_same_title_alone_is_not_the_same_file(admin_client, service, difference):
    sync, _records, fields = SERVICES[service]
    more = {"platform": "snes"} if service == "romm" else {"series_name": "Ships", "series_position": 1.0}
    with get_db() as db:
        keep = item_write.insert_item(db, title="Tide", source=service, **more, **fields)
        other = sync(db, **difference)["item_id"]
    _merge(admin_client, keep, other)
    with get_db() as db:
        assert sync(db, **difference)["action"] == "unchanged"
    assert {name: _row(keep)[name] for name in more} == more


def test_a_file_that_was_only_a_link_stays_one(admin_client):
    """It is no more the own file of the next item it is merged into."""
    with get_db() as db:
        first = _komga(db, komga_id="a", title="Crater")["item_id"]
        second = _komga(db, komga_id="b", title="Landing")["item_id"]
        imported = item_write.insert_item(db, title="Crater", source="komga", media_type="comic")
    _merge(admin_client, first, second)
    _merge(admin_client, imported, first)
    with get_db() as db:
        assert _komga(db, komga_id="a", title="Crater")["action"] == "updated"
        assert _komga(db, komga_id="b", title="Landing")["action"] == "unchanged"
    assert _row(imported)["title"] == "Crater"
