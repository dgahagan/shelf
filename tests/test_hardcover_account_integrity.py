"""Hardcover account integrity (#285/#286): a failed library read is not an empty one."""
import asyncio
import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.services import hardcover as hc
from app.services import provider_result as pr


def _events(resp):
    return [json.loads(line[len("data: "):]) for line in resp.text.splitlines()
            if line.startswith("data: ")]


# --- get_user_books: absent is not empty (G87) ------------------------------

def test_a_found_empty_user_books_list_is_an_empty_library(monkeypatch):
    monkeypatch.setattr(hc, "_graphql_outcome", AsyncMock(
        return_value=pr.found("hardcover", {"user_books": []})))
    assert asyncio.run(hc.get_user_books("tok", 1)) == []


@pytest.mark.parametrize("outcome", [
    pr.transport_failed("hardcover"),
    pr.rejected("hardcover", status=401),
    pr.rate_limited("hardcover"),
    pr.no_credential("hardcover"),
    pr.no_match("hardcover", status=200),
    pr.found("hardcover", {}),
    pr.found("hardcover", None),
    pr.found("hardcover", {"user_books": None}),
    pr.found("hardcover", {"user_books": {"id": 1}}),
], ids=["transport_failed", "rejected", "rate_limited", "no_credential", "no_match",
        "empty_data", "no_data", "null_list", "non_list"])
def test_a_failed_read_is_none_not_an_empty_library(monkeypatch, outcome):
    monkeypatch.setattr(hc, "_graphql_outcome", AsyncMock(return_value=outcome))
    assert asyncio.run(hc.get_user_books("tok", 1)) is None


# --- sync_reading_statuses / the periodic pass -------------------------------

def test_sync_reading_statuses_reports_an_unreadable_library(monkeypatch):
    from app import household
    from tests.conftest import _create_user
    monkeypatch.setattr(hc, "get_user_id", AsyncMock(return_value=1))
    monkeypatch.setattr(hc, "get_user_books", AsyncMock(return_value=None))
    with household.user_scope(_create_user("syncer", "password123", "Syncer", "editor")["id"]):
        result = asyncio.run(hc.sync_reading_statuses("tok"))
    assert result == {"updated": 0, "unchanged": 0, "total": 0,
                      "error": "Could not read Hardcover library"}


@pytest.mark.asyncio
async def test_the_periodic_pass_does_not_stamp_an_unreadable_library(admin_user, db):
    from app.database import get_db
    from app.main import _hardcover_sync_pass
    from app.services import user_settings
    from tests.test_background_jobs import _set_setting

    _set_setting(db, "hc_sync_interval", "daily")
    _set_setting(db, "hardcover_token", "tok")
    db.execute("COMMIT")
    # G31: fail at the network seam so the real get_user_books is in the path.
    with patch.object(hc, "get_user_id", new=AsyncMock(return_value=1)), \
            patch.object(hc, "_graphql_outcome",
                         new=AsyncMock(return_value=pr.transport_failed("hardcover"))):
        await _hardcover_sync_pass()
    with get_db() as check:
        assert not user_settings.get(check, admin_user["id"], "hc_last_sync")


@pytest.mark.asyncio
async def test_the_periodic_pass_does_not_stamp_a_sync_whose_binding_moved(
        admin_user, db, monkeypatch, caplog):
    from app.database import get_db
    from app.main import _hardcover_sync_pass
    from app.services import user_settings
    from tests.conftest import _insert_item
    from tests.test_background_jobs import _set_setting

    uid = admin_user["id"]
    _set_setting(db, "hc_sync_interval", "daily")
    _set_setting(db, "hardcover_token", "tok")
    _insert_item(db, title="HC 11", isbn=None, hardcover_book_id=11)
    db.execute("COMMIT")
    before = _library()
    monkeypatch.setattr(hc, "get_user_id", AsyncMock(return_value=1))
    monkeypatch.setattr(hc, "get_user_books", _books_then_rebind(uid, [_book(11, 101)]))
    assert await _hardcover_sync_pass() is False
    assert "Hardcover account changed during the sync" in caplog.text
    with get_db() as check:
        assert not user_settings.get(check, uid, "hc_last_sync")
    assert _library() == before


# --- the import stream -------------------------------------------------------

def _drive_import(admin_client, admin_user, monkeypatch, books):
    from app.database import get_db
    from app.services import user_settings
    with get_db() as db:
        user_settings.put(db, admin_user["id"], "hardcover_token", "tok")
    monkeypatch.setattr(hc, "get_user_id", AsyncMock(return_value=1))
    outcome = (pr.transport_failed("hardcover") if books is None
               else pr.found("hardcover", {"user_books": books}))
    monkeypatch.setattr(hc, "_graphql_outcome", AsyncMock(return_value=outcome))
    return _events(admin_client.get("/api/hardcover/import/stream"))


def test_the_import_stream_ends_in_error_when_the_library_is_unreadable(
        admin_client, admin_user, monkeypatch):
    events = _drive_import(admin_client, admin_user, monkeypatch, None)
    assert events[-1] == {"type": "error", "message": "Could not read your Hardcover library"}
    assert all(e["type"] != "done" for e in events)


