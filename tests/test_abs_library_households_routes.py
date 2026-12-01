"""The libraries routes show and save each ABS library's household; cleanup acts in every household."""
import json

import httpx
import pytest
import respx

from tests.conftest import _insert_item
from tests.test_abs_libraries import ABS, _abs_items_response, _set_setting

URL = "/api/sync/audiobookshelf/libraries"


@pytest.fixture
def two_households(db):
    db.execute("INSERT INTO households (id, name) VALUES (2, 'Second')")
    db.execute("COMMIT")


def _libs_response():
    return httpx.Response(200, json={"libraries": [
        {"id": "lib_a", "name": "A", "mediaType": "book"},
        {"id": "lib_b", "name": "B", "mediaType": "book"},
    ]})


def _stored(db, key):
    row = db.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return row[0] if row else None


@respx.mock
def test_get_shows_each_librarys_household(admin_client, db, two_households):
    _set_setting(db, "abs_url", ABS)
    _set_setting(db, "abs_token", "tok")
    _set_setting(db, "abs_library_households", json.dumps({"lib_b": 2}))
    respx.get(f"{ABS}/api/libraries").mock(return_value=_libs_response())
    data = admin_client.get(URL).json()
    by_id = {lib["id"]: lib for lib in data["libraries"]}
    assert by_id["lib_a"]["household_id"] == 1
    assert by_id["lib_b"]["household_id"] == 2
    assert [h["id"] for h in data["households"]] == [1, 2]
    assert data["households"][1]["name"] == "Second"


@respx.mock
def test_get_stale_mapping_is_null(admin_client, db, two_households):
    _set_setting(db, "abs_url", ABS)
    _set_setting(db, "abs_token", "tok")
    _set_setting(db, "abs_library_households", json.dumps({"lib_b": 9}))
    respx.get(f"{ABS}/api/libraries").mock(return_value=_libs_response())
    data = admin_client.get(URL).json()
    by_id = {lib["id"]: lib for lib in data["libraries"]}
    assert by_id["lib_b"]["household_id"] is None
    assert by_id["lib_a"]["household_id"] == 1


@respx.mock
def test_post_stores_both_keys_and_get_reflects_it(admin_client, db, two_households):
    _set_setting(db, "abs_url", ABS)
    _set_setting(db, "abs_token", "tok")
    respx.get(f"{ABS}/api/libraries").mock(return_value=_libs_response())
    resp = admin_client.post(URL, json={"excluded": [], "households": {"lib_b": 2}})
    assert resp.json() == {"ok": True, "excluded": [], "households": {"lib_b": 2}}
    assert json.loads(_stored(db, "abs_library_households")) == {"lib_b": 2}
    data = admin_client.get(URL).json()
    assert {lib["id"]: lib["household_id"] for lib in data["libraries"]} == {
        "lib_a": 1, "lib_b": 2}


def test_post_without_households_leaves_the_map(admin_client, db, two_households):
    _set_setting(db, "abs_library_households", json.dumps({"lib_b": 2}))
    resp = admin_client.post(URL, json={"excluded": ["x"]})
    assert resp.json() == {"ok": True, "excluded": ["x"], "households": {"lib_b": 2}}
    assert json.loads(_stored(db, "abs_library_households")) == {"lib_b": 2}


def test_post_empty_households_clears_the_map(admin_client, db, two_households):
    _set_setting(db, "abs_library_households", json.dumps({"lib_b": 2}))
    resp = admin_client.post(URL, json={"excluded": [], "households": {}})
    assert resp.json()["ok"] is True
    assert json.loads(_stored(db, "abs_library_households")) == {}


