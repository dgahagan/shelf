"""A whole Kavita sync against the kept answers of a real server, its settings,
its routes and its daily job."""

import asyncio
import json
import logging

import httpx
import pytest

import app.config
from app import features
from app.database import get_db, get_setting
from app.services import kavita_client, kavita_sync
from app.services.item_write import insert_item, trash_item, update_item_fields
from tests.kavita_server import KEY, URL, KavitaServer


@pytest.fixture
def server(monkeypatch):
    fake = KavitaServer()
    fake.install(monkeypatch)
    kavita_sync.save_configuration(url=URL, api_key=KEY)
    return fake


def _setting(key):
    with get_db() as db:
        return get_setting(db, key)


def _set(key, value):
    with get_db() as db:
        db.execute("INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE "
                   "SET value = excluded.value", (key, value))


def _rows(sql, *params):
    with get_db() as db:
        return [dict(row) for row in db.execute(sql, params)]


def _items():
    return {row["title"]: row for row in _rows("SELECT * FROM items_live")}


def _no_books(name):
    return f"Kavita shows no books in {name}. Check that the Kavita user may see this library."


def _counts(stats):
    return {name: value for name, value in stats.items() if value and name != "notes"}


# --- the sync ----------------------------------------------------------------


async def test_the_first_sync(server):
    progress = []

    async def on_progress(*step):
        progress.append(step)

    stats = await kavita_sync.sync(on_progress)
    assert _counts(stats) == {"created": 16, "adopted": 1}  # the PDF beside its EPUB
    assert stats["notes"] == []
    items = _items()
    assert len(items) == 16
    assert {(row["media_type"], row["source"], row["owned"]) for row in items.values()} == {("ebook", "kavita", 1)}
    assert "Moss Dragon, Vol. 2" in items  # a Light Novel library
    assert not any("Comic" in title for title in items)
    # The last step says that the links are made, which takes a while for many books.
    assert progress.pop() == (0, 16, "", "linking")
    assert [step[:2] for step in progress] == [(n, 17) for n in range(1, 18)]
    assert progress[0] == (1, 17, "Die Straße der Möwen", "created")


async def test_every_book_gets_its_cover_and_a_chosen_one_stays(server):
    await kavita_sync.sync()
    items = _items()
    assert all(row["cover_path"] for row in items.values())
    assert (app.config.COVERS_DIR / f"{items['Low Tide']['id']}.jpg").exists()
    asked = server.paths().count("/api/Image/chapter-cover")
    await kavita_sync.sync()
    assert server.paths().count("/api/Image/chapter-cover") == asked


async def test_the_second_sync_changes_nothing(server):
    await kavita_sync.sync()
    before = _rows("SELECT * FROM items ORDER BY id")
    steps = []

    async def on_progress(*step):
        steps.append(step[3])

    assert _counts(await kavita_sync.sync(on_progress)) == {"unchanged": 17}
    assert _rows("SELECT * FROM items ORDER BY id") == before
    assert set(steps) == {"unchanged"}  # nothing to link, so no word about it


async def test_changes_on_the_server_make_no_book_twice(server):
    """Titles and series corrected, files renamed, one replaced, one taken away and
    put back: every pair of numbers comes from the real server."""
    await kavita_sync.sync()
    ids = {title: row["id"] for title, row in _items().items()}
    server.show("after")
    stats = await kavita_sync.sync()
    now = {title: row["id"] for title, row in _items().items()}
    same = {"Die Straße der Möwen": "Die Straße der Raben", "Last Watch": "Last Watch (corrected)",
            **{title: title for title in ("Dawn", "Paper Harbour: A Novel", "Salt Roads", "Iron Bridges",
                                          "First Light", "Low Tide", "Interlude", "Field Notes", "Noon")}}
    assert {old: now[new] for old, new in same.items()} == {old: ids[old] for old in same}
    items = _items()
    assert (items["Interlude"]["series_position"], items["Salt Roads"]["series_name"]) == (4.0, "Merchant Coast")
    assert (items["First Light"]["isbn"], items["First Light"]["description"]) == ("9780000001092", "New text.")
    assert (items["Dawn"]["series_name"], items["Dawn"]["series_position"]) == ("Folder Saga", 1.0)
    # Gone for this user: one book of the library that was read, and the whole
    # Light Novel library, which is not in Kavita's list any more.
    assert stats["missing"] == 1
    assert stats["notes"] == [_no_books("Light Novels")]
    assert "海辺の図書館" in items and "Moss Dragon, Vol. 1" in items
    assert len(_rows("SELECT id FROM items_live")) == len(ids) + stats["created"]
    assert _counts(await kavita_sync.sync()) == {"unchanged": 28, "missing": 1}


