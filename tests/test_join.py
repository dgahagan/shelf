"""Invite links: `GET` and `POST /join/{token}` (Households 2a, T9).

Design §4; decisions D4 (the library cookie), D8 (one byte-identical invalid
answer on GET and POST), D9 (consumed means `used_at IS NOT NULL`). The
middleware arithmetic is pinned here too: auth and the CSRF token check are
skipped, the fetch-metadata gate is not, a cookie-less cross-site GET is
bounced, and a POST draws on the sign-in bucket it shares with /login.

Every test that needs an owner and an anonymous visitor creates the invite
first and clears the cookies after (G173): the client fixtures share one
TestClient.
"""

import logging

import pytest

from app import household
from app.database import get_db
from app.services import invites
from tests.conftest import _create_user, signed_in

LIB2 = "Second Shelf"
SIGNUP = {"username": "newbie", "display_name": "New Person",
          "password": "password123", "password_confirm": "password123"}


@pytest.fixture
def owner():
    """Owner of library 1 (so the server has a user), and library 2 exists."""
    user = _create_user("own1", "password123", "Owner One", "admin")
    with household.household_scope(None), get_db() as db:
        db.execute("INSERT INTO households (id, name) VALUES (2, ?)", (LIB2,))
    return user


def _invite(owner, household_id=2, role="member"):
    with household.household_scope(None), get_db() as db:
        return invites.create(db, household_id, role, created_by=owner["id"])["token"]


def _row(token):
    from app.services.api_tokens import hash_token
    with get_db() as db:
        return db.execute("SELECT * FROM household_invites WHERE token_hash = ?",
                          (hash_token(token),)).fetchone()


def _users():
    with get_db() as db:
        return {r["username"]: dict(r) for r in db.execute(
            "SELECT id, username, display_name, role, is_server_admin, token_version FROM users")}


def _memberships():
    with get_db() as db:
        return sorted(tuple(r) for r in db.execute(
            "SELECT household_id, user_id, role FROM household_members"))


def _set_cookies(resp, name):
    return [h for h in resp.headers.get_list("set-cookie") if h.split("=", 1)[0].strip() == name]


def _anon(client):
    client.cookies.clear()
    return client


def _assert_private(resp):
    assert resp.headers["cache-control"] == "no-store"
    assert resp.headers["x-robots-tag"] == "noindex"


# --- signup -----------------------------------------------------------------

def test_an_anonymous_visitor_sees_the_signup_form(client, owner):
    token = _invite(owner)
    resp = _anon(client).get(f"/join/{token}")
    assert resp.status_code == 200
    assert 'data-testid="join-signup-form"' in resp.text
    assert LIB2 in resp.text and "Member" in resp.text
    assert '<meta name="referrer" content="no-referrer">' in resp.text
    _assert_private(resp)


def test_signup_creates_one_user_one_membership_and_signs_in(client, owner):
    token = _invite(owner, role="viewer")
    before_members = _memberships()
    resp = _anon(client).post(f"/join/{token}", data=SIGNUP, follow_redirects=False)

    assert resp.status_code == 303
    assert resp.headers["location"] == "/"
    _assert_private(resp)
    users = _users()
    assert set(users) == {"own1", "newbie"}
    new = users["newbie"]
    assert new["is_server_admin"] == 0
    assert new["role"] == "viewer"
    assert new["display_name"] == "New Person"
    assert _memberships() == sorted(before_members + [(2, new["id"], "viewer")])
    row = _row(token)
    assert row["used_at"] is not None and row["used_by"] == new["id"]
    assert _set_cookies(resp, "access_token")
    [lib] = _set_cookies(resp, "shelf_library")
    assert lib.startswith("shelf_library=2;")

    # The session is live, in the invite's library.
    home = client.get("/", follow_redirects=False)
    assert home.status_code == 200
    assert LIB2 in home.text


def test_the_session_carries_the_rows_token_version(client, owner):
    """G10: a row whose token_version is not the default still gets a live session."""
    token = _invite(owner)
    with get_db() as db:
        db.execute("CREATE TRIGGER bump_tv AFTER INSERT ON users BEGIN "
                   "UPDATE users SET token_version = 7 WHERE id = NEW.id; END")
    resp = _anon(client).post(f"/join/{token}", data=SIGNUP, follow_redirects=False)
    assert resp.status_code == 303
    assert _users()["newbie"]["token_version"] == 7
    assert client.get("/", follow_redirects=False).status_code == 200


