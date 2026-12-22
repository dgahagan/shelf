"""A managed reader has no sign-in: every path that turns a request into a user refuses it.

Five guards (managed readers T2): the password form, the session cookie, the
trusted proxy's header, the bearer token, and `identities.find_user`. Each
refuses before any credential of the reader's is checked, and answers exactly
as for a name or credential that does not exist. Setting `managed` back to 0
restores every path, which proves the flag (not some other difference in the
seeded row) is what refuses.

Rows are seeded on committed connections before the first request (G48).
Redirect pins pass `follow_redirects=False` (G117). The proxy tests use their
own TestClient (`proxied_client`), never the shared `client` (G173).
"""

import logging

import pytest

from app.database import get_db
from app.services import api_tokens, identities
from tests.conftest import READER_PASSWORD, _create_reader, _create_user

STATS = "/api/v1/stats"
HEADER = "Remote-User"
ISS = "https://idp.example.com/realms/home"


@pytest.fixture
def guardian():
    return _create_user("guardian", "password123", "Guardian", "admin")


@pytest.fixture
def reader(guardian):
    reader_id = _create_reader("Kid", guardians=(guardian["id"],))
    with get_db() as db:
        row = db.execute(
            "SELECT id, username, display_name, token_version FROM users WHERE id = ?",
            (reader_id,),
        ).fetchone()
    return dict(row)


def _unmanage(reader_id):
    with get_db() as db:
        db.execute("UPDATE users SET managed = 0 WHERE id = ?", (reader_id,))


def _cookie_for(user):
    from app.auth import create_token
    return create_token(user["id"], user["username"], "viewer", user["display_name"],
                        user["token_version"])


def _token_for(user):
    with get_db() as db:
        created = api_tokens.create(db, user["id"], "dashboard", household_id=1)
    return created["token"]


# --- the helper itself -----------------------------------------------------------

def test_the_helper_seeds_a_managed_viewer_with_its_guardians(reader, guardian):
    from app.auth import verify_password
    with get_db() as db:
        row = db.execute("SELECT managed, role, password FROM users WHERE id = ?",
                         (reader["id"],)).fetchone()
        member = db.execute(
            "SELECT household_id, role FROM household_members WHERE user_id = ?",
            (reader["id"],)).fetchall()
        guardians = db.execute(
            "SELECT guardian_id, household_id FROM reader_guardians WHERE reader_id = ?",
            (reader["id"],)).fetchall()
    assert row["managed"] == 1 and row["role"] == "viewer"
    assert verify_password(READER_PASSWORD, row["password"])
    assert [tuple(m) for m in member] == [(1, "viewer")]
    assert [tuple(g) for g in guardians] == [(guardian["id"], 1)]
    assert reader["username"].startswith("~reader-")


# --- password ----------------------------------------------------------------------

def test_the_readers_correct_password_answers_as_an_unknown_name(client, reader, monkeypatch, caplog):
    from app.routers import auth_routes
    calls = []
    real = auth_routes.verify_password

    def spy(plain, hashed):
        calls.append((plain, hashed))
        return real(plain, hashed)

    monkeypatch.setattr(auth_routes, "verify_password", spy)
    client.cookies.clear()

    unknown = client.post("/login", data={"username": "nobody-here", "password": READER_PASSWORD},
                          follow_redirects=False)
    calls.clear()
    caplog.clear()
    with caplog.at_level(logging.WARNING):
        resp = client.post("/login", data={"username": reader["username"], "password": READER_PASSWORD},
                           follow_redirects=False)

    assert resp.status_code == 401
    assert resp.content == unknown.content
    assert "access_token" not in resp.cookies
    assert calls == [("dummy", auth_routes._DUMMY_PASSWORD_HASH)]
    assert f"Failed login attempt for username={reader['username']!r}" in caplog.text


# --- cookie ------------------------------------------------------------------------

def test_a_cookie_minted_for_the_reader_is_no_session(client, reader):
    client.cookies.clear()
    client.cookies.set("access_token", _cookie_for(reader))
    resp = client.get("/browse", follow_redirects=False)
    assert resp.status_code == 303
    assert resp.headers["location"] == "/login"


# --- proxy header ------------------------------------------------------------------

def test_a_proxy_header_naming_the_reader_is_an_unknown_user(proxied_client, reader, guardian):
    from app import auth
    from starlette.requests import Request

    scope = {"type": "http", "method": "GET", "path": "/", "headers": [
        (HEADER.lower().encode(), reader["username"].encode())],
        "client": ("10.0.0.5", 40000), "shelf.socket_peer": "10.0.0.5", "shelf.peer_trusted": True}
    ident = auth.identify(Request(scope))
    assert (ident.user, ident.via, ident.refusal) == (None, None, "unknown_user")

    name = reader["username"]
    stranger = "~stranger-" + "0" * (len(name) - len("~stranger-"))
    assert len(stranger) == len(name)
    r = proxied_client.get("/", headers={HEADER: name})
    r_unknown = proxied_client.get("/", headers={HEADER: stranger})
    assert r.status_code == r_unknown.status_code == 403
    assert 'data-kind="unknown_user"' in r.text
    assert r.text.replace(name, "NAME") == r_unknown.text.replace(stranger, "NAME")


# --- bearer ------------------------------------------------------------------------

def test_a_token_for_the_reader_never_resolves(client, reader):
    token = _token_for(reader)
    assert api_tokens.resolve(token) is None
    client.cookies.clear()
    resp = client.get(STATS, headers={"Authorization": f"Bearer {token}"})
    assert resp.status_code == 401
    assert resp.json()["message"] == "Invalid or revoked API token"


# --- external identities -----------------------------------------------------------

def test_find_user_does_not_match_a_linked_reader(reader):
    with get_db() as db:
        identities.link(db, reader["id"], ISS, "kid-subject")
    with get_db() as db:
        assert identities.find_user(db, ISS, "kid-subject") is None


# --- the flag is what refuses ------------------------------------------------------

def test_unmanaging_the_reader_restores_every_path(client, reader):
    token = _token_for(reader)
    with get_db() as db:
        identities.link(db, reader["id"], ISS, "kid-subject")
    _unmanage(reader["id"])
    client.cookies.clear()

    resp = client.post("/login", data={"username": reader["username"], "password": READER_PASSWORD},
                       follow_redirects=False)
    assert resp.status_code == 303
    assert "access_token" in resp.cookies

    client.cookies.clear()
    client.cookies.set("access_token", _cookie_for(reader))
    assert client.get("/browse", follow_redirects=False).status_code == 200

    client.cookies.clear()
    assert api_tokens.resolve(token) is not None
    assert client.get(STATS, headers={"Authorization": f"Bearer {token}"}).status_code == 200

    with get_db() as db:
        assert identities.find_user(db, ISS, "kid-subject") == reader["id"]


def test_unmanaging_the_reader_restores_the_proxy_header(proxied_client, reader, guardian):
    _unmanage(reader["id"])
    r = proxied_client.get("/", headers={HEADER: reader["username"]}, follow_redirects=False)
    assert r.status_code != 403
    assert 'data-kind="unknown_user"' not in r.text
