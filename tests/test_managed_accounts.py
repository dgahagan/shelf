"""Credentials and membership changes stay away from a managed reader (managed readers T3).

Design §1 and §5. A reader gets a password only by promotion, so the server
admin's reset refuses it in the route's own JSON shape. A reader is never
listed as a member, so the three member-management routes answer exactly as
for an unknown id (a 404 whose `HX-Trigger` toast is the visible channel,
G145). It can never hold the server-admin flag, and it belongs to one library.

Each refusal is pinned by what the person sees, and by the reader's row being
unchanged afterwards: `password`, `token_version`, `role`, `is_server_admin`,
its memberships and its guardian rows. Setting `managed` back to 0 lets the
same request through, which proves the flag is what refuses.

Rows are seeded on committed connections before the first request (G48).
"""

import json

import pytest

from app import household
from app.database import get_db
from app.services import membership
from tests.conftest import _create_reader

HX = {"HX-Request": "true"}
UNKNOWN = 999999


@pytest.fixture
def reader(admin_user):
    return _create_reader("Kid", guardians=(admin_user["id"],))


def _state(user_id):
    """Everything a refused write must leave alone."""
    with household.household_scope(None), get_db() as db:
        row = db.execute(
            "SELECT password, token_version, role, is_server_admin, managed FROM users WHERE id = ?",
            (user_id,),
        ).fetchone()
        members = db.execute(
            "SELECT household_id, role, can_see_wishlist FROM household_members "
            "WHERE user_id = ? ORDER BY household_id",
            (user_id,),
        ).fetchall()
        guardians = db.execute(
            "SELECT household_id, guardian_id FROM reader_guardians WHERE reader_id = ? "
            "ORDER BY guardian_id",
            (user_id,),
        ).fetchall()
    return tuple(row), [tuple(r) for r in members], [tuple(r) for r in guardians]


def _unmanage(user_id):
    with get_db() as db:
        db.execute("UPDATE users SET managed = 0 WHERE id = ?", (user_id,))


# --- the server admin's password reset ------------------------------------------

def test_reset_password_refuses_a_reader_and_changes_nothing(admin_client, reader):
    before = _state(reader)
    resp = admin_client.post(f"/api/users/{reader}/password", data={"password": "newpassword1"})
    assert resp.status_code == 200
    assert resp.json() == {
        "ok": False,
        "message": "A reader has no sign-in. Promote it from the library's Readers list.",
    }
    assert _state(reader) == before


def test_reset_password_goes_through_once_the_flag_is_gone(admin_client, reader):
    _unmanage(reader)
    before = _state(reader)
    resp = admin_client.post(f"/api/users/{reader}/password", data={"password": "newpassword1"})
    assert resp.json()["ok"] is True
    after = _state(reader)
    assert after[0][0] != before[0][0]
    assert after[0][1] == before[0][1] + 1


# --- the server-admin flag ------------------------------------------------------

@pytest.mark.parametrize("flag", ["1", "0"])
def test_server_admin_refuses_a_reader_as_an_unknown_id(admin_client, reader, flag):
    before = _state(reader)
    resp = admin_client.post(f"/api/users/{reader}/server-admin", data={"server_admin": flag})
    unknown = admin_client.post(f"/api/users/{UNKNOWN}/server-admin", data={"server_admin": flag})
    assert resp.json() == unknown.json() == {"ok": False, "message": "User not found"}
    assert _state(reader) == before


def test_server_admin_goes_through_once_the_flag_is_gone(admin_client, reader):
    _unmanage(reader)
    resp = admin_client.post(f"/api/users/{reader}/server-admin", data={"server_admin": "1"})
    assert resp.json()["ok"] is True
    assert _state(reader)[0][3] == 1


def test_set_server_admin_raises_managed_user(reader):
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        with pytest.raises(membership.ManagedUser):
            membership.set_server_admin(db, reader, True)


# --- the Members routes ---------------------------------------------------------