async def test_two_books_of_one_name_and_two_authors_are_two_items(server):
    server.show("after")
    await kavita_sync.sync()
    rows = _rows("SELECT authors, isbn FROM items WHERE title = 'Same Name' ORDER BY authors")
    assert rows == [{"authors": "Author One", "isbn": "9780000009012"},
                    {"authors": "Author Two", "isbn": "9780000009029"}]


async def test_new_ebooks_are_linked_to_the_paper_book_and_only_once(server):
    with get_db() as db:
        by_isbn = int(insert_item(db, title="First Light", isbn="9780000001016", media_type="book"))
        by_title = int(insert_item(db, title="Paper Harbour: A Novel", authors="June Pike", media_type="audiobook"))
    await kavita_sync.sync()
    items = {row["title"]: row["id"] for row in _rows("SELECT id, title FROM items_live WHERE media_type = 'ebook'")}
    links = {frozenset((row["item_a_id"], row["item_b_id"])) for row in _rows("SELECT * FROM item_links")}
    assert links == {frozenset((by_isbn, items["First Light"])),
                     frozenset((by_title, items["Paper Harbour: A Novel"]))}
    with get_db() as db:  # taken apart by hand
        db.execute("DELETE FROM item_links")
    await kavita_sync.sync()
    assert _rows("SELECT * FROM item_links") == []


async def test_a_sync_that_was_cut_off_links_the_rest_the_next_time(server, monkeypatch):
    with get_db() as db:
        insert_item(db, title="First Light", isbn="9780000001016", media_type="book")

    async def cancelled(*args):
        raise asyncio.CancelledError

    with monkeypatch.context() as patch:
        patch.setattr(kavita_sync, "_link_new", cancelled)
        with pytest.raises(asyncio.CancelledError):
            await kavita_sync.sync()
    assert _rows("SELECT * FROM item_links") == []
    cut = kavita_sync.configuration()["last_run"]
    assert (cut["cut"], cut["error"], cut["good"]) == (True, None, None)
    await kavita_sync.sync()
    assert len(_rows("SELECT * FROM item_links")) == 1
    last = kavita_sync.configuration()["last_run"]
    assert (last["cut"], last["good"]) == (False, last["at"])


async def test_what_a_person_added_stays_when_a_book_is_gone(server):
    await kavita_sync.sync()
    item_id = _items()["海辺の図書館"]["id"]
    with get_db() as db:
        update_item_fields(db, item_id, {"notes": "Read on the train"})
        assert item_id in kavita_sync.item_urls(db, [item_id])
    del server.series[6], server.volumes[6]
    assert _counts(await kavita_sync.sync()) == {"unchanged": 16, "missing": 1}
    row = _items()["海辺の図書館"]
    assert (row["id"], row["notes"]) == (item_id, "Read on the train")
    with get_db() as db:
        assert kavita_sync.item_urls(db, [item_id]) == {}


async def test_an_empty_library_marks_nothing_and_says_why(server):
    await kavita_sync.sync()
    server.clear()
    stats = await kavita_sync.sync()
    assert _counts(stats) == {}
    assert stats["notes"] == [_no_books(name) for name in ("Ebooks", "Light Novels")]
    assert _rows("SELECT * FROM kavita_records WHERE missing_since IS NOT NULL") == []


async def test_a_library_that_is_not_in_the_list_any_more_is_named(server):
    await kavita_sync.sync()
    item_id = _items()["Moss Dragon, Vol. 1"]["id"]
    kept = server.libraries
    server.only(1)
    for _ in range(2):  # until it is back or left out
        stats = await kavita_sync.sync()
        assert (_counts(stats), stats["notes"]) == ({"unchanged": 15}, [_no_books("Light Novels")])
    server.libraries = []
    assert (await kavita_sync.sync())["notes"] == [_no_books("Ebooks"), _no_books("Light Novels")]
    assert _rows("SELECT * FROM kavita_records WHERE missing_since IS NOT NULL") == []
    with get_db() as db:
        assert item_id in kavita_sync.item_urls(db, [item_id])
    server.libraries = kept
    assert (await kavita_sync.sync())["notes"] == []