def test_the_import_stream_ends_done_with_total_zero_for_an_empty_library(
        admin_client, admin_user, monkeypatch):
    events = _drive_import(admin_client, admin_user, monkeypatch, [])
    assert events[-1]["type"] == "done"
    assert events[-1]["total"] == 0
    assert all(e["type"] != "error" for e in events)


# --- update_user_book: ok only when it answers the id sent -------------------

def _update(reply, user_book_id=42):
    with patch.object(hc, "_graphql", new=AsyncMock(return_value=reply)):
        return asyncio.run(hc.update_user_book("tok", user_book_id, 3))


def test_an_update_that_answers_the_id_sent_is_ok():
    assert _update({"update_user_book": {"id": 42}}) == {"ok": True}
    assert _update({"update_user_book": {"id": "42"}}) == {"ok": True}


def test_an_update_answered_null_is_not_ok():
    assert _update({"update_user_book": None})["ok"] is False
    assert _update({"update_user_book": {"id": None}})["ok"] is False
    assert _update({"update_user_book": {}})["ok"] is False


def test_an_update_that_answers_a_different_id_is_not_ok():
    out = _update({"update_user_book": {"id": 7}})
    assert out == {"ok": False, "message": "Failed to update book on Hardcover"}


def test_a_list_shaped_update_reply_with_the_id_sent_is_ok():
    assert _update({"update_user_book": [{"id": 42}]}) == {"ok": True}
    assert _update({"update_user_book": [{"id": 7}]})["ok"] is False
    assert _update({"update_user_book": []})["ok"] is False


# --- bind_account: stored ids belong to one Hardcover account (#285) ---------

def _seed_reader_ids():
    """A reader (member of households 1 and 2) holding a user-book id on an
    item in each, plus a trashed item in household 1; and a second reader
    holding one on household 1's item. Returns (reader, other, items)."""
    from app import household
    from app.database import get_db
    from tests.conftest import _add_member, _create_user

    me = _create_user("binder", "password123", "Binder", "editor")["id"]
    other = _create_user("bystander", "password123", "Bystander", "editor")["id"]
    with household.household_scope(None), get_db() as conn:
        conn.execute("INSERT INTO households (id, name) VALUES (2, 'Second')")
        _add_member(conn, me, household_id=2, role="member")
        items = {}
        for key, hid, deleted in (("one", 1, None), ("two", 2, None), ("gone", 1, "2026-01-01")):
            items[key] = conn.execute(
                "INSERT INTO items (title, media_type, household_id, deleted_at) "
                "VALUES (?, 'book', ?, ?) RETURNING id", (f"Book {key}", hid, deleted),
            ).fetchone()[0]
        for n, key in enumerate(("one", "two", "gone"), start=1):
            conn.execute("INSERT INTO user_item_state (user_id, item_id, hardcover_user_book_id, "
                         "reading_status) VALUES (?, ?, ?, 'read')", (me, items[key], 100 + n))
        conn.execute("INSERT INTO user_item_state (user_id, item_id, hardcover_user_book_id) "
                     "VALUES (?, ?, 900)", (other, items["one"]))
    return me, other, items


def _user_book_ids(user_id):
    from app.database import get_db
    with get_db() as conn:
        return {r[0]: r[1] for r in conn.execute(
            "SELECT item_id, hardcover_user_book_id FROM user_item_state WHERE user_id = ?",
            (user_id,))}


def _binding(user_id):
    from app.database import get_db
    from app.services import user_settings
    with get_db() as conn:
        return user_settings.get(conn, user_id, "hardcover_account_id")


def _bind(monkeypatch, me_id, user_id):
    monkeypatch.setattr(hc, "get_user_id", AsyncMock(return_value=me_id))
    return asyncio.run(hc.bind_account("tok", user_id))


def test_a_first_bind_stores_the_account_and_keeps_every_id(monkeypatch):
    me, other, items = _seed_reader_ids()
    before = _user_book_ids(me)
    assert _bind(monkeypatch, 7, me) == 7
    assert _binding(me) == "7"
    assert _user_book_ids(me) == before == {
        items["one"]: 101, items["two"]: 102, items["gone"]: 103}


def test_the_same_account_again_writes_nothing(monkeypatch):
    from app.services import item_write, user_settings
    me, other, items = _seed_reader_ids()
    _bind(monkeypatch, 7, me)
    before = _user_book_ids(me)
    put, clear = MagicMock(), MagicMock()
    monkeypatch.setattr(user_settings, "put", put)
    monkeypatch.setattr(item_write, "clear_hardcover_user_book_ids", clear)
    assert _bind(monkeypatch, 7, me) == 7
    assert put.call_count == 0 and clear.call_count == 0
    assert _user_book_ids(me) == before
    assert _binding(me) == "7"


def test_another_account_clears_the_readers_ids_in_every_household(monkeypatch):
    me, other, items = _seed_reader_ids()
    _bind(monkeypatch, 7, me)
    assert _bind(monkeypatch, 8, me) == 8
    # Both households, and the trashed item too — every one of the reader's ids.
    assert _user_book_ids(me) == {items["one"]: None, items["two"]: None, items["gone"]: None}
    assert _binding(me) == "8"
    # Another reader's ids and the reader's other state are untouched.
    assert _user_book_ids(other) == {items["one"]: 900}
    from app.database import get_db
    with get_db() as conn:
        statuses = {r[0] for r in conn.execute(
            "SELECT reading_status FROM user_item_state WHERE user_id = ?", (me,))}
    assert statuses == {"read"}


