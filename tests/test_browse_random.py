"""`GET /api/browse/random` — "Surprise me" on Browse.

The route answers an empty 204: `HX-Redirect` to one item drawn from the whole
filtered result, or an info toast when nothing matches. Every seed is committed
before the first request (G48); `app` is imported inside fixtures only (G14).
"""

import json

import pytest
from fastapi.testclient import TestClient

from app import household
from app.database import get_db
from tests.conftest import _add_member, _insert_item, signed_in

NO_MATCH = {"showToast": {"message": "No item matches these filters.", "type": "info"}}


def _pick(client, query=""):
    return client.get("/api/browse/random" + (f"?{query}" if query else ""))


def _assert_hit(resp, item_id, base=""):
    assert resp.status_code == 204
    assert resp.content == b""
    assert resp.headers["HX-Redirect"] == f"{base}/item/{item_id}"
    assert resp.headers["Cache-Control"] == "no-store"


def _assert_miss(resp):
    assert resp.status_code == 204
    assert resp.content == b""
    assert "HX-Redirect" not in resp.headers
    assert json.loads(resp.headers["HX-Trigger"]) == NO_MATCH
    assert resp.headers["Cache-Control"] == "no-store"


def test_two_matches_redirects_to_one_of_them(viewer_client, db):
    a = _insert_item(db, title="Quokka One", isbn=None)
    b = _insert_item(db, title="Quokka Two", isbn=None)
    _insert_item(db, title="Unrelated", isbn=None)
    db.commit()
    resp = _pick(viewer_client, "q=quokka")
    assert resp.status_code == 204
    assert resp.headers["HX-Redirect"] in (f"/item/{a}", f"/item/{b}")
    _assert_hit(resp, int(resp.headers["HX-Redirect"].rsplit("/", 1)[1]))


def test_one_match_is_that_item(viewer_client, db):
    only = _insert_item(db, title="Solitary Wombat", isbn=None)
    _insert_item(db, title="Something Else", isbn=None)
    db.commit()
    _assert_hit(_pick(viewer_client, "q=wombat"), only)


def test_filters_are_honoured(viewer_client, db):
    """`q` plus a type filter select one item among several types."""
    _insert_item(db, title="Heron Saga", isbn=None, media_type="book")
    dvd = _insert_item(db, title="Heron Saga", isbn=None, media_type="dvd")
    _insert_item(db, title="Heron Saga", isbn=None, media_type="vinyl")
    db.commit()
    for _ in range(10):
        _assert_hit(_pick(viewer_client, "q=heron&media_type_filter=dvd"), dvd)


def test_zero_matches_is_a_toast(viewer_client, db):
    _insert_item(db, title="Present", isbn=None)
    db.commit()
    _assert_miss(_pick(viewer_client, "q=nothingmatchesthis"))


def test_trashed_item_is_never_returned(viewer_client, db):
    from app.services import item_write

    item = _insert_item(db, title="Doomed Pangolin", isbn=None)
    db.commit()
    _assert_hit(_pick(viewer_client, "q=pangolin"), item)  # positive control
    assert item_write.trash_item(db, item)
    db.commit()
    _assert_miss(_pick(viewer_client, "q=pangolin"))


def test_private_item_hidden_from_viewer_shown_to_owner(viewer_client, owner_only, db):
    item = _insert_item(db, title="Secret Axolotl", isbn=None, visibility="private")
    db.commit()
    _assert_miss(_pick(viewer_client, "q=axolotl"))
    owner = signed_in(viewer_client, owner_only)
    _assert_hit(_pick(owner, "q=axolotl"), item)


def test_other_library_item_is_never_returned(admin_client, admin_user, db):
    """An item only in library 2 stays out, even with `all_libraries=1` and
    the user a member there (G200: the seed names its household)."""
    item = _insert_item(db, title="Roaming Okapi", isbn=None)
    db.commit()
    _assert_hit(_pick(admin_client, "q=okapi&all_libraries=1"), item)  # positive control
    with household.household_scope(None), get_db() as conn:
        conn.execute("INSERT INTO households (id, name) VALUES (2, 'Second')")
        _add_member(conn, admin_user["id"], household_id=2, role="member")
        conn.execute("UPDATE items SET household_id = 2 WHERE id = ?", (item,))
    _assert_miss(_pick(admin_client, "q=okapi&all_libraries=1"))


def test_item_seeded_only_in_library_two_is_never_returned(admin_client, admin_user):
    with household.household_scope(None), get_db() as conn:
        conn.execute("INSERT INTO households (id, name) VALUES (2, 'Second')")
        _add_member(conn, admin_user["id"], household_id=2, role="member")
        _insert_item(conn, title="Faraway Tapir", isbn=None, household_id=2)
    _assert_miss(_pick(admin_client, "q=tapir&all_libraries=1"))


@pytest.mark.parametrize("query", [
    "media_types_filter=book&media_type_filter=dvd",
    "media_types_filter=book,book",
])
def test_bad_type_selection_matches_search(viewer_client, db, query):
    _insert_item(db, title="Any", isbn=None)
    db.commit()
    pick = _pick(viewer_client, query)
    search = viewer_client.get("/api/search?" + query)
    assert pick.status_code == search.status_code == 422
    assert pick.text == search.text and pick.text
    assert pick.headers["HX-Trigger"] == search.headers["HX-Trigger"]
    assert json.loads(pick.headers["HX-Trigger"])["showToast"]["type"] == "error"
    assert "HX-Redirect" not in pick.headers


def test_signed_out_is_sent_to_login(admin_client, db):
    """Anonymous → AuthMiddleware's 303 (G117). The admin exists, so it is not
    the setup redirect; cookies are cleared after seeding (G173)."""
    _insert_item(db, title="Anything", isbn=None)
    db.commit()
    admin_client.cookies.clear()
    resp = admin_client.get("/api/browse/random", follow_redirects=False)
    assert resp.status_code == 303
    assert resp.headers["location"].endswith("/login")


def test_redirect_carries_base_path(viewer_client, with_base_path, db):
    from app.base_path import BasePathHeadersMiddleware

    item = _insert_item(db, title="Prefixed Quetzal", isbn=None)
    db.commit()
    prefixed = TestClient(
        BasePathHeadersMiddleware(viewer_client.app, base_path=with_base_path),
        base_url="https://testserver", cookies=viewer_client.cookies, headers=viewer_client.headers,
    )
    _assert_hit(_pick(prefixed, "q=quetzal"), item, base=with_base_path)
