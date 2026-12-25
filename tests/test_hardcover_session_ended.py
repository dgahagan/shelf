"""A Hardcover import or export whose reader is deleted mid-run ends `session_ended` (#283).

A stream cannot answer 401 once its 200 is sent, so the run ends with one
`{"type": "session_ended"}` frame and never `done`. The reader is deleted
inside a service stub, after the route's `require_role` gate (G210).
"""
from unittest.mock import AsyncMock

from app.services import hardcover as hc
from tests.conftest import COVER_BYTES, _insert_item
from tests.test_hardcover_account_integrity import (
    _Hardcover, _book, _events, _linked_item, _with_token)


def _delete_user(uid):
    from app.database import get_db
    with get_db() as db:
        db.execute("DELETE FROM users WHERE id = ?", (uid,))


def _titles():
    from app.database import get_db
    with get_db() as db:
        return [r["title"] for r in db.execute("SELECT title FROM items").fetchall()]


def _stub_import(monkeypatch, uid, books, *, delete_in="books"):
    async def get_user_id(token):
        if delete_in == "bind":
            _delete_user(uid)
        return 1

    async def get_user_books(token, user_id, status_ids=None, client=None):
        if delete_in == "books":
            _delete_user(uid)
        return books

    monkeypatch.setattr(hc, "get_user_id", get_user_id)
    monkeypatch.setattr(hc, "get_user_books", get_user_books)
    monkeypatch.setattr("app.routers.hardcover._download_cover_with_fallback",
                        AsyncMock(return_value=None))


def _assert_ended(events):
    assert events[-1] == {"type": "session_ended"}, events
    assert all(e["type"] not in ("done", "error") for e in events), events


def test_an_import_whose_reader_is_deleted_mid_run_ends_session_ended(
        admin_client, admin_user, monkeypatch):
    uid = admin_user["id"]
    _with_token(uid)
    _stub_import(monkeypatch, uid, [_book(11, 101), _book(12, 102)])
    _assert_ended(_events(admin_client.get("/api/hardcover/import/stream")))
    assert _titles() == []  # the book whose write raised is not stored


def test_an_import_whose_reader_is_deleted_at_bind_time_ends_session_ended(
        admin_client, admin_user, monkeypatch):
    uid = admin_user["id"]
    _with_token(uid)
    _stub_import(monkeypatch, uid, [_book(11, 101)], delete_in="bind")
    _assert_ended(_events(admin_client.get("/api/hardcover/import/stream")))
    assert _titles() == []


def test_an_import_of_an_empty_library_checks_the_reader_before_done(
        admin_client, admin_user, monkeypatch):
    uid = admin_user["id"]
    _with_token(uid)
    _stub_import(monkeypatch, uid, [])
    _assert_ended(_events(admin_client.get("/api/hardcover/import/stream")))


def test_an_import_checks_the_reader_before_its_cover_phase_writes(
        admin_client, admin_user, monkeypatch):
    """codex-R3: the reader leaves after the last book is stored, during the
    cover downloads; no cover is written and the run does not end `done`."""
    from app.database import get_db
    from app.services import cover_fill
    uid = admin_user["id"]
    _with_token(uid)
    # A live item and its full reading: only the reader check refuses it.
    with get_db() as db:
        item_id = _insert_item(db, title="HC 11")
    _stub_import(monkeypatch, uid, [_book(11, 101)], delete_in=None)
    written = []
    monkeypatch.setattr("app.services.covers.set_item_cover",
                        lambda *a, **k: written.append(a))

    async def cover(job, client, *, overwrite):
        seen = cover_fill.read(job["item_id"])
        _delete_user(uid)
        return seen, COVER_BYTES

    monkeypatch.setattr("app.routers.hardcover._download_cover_with_fallback", cover)
    monkeypatch.setattr("app.routers.hardcover._import_single_book_metadata",
                        lambda book, overwrite, idx, *, user_id, hc_id:
                        ("added", {"item_id": item_id, "isbn": None, "cover_url": "u"}))
    events = _events(admin_client.get("/api/hardcover/import/stream"))
    _assert_ended(events)
    assert written == []
    with get_db() as db:
        assert db.execute("SELECT 1 FROM users WHERE id = ?", (uid,)).fetchone() is None


def test_an_export_whose_reader_is_deleted_mid_run_ends_session_ended(
        admin_client, admin_user, monkeypatch):
    uid = admin_user["id"]
    _with_token(uid)
    item = _linked_item(uid, ubid=None)
    fake = _Hardcover(monkeypatch, me=1, library=[{"title": "HC", "hardcover_book_id": 5,
                                                   "hardcover_user_book_id": 77}])
    fake.on_update = lambda: _delete_user(uid)  # the first push
    _assert_ended(_events(admin_client.get("/api/hardcover/export/stream")))
    assert fake.updates == [(1, 77)]
    from app.database import get_db
    with get_db() as db:  # the id the raised write would have stored is not stored
        assert db.execute("SELECT 1 FROM user_item_state WHERE item_id = ?", (item,)).fetchone() is None


def test_an_export_with_nothing_to_push_checks_the_reader_before_done(
        admin_client, admin_user, monkeypatch):
    uid = admin_user["id"]
    _with_token(uid)
    fake = _Hardcover(monkeypatch, me=1)
    fake.on_books = lambda: _delete_user(uid)
    _assert_ended(_events(admin_client.get("/api/hardcover/export/stream")))