async def test_no_word_about_a_library_that_was_left_out_or_whose_books_are_in_trash(server):
    await kavita_sync.sync()
    server.only(1)
    kavita_sync.save_library_selection({3: False})
    assert (await kavita_sync.sync())["notes"] == []
    kavita_sync.save_library_selection({3: True})
    assert len((await kavita_sync.sync())["notes"]) == 1
    with get_db() as db:
        for title in ("Moss Dragon, Vol. 1", "Moss Dragon, Vol. 2"):
            trash_item(db, _items()[title]["id"])
    assert (await kavita_sync.sync())["notes"] == []


async def test_a_book_that_moved_to_another_library_leaves_no_note(server):
    server.clear()
    server.add(1, 1, "Alone", library_id=1, path="/a.epub", file_hash="same")
    await kavita_sync.sync()
    server.clear()
    server.add(2, 2, "Alone", library_id=3, path="/b.epub", file_hash="same")
    stats = await kavita_sync.sync()
    assert (_counts(stats), stats["notes"], len(_items())) == ({"unchanged": 1}, [], 1)


async def test_a_series_that_fails_marks_nothing_as_missing(server):
    await kavita_sync.sync()
    server.fail["/api/Series/volumes?seriesId=6"] = httpx.Response(500)
    assert _counts(await kavita_sync.sync()) == {"unchanged": 16, "errors": 1}


async def test_one_library_that_fails_does_not_stop_the_other(server):
    server.fail["/api/Series/volumes?seriesId=13"] = httpx.Response(500)
    stats = await kavita_sync.sync()
    assert stats["created"] == 14 and stats["errors"] == 1


async def test_a_server_that_stops_answering_changes_nothing(server):
    server.fail["/api/Series/volumes"] = httpx.ReadTimeout("slow")
    with pytest.raises(kavita_client.KavitaUnreachable, match="could not reach Kavita"):
        await kavita_sync.sync()
    assert _items() == {} and _setting("kavita_last_sync")


async def test_when_no_library_can_be_read_the_sync_fails(server):
    server.fail["/api/Series/all-v2"] = httpx.Response(500)
    with pytest.raises(kavita_client.KavitaError, match="HTTP 500"):
        await kavita_sync.sync()


async def test_a_book_without_a_title_is_skipped(server):
    server.clear()
    server.add(1, 1, "", series=" ")["title"] = "-100000"
    assert _counts(await kavita_sync.sync()) == {"skipped": 1}


async def test_one_book_that_fails_does_not_stop_the_rest(server, monkeypatch):
    real = kavita_sync.kavita_records.Matcher.store

    def store(self, db, book):
        if book.title == "Low Tide":
            raise RuntimeError("broken")
        return real(self, db, book)

    monkeypatch.setattr(kavita_sync.kavita_records.Matcher, "store", store)
    assert _counts(await kavita_sync.sync()) == {"created": 15, "adopted": 1, "errors": 1}


async def test_an_item_in_trash_gets_no_cover_and_stays_there(server):
    server.cover = httpx.Response(404)
    await kavita_sync.sync()
    item_id = _items()["Low Tide"]["id"]
    with get_db() as db:
        trash_item(db, item_id)
    server.cover = KavitaServer().cover
    assert _counts(await kavita_sync.sync()) == {"unchanged": 16, "in_trash": 1}
    (row,) = _rows("SELECT deleted_at, cover_path FROM items WHERE id = ?", item_id)
    assert row["deleted_at"] and not row["cover_path"]


async def test_covers_stop_when_the_server_is_gone(server):
    server.fail["/api/Image/chapter-cover"] = httpx.ConnectError("gone")
    assert (await kavita_sync.sync())["created"] == 16
    assert server.paths().count("/api/Image/chapter-cover") == 3


async def test_an_excluded_library_is_not_read_and_a_new_one_is(server):
    kavita_sync.save_library_selection({1: False})
    await kavita_sync.sync()
    assert set(_items()) == {"Moss Dragon, Vol. 1", "Moss Dragon, Vol. 2"}


async def test_a_second_sync_at_the_same_time_is_refused(server):
    gate = asyncio.Event()

    async def wait(*_step):
        await gate.wait()

    first = asyncio.create_task(kavita_sync.sync(wait))
    while not kavita_sync._lock.locked():
        await asyncio.sleep(0)
    with pytest.raises(kavita_sync.KavitaBusy, match="already running"):
        await kavita_sync.sync()
    gate.set()
    assert (await first)["created"] == 16


