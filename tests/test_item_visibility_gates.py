"""Item visibility (row 14d, T5) — the `sees-all, gated` allowlist tag is a claim.

Every allowlisted physical read tagged `[visibility: sees-all, gated]` in
scripts/check_items_live.py reads private rows on purpose, because the routes
that reach it are member-, owner- or server-admin-gated. A viewer who got
past the gate would see private rows through them. This pins the gates: one
parametrised request per route family, as a viewer, answers the gate's
refusal and never data.

An API path refuses with 403; a page refuses with a 303 to /browse
(`app.auth._raise_insufficient_role`).
"""

import pytest

from tests.conftest import _insert_item

_PRIVATE_TITLE = "Quietly Private Volume"

#: (method, path) for each route family behind a `sees-all, gated` read.
_GATED_ROUTES = [
    # item_write funnel (edit, bulk), item_merge, barcode_resolve (scan)
    ("POST", "/api/items/1"),
    ("POST", "/api/items/bulk-update"),
    ("POST", "/api/items/merge"),
    ("POST", "/api/scan"),
    ("GET", "/item/1/edit"),
    ("POST", "/api/digitization/items/1"),
    ("POST", "/api/digitization/bulk"),
    # item_copies service and its router
    ("POST", "/api/items/1/copies"),
    ("POST", "/api/items/1/copies/1"),
    ("DELETE", "/api/items/1/copies/1"),
    # copy_labels
    ("POST", "/api/labels/assign"),
    ("POST", "/api/items/1/copies/1/assign-code"),
    ("GET", "/labels"),
    # trash
    ("GET", "/trash"),
    ("POST", "/api/trash/items/restore"),
    ("POST", "/api/trash/items/1/restore"),
    ("POST", "/api/trash/copies/1/restore"),
    ("DELETE", "/api/trash/items/1"),
    ("DELETE", "/api/trash/copies/1"),
    ("POST", "/api/trash/empty-expired"),
    # duplicates (owner only)
    ("GET", "/duplicates"),
    ("POST", "/api/duplicates/dismiss"),
    ("DELETE", "/api/duplicates/dismiss"),
    # media_groups
    ("DELETE", "/api/related-media/items/1/links/2"),
    ("POST", "/api/related-media/items/1/links"),
    # music and music_catalog
    ("POST", "/api/music/add"),
    ("POST", "/api/music/scan-add"),
    ("POST", "/api/music/items/1/refresh"),
    # periodical_records
    ("POST", "/api/periodicals/confirm"),
    # hardcover
    ("POST", "/api/hardcover/add-to-shelf"),
    ("GET", "/api/hardcover/import/stream"),
    # series (the orphan sweep behind remove-all)
    ("POST", "/api/series/Some%20Series/remove-all"),
    # csv_import and items_csv dedup
    ("POST", "/api/import/csv"),
    # archive (owner only)
    ("GET", "/api/export/archive"),
    ("POST", "/api/import/archive"),
    ("POST", "/api/import/archive/plan"),
    ("POST", "/api/import/archive/apply"),
]


@pytest.fixture
def private_item(admin_user):
    from app.database import get_db
    with get_db() as db:
        item_id = _insert_item(db, title=_PRIVATE_TITLE, isbn="9780000000118")
        db.execute("UPDATE items SET visibility = 'private' WHERE id = ?", (item_id,))
        db.commit()
    return item_id


@pytest.mark.parametrize("method,path", _GATED_ROUTES, ids=lambda v: v if isinstance(v, str) else None)
def test_a_viewer_gets_the_gates_refusal(viewer_client, private_item, method, path):
    resp = viewer_client.request(method, path, follow_redirects=False)
    if path.startswith("/api/"):
        assert resp.status_code == 403, (method, path, resp.status_code)
    else:
        assert resp.status_code == 303, (method, path, resp.status_code)
        assert resp.headers["location"] == "/browse"
    assert _PRIVATE_TITLE not in resp.text


def test_a_viewers_csv_export_leaves_out_a_private_item(admin_client, viewer_user, private_item):
    """items_csv's physical branch is for editors; the viewer branch reads the view."""
    from app.auth import create_token

    owner = admin_client.get("/api/export/csv")
    assert _PRIVATE_TITLE in owner.text  # the control: an owner's export carries it

    admin_client.cookies.set("access_token", create_token(
        viewer_user["id"], viewer_user["username"], viewer_user["role"], viewer_user["display_name"]))
    viewer = admin_client.get("/api/export/csv")
    assert viewer.status_code == 200
    assert _PRIVATE_TITLE not in viewer.text
