"""Households 2a: the active library and its role are resolved every request.

`get_current_user` reads the user's memberships and picks the one the
`shelf_library` cookie names, falling back to the lowest; the role is the
gate word of that membership (owner -> admin, member -> editor, viewer).
"""

import pytest
from starlette.requests import Request

from app import household
from app.auth import create_token, get_current_user
from app.database import get_db
from tests.conftest import _create_user


def _request(user, *, library=None, extra_cookie=""):
    token = create_token(user["id"], user["username"], "viewer", user["display_name"])
    cookie = f"access_token={token}"
    if library is not None:
        cookie += f"; {household.LIBRARY_COOKIE}={library}"
    if extra_cookie:
        cookie = extra_cookie + "; " + cookie
    scope = {"type": "http", "method": "GET", "path": "/", "headers": [(b"cookie", cookie.encode())],
             "query_string": b""}
    return Request(scope)


@pytest.fixture
def two_libraries():
    """A user who owns household 1 and is a viewer of household 2."""
    with household.household_scope(None), get_db() as db:
        db.execute("INSERT INTO households (id, name) VALUES (2, 'Second')")
    user = _create_user("multi", "password123", "Multi", "admin")
    with get_db() as db:
        db.execute("INSERT INTO household_members (household_id, user_id, role) VALUES (2, ?, 'viewer')",
                   (user["id"],))
    return user


def test_no_cookie_resolves_to_the_lowest_library(two_libraries):
    me = get_current_user(_request(two_libraries))
    assert me["household_id"] == 1
    assert [h["id"] for h in me["households"]] == [1, 2]


def test_the_cookie_picks_a_library_the_user_is_in(two_libraries):
    me = get_current_user(_request(two_libraries, library=2))
    assert (me["household_id"], me["household_name"]) == (2, "Second")


@pytest.mark.parametrize("value", ["3", "abc", "-1", "0", ""])
def test_a_foreign_or_malformed_cookie_falls_back(two_libraries, value):
    assert get_current_user(_request(two_libraries, library=value))["household_id"] == 1


def test_the_role_follows_the_active_library(two_libraries):
    one = get_current_user(_request(two_libraries, library=1))
    two = get_current_user(_request(two_libraries, library=2))
    assert (one["role"], one["household_role"]) == ("admin", "owner")
    assert (two["role"], two["household_role"]) == ("viewer", "viewer")


def test_a_removed_membership_takes_effect_on_the_next_request(two_libraries):
    assert get_current_user(_request(two_libraries, library=2))["household_id"] == 2
    with get_db() as db:
        db.execute("DELETE FROM household_members WHERE household_id = 2 AND user_id = ?", (two_libraries["id"],))
    me = get_current_user(_request(two_libraries, library=2))
    assert me is not None and me["household_id"] == 1


def test_no_membership_resolves_with_no_library():
    user = _create_user("nobody", "password123", "Nobody", "viewer")
    with get_db() as db:
        db.execute("DELETE FROM household_members WHERE user_id = ?", (user["id"],))
    me = get_current_user(_request(user))
    assert (me["household_id"], me["role"], me["households"]) == (None, None, [])


def test_the_server_admin_flag_is_independent_of_the_role(two_libraries):
    with get_db() as db:
        db.execute("UPDATE users SET is_server_admin = 0 WHERE id = ?", (two_libraries["id"],))
    me = get_current_user(_request(two_libraries, library=1))
    assert me["role"] == "admin" and me["is_server_admin"] is False


def test_a_root_path_cookie_does_not_shadow_the_scoped_one(two_libraries, with_base_path):
    # The browser sends the longer-path cookie first (G163): ours names 2.
    token = create_token(two_libraries["id"], two_libraries["username"], "viewer", two_libraries["display_name"])
    cookie = f"access_token={token}; {household.LIBRARY_COOKIE}=2; {household.LIBRARY_COOKIE}=1"
    req = Request({"type": "http", "method": "GET", "path": "/", "query_string": b"",
                   "headers": [(b"cookie", cookie.encode())]})
    assert get_current_user(req)["household_id"] == 2


def test_an_owner_who_is_not_a_server_admin_passes_library_gates(owner_only_client):
    assert owner_only_client.post("/api/items/bulk-update", json={}).status_code != 403


def test_a_server_admin_viewer_is_refused_a_library_owner_gate(server_admin_viewer_client):
    assert server_admin_viewer_client.post("/api/items/bulk-update", json={}).status_code == 403
