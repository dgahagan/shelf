"""The Sharing page: members, invites and the library's name (Households 2a, T10).

Design §5; decisions D7 (every route acts on the active library and takes no
library id), D8 (invite bounds), D19 (guards run inside the caller's
transaction). A refusal the owner can correct is a 200 with an inline error
(G145); a missing row is a 404 carrying an `HX-Trigger` toast.

Tests that need an owner and an anonymous visitor create the invite first and
clear the cookies after (G173).
"""

import json
import logging
import re

import pytest

from app import household
from app.database import get_db
from app.services import invites
from app.services.api_tokens import hash_token
from tests.conftest import _add_member, _create_reader, _create_user, signed_in

LIB2 = "Second Shelf"
HX = {"HX-Request": "true"}


@pytest.fixture
def owner(client):
    user = _create_user("own1", "password123", "Owner One", "admin")
    return signed_in(client, user) and user


@pytest.fixture
def second_owner():
    """A second owner of library 1, so the last-owner guard is not in play."""
    return _create_user("own2", "password123", "Owner Two", "admin")


def _add(username, role, household_id=1):
    user = _create_user(username, "password123", username.title(), "viewer")
    with household.household_scope(None), get_db() as db:
        db.execute("DELETE FROM household_members WHERE user_id = ?", (user["id"],))
        _add_member(db, user["id"], household_id=household_id, role=role)
    return user


def _roles(user_id=None):
    with household.household_scope(None), get_db() as db:
        sql = "SELECT household_id, user_id, role FROM household_members"
        args = ()
        if user_id is not None:
            sql, args = sql + " WHERE user_id = ?", (user_id,)
        return sorted(tuple(r) for r in db.execute(sql, args))


def _invite_rows():
    with household.household_scope(None), get_db() as db:
        return sorted(tuple(r) for r in db.execute(
            "SELECT id, household_id, role, label, used_at FROM household_invites"))


def _toast(resp):
    return json.loads(resp.headers["HX-Trigger"])["showToast"]


# --- who may see it -----------------------------------------------------------

def test_the_owner_sees_members_invites_and_the_name(client, owner):
    _add("memb", "member")
    resp = client.get("/library/sharing")
    assert resp.status_code == 200
    html = resp.text
    assert 'data-testid="sharing-member"' in html and "Owner One" in html and "Memb" in html
    assert 'data-testid="sharing-invite-form"' in html
    assert 'data-testid="sharing-name-form"' in html
    # Each role's meaning is visible text, not a title (G129).
    assert "Browse only" in html and "managing members" in html


@pytest.mark.parametrize("role", ["member", "viewer"])
def test_a_non_owner_is_sent_to_browse(client, owner, role):
    user = _add("plain", role)
    signed_in(client, user)
    resp = client.get("/library/sharing", follow_redirects=False)
    assert resp.status_code == 303 and resp.headers["location"] == "/browse"


@pytest.mark.parametrize("role", ["member", "viewer"])
def test_a_non_owner_cannot_use_the_routes(client, owner, role):
    other = _add("other", "member")
    user = _add("plain", role)
    before = (_roles(), _invite_rows())
    signed_in(client, user)
    for path, data in (
        (f"/api/library/members/{other['id']}/role", {"role": "owner"}),
        (f"/api/library/members/{other['id']}/remove", {}),
        ("/api/library/invites", {"role": "member"}),
        ("/api/library/invites/1/revoke", {}),
        ("/api/library/name", {"name": "Mine now"}),
    ):
        assert client.post(path, data=data, headers=HX).status_code == 403, path
    assert (_roles(), _invite_rows()) == before


def test_the_account_menu_links_sharing_to_owners_only(client, owner):
    assert 'data-testid="account-menu-sharing"' in client.get("/browse").text
    signed_in(client, _add("memb", "member"))
    assert 'data-testid="account-menu-sharing"' not in client.get("/browse").text