def test_an_unreadable_me_binds_nothing(monkeypatch):
    me, other, items = _seed_reader_ids()
    _bind(monkeypatch, 7, me)
    before = _user_book_ids(me)
    assert _bind(monkeypatch, None, me) is None
    assert _binding(me) == "7"
    assert _user_book_ids(me) == before


def test_an_unreadable_me_on_first_use_stores_no_binding(monkeypatch):
    me, other, items = _seed_reader_ids()
    assert _bind(monkeypatch, None, me) is None
    assert _binding(me) == ""


def _delete_user(user_id):
    from app.database import get_db
    with get_db() as conn:
        conn.execute("DELETE FROM users WHERE id = ?", (user_id,))


def test_a_deleted_reader_is_user_gone_not_a_bind(monkeypatch):
    from app import live_user
    me, other, items = _seed_reader_ids()
    _delete_user(me)
    with pytest.raises(live_user.UserGone):
        _bind(monkeypatch, 7, me)


def test_ids_still_bound_answers_for_the_binding_on_the_callers_connection(monkeypatch):
    from app.database import get_db
    me, other, items = _seed_reader_ids()
    _bind(monkeypatch, 7, me)
    with get_db() as conn:
        assert hc.ids_still_bound(conn, me, 7) is True
        assert hc.ids_still_bound(conn, me, 8) is False
        assert hc.ids_still_bound(conn, other, 7) is False  # never bound


def test_ids_still_bound_raises_user_gone_for_a_deleted_reader(monkeypatch):
    from app import live_user
    from app.database import get_db
    me, other, items = _seed_reader_ids()
    _bind(monkeypatch, 7, me)
    _delete_user(me)
    with get_db() as conn, pytest.raises(live_user.UserGone):
        hc.ids_still_bound(conn, me, 7)


# --- the import stream binds first (#285) and stops when the binding moves ---

def _book(bid, ubid, title=None):
    return {"title": title or f"HC {bid}", "hardcover_book_id": bid,
            "hardcover_user_book_id": ubid, "reading_status": "read"}


def _run_import(admin_client, monkeypatch, me_id, books, *, ends="done", overwrite=False):
    monkeypatch.setattr(hc, "get_user_id", AsyncMock(return_value=me_id))
    monkeypatch.setattr(hc, "get_user_books",
                        books if callable(books) else AsyncMock(return_value=books))
    monkeypatch.setattr("app.routers.hardcover._download_cover_with_fallback",
                        AsyncMock(return_value=None))
    events = _events(admin_client.get("/api/hardcover/import/stream",
                                      params={"overwrite": "true"} if overwrite else None))
    assert events[-1]["type"] == ends, events
    return events


def _ids_by_title(user_id):
    from app.database import get_db
    from tests.conftest import personal_state
    with get_db() as conn:
        rows = conn.execute("SELECT id, title, hardcover_book_id FROM items").fetchall()
        out = {r["title"]: (r["hardcover_book_id"],
                            personal_state(conn, r["id"], user_id)["hardcover_user_book_id"])
               for r in rows}
    assert len(out) == len(rows), "one row per title"  # no duplicate hides behind the dict
    return out


def _with_token(user_id):
    from app.database import get_db
    from app.services import user_settings
    with get_db() as db:
        user_settings.put(db, user_id, "hardcover_token", "tok")


def test_an_import_under_a_new_account_leaves_no_old_account_id(admin_client, admin_user, monkeypatch):
    uid = admin_user["id"]
    _with_token(uid)
    _run_import(admin_client, monkeypatch, 1, [_book(11, 101), _book(12, 102)])
    assert _ids_by_title(uid) == {"HC 11": (11, 101), "HC 12": (12, 102)}
    assert _binding(uid) == "1"

    # Account 2's library holds only book 11. Book 12's id from account 1 is
    # not rewritten by this run, and must not survive it.
    _run_import(admin_client, monkeypatch, 2, [_book(11, 201)])
    assert _ids_by_title(uid) == {"HC 11": (11, 201), "HC 12": (12, None)}
    assert _binding(uid) == "2"


ACCOUNT_CHANGED = {"type": "error", "message": (
    "Your Hardcover account changed during the import. "
    "The books already imported are kept. Start the import again.")}


def _books_then_rebind(user_id, books):
    """A `get_user_books` during which another run binds another account. It
    runs on the client's thread, so `_rebind` opens its own connection (G223)."""
    async def fetch(token, hc_id, status_ids=None, client=None):
        _rebind(user_id, 99)()
        return books
    return fetch


def _library():
    """Every row an import or a sync can write, every column."""
    from app.database import get_db
    with get_db() as conn:
        return {t: [tuple(r) for r in conn.execute(f"SELECT * FROM {t} ORDER BY rowid")]
                for t in ("items", "user_item_state", "user_reads", "list_items", "item_copies")}


def _assert_stopped(events):
    """One `error` event, the last, with the message; no `done`, and no book
    counted as an error of its own."""
    assert events[-1] == ACCOUNT_CHANGED, events
    assert [e["type"] for e in events].count("error") == 1
    assert all(e["type"] != "done" for e in events)
    assert not [e for e in events if str(e.get("status", "")).startswith("error")], events