def test_a_taken_username_rerenders_the_form_and_spends_nothing(client, owner):
    token = _invite(owner)
    before_users, before_members = _users(), _memberships()
    resp = _anon(client).post(f"/join/{token}", data={**SIGNUP, "username": "OWN1"},
                              follow_redirects=False)
    assert resp.status_code == 200
    assert 'data-testid="join-error"' in resp.text and "Username already exists" in resp.text
    # A screen reader reads the reason with the field that gets the focus.
    field = resp.text[resp.text.index('<input type="text" id="username"'):].split(">", 1)[0]
    assert "autofocus" in field
    assert 'aria-describedby="form-error"' in field and 'aria-invalid="true"' in field
    assert "set-cookie" not in resp.headers
    assert _users() == before_users and _memberships() == before_members
    assert _row(token)["used_at"] is None
    # The link still works.
    assert client.post(f"/join/{token}", data=SIGNUP, follow_redirects=False).status_code == 303


@pytest.mark.parametrize("change,message", [
    ({"username": " x "}, "Username must be at least 2 characters"),
    ({"password": "short", "password_confirm": "short"}, "Password must be at least 8 characters"),
    ({"password_confirm": "different123"}, "Passwords do not match"),
])
def test_bad_fields_rerender_the_form_and_write_nothing(client, owner, change, message):
    token = _invite(owner)
    before = _users()
    resp = _anon(client).post(f"/join/{token}", data={**SIGNUP, **change}, follow_redirects=False)
    assert resp.status_code == 200
    assert message in resp.text
    assert _users() == before
    assert _row(token)["used_at"] is None


def test_a_rival_spending_the_link_mid_signup_rolls_the_account_back(client, owner, monkeypatch):
    """The peek said valid; consume says Invalid; the new account goes with it (G118)."""
    from app.routers import join

    token = _invite(owner)
    peeked = join._peek(token)
    rival = _create_user("rival", "password123", "Rival", "viewer")
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        invites.consume(db, token, rival["id"])
    monkeypatch.setattr(join, "_peek", lambda raw: peeked)
    before_users, before_members = _users(), _memberships()

    resp = _anon(client).post(f"/join/{token}", data=SIGNUP, follow_redirects=False)
    assert resp.status_code == 404
    assert "set-cookie" not in resp.headers
    assert _users() == before_users and _memberships() == before_members


def test_an_invalid_token_costs_no_bcrypt(client, owner, monkeypatch):
    from app.routers import join

    calls = []
    monkeypatch.setattr(join, "hash_password", lambda p: calls.append(p) or "x")
    resp = _anon(client).post("/join/not-a-real-token", data=SIGNUP, follow_redirects=False)
    assert resp.status_code == 404
    assert calls == []


# --- accept -----------------------------------------------------------------

def test_a_signed_in_visitor_sees_accept(client, owner):
    token = _invite(owner)
    signed_in(client, owner)
    resp = client.get(f"/join/{token}")
    assert resp.status_code == 200
    assert 'data-testid="join-accept"' in resp.text
    assert 'data-testid="join-signup-form"' not in resp.text
    _assert_private(resp)


def test_accept_adds_one_membership_and_no_user(client, owner):
    token = _invite(owner, role="viewer")
    signed_in(client, owner)
    before_users, before_members = _users(), _memberships()
    resp = client.post(f"/join/{token}", follow_redirects=False)
    assert resp.status_code == 303
    assert resp.headers["location"] == "/"
    _assert_private(resp)
    assert _users() == before_users
    assert _memberships() == sorted(before_members + [(2, owner["id"], "viewer")])
    row = _row(token)
    assert row["used_at"] is not None and row["used_by"] == owner["id"]
    [lib] = _set_cookies(resp, "shelf_library")
    assert lib.startswith("shelf_library=2;")
    assert not _set_cookies(resp, "access_token")


def test_a_user_with_no_library_can_accept(client, owner):
    """The no-library page is the middleware's; /join/ skips it (D5)."""
    token = _invite(owner)
    loner = _create_user("loner", "password123", "Loner", "viewer")
    with get_db() as db:
        db.execute("DELETE FROM household_members WHERE user_id = ?", (loner["id"],))
    signed_in(client, loner)
    assert client.get(f"/join/{token}").status_code == 200
    resp = client.post(f"/join/{token}", follow_redirects=False)
    assert resp.status_code == 303
    assert (2, loner["id"], "member") in _memberships()
    assert client.get("/", follow_redirects=False).status_code == 200