# --- role change and remove ---------------------------------------------------

def test_a_role_change_changes_one_row_in_the_active_library_only(client, owner):
    user = _add("memb", "member")
    with household.household_scope(None), get_db() as db:
        db.execute("INSERT INTO households (id, name) VALUES (2, ?)", (LIB2,))
        _add_member(db, user["id"], household_id=2, role="member")
    before = _roles()
    resp = client.post(f"/api/library/members/{user['id']}/role", data={"role": "viewer"}, headers=HX)
    assert resp.status_code == 200
    after = _roles()
    changed = sorted(set(after) ^ set(before))
    assert changed == sorted([(1, user["id"], "member"), (1, user["id"], "viewer")])
    assert (2, user["id"], "member") in after
    assert 'data-testid="sharing-member"' in resp.text


def test_remove_deletes_exactly_one_membership(client, owner):
    user = _add("memb", "member")
    before = _roles()
    resp = client.post(f"/api/library/members/{user['id']}/remove", headers=HX)
    assert resp.status_code == 200
    assert sorted(set(before) - set(_roles())) == [(1, user["id"], "member")]
    assert set(_roles()) < set(before)


def test_a_role_change_or_removal_tells_the_readers_section_to_refetch(client, owner):
    """Managed readers (triage gemini-R7): who may guard a reader follows the
    roles, and a removed guardian leaves their readers. Success only: a
    refusal sends no event."""
    user = _add("memb", "member")
    resp = client.post(f"/api/library/members/{user['id']}/role", data={"role": "viewer"}, headers=HX)
    assert resp.status_code == 200 and "readers-changed" in resp.headers["HX-Trigger"]
    resp = client.post(f"/api/library/members/{user['id']}/remove", headers=HX)
    assert resp.status_code == 200 and "readers-changed" in resp.headers["HX-Trigger"]
    resp = client.post(f"/api/library/members/{owner['id']}/role", data={"role": "member"}, headers=HX)
    assert 'data-testid="sharing-error"' in resp.text and "HX-Trigger" not in resp.headers


def test_the_owner_sees_the_readers_card_and_it_refetches_on_readers_changed(client, owner):
    _create_reader("Mia", guardians=(owner["id"],))
    html = client.get("/library/sharing").text
    section = re.search(r'<section id="sharing-readers"[^>]*>', html, re.S).group(0)
    assert 'hx-get="/api/library/readers"' in section
    assert 'hx-trigger="readers-changed from:body"' in section
    assert 'data-testid="reader-name">Mia<' in html
    # A reader is never a member (design §5).
    members = html.split('data-testid="sharing-member-list"', 1)[1].split("</ul>", 1)[0]
    assert "Mia" not in members


def test_a_bad_role_is_refused_inline_and_changes_nothing(client, owner):
    user = _add("memb", "member")
    before = _roles()
    resp = client.post(f"/api/library/members/{user['id']}/role", data={"role": "root"}, headers=HX)
    assert resp.status_code == 200 and 'data-testid="sharing-error"' in resp.text
    assert _roles() == before


def test_the_last_owner_cannot_be_demoted_or_removed(client, owner):
    before = _roles()
    for path, data in ((f"/api/library/members/{owner['id']}/role", {"role": "member"}),
                       (f"/api/library/members/{owner['id']}/remove", {})):
        resp = client.post(path, data=data, headers=HX)
        assert resp.status_code == 200, path
        # The visible channel: the inline error in the 200 body (G145).
        assert 'data-testid="sharing-error"' in resp.text, path
        assert "at least one owner" in resp.text, path
        assert _roles() == before, path


def test_an_owner_can_step_down_when_another_owner_exists(client, owner, second_owner):
    resp = client.post(f"/api/library/members/{owner['id']}/role", data={"role": "member"}, headers=HX)
    assert resp.status_code == 200 and resp.headers["HX-Redirect"] == "/"
    assert (1, owner["id"], "member") in _roles()