@pytest.mark.parametrize("body", [
    {"excluded": ["new"], "households": ["lib_b"]},
    {"excluded": ["new"], "households": None},
    {"excluded": ["new"], "households": {"lib_b": "2"}},
    {"excluded": ["new"], "households": {"lib_b": True}},
    {"excluded": ["new"], "households": {"lib_b": 9}},
    {"excluded": "new", "households": {"lib_b": 2}},
    # Presence, not truthiness (G87): a falsy non-list is refused, not read as [].
    {"excluded": None, "households": {"lib_b": 2}},
    {"excluded": False, "households": {"lib_b": 2}},
    {"excluded": "", "households": {"lib_b": 2}},
    {"excluded": 0, "households": {"lib_b": 2}},
    ["lib_b"],
])
def test_refused_bodies_write_neither_key(admin_client, db, two_households, body):
    _set_setting(db, "abs_excluded_libraries", json.dumps(["old"]))
    _set_setting(db, "abs_library_households", json.dumps({"lib_a": 1}))
    resp = admin_client.post(URL, json=body)
    assert resp.json() == {"ok": False, "message": "Invalid request body"}
    assert json.loads(_stored(db, "abs_excluded_libraries")) == ["old"]
    assert json.loads(_stored(db, "abs_library_households")) == {"lib_a": 1}


@pytest.mark.parametrize("stored", [{"lib_b": 2}, {"lib_b": 9}],
                         ids=["unlisted", "stale"])
def test_post_keeps_a_stored_entry_the_body_does_not_name(
        admin_client, db, two_households, stored):
    # gemini-B1: the UI posts only the libraries ABS lists now, and skips a
    # stale "—" one. Neither may lose its stored entry.
    _set_setting(db, "abs_library_households", json.dumps(stored))
    resp = admin_client.post(URL, json={"excluded": [], "households": {"lib_a": 1}})
    assert resp.json() == {"ok": True, "excluded": [], "households": {**stored, "lib_a": 1}}
    assert json.loads(_stored(db, "abs_library_households")) == {**stored, "lib_a": 1}


def test_post_named_entry_overwrites_the_stored_one(admin_client, db, two_households):
    _set_setting(db, "abs_library_households", json.dumps({"lib_a": 2, "lib_b": 2}))
    admin_client.post(URL, json={"excluded": [], "households": {"lib_a": 1}})
    assert json.loads(_stored(db, "abs_library_households")) == {"lib_a": 1, "lib_b": 2}


def _probe_lock():
    """From inside a route's transaction: a rival writer must be locked out (G18)."""
    import sqlite3

    import app.config
    rival = sqlite3.connect(str(app.config.DATABASE_PATH), timeout=0)
    try:
        rival.execute("BEGIN IMMEDIATE")
        rival.rollback()
        return "acquired"
    except sqlite3.OperationalError as exc:
        return str(exc)
    finally:
        rival.close()


def test_post_merge_reads_the_stored_map_under_the_write_lock(
        admin_client, db, two_households, monkeypatch):
    from app.services import audiobookshelf
    _set_setting(db, "abs_library_households", json.dumps({"lib_b": 2}))
    real = audiobookshelf._parse_library_households
    probes = []

    def probing(value):
        probes.append(_probe_lock())
        return real(value)

    monkeypatch.setattr(audiobookshelf, "_parse_library_households", probing)
    assert admin_client.post(
        URL, json={"excluded": [], "households": {"lib_a": 1}}).json()["ok"] is True
    # The first parse is the merge's; the response re-reads after the commit.
    assert probes[0] == "database is locked"


def test_editor_cannot_post(editor_client, db, two_households):
    resp = editor_client.post(URL, json={"excluded": [], "households": {"lib_b": 2}})
    assert resp.status_code in (401, 403)
    assert _stored(db, "abs_library_households") is None


# --- Cleanup across households (T4) -----------------------------------------

CLEANUP = "/api/sync/audiobookshelf/libraries/cleanup"


def _row(db, title, hid, lib=None, abs_id=None):
    return _insert_item(db, title=title, isbn=None, media_type="audiobook",
                        abs_id=abs_id, abs_library_id=lib, household_id=hid)


def _live(db):
    return {r["title"] for r in db.execute("SELECT title FROM items WHERE deleted_at IS NULL")}


def _trashed(db):
    return {r["title"] for r in db.execute(
        "SELECT title FROM items WHERE deleted_at IS NOT NULL")}