async def test_the_sync_fills_the_library_that_was_chosen(server, two_households):
    kavita_sync.save_library_selection({}, 2)
    await kavita_sync.sync()
    assert {row["household_id"] for row in _rows("SELECT household_id FROM items WHERE source = 'kavita'")} == {2}


async def test_a_chosen_library_that_is_gone_is_an_error(server):
    _set("kavita_household", "99")
    with pytest.raises(kavita_client.KavitaError, match="no longer exists"):
        await kavita_sync.sync()
    assert server.requests == []


async def test_the_key_never_reaches_the_log(server, caplog):
    caplog.set_level(logging.DEBUG)
    server.fail["/api/Image/chapter-cover"] = httpx.LocalProtocolError(f"Illegal header value {KEY}")
    server.fail["/api/Series/volumes?seriesId=2"] = httpx.LocalProtocolError(f"Illegal header value {KEY}")
    await kavita_sync.sync()
    assert "No cover for Kavita chapter" in caplog.text
    assert KEY not in caplog.text


# --- settings and routes -----------------------------------------------------


def test_the_key_is_stored_encrypted_and_never_sent_to_a_page(admin_client, server):
    (row,) = _rows("SELECT value FROM settings WHERE key = 'kavita_api_key'")
    assert row["value"].startswith("gAAAAA")
    assert kavita_sync.configuration()["api_key"] == KEY
    status = admin_client.get("/api/kavita/status").json()
    # Saving the key is no sync, though it starts the day before the first one.
    assert status == {"ok": True, "url": URL, "public_url": "", "api_key_saved": True, "interval": "daily",
                      "last_run": None}
    assert KEY not in admin_client.get("/settings").text


def test_saving_the_card(admin_client):
    body = {"url": URL + "/", "public_url": "https://read.example/kavita/", "api_key": f" {KEY} "}
    assert admin_client.post("/api/kavita/settings", json=body).json() == {
        "ok": True, "message": "Kavita settings saved"}
    config = kavita_sync.configuration()
    assert (config["url"], config["public_url"], config["api_key"]) == (
        URL, "https://read.example/kavita", KEY)
    refused = admin_client.post("/api/kavita/settings", json={"url": "ftp://x"}).json()
    assert refused == {"ok": False, "message": "Kavita URL must use http:// or https://"}
    assert admin_client.post("/api/kavita/settings", json={"url": 5}).json()["ok"] is False


def test_the_connection_test_says_how_many_libraries(admin_client, server):
    assert admin_client.post("/api/kavita/test", json={}).json() == {
        "ok": True, "message": "Connected — 2 ebook libraries found"}
    server.only(1)
    assert admin_client.post("/api/kavita/test", json={}).json()["message"] == "Connected — 1 ebook library found"
    wrong = admin_client.post("/api/kavita/test", json={"url": URL, "api_key": "wrong"}).json()
    assert wrong["ok"] is False and "Manage Auth Keys" in wrong["message"]


def test_the_library_list(admin_client, server):
    kavita_sync.save_library_selection({3: False, 77: False})
    answer = admin_client.get("/api/kavita/libraries").json()
    assert answer["libraries"] == [{"id": 1, "name": "Ebooks", "included": True},
                                   {"id": 3, "name": "Light Novels", "included": False}]
    assert (answer["left_out"], answer["household"], len(answer["households"])) == (1, 1, 1)
    # Library 77 is out of sight today: its choice stays.
    saved = admin_client.post("/api/kavita/libraries", json={"libraries": [{"id": 3, "included": True}]}).json()
    assert saved["ok"] is True
    assert kavita_sync.configuration()["excluded"] == {77}


@pytest.mark.parametrize("body", [
    {}, {"libraries": [{"id": "1", "included": True}]}, {"libraries": [{"id": True, "included": True}]},
    {"libraries": [{"id": 1, "included": 1}]}, {"libraries": [4]}, {"libraries": [], "household": "1"},
    {"libraries": [], "household": 99}])
def test_a_library_choice_that_is_wrong_changes_nothing(admin_client, body):
    assert admin_client.post("/api/kavita/libraries", json=body).json()["ok"] is False
    assert not _setting("kavita_excluded_libraries") and not _setting("kavita_household")