def test_an_existing_member_is_told_and_the_invite_is_not_spent(client, owner):
    token = _invite(owner, household_id=1)
    signed_in(client, owner)
    page = client.get(f"/join/{token}")
    assert page.status_code == 200
    assert 'data-testid="join-already"' in page.text
    assert 'data-testid="join-accept"' not in page.text
    before = _memberships()
    resp = client.post(f"/join/{token}", follow_redirects=False)
    assert resp.status_code == 200
    assert 'data-testid="join-already"' in resp.text
    assert _memberships() == before
    assert _row(token)["used_at"] is None


# --- one invalid answer -----------------------------------------------------

def _spoil(owner, kind):
    if kind == "unknown":
        return "no-such-invite-token"
    token = _invite(owner)
    spender = _create_user("spender", "password123", "Spender", "viewer") if kind == "used" else None
    with get_db() as db:
        if kind == "used":
            db.execute("BEGIN IMMEDIATE")
            invites.consume(db, token, spender["id"])
        elif kind == "expired":
            db.execute("UPDATE household_invites SET expires_at = datetime('now', '-1 minute') "
                       "WHERE id = ?", (_row(token)["id"],))
        elif kind == "revoked":
            assert invites.revoke(db, 2, _row(token)["id"])
    return token


def test_unknown_used_expired_and_revoked_are_one_answer(client, owner):
    tokens = {kind: _spoil(owner, kind) for kind in ("unknown", "used", "expired", "revoked")}
    tokens["overlong"] = "x" * 65
    _anon(client)
    bodies = set()
    for kind, token in tokens.items():
        for resp in (client.get(f"/join/{token}"),
                     client.post(f"/join/{token}", data=SIGNUP, follow_redirects=False)):
            assert resp.status_code == 404, kind
            assert "set-cookie" not in resp.headers, kind
            _assert_private(resp)
            bodies.add(resp.content)
    # A signed-in visitor gets the same bytes.
    signed_in(client, owner)
    bodies.add(client.get(f"/join/{tokens['used']}").content)
    bodies.add(client.post(f"/join/{tokens['revoked']}", follow_redirects=False).content)
    assert len(bodies) == 1
    assert b"This invite link is no longer valid." in bodies.pop()
    assert set(_users()) == {"own1", "spender"}


def test_with_no_users_every_token_is_invalid(client):
    """An invite must never create the first account: the server would have no admin."""
    with household.household_scope(None), get_db() as db:
        token = invites.create(db, 1, "owner")["token"]
    resp = _anon(client).get(f"/join/{token}", follow_redirects=False)
    assert resp.status_code == 404
    resp = client.post(f"/join/{token}", data=SIGNUP, follow_redirects=False)
    assert resp.status_code == 404
    assert _users() == {}


# --- middleware arithmetic --------------------------------------------------

def test_a_cross_site_post_is_refused_before_the_route(client, owner):
    token = _invite(owner)
    resp = _anon(client).post(f"/join/{token}", data=SIGNUP,
                              headers={"Sec-Fetch-Site": "cross-site"}, follow_redirects=False)
    assert resp.status_code == 403
    assert resp.content == b"Cross-site request refused"
    assert "set-cookie" not in resp.headers
    assert "newbie" not in _users()
    assert _row(token)["used_at"] is None


def test_an_anonymous_post_needs_no_csrf_token(client, owner):
    token = _invite(owner)
    _anon(client)
    client.headers.pop("X-CSRF-Token", None)
    resp = client.post(f"/join/{token}", data=SIGNUP, headers={"Sec-Fetch-Site": "same-origin"},
                       follow_redirects=False)
    assert resp.status_code == 303


NAVIGATE_CROSS_SITE = {"Sec-Fetch-Site": "cross-site", "Sec-Fetch-Mode": "navigate"}


