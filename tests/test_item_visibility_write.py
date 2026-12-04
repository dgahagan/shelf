"""Writing item visibility through the routes (row 14d, impl plan T8).

Two writers: the edit route (`POST /api/items/{id}`), which refuses with a 303
to `?error=invalid_visibility` like every other edit-form refusal (R3), and
`POST /api/items/bulk-visibility`, member-gated, which answers 400 JSON (R2).

The edit form does not render a visibility control until T9, so these edit
tests post the `visibility` and `original_visibility` fields by hand. T9 adds
the round-trip through the scraped form (G36).

One `TestClient` (G173): every user is created first, and each test switches
identity with `signed_in`, never by holding two clients.
"""

import pytest

from app.database import get_db
from app.services import api_tokens
from tests.conftest import _create_user, _insert_item, signed_in

BULK = "/api/items/bulk-visibility"


@pytest.fixture
def people(client):
    return {
        "owner": _create_user("owner", "password123", "Owner", "admin"),
        "member": _create_user("member", "password123", "Member", "editor"),
        "viewer": _create_user("viewer", "password123", "Viewer", "viewer"),
    }


def _vis(item_id):
    with get_db() as conn:
        return conn.execute("SELECT visibility FROM items WHERE id = ?", (item_id,)).fetchone()[0]


def _title(item_id):
    with get_db() as conn:
        return conn.execute("SELECT title FROM items WHERE id = ?", (item_id,)).fetchone()[0]


def _seed(db, n=3, **kwargs):
    ids = [_insert_item(db, title=f"Vis {i}", isbn=f"97890000{i:05d}", **kwargs) for i in range(n)]
    db.commit()
    return ids


# --- the edit route ------------------------------------------------------------


def _edit(client, item_id, **fields):
    return client.post(f"/api/items/{item_id}", data=fields, follow_redirects=False)


@pytest.mark.parametrize("who", ["owner", "member"])
def test_owner_and_member_set_private_and_back(client, people, db, who):
    (item_id,) = _seed(db, 1)
    signed_in(client, people[who])
    resp = _edit(client, item_id, visibility="private")
    assert resp.status_code == 303 and "error=" not in resp.headers["location"]
    assert _vis(item_id) == "private"
    _edit(client, item_id, visibility="household")
    assert _vis(item_id) == "household"


@pytest.mark.parametrize("value", ["public", "PRIVATE", "secret", " private"])
def test_a_bad_value_is_refused_and_saves_nothing(client, people, db, value):
    (item_id,) = _seed(db, 1, visibility="private")
    signed_in(client, people["owner"])
    resp = _edit(client, item_id, title="Should Not Save", visibility=value)
    assert resp.status_code == 303
    assert resp.headers["location"] == f"/item/{item_id}/edit?error=invalid_visibility"
    assert (_vis(item_id), _title(item_id)) == ("private", "Vis 0")


def test_a_bad_value_equal_to_the_original_is_still_refused(client, people, db):
    """Validated before the stale-form drop: `public`/`public` is not "unchanged"."""
    (item_id,) = _seed(db, 1)
    signed_in(client, people["owner"])
    resp = _edit(client, item_id, title="No", visibility="public", original_visibility="public")
    assert resp.headers["location"] == f"/item/{item_id}/edit?error=invalid_visibility"
    assert _title(item_id) == "Vis 0"


@pytest.mark.parametrize("fields", [{"title": "Renamed"}, {"title": "Renamed", "visibility": ""}])
def test_an_absent_or_empty_field_leaves_a_private_item_private(client, people, db, fields):
    (item_id,) = _seed(db, 1, visibility="private")
    signed_in(client, people["member"])
    resp = _edit(client, item_id, **fields)
    assert resp.status_code == 303 and "error=" not in resp.headers["location"]
    assert (_vis(item_id), _title(item_id)) == ("private", "Renamed")


def test_a_stale_form_does_not_undo_a_later_private(client, people, db):
    """Triage codex-R1: the form rendered `household`; the item went private
    since. Reposting the unchanged select must not republish it."""
    (item_id,) = _seed(db, 1)
    signed_in(client, people["member"])
    client.post(BULK, json={"item_ids": [item_id], "visibility": "private"})
    resp = _edit(client, item_id, title="Renamed", visibility="household",
                 original_visibility="household")
    assert resp.status_code == 303 and "error=" not in resp.headers["location"]
    assert (_vis(item_id), _title(item_id)) == ("private", "Renamed")