def test_the_schedule(admin_client):
    for value in ("off", "weekly", "daily"):
        assert admin_client.post("/api/kavita/schedule", json={"interval": value}).json()["ok"] is True
        assert kavita_sync.configuration()["interval"] == value
    assert admin_client.post("/api/kavita/schedule", json={"interval": "hourly"}).json() == {
        "ok": False, "message": "Invalid sync interval"}
    assert admin_client.post("/api/kavita/schedule", json={"interval": 5}).json()["ok"] is False


def _stream(client):
    text = client.get("/api/kavita/sync/stream").text
    return [json.loads(line[6:]) for line in text.splitlines() if line.startswith("data: ")]


def test_the_stream_ends_with_the_counts(admin_client, server):
    events = _stream(admin_client)
    assert events[0]["type"] == "progress" and len(events) == 19
    assert (events[-1]["type"], events[-1]["created"], events[-1]["notes"]) == ("done", 16, [])


def test_the_stream_says_what_went_wrong(admin_client, server):
    server.fail["/api/Library/libraries"] = httpx.ConnectError("down")
    assert _stream(admin_client) == [{
        "type": "error",
        "message": "Shelf could not reach Kavita. Check the Kavita URL, and that Kavita is running."}]


@pytest.mark.parametrize("method,path", [
    ("GET", "/api/kavita/status"), ("POST", "/api/kavita/settings"), ("POST", "/api/kavita/test"),
    ("GET", "/api/kavita/libraries"), ("POST", "/api/kavita/libraries"), ("POST", "/api/kavita/schedule"),
    ("GET", "/api/kavita/sync/stream")])
def test_only_the_server_admin_gets_in(editor_client, server, method, path):
    assert editor_client.request(method, path).status_code == 403
    assert server.requests == []


# --- the link ----------------------------------------------------------------


async def test_the_item_page_has_the_button(server, viewer_client):
    await kavita_sync.sync()
    item_id = _items()["First Light"]["id"]
    page = viewer_client.get(f"/item/{item_id}").text
    assert f'href="{URL}/library/1/series/7/chapter/8"' in page and "Open in Kavita" in page
    _set("kavita_public_url", "https://read.example/kavita")
    assert 'href="https://read.example/kavita/library/1/series/7/chapter/8"' in viewer_client.get(
        f"/item/{item_id}").text
    with get_db() as db:
        features.set_feature_enabled(db, "kavita", False)
    assert "Open in Kavita" not in viewer_client.get(f"/item/{item_id}").text


async def test_the_paper_book_shows_it_beside_its_ebook(server, viewer_client):
    with get_db() as db:
        paper = int(insert_item(db, title="First Light", isbn="9780000001016", media_type="book"))
    await kavita_sync.sync()
    page = viewer_client.get(f"/item/{paper}").text
    assert 'data-testid="edition-open-kavita"' in page
    assert 'data-testid="kavita-open"' not in page  # that button is for the item itself


def test_a_bad_address_gives_no_link():
    _set("kavita_url", "javascript:alert(1)")
    with get_db() as db:
        assert kavita_sync.item_urls(db, [1]) == {}


# --- the daily job -----------------------------------------------------------


@pytest.fixture
def job(monkeypatch):
    from app import main

    monkeypatch.setattr(main, "_server_backoffs", main.Backoffs())
    return main


def _wait(main):
    now = kavita_sync.configuration()
    return main._server_backoffs.of("kavita", now["url"], now["api_key"])


async def test_the_job_runs_a_day_after_the_key_was_saved(job, server):
    assert await job._kavita_sync_pass() is False  # time to choose the libraries first
    assert server.requests == []
    _set("kavita_last_sync", "1")
    assert await job._kavita_sync_pass() is True
    assert len(_items()) == 16
    assert await job._kavita_sync_pass() is False


@pytest.mark.parametrize("key,value", [
    ("kavita_sync_interval", "off"), ("feature.kavita", "0"), ("kavita_api_key", ""), ("kavita_url", "")])
async def test_when_the_job_does_nothing(job, server, key, value):
    _set("kavita_last_sync", "1")
    _set(key, value)
    features.invalidate_cache()
    assert await job._kavita_sync_pass() is False
    assert server.requests == []