def test_a_cookieless_cross_site_navigation_is_bounced_once(client, owner):
    """Webmail: the Strict session cookie is withheld, so re-request same-origin (gemini-R3)."""
    token = _invite(owner)
    resp = _anon(client).get(f"/join/{token}?x=1", headers=NAVIGATE_CROSS_SITE)
    assert resp.status_code == 200
    assert resp.headers["refresh"] == f"0;url=/join/{token}?x=1"
    assert resp.headers["content-type"] == "text/html; charset=utf-8"
    # The browser's re-request is same-origin; a signed-in user then sees Accept.
    signed_in(client, owner)
    again = client.get(f"/join/{token}", headers={"Sec-Fetch-Site": "same-origin",
                                                  "Sec-Fetch-Mode": "navigate"})
    assert "refresh" not in again.headers
    assert 'data-testid="join-accept"' in again.text


def test_a_cross_site_navigation_with_the_cookie_is_not_bounced(client, owner):
    token = _invite(owner)
    signed_in(client, owner)
    resp = client.get(f"/join/{token}", headers=NAVIGATE_CROSS_SITE)
    assert "refresh" not in resp.headers
    assert 'data-testid="join-accept"' in resp.text


def test_the_join_skips_are_listed_on_their_own_lines():
    from app import main

    assert "/join/" in main._SKIP_AUTH_PREFIXES
    assert "/join/" in main._SKIP_CSRF_PREFIXES


def _limiter():
    """The live RateLimitMiddleware (G151: build once and assign)."""
    from app.main import RateLimitMiddleware, app

    if app.middleware_stack is None:
        app.middleware_stack = app.build_middleware_stack()
    node = app.middleware_stack
    while node is not None and not isinstance(node, RateLimitMiddleware):
        node = getattr(node, "app", None)
    assert node is not None, "RateLimitMiddleware is not in the stack"
    return node


@pytest.fixture
def limited(client, owner, monkeypatch):
    monkeypatch.delenv("SHELF_DISABLE_RATE_LIMIT", raising=False)
    limiter = _limiter()
    limiter._hits.clear()
    monkeypatch.setattr("app.main.get_client_ip", lambda request: "203.0.113.9")
    yield _anon(client)
    limiter._hits.clear()


def _join_post(client):
    return client.post("/join/no-such-token", data=SIGNUP, follow_redirects=False).status_code


def test_the_eleventh_join_post_in_a_minute_is_limited(limited):
    for _ in range(10):
        assert _join_post(limited) == 404
    assert _join_post(limited) == 429


def test_join_posts_share_the_sign_in_bucket_with_login(limited):
    for _ in range(5):
        assert _join_post(limited) != 429
    for _ in range(5):
        assert limited.post("/login", data={"username": "own1", "password": "nope"},
                            follow_redirects=False).status_code != 429
    assert _join_post(limited) == 429
    assert limited.post("/login", data={"username": "own1", "password": "nope"},
                        follow_redirects=False).status_code == 429


def test_join_gets_draw_on_the_per_ip_bucket(limited):
    for _ in range(10):
        assert _join_post(limited) == 404
    # The sign-in bucket is full; a GET is charged to the IP bucket instead.
    assert limited.get("/join/no-such-token").status_code == 404
    assert any(k == "203.0.113.9" for k in _limiter()._hits)


# --- logging ----------------------------------------------------------------

def test_no_log_row_carries_the_token(client, owner, caplog):
    caplog.set_level(logging.INFO, logger="app")  # G170: else INFO rows never land
    signup, accept = _invite(owner), _invite(owner, household_id=1)
    other = _create_user("other", "password123", "Other", "viewer")
    with get_db() as db:
        db.execute("DELETE FROM household_members WHERE user_id = ?", (other["id"],))
    assert _anon(client).post(f"/join/{signup}", data=SIGNUP, follow_redirects=False).status_code == 303
    signed_in(client, other)
    assert client.post(f"/join/{accept}", follow_redirects=False).status_code == 303
    client.get(f"/join/{signup}")
    with get_db() as db:
        rows = [r[0] for r in db.execute("SELECT message FROM log_entries")]
    assert any("signed up by invite" in m and "'newbie'" in m for m in rows)
    assert any("joined library 1 by invite" in m for m in rows)
    assert not [m for m in rows if signup in m or accept in m]


# --- the page ---------------------------------------------------------------

def test_the_page_loads_the_guard_before_the_components():
    from pathlib import Path

    html = Path("app/templates/join.html").read_text()
    assert html.index("component-load-guard.js") < html.index("components.js\"")
    assert "current_locale()|replace('_', '-')" in html