def test_an_import_whose_binding_moves_mid_run_stores_no_item(
        admin_client, admin_user, monkeypatch):
    uid = admin_user["id"]
    _with_token(uid)
    events = _run_import(admin_client, monkeypatch, 1,
                         _books_then_rebind(uid, [_book(11, 101), _book(12, 102)]), ends="error")
    _assert_stopped(events)
    assert _ids_by_title(uid) == {}


def test_an_import_onto_an_existing_item_after_the_binding_moved_changes_nothing(
        admin_client, admin_user, monkeypatch):
    """The update arm of the guard, beside the insert arm above."""
    from app.database import get_db
    from tests.conftest import _insert_item, personal_state
    uid = admin_user["id"]
    _with_token(uid)
    with get_db() as db:
        existing = _insert_item(db, title="HC 11", isbn=None, hardcover_book_id=11,
                                reading_status="reading", date_started="2024-05-01")
        before = personal_state(db, existing, uid)
    library = _library()

    events = _run_import(admin_client, monkeypatch, 1,
                         _books_then_rebind(uid, [_book(11, 101, title="HC 11")]), ends="error")
    _assert_stopped(events)
    with get_db() as conn:
        assert personal_state(conn, existing, uid) == before
    assert _library() == library


@pytest.mark.parametrize("overwrite", [False, True], ids=["fill", "overwrite"])
@pytest.mark.parametrize("existing", [False, True], ids=["new", "existing"])
@pytest.mark.parametrize("status", ["want_to_read", "read"])
def test_an_import_after_the_binding_moved_writes_nothing_for_the_book(
        admin_client, admin_user, monkeypatch, overwrite, existing, status):
    """No `owned`, no wishlist membership, no status, rating, read or id. The
    second half runs the same book under a binding that holds, so a book that
    had nothing to write could not pass."""
    from app.database import get_db
    from tests.conftest import _insert_item
    uid = admin_user["id"]
    _with_token(uid)
    if existing:
        with get_db() as db:
            _insert_item(db, title="HC 11", isbn=None, hardcover_book_id=11)
    book = {**_book(11, 101), "reading_status": status, "rating": 4.0, "publisher": "Ace",
            "reads": [{"id": 1, "started_at": "2024-05-01", "finished_at": "2024-06-02",
                       "precision": None}] if status == "read" else []}
    before = _library()
    events = _run_import(admin_client, monkeypatch, 1, _books_then_rebind(uid, [book]),
                         ends="error", overwrite=overwrite)
    _assert_stopped(events)
    assert _library() == before

    events = _run_import(admin_client, monkeypatch, 1, [book], overwrite=overwrite)
    assert events[-1]["updated" if existing else "added"] == 1, events
    assert _ids_by_title(uid) == {"HC 11": (11, 101)}
    after = _library()
    assert after["user_item_state"] != before["user_item_state"]
    assert bool(after["list_items"]) == (status == "want_to_read" and not existing)


def test_a_binding_that_moves_between_two_books_keeps_the_first_and_stops(
        admin_client, admin_user, monkeypatch):
    """*Mutation:* without the loop's `AccountChanged` arm, the broad `except`
    counts each remaining book as an error and the run goes on to `done`."""
    from app.routers import hardcover as hc_router
    uid = admin_user["id"]
    _with_token(uid)
    real, tried = hc_router._import_single_book_metadata, []

    def import_then_rebind(book, *args, **kwargs):
        tried.append(book["title"])
        out = real(book, *args, **kwargs)
        if len(tried) == 1:
            _rebind(uid, 99)()
        return out

    monkeypatch.setattr(hc_router, "_import_single_book_metadata", import_then_rebind)
    events = _run_import(admin_client, monkeypatch, 1,
                         [_book(11, 101), _book(12, 102), _book(13, 103)], ends="error")
    _assert_stopped(events)
    assert tried == ["HC 11", "HC 12"]
    assert _ids_by_title(uid) == {"HC 11": (11, 101)}
    # The first book did queue a cover; the stopped run fetches none.
    hc_router._download_cover_with_fallback.assert_not_awaited()


@pytest.mark.parametrize("when", ["before_the_check", "after_the_check"])
def test_a_reader_deleted_as_the_binding_moves_ends_the_session(
        admin_client, admin_user, monkeypatch, when):
    """A deleted reader is `session_ended`, never the account message, on
    either side of the check."""
    from app.routers import hardcover as hc_router
    uid = admin_user["id"]
    _with_token(uid)
    real, outcomes = hc_router._import_single_book_metadata, []

    def import_and_delete(*args, **kwargs):
        if when == "before_the_check":
            _delete_user(uid)
        try:
            return real(*args, **kwargs)
        except Exception as e:
            outcomes.append(type(e).__name__)
            if when == "after_the_check":
                _delete_user(uid)
            raise

    monkeypatch.setattr(hc_router, "_import_single_book_metadata", import_and_delete)
    events = _run_import(admin_client, monkeypatch, 1,
                         _books_then_rebind(uid, [_book(11, 101)]), ends="session_ended")
    assert outcomes == ["UserGone" if when == "before_the_check" else "AccountChanged"]
    assert [e for e in events if e["type"] in ("error", "done")] == []
    assert _library()["items"] == []