def test_a_stale_private_form_re_hides_an_item_revealed_since(client, people, db):
    """Diff review claude-DR2, the mirror of the test above: the form rendered
    `private`; the item was revealed since. The saved form said "Owners and
    members only", so the item goes private again: the rule only tightens."""
    (item_id,) = _seed(db, 1, visibility="private")
    signed_in(client, people["member"])
    client.post(BULK, json={"item_ids": [item_id], "visibility": "household"})
    assert _vis(item_id) == "household"
    resp = _edit(client, item_id, title="Renamed", visibility="private",
                 original_visibility="private")
    assert resp.status_code == 303 and "error=" not in resp.headers["location"]
    assert (_vis(item_id), _title(item_id)) == ("private", "Renamed")


def test_a_changed_select_still_writes_over_its_original(client, people, db):
    (item_id,) = _seed(db, 1)
    signed_in(client, people["member"])
    _edit(client, item_id, visibility="private", original_visibility="household")
    assert _vis(item_id) == "private"


def test_a_viewer_cannot_edit_visibility(client, people, db):
    (item_id,) = _seed(db, 1)
    signed_in(client, people["viewer"])
    resp = _edit(client, item_id, visibility="private")
    assert resp.status_code == 403
    assert _vis(item_id) == "household"


# --- the bulk route ------------------------------------------------------------


@pytest.mark.parametrize("who", ["owner", "member"])
def test_bulk_sets_many_and_back(client, people, db, who):
    a, b, c = _seed(db)
    signed_in(client, people[who])
    resp = client.post(BULK, json={"item_ids": [a, b], "visibility": "private"})
    assert resp.status_code == 200
    assert resp.json() == {"ok": True, "updated": 2}
    assert [_vis(i) for i in (a, b, c)] == ["private", "private", "household"]
    resp = client.post(BULK, json={"item_ids": [a, b], "visibility": "household"})
    assert resp.json() == {"ok": True, "updated": 2}
    assert [_vis(i) for i in (a, b)] == ["household", "household"]


def test_bulk_refuses_a_viewer(client, people, db):
    a, b, _ = _seed(db)
    signed_in(client, people["viewer"])
    resp = client.post(BULK, json={"item_ids": [a, b], "visibility": "private"})
    assert resp.status_code == 403
    assert [_vis(a), _vis(b)] == ["household", "household"]


def test_bulk_ignores_a_bearer_token(client, people, db):
    """Triage codex-R8: a bearer is read only under /api/v1, so an owner's
    token here is no session at all — the anonymous 303 to /login (G117)."""
    (item_id,) = _seed(db, 1)
    token = api_tokens.create(db, people["owner"]["id"], "script", household_id=1)["token"]
    db.commit()
    client.cookies.delete("access_token")
    resp = client.post(BULK, json={"item_ids": [item_id], "visibility": "private"},
                       headers={"Authorization": f"Bearer {token}"}, follow_redirects=False)
    assert resp.status_code == 303 and resp.headers["location"] == "/login"
    assert _vis(item_id) == "household"


def test_bulk_refuses_a_request_without_the_csrf_token(client, people, db):
    (item_id,) = _seed(db, 1)
    signed_in(client, people["owner"])
    resp = client.post(BULK, json={"item_ids": [item_id], "visibility": "private"},
                       headers={"X-CSRF-Token": ""})
    assert resp.status_code == 403
    assert _vis(item_id) == "household"


@pytest.mark.parametrize("value", ["public", "PRIVATE", "", None, 1, ["private"]])
def test_bulk_refuses_a_bad_value_and_writes_nothing(client, people, db, value):
    a, b, _ = _seed(db)
    signed_in(client, people["owner"])
    resp = client.post(BULK, json={"item_ids": [a, b], "visibility": value})
    assert resp.status_code == 400
    assert resp.json()["ok"] is False
    assert [_vis(a), _vis(b)] == ["household", "household"]


def test_bulk_refuses_a_missing_value_even_for_ids_it_cannot_see(client, people, db):
    signed_in(client, people["owner"])
    resp = client.post(BULK, json={"item_ids": [999999]})
    assert resp.status_code == 400


@pytest.mark.parametrize("body", [
    {"item_ids": [], "visibility": "private"},
    {"item_ids": "1", "visibility": "private"},
    {"item_ids": [True], "visibility": "private"},   # G182: true is not item 1
    {"item_ids": ["1"], "visibility": "private"},
    {"item_ids": [1.0], "visibility": "private"},
    {"visibility": "private"},
    [1, 2],
])
def test_bulk_refuses_a_malformed_body(client, people, db, body):
    (item_id,) = _seed(db, 1)
    assert item_id == 1
    signed_in(client, people["owner"])
    resp = client.post(BULK, json=body)
    assert resp.status_code == 400
    assert resp.json()["ok"] is False
    assert _vis(item_id) == "household"