def test_cleanup_no_map_trashes_the_second_households_copy(admin_client, db, two_households):
    _row(db, "a-in-1", 1, "lib_a", "li_a")
    _row(db, "a-in-2", 2, "lib_a", "li_a")
    db.execute("COMMIT")
    assert admin_client.post(CLEANUP).json() == {"ok": True, "deleted": 1}
    assert _live(db) == {"a-in-1"}
    assert _trashed(db) == {"a-in-2"}


def test_cleanup_remapped_library_trashes_the_default_households_copy(
        admin_client, db, two_households):
    _set_setting(db, "abs_library_households", json.dumps({"lib_b": 2}))
    _row(db, "b-in-1", 1, "lib_b", "li_b")
    _row(db, "b-in-2", 2, "lib_b", "li_b")
    _row(db, "a-in-1", 1, "lib_a", "li_a")
    db.execute("COMMIT")
    assert admin_client.post(CLEANUP).json() == {"ok": True, "deleted": 1}
    assert _live(db) == {"b-in-2", "a-in-1"}
    assert _trashed(db) == {"b-in-1"}


@respx.mock
def test_cleanup_excluded_library_trashes_in_both_households(admin_client, db, two_households):
    _set_setting(db, "abs_url", ABS)
    _set_setting(db, "abs_token", "tok")
    _set_setting(db, "abs_excluded_libraries", json.dumps(["lib_x"]))
    _row(db, "x-in-1", 1, "lib_x", "li_x1")
    _row(db, "x-in-2", 2, "lib_x", "li_x1")
    _row(db, "legacy-named", 2, None, "li_x2")
    _row(db, "legacy-unnamed", 1, None, "li_other")
    db.execute("COMMIT")
    respx.get(f"{ABS}/api/libraries/lib_x/items").mock(
        return_value=_abs_items_response(("li_x1", "x"), ("li_x2", "legacy")))
    assert admin_client.post(CLEANUP).json() == {"ok": True, "deleted": 3}
    assert _live(db) == {"legacy-unnamed"}
    assert _trashed(db) == {"x-in-1", "x-in-2", "legacy-named"}


def test_cleanup_keeps_a_stale_mapped_librarys_rows(admin_client, db, two_households):
    _set_setting(db, "abs_library_households", json.dumps({"lib_s": 9}))
    _row(db, "s-in-1", 1, "lib_s", "li_s")
    _row(db, "s-in-2", 2, "lib_s", "li_s")
    db.execute("COMMIT")
    assert admin_client.post(CLEANUP).json() == {"ok": True, "deleted": 0}
    assert _live(db) == {"s-in-1", "s-in-2"}


def test_cleanup_second_call_moves_nothing_and_rows_are_restorable(
        admin_client, db, two_households):
    _set_setting(db, "abs_library_households", json.dumps({"lib_b": 2}))
    first = _row(db, "b-in-1", 1, "lib_b", "li_b")
    second = _row(db, "a-in-2", 2, "lib_a", "li_a")
    db.execute("COMMIT")
    assert admin_client.post(CLEANUP).json() == {"ok": True, "deleted": 2}
    assert admin_client.post(CLEANUP).json() == {"ok": True, "deleted": 0}
    rows = db.execute(
        "SELECT id, deleted_at FROM items WHERE id IN (?, ?)", (first, second)).fetchall()
    assert len(rows) == 2
    assert all(r["deleted_at"] is not None for r in rows)


@respx.mock(assert_all_called=False)
def test_cleanup_remap_only_needs_no_abs_server(admin_client, db, two_households):
    # No abs_url/abs_token and no respx routes: any HTTP call would raise.
    _row(db, "a-in-2", 2, "lib_a", "li_a")
    db.execute("COMMIT")
    assert admin_client.post(CLEANUP).json() == {"ok": True, "deleted": 1}
    assert respx.calls.call_count == 0


@pytest.mark.parametrize("stored", [{"lib_b": 2}, {"lib_b": 9}],
                         ids=["unlisted", "stale"])
