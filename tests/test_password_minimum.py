"""Every form that sets a password refuses seven characters and takes eight.

The reset command's own cases are in `test_cli.py`.
"""

import pytest

from app import household
from app.auth import PASSWORD_MIN, verify_password
from app.database import get_db
from app.services import invites
from tests.conftest import _create_reader, _create_user, signed_in

SEVEN, EIGHT = "1234567", "12345678"


def _account(username):
    with get_db() as db:
        row = db.execute("SELECT password, token_version, managed FROM users WHERE username = ?",
                         (username,)).fetchone()
    return tuple(row) if row else None


def _setup(client, password):
    client.post("/setup", data={"username": "newbie", "display_name": "N", "password": password,
                                "password_confirm": password}, follow_redirects=False)
    return "newbie"


def _new_user(client, password):
    signed_in(client, _create_user("boss", "password123", "Boss", "admin"))
    client.post("/api/users", data={"username": "newbie", "display_name": "N",
                                    "password": password, "role": "viewer"})
    return "newbie"


def _admin_reset(client, password):
    signed_in(client, _create_user("boss", "password123", "Boss", "admin"))
    user = _create_user("held", "password123", "Held", "viewer")
    return "held", lambda: client.post(f"/api/users/{user['id']}/password",
                                       data={"password": password})


def _own(client, password):
    signed_in(client, _create_user("held", "password123", "Held", "viewer"))
    return "held", lambda: client.post("/api/account/password", data={
        "current_password": "password123", "new_password": password})


def _join(client, password):
    owner = _create_user("boss", "password123", "Boss", "admin")
    with household.household_scope(1), get_db() as db:
        token = invites.create(db, 1, "member", created_by=owner["id"])["token"]
    client.cookies.delete("access_token")
    client.post(f"/join/{token}", data={"username": "newbie", "display_name": "N",
                                        "password": password, "password_confirm": password},
                follow_redirects=False)
    return "newbie"


@pytest.mark.parametrize("create", [_setup, _new_user, _join])
def test_a_new_account(create, client):
    assert _account(create(client, SEVEN)) is None


@pytest.mark.parametrize("create", [_setup, _new_user, _join])
def test_a_new_account_with_eight(create, client):
    stored = _account(create(client, EIGHT))
    assert stored and verify_password(EIGHT, stored[0])


@pytest.mark.parametrize("change", [_admin_reset, _own])
@pytest.mark.parametrize("password,taken", [(SEVEN, False), (EIGHT, True)])
def test_a_changed_password(change, password, taken, client):
    username, send = change(client, password)
    before = _account(username)
    assert send().status_code == 200
    after = _account(username)
    if taken:
        assert verify_password(EIGHT, after[0])
        assert after[1] == before[1] + 1
    else:
        assert after == before


@pytest.mark.parametrize("password,taken", [(SEVEN, False), (EIGHT, True)])
def test_a_promoted_reader(password, taken, client):
    boss = _create_user("boss", "password123", "Boss", "admin")
    reader = _create_reader("Mia", guardians=(boss["id"],))
    signed_in(client, boss)

    def row():
        with get_db() as db:
            return tuple(db.execute("SELECT username, password, token_version, managed "
                                    "FROM users WHERE id = ?", (reader,)).fetchone())

    before = row()
    client.post(f"/api/library/readers/{reader}/promote",
                data={"username": "mia", "password": password}, headers={"HX-Request": "true"})
    after = row()
    if taken:
        assert after[0] == "mia" and after[3] == 0 and verify_password(EIGHT, after[1])
    else:
        assert after == before


def test_the_minimum_is_eight():
    assert PASSWORD_MIN == 8