MEMBER_ROUTES = [
    ("/api/library/members/{id}/role", {"role": "owner"}),
    ("/api/library/members/{id}/remove", {}),
    ("/api/library/members/{id}/wishlist", {"on": "1"}),
]


@pytest.mark.parametrize(("path", "data"), MEMBER_ROUTES, ids=["role", "remove", "wishlist"])
def test_member_routes_answer_a_reader_as_an_unknown_id(admin_client, reader, path, data):
    before = _state(reader)
    resp = admin_client.post(path.format(id=reader), data=data, headers=HX)
    unknown = admin_client.post(path.format(id=UNKNOWN), data=data, headers=HX)
    assert resp.status_code == unknown.status_code == 404
    assert resp.headers["HX-Trigger"] == unknown.headers["HX-Trigger"]
    assert json.loads(resp.headers["HX-Trigger"]) == {
        "showToast": {"message": "That person is not in this library.", "type": "error"}}
    assert _state(reader) == before


@pytest.mark.parametrize(("path", "data"), MEMBER_ROUTES, ids=["role", "remove", "wishlist"])
def test_member_routes_go_through_once_the_flag_is_gone(admin_client, reader, path, data):
    _unmanage(reader)
    resp = admin_client.post(path.format(id=reader), data=data, headers=HX)
    assert resp.status_code == 200
    assert _state(reader)[1] != [(1, "viewer", 0)]


# --- one library only -----------------------------------------------------------

def _second_library():
    with household.household_scope(None), get_db() as db:
        db.execute("INSERT INTO households (id, name) VALUES (2, 'Second Shelf')")


def test_add_member_refuses_a_reader_a_second_library(reader):
    _second_library()
    before = _state(reader)
    with household.household_scope(None), get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        with pytest.raises(membership.ManagedUser):
            membership.add_member(db, 2, reader, "viewer")
    assert _state(reader) == before


def test_add_member_takes_a_reader_with_no_library(reader):
    """The first membership is how a reader gets its library."""
    _second_library()
    with household.household_scope(None), get_db() as db:
        db.execute("DELETE FROM household_members WHERE user_id = ?", (reader,))
    with household.household_scope(None), get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        membership.add_member(db, 2, reader, "viewer")
    assert _state(reader)[1] == [(2, "viewer", 0)]


def test_add_member_takes_a_second_library_once_the_flag_is_gone(reader):
    _second_library()
    _unmanage(reader)
    with household.household_scope(None), get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        membership.add_member(db, 2, reader, "viewer")
    assert [m[0] for m in _state(reader)[1]] == [1, 2]


# --- deleting a reader from Settings -> Users ----------------------------------


def test_deleting_a_reader_tells_the_page_to_reload(admin_client, reader):
    resp = admin_client.delete(f"/api/users/{reader}")
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True and body["reload"] is True


def test_deleting_the_reader_being_read_as_deletes_the_cookie(admin_client, reader):
    admin_client.cookies.set("shelf_reading_as", str(reader))
    resp = admin_client.delete(f"/api/users/{reader}")
    assert resp.json()["reload"] is True
    headers = [h for h in resp.headers.get_list("set-cookie") if h.startswith("shelf_reading_as=")]
    assert headers and all("max-age=0" in h.lower() for h in headers)


def test_deleting_another_reader_keeps_the_reading_as_cookie(admin_client, admin_user, reader):
    other = _create_reader("Other", guardians=(admin_user["id"],))
    admin_client.cookies.set("shelf_reading_as", str(reader))
    resp = admin_client.delete(f"/api/users/{other}")
    assert resp.json()["reload"] is True
    assert not [h for h in resp.headers.get_list("set-cookie") if h.startswith("shelf_reading_as=")]


def test_deleting_an_account_is_unchanged(admin_client):
    from tests.conftest import _create_user
    uid = _create_user("plainuser", "password123", "Plain", "editor")
    uid = uid["id"] if isinstance(uid, dict) else uid
    resp = admin_client.delete(f"/api/users/{uid}")
    assert resp.json() == {"ok": True, "message": "User deleted"}