@pytest.mark.parametrize("ids", [
    [10**30],          # past a SQLite INTEGER: was an OverflowError 500
    [2**63],
    [0],
    [-1],
    "over_cap",        # past SQLite's variable limit: was "too many SQL variables" 500
])
def test_bulk_refuses_an_id_sqlite_cannot_hold_or_a_list_past_the_cap(client, people, db, ids):
    """Diff review claude-DR1 / gemini-F1: each answered 500 before."""
    from app.config import BULK_VISIBILITY_MAX
    (item_id,) = _seed(db, 1)
    if ids == "over_cap":
        ids = [item_id] * (BULK_VISIBILITY_MAX + 1)
    signed_in(client, people["owner"])
    resp = client.post(BULK, json={"item_ids": ids, "visibility": "private"})
    assert resp.status_code == 400
    assert resp.json() == {"ok": False, "message": "Invalid item IDs"}
    assert _vis(item_id) == "household"


def test_bulk_takes_a_list_at_the_cap_and_the_largest_id(client, people, db):
    from app.config import BULK_VISIBILITY_MAX
    (item_id,) = _seed(db, 1)
    signed_in(client, people["owner"])
    ids = [item_id] * (BULK_VISIBILITY_MAX - 1) + [2**63 - 1]
    resp = client.post(BULK, json={"item_ids": ids, "visibility": "private"})
    assert resp.status_code == 200
    assert resp.json() == {"ok": True, "updated": 1}
    assert _vis(item_id) == "private"


def test_bulk_refuses_a_body_that_is_not_json(client, people, db):
    signed_in(client, people["owner"])
    resp = client.post(BULK, content=b"not json", headers={"Content-Type": "application/json"})
    assert resp.status_code == 400


def test_bulk_leaves_another_librarys_items_alone(client, people, db):
    (mine,) = _seed(db, 1)
    db.execute("INSERT INTO households (id, name) VALUES (2, 'Second')")
    theirs = _insert_item(db, title="Theirs", isbn="9780000000118", household_id=2)
    db.commit()
    signed_in(client, people["owner"])
    resp = client.post(BULK, json={"item_ids": [mine, theirs], "visibility": "private"})
    assert resp.json() == {"ok": True, "updated": 1}
    assert (_vis(mine), _vis(theirs)) == ("private", "household")


def test_bulk_leaves_a_trashed_item_alone(client, people, db):
    """Triage codex-R2: a stale Browse selection still holding a row trashed
    since must not write to it, nor count it."""
    (live,) = _seed(db, 1)
    trashed = _insert_item(db, title="Binned", isbn="9780000000118",
                           deleted_at="2026-12-01T00:00:00")
    db.commit()
    signed_in(client, people["member"])
    resp = client.post(BULK, json={"item_ids": [live, trashed], "visibility": "private"})
    assert resp.json() == {"ok": True, "updated": 1}
    assert (_vis(live), _vis(trashed)) == ("private", "household")


def test_bulk_update_still_refuses_visibility(client, people, db):
    """The owner-only bulk-update keeps its `allowed` set (R2)."""
    (item_id,) = _seed(db, 1)
    signed_in(client, people["owner"])
    resp = client.post("/api/items/bulk-update",
                       json={"item_ids": [item_id], "updates": {"visibility": "private"}})
    assert resp.json()["ok"] is False
    assert _vis(item_id) == "household"


def test_route_order_reaches_the_bulk_visibility_handler(client):
    """items.py's POST /items/{item_id} also matches this path; the first full
    match must be the static route, or every click answers 422 (G119)."""
    from starlette.routing import Match

    from app.main import app

    scope = {"type": "http", "method": "POST", "path": BULK, "root_path": ""}
    first = next(r for r in app.router.routes
                 if hasattr(r, "matches") and r.matches(scope)[0] == Match.FULL)
    assert f"{first.endpoint.__module__}.{first.endpoint.__name__}" == \
        "app.routers.items.bulk_visibility"


def test_the_bulk_route_answers_with_its_own_shape(client, people, db):
    """A request that reached update_item would answer a 422 or a 303, not
    this JSON (G119, at the request level)."""
    (item_id,) = _seed(db, 1)
    signed_in(client, people["member"])
    resp = client.post(BULK, json={"item_ids": [item_id], "visibility": "private"},
                       follow_redirects=False)
    assert resp.status_code == 200 and set(resp.json()) == {"ok", "updated"}
