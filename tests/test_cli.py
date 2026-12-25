"""The operator CLI's `reset-password` (managed readers T3).

A managed reader gets a password only by promotion (design §1), so the CLI
refuses one before it prompts. A normal account is reset and its sessions end.
"""

import argparse

import pytest

from app import cli
from app.auth import verify_password
from app.database import get_db
from tests.conftest import _create_reader, _create_user


def _row(user_id):
    with get_db() as db:
        return tuple(db.execute(
            "SELECT username, password, token_version FROM users WHERE id = ?", (user_id,)
        ).fetchone())


@pytest.fixture
def prompts(monkeypatch):
    asked = []

    def fake(prompt=""):
        asked.append(prompt)
        return "newpassword1"

    monkeypatch.setattr(cli.getpass, "getpass", fake)
    return asked


def test_reset_password_refuses_a_reader_before_any_prompt(prompts, capsys):
    owner = _create_user("owner", "password123", "Owner", "admin")
    reader = _create_reader("Kid", guardians=(owner["id"],))
    before = _row(reader)

    assert cli.cmd_reset_password(argparse.Namespace(username=before[0])) == 1

    assert prompts == []
    err = capsys.readouterr().err
    assert "managed reader with no sign-in" in err and "Readers list" in err
    assert _row(reader) == before


def test_reset_password_resets_a_normal_user_and_ends_their_sessions(prompts, capsys):
    user = _create_user("someone", "password123", "Someone", "editor")
    before = _row(user["id"])

    assert cli.cmd_reset_password(argparse.Namespace(username="someone")) == 0

    assert len(prompts) == 2
    after = _row(user["id"])
    assert verify_password("newpassword1", after[1])
    assert after[2] == before[2] + 1
    assert "Password updated for 'someone'" in capsys.readouterr().out


def test_reset_password_refuses_an_unknown_username(prompts, capsys):
    assert cli.main(["reset-password", "nobody"]) == 1
    assert prompts == []
    assert "no user with username 'nobody'" in capsys.readouterr().err


@pytest.mark.parametrize("typed", ["", "1234567"])
def test_reset_password_refuses_a_short_password_before_it_asks_again(typed, monkeypatch, capsys):
    user = _create_user("someone", "password123", "Someone", "editor")
    before = _row(user["id"])
    asked = []
    monkeypatch.setattr(cli.getpass, "getpass", lambda prompt="": asked.append(prompt) or typed)

    assert cli.main(["reset-password", "someone"]) == 1

    assert len(asked) == 1
    assert capsys.readouterr().err == "error: password must be at least 8 characters\n"
    assert _row(user["id"]) == before


def test_reset_password_takes_eight_characters(monkeypatch):
    user = _create_user("someone", "password123", "Someone", "editor")
    monkeypatch.setattr(cli.getpass, "getpass", lambda prompt="": "12345678")
    assert cli.main(["reset-password", "someone"]) == 0
    assert verify_password("12345678", _row(user["id"])[1])