async def test_a_weekly_job_waits_a_week(job, server, monkeypatch):
    kavita_sync.save_schedule("weekly")
    import time
    _set("kavita_last_sync", str(time.time() - 3 * 86400))
    assert await job._kavita_sync_pass() is False
    _set("kavita_last_sync", str(time.time() - 8 * 86400))
    assert await job._kavita_sync_pass() is True


async def test_a_stamp_that_is_no_time_does_not_stop_the_job(job, server):
    for stamp in ("x", "99999999999", "nan"):
        _set("kavita_last_sync", stamp)
        assert await job._kavita_sync_pass() is True


async def test_a_server_that_is_down_is_asked_less_and_less(job, server, monkeypatch, caplog):
    clock = [1000.0]
    monkeypatch.setattr(job.time, "monotonic", lambda: clock[0])
    _set("kavita_last_sync", "1")
    server.fail["/api/Library/libraries"] = httpx.ConnectError("down")
    assert await job._kavita_sync_pass() is False
    assert await job._kavita_sync_pass() is False  # the first try again comes at once
    assert len(server.requests) == 2
    assert await job._kavita_sync_pass() is False
    assert len(server.requests) == 2
    clock[0] += 901
    server.fail.clear()
    assert await job._kavita_sync_pass() is True
    assert "could not reach Kavita" in caplog.text and "Traceback" not in caplog.text


async def test_the_job_logs_the_library_that_is_gone(job, server, caplog):
    await kavita_sync.sync()
    server.only(1)
    _set("kavita_last_sync", "1")
    assert await job._kavita_sync_pass() is True
    assert _no_books("Light Novels") in [r.getMessage().removeprefix("Periodic Kavita sync: ")
                                         for r in caplog.records if r.levelno == logging.WARNING]


async def test_the_card_learns_of_the_last_run_and_why_it_failed(job, server, admin_client, monkeypatch):
    def last_run():
        return admin_client.get("/api/kavita/status").json()["last_run"]

    clock = [5000.0]
    monkeypatch.setattr(kavita_sync.time, "time", lambda: clock[0])
    await kavita_sync.sync()
    assert last_run() == {"at": 5000.0, "error": None, "good": 5000.0, "cut": False}
    clock[0] += 2 * 86400
    server.fail["/api/Library/libraries"] = httpx.ConnectError(f"down {KEY}")
    assert await job._kavita_sync_pass() is False
    assert last_run() == {
        "at": clock[0], "good": 5000.0, "cut": False,
        "error": "Shelf could not reach Kavita. Check the Kavita URL, and that Kavita is running."}
    clock[0] += 60
    server.fail.clear()
    with monkeypatch.context() as patch:
        patch.setattr(kavita_sync, "_store", lambda *args: 1 / 0)
        assert await job._kavita_sync_pass() is False
    assert last_run() == {"at": clock[0], "good": 5000.0, "cut": False,
                          "error": "Kavita sync failed — check server logs"}
    _wait(job).succeeded()
    assert await job._kavita_sync_pass() is True
    assert last_run() == {"at": clock[0], "error": None, "good": clock[0], "cut": False}


async def test_a_second_sync_that_is_refused_is_not_the_last_run(server):
    await kavita_sync.sync()
    before = _setting("kavita_last_run")
    async with kavita_sync._lock:
        with pytest.raises(kavita_sync.KavitaBusy):
            await kavita_sync.sync()
    assert _setting("kavita_last_run") == before


@pytest.mark.parametrize("stored", ["", "x", "[]", "{}", '{"at": "x"}'])
def test_a_last_run_that_cannot_be_read_is_none(admin_client, stored):
    _set("kavita_last_run", stored)
    assert admin_client.get("/api/kavita/status").json()["last_run"] is None


async def test_an_error_nobody_expected_does_not_end_the_job(job, server, monkeypatch):
    async def broken(*args):
        raise RuntimeError("broken")

    _set("kavita_last_sync", "1")
    monkeypatch.setattr(kavita_sync, "sync", broken)
    assert await job._kavita_sync_pass() is False
    assert _wait(job).failures == 1


async def test_a_sync_by_hand_is_no_failure_of_the_job(job, server, monkeypatch):
    async def busy(*args):
        raise kavita_sync.KavitaBusy("running")

    _set("kavita_last_sync", "1")
    monkeypatch.setattr(kavita_sync, "sync", busy)
    assert await job._kavita_sync_pass() is False
    assert _wait(job).failures == 0