def test_a_book_whose_twin_is_in_trash_also_ends_an_unbound_run(
        admin_client, admin_user, monkeypatch):
    """*Mutation:* asking below the trash arm reports `in_trash` and the run
    goes on to `done`."""
    from app.database import get_db
    from app.services import item_write
    from tests.conftest import _insert_item
    uid = admin_user["id"]
    _with_token(uid)
    with get_db() as db:
        item_write.trash_item(db, _insert_item(db, title="HC 11", isbn=None, hardcover_book_id=11))
    before = _library()
    events = _run_import(admin_client, monkeypatch, 1,
                         _books_then_rebind(uid, [_book(11, 101)]), ends="error")
    _assert_stopped(events)
    assert _library() == before


# --- the portable archive carries no Hardcover link (#285, codex-R1) ---------

def _archive_reader():
    from tests.conftest import _create_user
    return _create_user("archivist", "password123", "Archivist", "editor")["id"]


def test_an_export_carries_no_hardcover_user_book_id(tmp_path):
    from app.database import get_db
    from tests.conftest import _insert_item
    from tests.test_household_archive import _export
    uid = _archive_reader()
    with get_db() as db:
        _insert_item(db, title="Linked", isbn="9780441013593", hardcover_book_id=5,
                     hardcover_user_book_id=555, reading_status="read", state_user=uid)
    lib = _export(1, tmp_path / "a.zip", uid)
    book = next(i for i in lib["items"] if i["title"] == "Linked")
    assert book["hardcover_user_book_id"] is None
    assert "hardcover_user_book_id" in book  # the key stays in the format
    assert book["hardcover_book_id"] == 5 and book["reading_status"] == "read"


def test_an_archive_carrying_a_user_book_id_creates_without_it(tmp_path):
    from app.database import get_db
    from tests.conftest import personal_state
    from tests.test_household_archive import _hand_archive, _import, _library
    uid = _archive_reader()
    path = _hand_archive(tmp_path, _library(items=[{
        "id": 1, "title": "Carried", "isbn": "9780441013593", "media_type": "book",
        "hardcover_book_id": 5, "hardcover_user_book_id": 999, "reading_status": "read"}]))
    result = _import(1, path, uid)
    assert result["errors"] == [] and result["imported"] == 1, result
    with get_db() as conn:
        item = conn.execute("SELECT id, hardcover_book_id FROM items WHERE title = 'Carried'").fetchone()
        state = personal_state(conn, item["id"], uid)
    assert state["hardcover_user_book_id"] is None
    assert state["reading_status"] == "read" and item["hardcover_book_id"] == 5


def test_an_archive_update_keeps_the_recipients_own_link(tmp_path):
    from app.database import get_db
    from tests.conftest import _insert_item, personal_state
    from tests.test_household_archive import _hand_archive, _import, _library
    uid = _archive_reader()
    with get_db() as db:
        item = _insert_item(db, title="Matched", isbn="9780441013593",
                            hardcover_user_book_id=77, reading_status="reading", state_user=uid)
    path = _hand_archive(tmp_path, _library(items=[{
        "id": 1, "title": "Matched", "isbn": "9780441013593", "media_type": "book",
        "hardcover_user_book_id": 999, "reading_status": "read"}]))
    result = _import(1, path, uid, mode="update")
    assert result["errors"] == [] and result["updated"] == 1, result
    with get_db() as conn:
        state = personal_state(conn, item, uid)
    assert state["hardcover_user_book_id"] == 77
    assert state["reading_status"] == "read"  # the update did apply


# --- find_user_book: one book in one library, three answers (R5) -------------

def _find(monkeypatch, outcome):
    spy = AsyncMock(return_value=outcome)
    monkeypatch.setattr(hc, "_graphql_outcome", spy)
    return asyncio.run(hc.find_user_book("tok", "7", "5", None)), spy


def test_find_user_book_sends_int_ids_as_variables(monkeypatch):
    result, spy = _find(monkeypatch, pr.found("hardcover", {"user_books": [{"id": 77}]}))
    query, variables = spy.await_args.args[0], spy.await_args.args[1]
    assert variables == {"uid": 7, "bid": 5}
    assert "$uid" in query and "$bid" in query
    assert "7" not in query and "5" not in query  # nothing interpolated
    assert result.found and result.payload == 77


def test_find_user_book_refuses_a_non_int_id(monkeypatch):
    spy = AsyncMock()
    monkeypatch.setattr(hc, "_graphql_outcome", spy)
    with pytest.raises(ValueError):
        asyncio.run(hc.find_user_book("tok", 7, "5}", None))
    spy.assert_not_awaited()


def test_find_user_book_answers_found_none_for_a_book_not_in_the_library(monkeypatch):
    result, _ = _find(monkeypatch, pr.found("hardcover", {"user_books": []}))
    assert result.found and result.payload is None


@pytest.mark.parametrize("outcome", [
    pr.transport_failed("hardcover"),
    pr.rejected("hardcover", status=401),
    pr.rate_limited("hardcover"),
    pr.no_match("hardcover", status=200),
    pr.found("hardcover", {}),
    pr.found("hardcover", None),
    pr.found("hardcover", {"user_books": None}),
    pr.found("hardcover", {"user_books": [{}]}),
], ids=["transport_failed", "rejected", "rate_limited", "no_match", "empty_data",
        "no_data", "null_list", "row_without_id"])
