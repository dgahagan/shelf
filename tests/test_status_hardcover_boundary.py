"""A disc's or game's status stays in Shelf, even when the row still carries
Hardcover IDs from before it was retyped out of the book family."""
import asyncio
from unittest.mock import AsyncMock, patch

from app.database import get_db
from app.services import hardcover as hardcover_service
from tests.conftest import _insert_item, personal_state


def test_a_book_retyped_to_dvd_never_pushes_its_status_to_hardcover(admin_client, db):
    item_id = _insert_item(
        db, title="Linked Book Becomes DVD", isbn="9780000000910", media_type="book",
        hardcover_book_id=91, hardcover_user_book_id=92,
    )
    db.commit()

    changed = admin_client.post(
        f"/api/items/{item_id}", data={"media_type": "dvd"}, follow_redirects=False,
    )
    assert changed.status_code == 303, changed.text
    with get_db() as check_db:
        media_type = check_db.execute(
            "SELECT media_type FROM items WHERE id = ?", (item_id,),
        ).fetchone()["media_type"]
        user_book_id = personal_state(check_db, item_id)["hardcover_user_book_id"]
    assert (media_type, user_book_id) == ("dvd", 92)

    with patch("app.routers.items._push_status_to_hardcover", new=AsyncMock()) as push:
        resp = admin_client.post(
            f"/api/items/{item_id}/reading-status", data={"status": "read"},
        )

    assert resp.status_code == 200
    assert "Status: Watched" in resp.headers["HX-Trigger"]
    assert push.call_count == 0


def test_a_linked_book_still_pushes_its_status(admin_client, db):
    item_id = _insert_item(
        db, title="Linked Book", isbn="9780000000927", media_type="book",
        hardcover_book_id=93, hardcover_user_book_id=94,
    )
    db.commit()

    with patch("app.routers.items._push_status_to_hardcover", new=AsyncMock()) as push:
        admin_client.post(f"/api/items/{item_id}/reading-status", data={"status": "read"})

    assert push.call_count == 1


def test_the_hardcover_pull_never_overwrites_a_retyped_dvd(reader, db, monkeypatch):
    dvd_id = _insert_item(
        db, title="Retyped DVD", isbn="9780000000934", media_type="dvd",
        hardcover_book_id=42, reading_status="want_to_read",
    )
    book_id = _insert_item(
        db, title="Linked Book", isbn="9780000000941", media_type="book",
        hardcover_book_id=43, reading_status="want_to_read",
    )
    db.commit()
    monkeypatch.setattr(hardcover_service, "get_user_id", AsyncMock(return_value=7))
    monkeypatch.setattr(
        hardcover_service, "get_user_books",
        AsyncMock(return_value=[
            {"hardcover_book_id": 42, "reading_status": "read"},
            {"hardcover_book_id": 43, "reading_status": "read"},
        ]),
    )

    result = asyncio.run(hardcover_service.sync_reading_statuses("token"))

    with get_db() as check_db:
        status = {
            r["id"]: personal_state(check_db, r["id"])["reading_status"]
            for r in check_db.execute("SELECT id FROM items").fetchall()
        }
    assert status[dvd_id] == "want_to_read"
    assert status[book_id] == "read"
    assert result["updated"] == 1


# --- the auto-push uses the toggling user's own account (Households 2b, T4) ---

def _push_as(user_id, item_id, monkeypatch):
    from app import household
    from app.routers.items import _push_status_to_hardcover

    stub = AsyncMock(return_value={"ok": True})
    monkeypatch.setattr(hardcover_service, "update_user_book", stub)
    monkeypatch.setattr(hardcover_service, "get_user_id", AsyncMock(return_value=1))
    with household.household_scope(1), household.user_scope(user_id):
        asyncio.run(_push_status_to_hardcover(item_id, "read"))
    return stub


def _linked_book(db, user_id):
    item_id = _insert_item(
        db, title="Pushed Book", isbn="9780000000958", media_type="book",
        hardcover_book_id=95, hardcover_user_book_id=96, state_user=user_id,
    )
    db.commit()
    return item_id


def test_the_auto_push_uses_the_stand_in_admins_instance_token(admin_user, db, monkeypatch):
    monkeypatch.setenv("HARDCOVER_TOKEN", "instance-token")
    stub = _push_as(admin_user["id"], _linked_book(db, admin_user["id"]), monkeypatch)
    stub.assert_awaited_once()
    assert stub.await_args.args[0] == "instance-token"


def test_the_auto_push_uses_a_readers_own_token(editor_user, db, monkeypatch):
    from app.services import user_settings

    monkeypatch.setenv("HARDCOVER_TOKEN", "instance-token")
    with get_db() as conn:
        user_settings.put(conn, editor_user["id"], "hardcover_token", "editor-own")
    stub = _push_as(editor_user["id"], _linked_book(db, editor_user["id"]), monkeypatch)
    stub.assert_awaited_once()
    assert stub.await_args.args[0] == "editor-own"


def test_the_auto_push_is_silent_for_a_reader_with_no_token(admin_user, editor_user, db, monkeypatch):
    monkeypatch.setenv("HARDCOVER_TOKEN", "instance-token")
    stub = _push_as(editor_user["id"], _linked_book(db, editor_user["id"]), monkeypatch)
    stub.assert_not_awaited()
