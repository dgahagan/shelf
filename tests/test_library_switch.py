"""The library switcher, the Libraries page and the no-library page (Households 2a, T6).

Design §2 and §5; decisions D4 (the cookie), D5 (no membership), D7 (a
library the caller is not in answers as a missing one). Cookie attributes are
read from the raw Set-Cookie headers: the httpx jar hides them (G123), and the
shared client's base URL is https, so the scheme is named on both branches.
"""

import pytest

from app import household
from app.database import get_db
from tests.conftest import _add_member, _create_user, signed_in

LIB2 = "Second Shelf"


def _second_library(*members):
    """Household 2, with each `(user, role)` added to it. Committed (G48)."""
    with household.household_scope(None), get_db() as db:
        db.execute("INSERT INTO households (id, name) VALUES (2, ?)", (LIB2,))
        for user, role in members:
            _add_member(db, user["id"], household_id=2, role=role)


def _set_cookies(resp, name="shelf_library"):
    return [h for h in resp.headers.get_list("set-cookie") if h.split("=", 1)[0].strip() == name]


def _attrs(header):
    out = {}
    for part in header.split(";")[1:]:
        k, _, v = part.strip().partition("=")
        out[k.lower()] = v
    return out


def _memberships(user_id):
    with household.household_scope(None), get_db() as db:
        return {r[0]: r[1] for r in db.execute(
            "SELECT household_id, role FROM household_members WHERE user_id = ?", (user_id,))}


@pytest.fixture
def both(client):
    """An owner of library 1 who is a member of library 2, signed in."""
    user = _create_user("both", "password123", "Both Libs", "admin")
    _second_library((user, "member"))
    signed_in(client, user)
    return user


# --- switch -------------------------------------------------------------------

@pytest.mark.parametrize("scheme,secure", [("http", False), ("https", True)])
def test_switch_sets_the_hint_and_lands_on_home(client, both, scheme, secure):
    resp = client.post(f"{scheme}://testserver/api/libraries/2/switch", follow_redirects=False)
    assert resp.status_code == 303
    assert resp.headers["location"] == "/"
    [cookie] = _set_cookies(resp)
    assert cookie.split(";", 1)[0] == "shelf_library=2"
    attrs = _attrs(cookie)
    assert "httponly" in attrs
    assert attrs["samesite"].lower() == "strict"
    assert attrs["path"] == "/"
    assert ("secure" in attrs) is secure
    assert int(attrs["max-age"]) == 365 * 24 * 3600


def test_switch_scopes_the_hint_to_the_base_path(client, both, with_base_path):
    resp = client.post("/api/libraries/2/switch", follow_redirects=False)
    assert resp.status_code == 303
    [cookie] = _set_cookies(resp)
    assert _attrs(cookie)["path"] == with_base_path


def test_after_the_switch_the_active_library_and_role_follow(client, both):
    assert client.post("/api/libraries/2/switch", follow_redirects=False).status_code == 303
    html = client.get("/libraries").text
    assert 'data-testid="account-menu-active-library"' in html
    header = html.split('data-testid="account-menu-active-library"', 1)[1].split("</p>", 1)[0]
    assert LIB2 in header and "Member" in header
    # A member is not an owner: library 2's owner-only routes now refuse.
    assert client.get("/api/export/archive", follow_redirects=False).status_code == 403


@pytest.mark.parametrize("library_id", [2, 999999])
def test_a_library_the_caller_is_not_in_answers_404_without_a_cookie(client, admin_user, library_id):
    _second_library()
    signed_in(client, admin_user)
    resp = client.post(f"/api/libraries/{library_id}/switch", follow_redirects=False)
    assert resp.status_code == 404
    assert not _set_cookies(resp)


def test_a_forged_hint_grants_nothing(client, admin_user):
    _second_library()
    signed_in(client, admin_user)
    client.cookies.set("shelf_library", "2")
    html = client.get("/libraries").text
    assert LIB2 not in html


def test_switch_takes_no_next_parameter(client, both):
    resp = client.post("/api/libraries/2/switch?next=//evil.example/", follow_redirects=False)
    assert resp.headers["location"] == "/"


# --- leave --------------------------------------------------------------------

def test_the_last_owner_cannot_leave(client, admin_user):
    signed_in(client, admin_user)
    resp = client.post("/api/libraries/1/leave", follow_redirects=False)
    assert resp.status_code == 200
    assert 'data-testid="libraries-error"' in resp.text
    assert "You are the last owner of Library." in resp.text
    assert not _set_cookies(resp)
    assert _memberships(admin_user["id"]) == {1: "owner"}


def test_a_member_leaves_a_library_that_is_not_active(client, both):
    resp = client.post("/api/libraries/2/leave", follow_redirects=False)
    assert resp.status_code == 303
    assert resp.headers["location"] == "/libraries"
    assert not _set_cookies(resp)
    assert _memberships(both["id"]) == {1: "owner"}


def test_leaving_the_active_library_deletes_the_hint_and_lands_on_another(client, admin_user):
    member = _create_user("member", "password123", "Member", "editor")
    _second_library((admin_user, "owner"), (member, "member"))
    signed_in(client, member)
    assert client.post("/api/libraries/2/switch", follow_redirects=False).status_code == 303
    resp = client.post("/api/libraries/2/leave", follow_redirects=False)
    assert resp.status_code == 303
    assert resp.headers["location"] == "/libraries"
    [cookie] = _set_cookies(resp)
    assert _attrs(cookie)["max-age"] == "0"
    assert _memberships(member["id"]) == {1: "member"}
    page = client.get("/libraries")
    assert page.status_code == 200
    rows = page.text.split('data-testid="libraries-list"', 1)[1]
    assert LIB2 not in rows and 'data-library-id="1"' in rows