def test_find_user_book_is_not_found_when_the_library_cannot_be_read(monkeypatch, outcome):
    result, _ = _find(monkeypatch, outcome)
    assert not result.found


# --- push and export: bind first, adopt before create (#285) -----------------

class _Hardcover:
    """Records every per-account call the push and export make (G115)."""

    def __init__(self, monkeypatch, me=1, library=None, lookup=None, created=88):
        self.me = me
        self.updates, self.creates, self.finds = [], [], []
        self.created = created
        self.lookup = lookup if lookup is not None else pr.found("hardcover", None)
        self.library = library if library is not None else []
        self.on_create = self.on_update = self.on_books = None
        monkeypatch.setattr(hc, "get_user_id", self._get_user_id)
        monkeypatch.setattr(hc, "get_user_books", self._get_user_books)
        monkeypatch.setattr(hc, "find_user_book", self._find_user_book)
        monkeypatch.setattr(hc, "create_user_book", self._create_user_book)
        monkeypatch.setattr(hc, "update_user_book", self._update_user_book)
        monkeypatch.setattr(hc, "find_book_id_by_isbn", AsyncMock(return_value=5))

    async def _get_user_id(self, token):
        return self.me

    async def _get_user_books(self, token, user_id, status_ids=None, client=None):
        if self.on_books:
            self.on_books()
        return self.library

    async def _find_user_book(self, token, hc_user_id, book_id, client=None):
        self.finds.append((hc_user_id, book_id))
        return self.lookup

    async def _create_user_book(self, token, book_id, status_id=None, *, rating=None):
        self.creates.append((self.me, book_id))
        if self.on_create:
            self.on_create()
        return {"ok": True, "user_book_id": self.created}

    async def _update_user_book(self, token, user_book_id, status_id=None, *, rating=None):
        self.updates.append((self.me, user_book_id))
        if self.on_update:
            self.on_update()
        return {"ok": True}


def _linked_item(uid, title="Linked", isbn="9780441013593", hardcover_book_id=5, ubid=55):
    from app.database import get_db
    from tests.conftest import _insert_item
    with get_db() as db:
        return _insert_item(db, title=title, isbn=isbn, hardcover_book_id=hardcover_book_id,
                            hardcover_user_book_id=ubid, reading_status="read", state_user=uid)


def _ids(item_id, uid):
    from app.database import get_db
    from tests.conftest import personal_state
    with get_db() as conn:
        book = conn.execute("SELECT hardcover_book_id FROM items WHERE id = ?",
                            (item_id,)).fetchone()[0]
        return book, personal_state(conn, item_id, uid)["hardcover_user_book_id"]


def _rebind(uid, hc_id):
    from app.database import get_db
    from app.services import user_settings

    def go():
        with get_db() as db:
            user_settings.put(db, uid, "hardcover_account_id", str(hc_id))
    return go


def _push(admin_client, item_id):
    return admin_client.post(f"/api/hardcover/push/{item_id}").json()


def test_a_push_under_a_new_account_sends_no_old_account_id(admin_client, admin_user, monkeypatch):
    """(a)"""
    uid = admin_user["id"]
    _with_token(uid)
    item = _linked_item(uid)
    fake = _Hardcover(monkeypatch, me=1)
    assert _push(admin_client, item)["ok"] is True
    assert fake.updates == [(1, 55)]

    fake.me = 2
    result = _push(admin_client, item)
    assert (2, 55) not in fake.updates
    assert fake.updates == [(1, 55)]
    assert fake.finds == [(2, 5)]
    assert fake.creates == [(2, 5)]
    assert result["ok"] is True and result["status"] == "added"
    assert _ids(item, uid) == (5, 88)


def test_the_same_account_twice_updates_the_stored_id_and_creates_nothing(
        admin_client, admin_user, monkeypatch):
    """(b)"""
    uid = admin_user["id"]
    _with_token(uid)
    item = _linked_item(uid)
    fake = _Hardcover(monkeypatch, me=1)
    _push(admin_client, item)
    _push(admin_client, item)
    assert fake.updates == [(1, 55), (1, 55)]
    assert fake.creates == [] and fake.finds == []
    assert _ids(item, uid) == (5, 55)


def test_a_book_already_in_the_library_is_adopted_not_created(admin_client, admin_user, monkeypatch):
    """(c)"""
    uid = admin_user["id"]
    _with_token(uid)
    item = _linked_item(uid, ubid=None)
    fake = _Hardcover(monkeypatch, me=1, lookup=pr.found("hardcover", 77))
    result = _push(admin_client, item)
    assert fake.creates == []
    assert fake.finds == [(1, 5)]
    assert fake.updates == [(1, 77)]
    assert result["status"] == "updated" and result["hardcover_user_book_id"] == 77
    assert _ids(item, uid) == (5, 77)


