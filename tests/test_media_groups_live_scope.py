"""Related-media traversal cannot use an unavailable item as a bridge."""

import pytest

from app import household
from app.database import get_db
from app.services import item_write, media_groups
from tests.conftest import _insert_item


def _chain(db, blocker, *, alternate=False):
    # Insert the bridge first to exercise both stored edge orientations.
    bridge = _insert_item(db, title="Unavailable bridge", isbn=None)
    first = _insert_item(db, title="Visible start", isbn=None)
    last = _insert_item(db, title="Visible destination", isbn=None)
    media_groups.link_items(db, first, bridge, link_type="format")
    media_groups.link_items(db, bridge, last, link_type="adaptation")
    if alternate:
        media_groups.link_items(db, first, last, link_type="related")
    if blocker == "trashed":
        item_write.trash_item(db, bridge)
    elif blocker == "private":
        item_write.update_item_fields(db, bridge, {"visibility": "private"})
    else:
        # A historical link can outlive an item moving to another library.
        db.execute("INSERT INTO households (id, name) VALUES (2, 'Other library')")
        db.execute("UPDATE items SET household_id = 2 WHERE id = ?", (bridge,))
    db.commit()
    return first, bridge, last


@pytest.mark.parametrize("blocker", ["trashed", "private", "foreign"])
@pytest.mark.parametrize("alternate", [False, True])
def test_related_ids_and_candidates_use_only_live_visible_paths(viewer_user, db, blocker, alternate):
    first, bridge, last = _chain(db, blocker, alternate=alternate)
    edges = [tuple(r) for r in db.execute("SELECT * FROM item_links ORDER BY item_a_id, item_b_id")]

    with household.user_scope(viewer_user["id"]), get_db() as scoped:
        assert media_groups.related_ids(scoped, first) == ([last] if alternate else [])
        assert media_groups.related_ids(scoped, last) == ([first] if alternate else [])
        assert media_groups.related_ids(scoped, first, include_self=True) == (
            sorted([first, last]) if alternate else [first]
        )
        assert media_groups.related_ids(scoped, bridge, include_self=True) == []
        assert [r["id"] for r in media_groups.related_items(scoped, first)] == (
            [last] if alternate else []
        )
        assert [r["id"] for r in media_groups.search_candidates(scoped, first, "Visible destination")] == (
            [] if alternate else [last]
        )
    assert [tuple(r) for r in db.execute("SELECT * FROM item_links ORDER BY item_a_id, item_b_id")] == edges


@pytest.mark.parametrize("blocker", ["trashed", "private", "foreign"])
def test_related_panel_does_not_show_a_visible_item_via_an_unavailable_bridge(viewer_client, db, blocker):
    first, _, last = _chain(db, blocker)
    response = viewer_client.get(f"/api/related-media/items/{first}/panel")

    assert response.status_code == 200
    assert "Unavailable bridge" not in response.text
    assert "Visible destination" not in response.text
    assert f"/item/{last}" not in response.text


def test_restoring_a_bridge_restores_the_original_relationship_without_relinking(db):
    first, bridge, last = _chain(db, "trashed")
    assert media_groups.related_ids(db, first) == []

    item_write.restore_item(db, bridge)

    assert media_groups.related_ids(db, first) == sorted([bridge, last])
    assert media_groups.related_ids(db, last) == sorted([bridge, first])
    assert db.execute("SELECT COUNT(*) FROM item_links").fetchone()[0] == 2


def test_a_user_who_can_see_the_private_bridge_keeps_the_transitive_group(admin_user, db):
    first, bridge, last = _chain(db, "private")

    with household.user_scope(admin_user["id"]), get_db() as scoped:
        assert media_groups.related_ids(scoped, first) == sorted([bridge, last])
        assert media_groups.related_ids(scoped, last) == sorted([bridge, first])


def _format_chain(db, blocker, *, alternate=False):
    """A paperback, a middle edition and an audiobook, all linked by format."""
    middle = _insert_item(db, title="Middle edition", isbn=None)
    first = _insert_item(db, title="Visible start", isbn=None)
    last = _insert_item(db, title="Visible destination", isbn=None)
    media_groups.link_items(db, first, middle, link_type="format")
    media_groups.link_items(db, middle, last, link_type="format")
    if alternate:
        media_groups.link_items(db, first, last, link_type="format")
    if blocker == "trashed":
        item_write.trash_item(db, middle)
    elif blocker == "private":
        item_write.update_item_fields(db, middle, {"visibility": "private"})
    db.commit()
    return first, middle, last


@pytest.mark.parametrize("blocker", ["trashed", "private"])
@pytest.mark.parametrize("alternate", [False, True])
def test_edition_ids_use_only_live_visible_paths(viewer_user, db, blocker, alternate):
    first, middle, last = _format_chain(db, blocker, alternate=alternate)

    with household.user_scope(viewer_user["id"]), get_db() as scoped:
        assert media_groups.edition_ids(scoped, first) == ([last] if alternate else [])
        assert media_groups.edition_ids(scoped, last) == ([first] if alternate else [])
        assert media_groups.edition_ids(scoped, middle, include_self=True) == []


def test_restoring_a_trashed_edition_restores_the_chain(db):
    first, middle, last = _format_chain(db, "trashed")
    assert media_groups.edition_ids(db, first) == []

    item_write.restore_item(db, middle)

    assert media_groups.edition_ids(db, first) == sorted([middle, last])
    assert media_groups.edition_ids(db, last) == sorted([middle, first])


def test_an_owner_still_sees_a_private_edition(admin_user, db):
    first, middle, last = _format_chain(db, "private")

    with household.user_scope(admin_user["id"]), get_db() as scoped:
        assert media_groups.edition_ids(scoped, first) == sorted([middle, last])
        assert media_groups.edition_ids(scoped, last) == sorted([middle, first])