def test_removing_oneself_leaves_the_library(client, owner, second_owner):
    resp = client.post(f"/api/library/members/{owner['id']}/remove", headers=HX)
    assert resp.status_code == 200 and resp.headers["HX-Redirect"] == "/libraries"
    assert _roles(owner["id"]) == []


def test_a_member_who_is_not_here_is_a_404_with_a_toast(client, owner):
    for path, data in (("/api/library/members/999999/role", {"role": "viewer"}),
                       ("/api/library/members/999999/remove", {}),
                       ("/api/library/invites/999999/revoke", {})):
        resp = client.post(path, data=data, headers=HX)
        assert resp.status_code == 404, path
        assert _toast(resp)["type"] == "error", path


def test_another_librarys_member_and_invite_answer_as_missing_ones(client, owner):
    with household.household_scope(None), get_db() as db:
        db.execute("INSERT INTO households (id, name) VALUES (2, ?)", (LIB2,))
    stranger = _add("stranger", "member", household_id=2)
    with household.household_scope(None), get_db() as db:
        foreign = invites.create(db, 2, "member", "theirs")["id"]
    before = (_roles(), _invite_rows())
    for path, data in ((f"/api/library/members/{stranger['id']}/role", {"role": "owner"}),
                       (f"/api/library/members/{stranger['id']}/remove", {}),
                       (f"/api/library/invites/{foreign}/revoke", {})):
        mine = client.post(path.replace(str(stranger["id"]), "999999").replace(str(foreign), "999999"),
                           data=data, headers=HX)
        theirs = client.post(path, data=data, headers=HX)
        assert theirs.status_code == mine.status_code == 404, path
        assert theirs.headers["HX-Trigger"] == mine.headers["HX-Trigger"], path
    assert (_roles(), _invite_rows()) == before


# --- invites ------------------------------------------------------------------

def _create(client, **data):
    return client.post("/api/library/invites", data={"role": "member", **data}, headers=HX)


def _token(resp):
    return re.search(r'data-token="([^"]+)"', resp.text).group(1)


def test_create_shows_the_link_once_and_stores_only_its_hash(client, owner, caplog):
    caplog.set_level(logging.INFO, logger="app")  # G170: else INFO rows never land
    resp = _create(client, label="For Sam", expiry_days="3")
    assert resp.status_code == 200
    token = _token(resp)
    assert 'data-testid="sharing-new-invite"' in resp.text
    assert resp.headers["Cache-Control"] == "no-store"
    with household.household_scope(None), get_db() as db:
        row = db.execute("SELECT token_hash, role, label, household_id FROM household_invites").fetchone()
    assert row[0] == hash_token(token) and token not in row[0]
    assert tuple(row)[1:] == ("member", "For Sam", 1)
    # A reload of the page, and the next fragment, never carry it again.
    assert token not in client.get("/library/sharing").text
    second = _create(client, role="viewer")
    assert token not in second.text and _token(second) != token
    # And the log never saw it, though the create itself was logged (G170).
    with get_db() as db:
        rows = [r[0] for r in db.execute("SELECT message FROM log_entries")]
    assert any("created a member invite" in m for m in rows)
    assert not [m for m in rows if token in m or hash_token(token) in m]


def test_the_page_fragment_with_a_link_has_no_url_in_python(client, owner):
    """The link is built in the browser (G58): the markup carries the bare token."""
    resp = _create(client)
    assert "/join/" not in resp.text


def test_revoke_deletes_the_row_and_the_link_is_then_invalid(client, owner):
    resp = _create(client)
    token = _token(resp)
    [(invite_id, *_)] = _invite_rows()
    assert client.get(f"/join/{token}").status_code == 200
    resp = client.post(f"/api/library/invites/{invite_id}/revoke", headers=HX)
    assert resp.status_code == 200
    assert _invite_rows() == []
    client.cookies.clear()
    gone = client.get(f"/join/{token}")
    assert gone.status_code == 404 and 'data-testid="join-invalid"' in gone.text


