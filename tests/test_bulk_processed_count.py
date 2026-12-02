"""Receipts count the native scoped write, not submitted IDs or value changes.

The native funnel explicitly accepts Trash targets. These tests preserve that
contract rather than quietly narrowing the write to make a receipt look right.
"""

import pytest

from tests.conftest import _insert_item


@pytest.mark.parametrize("updates", [{"language": "en"}, {"reading_status": "read"},
                                     {"language": "en", "reading_status": "read"}])
@pytest.mark.parametrize("selection", ["duplicate", "missing"])
def test_receipt_counts_distinct_existing_targets(admin_client, db, updates, selection):
    item = _insert_item(db, title="Receipt sample", isbn=None)
    db.commit()
    ids = [item, item] if selection == "duplicate" else [item, 999999999]
    response = admin_client.post("/api/items/bulk-update", json={"item_ids": ids, "updates": updates})
    assert response.status_code == 200
    assert response.json() == {"ok": True, "updated": 1}


def test_foreign_and_missing_ids_do_not_inflate_receipt(two_households):
    ids = [two_households["h2"]["item"], two_households["h1"]["item"], 999999999]
    response = two_households["client"].post("/api/items/bulk-update", json={
        "item_ids": ids, "updates": {"language": "en"},
    })
    assert response.status_code == 200
    assert response.json() == {"ok": True, "updated": 1}


@pytest.mark.parametrize("updates", [{"language": "en"}, {"reading_status": "read"},
                                     {"language": "en", "reading_status": "read"}])
def test_trash_target_is_still_processed_without_being_restored(admin_client, db, admin_user, updates):
    from app.database import get_db

    item = _insert_item(db, title="Trashed receipt target", isbn=None)
    db.commit()
    assert admin_client.delete(f"/api/items/{item}").status_code == 200
    deleted_at = db.execute("SELECT deleted_at FROM items WHERE id = ?", (item,)).fetchone()[0]
    response = admin_client.post("/api/items/bulk-update", json={"item_ids": [item], "updates": updates})
    assert response.status_code == 200
    assert response.json() == {"ok": True, "updated": 1}
    assert db.execute("SELECT deleted_at FROM items WHERE id = ?", (item,)).fetchone()[0] == deleted_at
    assert db.execute("SELECT id FROM items_live WHERE id = ?", (item,)).fetchone() is None
    if "language" in updates:
        assert db.execute("SELECT language FROM items WHERE id = ?", (item,)).fetchone()[0] == "en"
    if "reading_status" in updates:
        with get_db() as check:
            assert check.execute("SELECT reading_status FROM user_item_state WHERE user_id = ? AND item_id = ?",
                                 (admin_user["id"], item)).fetchone()[0] == "read"


@pytest.mark.parametrize("updates", [{"language": "en"}, {"reading_status": "read"},
                                     {"language": "en", "reading_status": "read"}])
def test_same_values_still_count_as_processed_targets(admin_client, db, updates):
    item = _insert_item(db, title="Accepted same-value target", isbn=None)
    db.commit()
    for _ in range(2):
        response = admin_client.post("/api/items/bulk-update", json={"item_ids": [item], "updates": updates})
        assert response.status_code == 200
        assert response.json() == {"ok": True, "updated": 1}


def test_missing_only_selection_reports_zero(admin_client):
    response = admin_client.post("/api/items/bulk-update", json={
        "item_ids": [999999998, 999999999], "updates": {"language": "en"},
    })
    assert response.status_code == 200
    assert response.json() == {"ok": True, "updated": 0}


def test_direct_funnel_returns_count_before_copy_side_effects(db):
    from app.services.item_write import update_items_fields
    from tests.conftest import _insert_location

    first = _insert_item(db, title="First target", isbn=None)
    second = _insert_item(db, title="Second target", isbn=None)
    location = _insert_location(db, name="Counted shelf")
    assert update_items_fields(db, [first, first, second, 999999999], {"location_id": location}) == 2
    assert update_items_fields(db, [], {"location_id": location}) == 0


def test_failed_validation_does_not_write_or_return_a_success_count(admin_client, db):
    item = _insert_item(db, title="Refused update", isbn=None, language="de")
    db.commit()
    before = tuple(db.execute("SELECT * FROM items WHERE id = ?", (item,)).fetchone())
    response = admin_client.post("/api/items/bulk-update", json={
        "item_ids": [item, item], "updates": {"language": "en", "reading_status": "invalid"},
    })
    assert response.status_code == 200
    assert response.json()["ok"] is False
    assert "updated" not in response.json()
    assert tuple(db.execute("SELECT * FROM items WHERE id = ?", (item,)).fetchone()) == before


@pytest.mark.parametrize("fixture", ["editor_client", "viewer_client"])
def test_count_does_not_broaden_bulk_permissions(request, fixture, db):
    client = request.getfixturevalue(fixture)
    item = _insert_item(db, title="Owner-only bulk", isbn=None)
    db.commit()
    before = tuple(db.execute("SELECT * FROM items WHERE id = ?", (item,)).fetchone())
    response = client.post("/api/items/bulk-update", json={"item_ids": [item], "updates": {"language": "en"}})
    assert response.status_code == 403
    assert response.content == b"Forbidden"
    assert tuple(db.execute("SELECT * FROM items WHERE id = ?", (item,)).fetchone()) == before


def test_personal_count_does_not_change_another_readers_state(admin_client, admin_user, editor_user, db):
    from app import household
    from app.database import get_db
    from app.services.item_write import update_item_fields

    item = _insert_item(db, title="Personal receipt", isbn=None)
    db.commit()
    with household.user_scope(editor_user["id"]), get_db() as connection:
        update_item_fields(connection, item, {"reading_status": "reading"})
    response = admin_client.post("/api/items/bulk-update", json={
        "item_ids": [item, item], "updates": {"reading_status": "read"},
    })
    assert response.status_code == 200
    assert response.json() == {"ok": True, "updated": 1}
    states = {row["user_id"]: row["reading_status"] for row in db.execute(
        "SELECT user_id, reading_status FROM user_item_state WHERE item_id = ?", (item,))}
    assert states == {admin_user["id"]: "read", editor_user["id"]: "reading"}