def test_a_failed_look_up_creates_nothing_and_stores_nothing(admin_client, admin_user, monkeypatch):
    """(d)"""
    uid = admin_user["id"]
    _with_token(uid)
    item = _linked_item(uid, hardcover_book_id=None, ubid=None)
    fake = _Hardcover(monkeypatch, me=1, lookup=pr.transport_failed("hardcover"))
    result = _push(admin_client, item)
    assert fake.creates == [] and fake.updates == []
    assert fake.finds == [(1, 5)]
    assert result == {"ok": False, "message": "Could not read your Hardcover library"}
    assert _ids(item, uid) == (None, None)


def test_a_push_with_an_unreadable_me_refuses_and_pushes_nothing(admin_client, admin_user, monkeypatch):
    uid = admin_user["id"]
    _with_token(uid)
    item = _linked_item(uid)
    fake = _Hardcover(monkeypatch, me=None)
    assert _push(admin_client, item) == {"ok": False, "message": "Could not get Hardcover user ID"}
    assert fake.updates == [] and fake.creates == [] and fake.finds == []


def test_a_push_whose_binding_moves_stores_the_book_id_not_the_user_book_id(
        admin_client, admin_user, monkeypatch):
    """(g) R2 on the single push."""
    uid = admin_user["id"]
    _with_token(uid)
    item = _linked_item(uid, hardcover_book_id=None, ubid=None)
    fake = _Hardcover(monkeypatch, me=1)
    fake.on_create = _rebind(uid, 99)  # another run binds while this one pushes
    result = _push(admin_client, item)
    assert result["ok"] is True and fake.creates == [(1, 5)]
    assert _ids(item, uid) == (5, None)


def _export(admin_client):
    return _events(admin_client.get("/api/hardcover/export/stream"))


def _hc_book(bid, ubid):
    return {"title": f"HC {bid}", "hardcover_book_id": bid, "hardcover_user_book_id": ubid}


def test_the_export_adopts_from_the_library_map(admin_client, admin_user, monkeypatch):
    """(e) the map half."""
    uid = admin_user["id"]
    _with_token(uid)
    item = _linked_item(uid, ubid=None)
    fake = _Hardcover(monkeypatch, me=1, library=[_hc_book(5, 77)])
    events = _export(admin_client)
    assert events[-1]["type"] == "done" and events[-1]["updated"] == 1, events
    assert fake.creates == [] and fake.finds == []
    assert fake.updates == [(1, 77)]
    assert _ids(item, uid) == (5, 77)


def test_an_unreadable_library_ends_the_export_in_error_with_no_push(
        admin_client, admin_user, monkeypatch):
    """(e) the failure half."""
    uid = admin_user["id"]
    _with_token(uid)
    _linked_item(uid)
    _linked_item(uid, title="Unlinked", isbn="9780441013594", ubid=None)
    fake = _Hardcover(monkeypatch, me=1)
    fake.library = None
    events = _export(admin_client)
    assert events == [{"type": "error", "message": "Could not read your Hardcover library"}]
    assert fake.updates == [] and fake.creates == [] and fake.finds == []


def test_an_export_with_an_unreadable_me_ends_in_error_with_no_push(
        admin_client, admin_user, monkeypatch):
    uid = admin_user["id"]
    _with_token(uid)
    _linked_item(uid)
    fake = _Hardcover(monkeypatch, me=None)
    assert _export(admin_client) == [{"type": "error", "message": "Could not get Hardcover user ID"}]
    assert fake.updates == [] and fake.creates == [] and fake.finds == []


def test_an_export_under_a_new_account_sends_no_old_account_id(admin_client, admin_user, monkeypatch):
    """(f)"""
    uid = admin_user["id"]
    _with_token(uid)
    item = _linked_item(uid)
    fake = _Hardcover(monkeypatch, me=1)
    assert _export(admin_client)[-1]["type"] == "done"
    assert fake.updates == [(1, 55)]

    fake.me = 2
    events = _export(admin_client)
    assert (2, 55) not in fake.updates
    assert events[-1]["type"] == "done" and events[-1]["pushed"] == 1, events
    assert fake.creates == [(2, 5)]
    assert _ids(item, uid) == (5, 88)


def test_an_export_whose_binding_moved_before_its_snapshot_pushes_nothing(
        admin_client, admin_user, monkeypatch):
    """codex-R2: a rebind between bind_account and the items read."""
    uid = admin_user["id"]
    _with_token(uid)
    item = _linked_item(uid)
    fake = _Hardcover(monkeypatch, me=1)
    fake.on_books = _rebind(uid, 99)
    events = _export(admin_client)
    assert events == [{"type": "error", "message":
                       "Your Hardcover account changed during the export — start it again"}]
    assert fake.updates == [] and fake.creates == [] and fake.finds == []
    assert _ids(item, uid) == (5, 55)


def test_an_export_whose_binding_moves_mid_run_stores_no_user_book_id(
        admin_client, admin_user, monkeypatch):
    """R2 on the export's per-item store."""
    uid = admin_user["id"]
    _with_token(uid)
    item = _linked_item(uid, ubid=None)
    fake = _Hardcover(monkeypatch, me=1)
    fake.on_create = _rebind(uid, 99)
    events = _export(admin_client)
    assert events[-1]["type"] == "done" and fake.creates == [(1, 5)], events
    assert _ids(item, uid) == (5, None)


