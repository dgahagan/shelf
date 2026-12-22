"""A managed reader is left out of the member lists and the sync loop (design §5)."""

from app.database import get_db
from app.services import membership, user_settings
from tests.conftest import _create_reader


def _reader():
    return _create_reader("Little Reader")


def test_a_reader_is_absent_from_members(admin_client, admin_user):
    reader = _reader()
    with get_db() as db:
        ids = [m["id"] for m in membership.members(db, 1)]
    assert reader not in ids


def test_the_sharing_page_member_fragment_omits_the_reader(admin_client):
    _reader()
    page = admin_client.get("/library/sharing")
    assert page.status_code == 200
    # The Readers card names the reader; the Members card must not.
    start = page.text.index('id="sharing-members"')
    end = page.text.index('id="sharing-readers"')
    assert "Little Reader" not in page.text[start:end]
    assert "Little Reader" in page.text[end:]


def test_hardcover_sync_skips_a_reader_holding_a_token(admin_client):
    reader = _reader()
    with get_db() as db:
        user_settings.put(db, reader, "hardcover_token", "secret-token")
        assert user_settings.hardcover_sync_users(db) == []
        db.execute("UPDATE users SET managed = 0 WHERE id = ?", (reader,))
        assert [u for u, _ in user_settings.hardcover_sync_users(db)] == [reader]


def test_api_users_marks_the_reader(admin_client):
    reader = _reader()
    rows = {u["id"]: u for u in admin_client.get("/api/users").json()}
    assert rows[reader]["managed"] is True
    assert all(u["managed"] is False for uid, u in rows.items() if uid != reader)


def test_the_library_member_count_ignores_a_reader(admin_client):
    def count():
        return {r["id"]: r["members"] for r in admin_client.get("/api/libraries").json()}[1]

    before = count()
    _reader()
    assert count() == before