@pytest.mark.parametrize("data,message", [
    ({"expiry_days": "0"}, "Expiry must be"),
    ({"expiry_days": "8"}, "Expiry must be"),
    ({"expiry_days": "soon"}, "Expiry must be"),
    ({"label": "x" * 101}, "at most 100"),
])
def test_a_bad_expiry_or_label_is_an_inline_error(client, owner, data, message):
    resp = _create(client, **data)
    assert resp.status_code == 200
    assert 'data-testid="sharing-invite-error"' in resp.text and message in resp.text
    assert _invite_rows() == []
    assert "data-token" not in resp.text


def test_a_bad_invite_role_is_an_inline_error(client, owner):
    resp = _create(client, role="root")
    assert resp.status_code == 200 and 'data-testid="sharing-invite-error"' in resp.text
    assert _invite_rows() == []


def test_the_invite_cap_is_an_inline_error(client, owner):
    with household.household_scope(None), get_db() as db:
        for _ in range(invites.MAX_UNUSED):
            invites.create(db, 1, "member")
    resp = _create(client)
    assert resp.status_code == 200 and "Revoke one first" in resp.text
    assert len(_invite_rows()) == invites.MAX_UNUSED


def test_the_list_never_carries_a_token_or_hash(client, owner):
    token = _token(_create(client))
    html = client.get("/library/sharing").text
    assert hash_token(token) not in html and token not in html
    assert 'data-testid="sharing-invite"' in html and 'data-testid="sharing-revoke"' in html


def test_a_member_invite_signs_up_and_appears_in_the_list(client, owner):
    token = _token(_create(client, label="Sam"))
    client.cookies.clear()
    resp = client.post(f"/join/{token}", data={
        "username": "sam", "display_name": "Sam Joiner",
        "password": "password123", "password_confirm": "password123"}, follow_redirects=False)
    assert resp.status_code == 303
    signed_in(client, owner)
    page = client.get("/library/sharing").text
    assert "Sam Joiner" in page
    assert 'data-testid="sharing-invite"' not in page   # spent: no longer listed


# --- name ---------------------------------------------------------------------

def test_rename_changes_the_name(client, owner):
    resp = client.post("/api/library/name", data={"name": "  Lake House  "}, headers=HX)
    assert resp.status_code == 200 and 'data-testid="sharing-name-saved"' in resp.text
    with get_db() as db:
        assert db.execute("SELECT name FROM households WHERE id = 1").fetchone()[0] == "Lake House"


@pytest.mark.parametrize("name", ["   ", "x" * 101])
def test_a_bad_name_is_an_inline_error(client, owner, name):
    with get_db() as db:
        before = db.execute("SELECT name FROM households WHERE id = 1").fetchone()[0]
    resp = client.post("/api/library/name", data={"name": name}, headers=HX)
    assert resp.status_code == 200 and 'data-testid="sharing-name-error"' in resp.text
    with get_db() as db:
        assert db.execute("SELECT name FROM households WHERE id = 1").fetchone()[0] == before


def test_rename_touches_only_the_active_library(client, owner):
    with household.household_scope(None), get_db() as db:
        db.execute("INSERT INTO households (id, name) VALUES (2, ?)", (LIB2,))
    client.post("/api/library/name", data={"name": "Renamed"}, headers=HX)
    with get_db() as db:
        assert db.execute("SELECT name FROM households WHERE id = 2").fetchone()[0] == LIB2


# --- structure ----------------------------------------------------------------

def test_every_control_names_its_own_swap(client, owner):
    _add("memb", "member")
    _create(client)
    html = client.get("/library/sharing").text
    for tag in re.findall(r"<[a-z]+\b[^>]*hx-post=[^>]*>", html, re.S):
        assert "hx-target" in tag and "hx-swap" in tag, tag