def test_leaving_the_only_library_lands_on_the_no_library_page(client, admin_user, editor_user):
    signed_in(client, editor_user)
    resp = client.post("/api/libraries/1/leave", follow_redirects=False)
    assert resp.status_code == 303
    [cookie] = _set_cookies(resp)  # library 1 was the active one, by lowest id
    assert _attrs(cookie)["max-age"] == "0"
    landed = client.get("/libraries", follow_redirects=False)
    assert landed.status_code == 403
    assert 'data-testid="no-library"' in landed.text


def test_leaving_a_library_the_caller_is_not_in_answers_404(client, admin_user):
    _second_library()
    signed_in(client, admin_user)
    assert client.post("/api/libraries/2/leave", follow_redirects=False).status_code == 404
    assert client.post("/api/libraries/999999/leave", follow_redirects=False).status_code == 404


def test_leave_and_switch_need_the_csrf_token(client, both):
    client.headers.pop("X-CSRF-Token")
    assert client.post("/api/libraries/2/switch", follow_redirects=False).status_code == 403
    assert client.post("/api/libraries/2/leave", follow_redirects=False).status_code == 403
    assert _memberships(both["id"]) == {1: "owner", 2: "member"}


# --- the page and the account menu -------------------------------------------

def test_the_libraries_page_lists_every_membership_with_its_controls(client, both):
    html = client.get("/libraries").text
    rows = html.split('data-testid="libraries-list"', 1)[1]
    assert rows.count('data-testid="library-row"') == 2
    assert 'action="/api/libraries/2/switch"' in rows
    assert 'action="/api/libraries/1/switch"' not in rows  # already active
    assert 'action="/api/libraries/1/leave"' in rows and 'action="/api/libraries/2/leave"' in rows
    assert "Owner" in rows and "Member" in rows


def test_the_account_menu_always_links_libraries(client, admin_user):
    signed_in(client, admin_user)
    html = client.get("/browse").text
    assert 'href="/libraries" data-testid="account-menu-libraries"' in html
    # One library: nothing to switch to.
    assert 'data-testid="account-menu-switcher"' not in html
    trigger = html.split('data-testid="account-menu-library"', 1)[1].split("</span>", 1)[0]
    assert "Library" in trigger
    header = html.split('data-testid="account-menu-active-library"', 1)[1].split("</p>", 1)[0]
    assert "Owner" in header


def test_the_account_menu_lists_the_other_libraries(client, both):
    html = client.get("/browse").text
    switcher = html.split('data-testid="account-menu-switcher"', 1)[1].split("</div>", 1)[0]
    assert 'action="/api/libraries/2/switch"' in switcher
    assert LIB2 in switcher
    assert 'action="/api/libraries/1/switch"' not in switcher


def test_the_account_menu_links_carry_the_base_path(client, both, with_base_path):
    html = client.get("/browse").text
    assert f'href="{with_base_path}/libraries"' in html
    assert f'action="{with_base_path}/api/libraries/2/switch"' in html


# --- no membership (D5) --------------------------------------------------------

def _without_membership(client, user, language=None):
    with household.household_scope(None), get_db() as db:
        db.execute("DELETE FROM household_members WHERE user_id = ?", (user["id"],))
        if language:
            db.execute("UPDATE users SET language = ? WHERE id = ?", (language, user["id"]))
    return signed_in(client, user)


def test_a_navigation_with_no_library_gets_the_page(client, admin_user):
    _without_membership(client, admin_user)
    resp = client.get("/", follow_redirects=False)
    assert resp.status_code == 403
    assert resp.headers["content-type"].startswith("text/html")
    assert "You are not in any library yet. Ask an owner for an invite." in resp.text
    assert 'action="/logout"' in resp.text


def test_an_api_request_with_no_library_keeps_the_plain_text(client, admin_user):
    _without_membership(client, admin_user)
    resp = client.post("/api/libraries/1/switch", follow_redirects=False)
    assert resp.status_code == 403
    assert resp.text == "No library membership"


def test_the_refusal_event_goes_only_where_the_text_goes(client, admin_user):
    _without_membership(client, admin_user)
    want = '{"shelfRefused": {"target": "body", "kind": "access"}}'
    for headers in ({}, {"HX-Request": "true"}):
        resp = client.post("/api/libraries/1/switch", headers=headers, follow_redirects=False)
        assert resp.headers["hx-trigger"] == want
    assert "hx-trigger" not in client.get("/", follow_redirects=False).headers


def test_logout_still_works_with_no_library(client, admin_user):
    _without_membership(client, admin_user)
    assert client.post("/logout", follow_redirects=False).status_code == 303


def test_the_no_library_page_speaks_the_saved_language(client, admin_user, monkeypatch):
    """The saved language is applied before the 403 (triage gemini-R10)."""
    monkeypatch.setenv("SHELF_I18N", "1")
    _without_membership(client, admin_user, language="de")
    resp = client.get("/", headers={"Accept-Language": "en"}, follow_redirects=False)
    assert resp.status_code == 403
    assert '<html lang="de"' in resp.text
