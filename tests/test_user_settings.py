"""Per-user settings and the effective Hardcover token (Households 2b, T4;
decisions D11, D12)."""

import pytest

from app import crypto
from app.database import get_db
from app.services import user_settings
from tests.conftest import _create_user


def _raw_on(db, uid, key):
    row = db.execute(
        "SELECT value FROM user_settings WHERE user_id = ? AND key = ?", (uid, key)
    ).fetchone()
    return row[0] if row else None


def _raw(uid, key):
    with get_db() as db:
        return _raw_on(db, uid, key)


@pytest.fixture
def reader():
    return _create_user("reader", "password123", "Reader", "editor")["id"]


# --- the store ----------------------------------------------------------------

def test_a_saved_token_round_trips_and_is_stored_as_ciphertext(reader):
    with get_db() as db:
        user_settings.put(db, reader, "hardcover_token", "secret-token")
    raw = _raw(reader, "hardcover_token")
    assert raw and raw != "secret-token"
    assert crypto.is_fernet_token(raw)
    with get_db() as db:
        assert user_settings.get(db, reader, "hardcover_token") == "secret-token"
        assert user_settings.present(db, reader, "hardcover_token") is True


def test_the_notify_url_is_a_credential_too(reader):
    with get_db() as db:
        user_settings.put(db, reader, "notify_url", "https://ntfy.example/me")
    assert crypto.is_fernet_token(_raw(reader, "notify_url"))


def test_raw_is_the_stored_text_undecrypted(reader):
    with get_db() as db:
        assert user_settings.raw(db, reader, "abs_token") == ""
        user_settings.put(db, reader, "abs_token", "abs-key")
        first = user_settings.raw(db, reader, "abs_token")
        assert crypto.is_fernet_token(first) and first == _raw_on(db, reader, "abs_token")
        user_settings.put(db, reader, "abs_token", "abs-key")
        assert user_settings.raw(db, reader, "abs_token") != first  # every save differs


def test_an_audiobookshelf_key_with_no_address_is_not_usable(reader, monkeypatch):
    monkeypatch.setenv("ABS_URL", "http://abs.example")
    with get_db() as db:
        assert user_settings.abs_key_for(db, reader) == ("no_key", "http://abs.example", "")
        user_settings.put(db, reader, "abs_token", "abs-key")
        assert user_settings.abs_key_for(db, reader) == ("address_changed", "http://abs.example", "")
        user_settings.put(db, reader, "abs_token_url", "http://abs.example/")
        assert user_settings.abs_key_for(db, reader) == ("ready", "http://abs.example", "abs-key")


def test_a_plain_key_is_stored_as_given(reader):
    with get_db() as db:
        user_settings.put(db, reader, "hc_last_sync", "123.5")
        assert user_settings.get(db, reader, "hc_last_sync") == "123.5"
    assert _raw(reader, "hc_last_sync") == "123.5"


@pytest.mark.parametrize("blank", ["", "   ", None])
def test_a_blank_value_clears_and_deletes_the_row(reader, blank):
    with get_db() as db:
        user_settings.put(db, reader, "hardcover_token", "secret-token")
    with get_db() as db:
        user_settings.put(db, reader, "hardcover_token", blank)
    assert _raw(reader, "hardcover_token") is None
    with get_db() as db:
        assert user_settings.get(db, reader, "hardcover_token") == ""
        assert user_settings.present(db, reader, "hardcover_token") is False


def test_clear_deletes_the_row(reader):
    with get_db() as db:
        user_settings.put(db, reader, "hardcover_token", "secret-token")
        user_settings.clear(db, reader, "hardcover_token")
    assert _raw(reader, "hardcover_token") is None


def test_an_undecryptable_value_reads_as_not_set(reader):
    foreign = crypto.encrypt_value("secret-token", "a-replaced-encryption-key")
    with get_db() as db:
        db.execute(
            "INSERT INTO user_settings (user_id, key, value) VALUES (?, 'hardcover_token', ?)",
            (reader, foreign),
        )
    with get_db() as db:
        assert user_settings.get(db, reader, "hardcover_token") == ""
        assert user_settings.present(db, reader, "hardcover_token") is False
        assert user_settings.effective_hardcover_token(db, reader) == ""


def test_a_plaintext_value_under_a_credential_key_reads_as_not_set(reader):
    with get_db() as db:
        db.execute(
            "INSERT INTO user_settings (user_id, key, value) VALUES (?, 'hardcover_token', 'plain')",
            (reader,),
        )
    with get_db() as db:
        assert user_settings.get(db, reader, "hardcover_token") == ""


def test_values_are_per_user(reader):
    other = _create_user("other", "password123", "Other", "editor")["id"]
    with get_db() as db:
        user_settings.put(db, reader, "hardcover_token", "mine")
        assert user_settings.get(db, other, "hardcover_token") == ""


# --- the effective Hardcover token (D12) -------------------------------------

@pytest.fixture
def admins():
    """Two server admins (the first has the lower id) and an editor."""
    first = _create_user("first-admin", "password123", "First", "admin")["id"]
    second = _create_user("second-admin", "password123", "Second", "admin")["id"]
    editor = _create_user("an-editor", "password123", "Editor", "editor")["id"]
    assert first < second
    return first, second, editor


def _instance_token(value):
    with get_db() as db:
        db.execute(
            "INSERT INTO settings (key, value) VALUES ('hardcover_token', ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (crypto.encrypt_value(value, crypto.get_encryption_key()),),
        )


def _effective(uid):
    with get_db() as db:
        return user_settings.effective_hardcover_token(db, uid)


def test_a_users_own_token_wins(admins):
    first, _, editor = admins
    _instance_token("instance")
    with get_db() as db:
        user_settings.put(db, first, "hardcover_token", "first-own")
        user_settings.put(db, editor, "hardcover_token", "editor-own")
    assert _effective(first) == "first-own"
    assert _effective(editor) == "editor-own"


def test_the_instance_row_reaches_the_lowest_id_server_admin_only(admins):
    first, second, editor = admins
    _instance_token("instance")
    assert _effective(first) == "instance"
    assert _effective(second) == ""
    assert _effective(editor) == ""


def test_the_env_token_with_no_row_reaches_the_lowest_id_server_admin_only(admins, monkeypatch):
    first, second, editor = admins
    monkeypatch.setenv("HARDCOVER_TOKEN", "from-env")
    assert _effective(first) == "from-env"
    assert _effective(second) == ""
    assert _effective(editor) == ""


def test_a_second_admin_gets_none_even_after_the_first_saves_their_own(admins):
    first, second, _ = admins
    _instance_token("instance")
    with get_db() as db:
        user_settings.put(db, first, "hardcover_token", "first-own")
    assert _effective(first) == "first-own"
    assert _effective(second) == ""


def test_no_user_has_no_token(admins):
    _instance_token("instance")
    assert _effective(None) == ""


def test_sync_users_are_those_with_an_effective_token_in_id_order(admins):
    first, second, editor = admins
    _instance_token("instance")
    with get_db() as db:
        user_settings.put(db, editor, "hardcover_token", "editor-own")
        assert user_settings.hardcover_sync_users(db) == [(first, "instance"), (editor, "editor-own")]


def test_user_household_ids_are_every_membership_in_id_order(admins):
    from tests.conftest import _add_member
    first, _, _ = admins
    with get_db() as db:
        db.execute("INSERT INTO households (id, name) VALUES (2, 'Second')")
        _add_member(db, first, household_id=2, role="viewer")
    with get_db() as db:
        assert user_settings.user_household_ids(db, first) == [1, 2]