def test_an_export_map_miss_is_looked_up_and_adopted(admin_client, admin_user, monkeypatch):
    """codex-R4: a miss in the map is not proof of absence."""
    uid = admin_user["id"]
    _with_token(uid)
    item = _linked_item(uid, ubid=None)
    fake = _Hardcover(monkeypatch, me=1, library=[_hc_book(6, 66)],
                      lookup=pr.found("hardcover", 77))
    events = _export(admin_client)
    assert events[-1]["type"] == "done", events
    assert fake.finds == [(1, 5)]
    assert fake.creates == [] and fake.updates == [(1, 77)]
    assert _ids(item, uid) == (5, 77)


def test_an_export_map_miss_whose_look_up_fails_refuses_that_item(
        admin_client, admin_user, monkeypatch):
    uid = admin_user["id"]
    _with_token(uid)
    item = _linked_item(uid, ubid=None)
    fake = _Hardcover(monkeypatch, me=1, lookup=pr.rate_limited("hardcover"))
    events = _export(admin_client)
    assert events[-1]["type"] == "done" and events[-1]["errors"] == 1, events
    assert fake.creates == [] and fake.updates == []
    assert _ids(item, uid) == (5, None)


def test_two_shelf_rows_for_one_work_create_one_entry(admin_client, admin_user, monkeypatch):
    """codex-R4: an entry this run created joins the map."""
    uid = admin_user["id"]
    _with_token(uid)
    first = _linked_item(uid, title="Copy A", isbn="9780441013593", ubid=None)
    second = _linked_item(uid, title="Copy B", isbn="9780441013594", ubid=None)
    fake = _Hardcover(monkeypatch, me=1)
    events = _export(admin_client)
    assert events[-1]["type"] == "done", events
    assert fake.creates == [(1, 5)]
    assert fake.finds == [(1, 5)]
    assert fake.updates == [(1, 88)]
    assert _ids(first, uid) == (5, 88) and _ids(second, uid) == (5, 88)


# --- the status push binds the account first (R3) ---------------------------

def _toggle_push(uid, item, monkeypatch, me):
    """Run the toggle push once; return (update_user_book calls, get_user_id calls)."""
    from app import household
    from app.routers.items import _push_status_to_hardcover
    updates, asked = [], []

    async def update(token, ubid, **kw):
        updates.append(ubid)
        return {"ok": True}

    async def who(token):
        asked.append(token)
        return me

    monkeypatch.setattr(hc, "update_user_book", update)
    monkeypatch.setattr(hc, "get_user_id", who)
    with household.household_scope(1), household.user_scope(uid):
        asyncio.run(_push_status_to_hardcover(item, "read"))
    return updates, asked


def test_a_toggle_after_the_account_changed_does_not_push_the_old_id(
        admin_user, monkeypatch):
    uid = admin_user["id"]
    _with_token(uid)
    item = _linked_item(uid, ubid=55)
    updates, _ = _toggle_push(uid, item, monkeypatch, me=1)
    assert updates == [55]  # first push binds account 1 and keeps the id
    updates, _ = _toggle_push(uid, item, monkeypatch, me=2)
    assert updates == []  # token now answers for account 2: id 55 is not its entry
    assert _ids(item, uid)[1] is None


def test_a_toggle_under_the_same_account_pushes_the_stored_id_once(admin_user, monkeypatch):
    uid = admin_user["id"]
    _with_token(uid)
    item = _linked_item(uid, ubid=55)
    _toggle_push(uid, item, monkeypatch, me=1)
    updates, _ = _toggle_push(uid, item, monkeypatch, me=1)
    assert updates == [55]


def test_a_toggle_with_hardcover_off_never_asks_who_the_token_is(admin_user, monkeypatch):
    from app.database import get_db
    from app.features import set_feature_enabled
    uid = admin_user["id"]
    _with_token(uid)
    item = _linked_item(uid, ubid=55)
    with get_db() as db:
        set_feature_enabled(db, "hardcover", False)
    updates, asked = _toggle_push(uid, item, monkeypatch, me=1)
    assert updates == [] and asked == []


def test_two_quick_toggles_leave_the_last_status_at_hardcover(admin_user, monkeypatch):
    """codex-B1: the first task's `me` is slow; the last send must carry the final status."""
    from app import household
    from app.routers.items import _push_status_to_hardcover
    uid = admin_user["id"]
    _with_token(uid)
    item = _linked_item(uid, ubid=55)  # stored status: read, the user's final toggle
    sent, release = [], asyncio.Event()
    calls = {"n": 0}

    async def update(token, ubid, status_id=None, **kw):
        sent.append(status_id)
        return {"ok": True}

    async def who(token):
        calls["n"] += 1
        if calls["n"] == 1:
            await release.wait()  # the first toggle's bind is held up
        return 1

    monkeypatch.setattr(hc, "update_user_book", update)
    monkeypatch.setattr(hc, "get_user_id", who)

    async def run():
        first = asyncio.create_task(_push_status_to_hardcover(item, "reading"))
        await asyncio.sleep(0)
        second = asyncio.create_task(_push_status_to_hardcover(item, "read"))
        await asyncio.sleep(0.05)
        release.set()
        await asyncio.gather(first, second)

    with household.household_scope(1), household.user_scope(uid):
        asyncio.run(run())
    assert len(sent) == 2
    assert sent[-1] == hc.STATUS_TO_HC["read"]
    assert hc._status_locks == {} and hc._status_waiters == {}