def test_an_export_whose_reader_is_deleted_at_bind_time_ends_session_ended(
        admin_client, admin_user, monkeypatch):
    uid = admin_user["id"]
    _with_token(uid)
    _linked_item(uid)
    _Hardcover(monkeypatch, me=1)

    async def gone(token):
        _delete_user(uid)
        return 1

    monkeypatch.setattr(hc, "get_user_id", gone)
    _assert_ended(_events(admin_client.get("/api/hardcover/export/stream")))


def _no_progress_error(events):
    """No per-item frame reports a failure: the run stopped, it did not carry on."""
    assert all("error" not in str(e.get("status", "")) for e in events), events


def test_an_import_stops_before_the_next_book_when_the_reader_is_deleted(
        admin_client, admin_user, monkeypatch):
    """codex-M2: the per-item `UserGone` arm and the per-item liveness check."""
    from app import live_user
    uid = admin_user["id"]
    _with_token(uid)
    _stub_import(monkeypatch, uid, [_book(11, 101), _book(12, 102)], delete_in=None)
    attempted = []

    def one(book, overwrite, idx, *, user_id, hc_id):
        attempted.append(book["hardcover_book_id"])
        _delete_user(uid)
        raise live_user.UserGone(uid)

    monkeypatch.setattr("app.routers.hardcover._import_single_book_metadata", one)
    events = _events(admin_client.get("/api/hardcover/import/stream"))
    _assert_ended(events)
    _no_progress_error(events)
    assert attempted == [11]


def test_an_export_stops_before_the_next_item_when_the_reader_is_deleted(
        admin_client, admin_user, monkeypatch):
    """codex-M2: the second item is never pushed and no per-item error is sent."""
    uid = admin_user["id"]
    _with_token(uid)
    _linked_item(uid, title="A", isbn="9780441013593", hardcover_book_id=5, ubid=None)
    _linked_item(uid, title="B", isbn="9780306406157", hardcover_book_id=6, ubid=None)
    fake = _Hardcover(monkeypatch, me=1, library=[
        {"title": "A", "hardcover_book_id": 5, "hardcover_user_book_id": 77},
        {"title": "B", "hardcover_book_id": 6, "hardcover_user_book_id": 78}])
    fake.on_update = lambda: _delete_user(uid)  # during the first push
    events = _events(admin_client.get("/api/hardcover/export/stream"))
    _assert_ended(events)
    _no_progress_error(events)
    assert fake.updates == [(1, 77)]


def test_an_export_whose_failed_push_coincides_with_deletion_ends_session_ended(
        admin_client, admin_user, monkeypatch):
    """codex-B2: a failing provider call is no reason to skip the liveness
    check; the next item is not pushed either."""
    uid = admin_user["id"]
    _with_token(uid)
    _linked_item(uid, title="A", isbn="9780441013593", hardcover_book_id=5, ubid=None)
    _linked_item(uid, title="B", isbn="9780306406157", hardcover_book_id=6, ubid=None)
    fake = _Hardcover(monkeypatch, me=1, library=[
        {"title": "A", "hardcover_book_id": 5, "hardcover_user_book_id": 77},
        {"title": "B", "hardcover_book_id": 6, "hardcover_user_book_id": 78}])

    async def failing(token, user_book_id, status_id=None, *, rating=None):
        fake.updates.append((1, user_book_id))
        _delete_user(uid)
        return {"ok": False, "message": "boom"}

    monkeypatch.setattr(hc, "update_user_book", failing)
    events = _events(admin_client.get("/api/hardcover/export/stream"))
    _assert_ended(events)
    assert fake.updates == [(1, 77)]


def test_a_failed_library_read_with_a_deleted_reader_ends_session_ended(
        admin_client, admin_user, monkeypatch):
    """codex-B2: the export and import library-read error frames."""
    uid = admin_user["id"]
    _with_token(uid)
    _Hardcover(monkeypatch, me=1)

    async def failing(token, user_id, status_ids=None, client=None):
        _delete_user(uid)
        return None

    monkeypatch.setattr(hc, "get_user_books", failing)
    _assert_ended(_events(admin_client.get("/api/hardcover/import/stream")))


def test_a_failed_export_library_read_with_a_deleted_reader_ends_session_ended(
        admin_client, admin_user, monkeypatch):
    uid = admin_user["id"]
    _with_token(uid)
    _linked_item(uid)
    _Hardcover(monkeypatch, me=1)

    async def failing(token, user_id, status_ids=None, client=None):
        _delete_user(uid)
        return None

    monkeypatch.setattr(hc, "get_user_books", failing)
    _assert_ended(_events(admin_client.get("/api/hardcover/export/stream")))


def test_a_failed_bind_with_a_deleted_reader_ends_session_ended(
        admin_client, admin_user, monkeypatch):
    """codex-B2: `me` fails while the reader is deleted."""
    uid = admin_user["id"]
    _with_token(uid)

    async def failing(token):
        _delete_user(uid)
        return None

    monkeypatch.setattr(hc, "get_user_id", failing)
    _assert_ended(_events(admin_client.get("/api/hardcover/import/stream")))


def test_a_failed_export_bind_with_a_deleted_reader_ends_session_ended(
        admin_client, admin_user, monkeypatch):
    uid = admin_user["id"]
    _with_token(uid)

    async def failing(token):
        _delete_user(uid)
        return None

    monkeypatch.setattr(hc, "get_user_id", failing)
    _assert_ended(_events(admin_client.get("/api/hardcover/export/stream")))