def test_ui_save_then_cleanup_keeps_an_unnamed_librarys_rows(
        admin_client, db, two_households, stored):
    # gemini-B1 round trip: the body the UI posts when lib_b is not listed
    # (vanished from ABS) or shows "—" (stale), then the cleanup it chains to.
    _set_setting(db, "abs_library_households", json.dumps(stored))
    _row(db, "b-in-2", 2, "lib_b", "li_b")
    _row(db, "a-in-1", 1, "lib_a", "li_a")
    db.execute("COMMIT")
    assert admin_client.post(
        URL, json={"excluded": [], "households": {"lib_a": 1}}).json()["ok"] is True
    assert admin_client.post(CLEANUP).json() == {"ok": True, "deleted": 0}
    assert _live(db) == {"b-in-2", "a-in-1"}


def test_cleanup_reads_its_rows_under_the_write_lock(
        admin_client, db, two_households, monkeypatch):
    # gemini-M1 / G18: library_targets runs inside each household's
    # transaction, after the items_live read it acts on.
    from app.services import audiobookshelf
    _row(db, "a-in-2", 2, "lib_a", "li_a")
    db.execute("COMMIT")
    real = audiobookshelf.library_targets
    probes = []

    def probing(*args):
        probes.append(_probe_lock())
        return real(*args)

    monkeypatch.setattr(audiobookshelf, "library_targets", probing)
    assert admin_client.post(CLEANUP).json() == {"ok": True, "deleted": 1}
    assert probes == ["database is locked", "database is locked"]


# --- Caller independence over HTTP (gemini-M2) -------------------------------

SYNC = "/api/sync/audiobookshelf"


def _ebook(abs_id, title):
    return {"id": abs_id, "media": {"metadata": {"title": title}, "ebookFormat": "pdf",
                                    "numAudioFiles": 0}}


def _mock_two_libraries(router):
    router.get(f"{ABS}/api/libraries").mock(return_value=_libs_response())
    router.get(f"{ABS}/api/libraries/lib_a/items").mock(return_value=httpx.Response(
        200, json={"results": [_ebook("la_1", "Alpha One")]}))
    router.get(f"{ABS}/api/libraries/lib_b/items").mock(return_value=httpx.Response(
        200, json={"results": [_ebook("lb_1", "Beta One")]}))
    router.get(url__regex=rf"{ABS}/api/items/.+/cover").mock(return_value=httpx.Response(404))


def _abs_rows(db):
    return [tuple(r) for r in db.execute(
        "SELECT abs_id, household_id, abs_library_id FROM items "
        "WHERE abs_id IS NOT NULL ORDER BY abs_id")]


@pytest.mark.parametrize("route", ["post", "stream"])
def test_http_sync_files_by_the_map_not_the_callers_library(
        admin_client, admin_user, db, two_households, route):
    from app import household
    from tests.conftest import _add_member
    _add_member(db, admin_user["id"], 2, "owner")
    _set_setting(db, "abs_url", ABS)
    _set_setting(db, "abs_token", "tok")
    _set_setting(db, "abs_library_households", json.dumps({"lib_a": 1, "lib_b": 2}))
    # The caller is looking at household 2: the map, not that, decides.
    admin_client.cookies.set(household.LIBRARY_COOKIE, "2")
    with respx.mock(assert_all_called=False) as router:
        _mock_two_libraries(router)
        if route == "post":
            stats = admin_client.post(SYNC).json()
            assert (stats["added"], stats["errors"]) == (2, 0)
        else:
            resp = admin_client.get(f"{SYNC}/stream", headers={"Accept": "text/event-stream"})
            frames = [json.loads(line[len("data: "):]) for line in resp.text.splitlines()
                      if line.startswith("data: ")]
            assert frames[-1]["type"] == "done"
            assert (frames[-1]["added"], frames[-1]["errors"]) == (2, 0)
    assert _abs_rows(db) == [("la_1", 1, "lib_a"), ("lb_1", 2, "lib_b")]
