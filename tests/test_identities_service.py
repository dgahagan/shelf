"""Contracts for app/services/identities.py."""

from pathlib import Path

import pytest

from app.services import identities as ids

ISS = "https://idp.example.com/realms/home"
ISS2 = "https://accounts.other.example"


def _user(db, name="alice", role="viewer", display_name=None):
    cur = db.execute(
        "INSERT INTO users (username, password, display_name, role) VALUES (?, 'x', ?, ?)",
        (name, display_name or name.title(), role),
    )
    from tests.conftest import _add_member
    _add_member(db, cur.lastrowid)
    return cur.lastrowid


def _users(db):
    return db.execute("SELECT COUNT(*) FROM users").fetchone()[0]


def _links(db):
    return db.execute("SELECT COUNT(*) FROM user_identities").fetchone()[0]


# ── find_user ────────────────────────────────────────────────────────────


class TestFindUser:
    def test_exact_match_returns_the_user(self, db):
        uid = _user(db)
        ids.link(db, uid, ISS, "Sub-123")
        assert ids.find_user(db, ISS, "Sub-123") == uid

    def test_issuer_differing_only_in_case_is_no_match(self, db):
        uid = _user(db)
        ids.link(db, uid, "https://IdP.example.com/realms/home", "s1")
        assert ids.find_user(db, "https://IdP.example.com/realms/home", "s1") == uid
        assert ids.find_user(db, "https://idp.example.com/realms/home", "s1") is None
        assert ids.find_user(db, "https://IdP.example.com/realms/Home", "s1") is None

    def test_subject_differing_only_in_case_is_no_match(self, db):
        uid = _user(db)
        ids.link(db, uid, ISS, "Sub-123")
        assert ids.find_user(db, ISS, "sub-123") is None
        assert ids.find_user(db, ISS, "SUB-123") is None

    def test_trailing_slash_added_or_removed_is_no_match(self, db):
        a, b = _user(db, "alice"), _user(db, "bob")
        ids.link(db, a, ISS, "s1")
        ids.link(db, b, ISS2 + "/", "s2")
        assert ids.find_user(db, ISS + "/", "s1") is None
        assert ids.find_user(db, ISS2, "s2") is None

    def test_unknown_pair_is_no_match(self, db):
        uid = _user(db)
        ids.link(db, uid, ISS, "s1")
        assert ids.find_user(db, ISS, "s2") is None
        assert ids.find_user(db, ISS2, "s1") is None

    def test_never_matches_by_username_or_email(self, db):
        """Pins "never by email or username": the subject equals a user's
        username, or an email-shaped display name, and neither is linked."""
        alice = _user(db, "alice", display_name="alice@example.com")
        ids.link(db, alice, ISS, "alice-opaque-id")
        assert ids.find_user(db, ISS, "alice") is None
        assert ids.find_user(db, ISS, "alice@example.com") is None

    @pytest.mark.parametrize("issuer, subject", [
        (None, "s1"), (ISS, None), (b"https://idp.example.com/realms/home", "s1"),
        (ISS, 1), (1, 1),
    ])
    def test_non_str_inputs_return_none(self, db, issuer, subject):
        uid = _user(db)
        ids.link(db, uid, ISS, "s1")
        assert ids.find_user(db, issuer, subject) is None


# ── link ─────────────────────────────────────────────────────────────────


class TestLink:
    def test_success_stores_values_byte_for_byte(self, db):
        uid = _user(db)
        before = _users(db)
        issuer, subject = "https://IdP.Example.com/Path/", "  MixedCase Sub/  "
        new_id = ids.link(db, uid, issuer, subject)
        row = db.execute("SELECT * FROM user_identities WHERE id = ?", (new_id,)).fetchone()
        assert (row["user_id"], row["issuer"], row["subject"]) == (uid, issuer, subject)
        assert row["created_at"] and row["last_used_at"] is None
        assert _users(db) == before

    def test_pair_held_by_another_user_is_taken(self, db):
        a, b = _user(db, "alice"), _user(db, "bob")
        ids.link(db, a, ISS, "s1")
        before = _users(db)
        with pytest.raises(ids.IdentityTaken) as exc:
            ids.link(db, b, ISS, "s1")
        assert exc.value.code == "identity_taken"
        assert ids.find_user(db, ISS, "s1") == a
        assert _users(db) == before

    def test_second_subject_at_same_issuer_is_already_linked(self, db):
        uid = _user(db)
        ids.link(db, uid, ISS, "s1")
        before = _users(db)
        with pytest.raises(ids.IssuerAlreadyLinked) as exc:
            ids.link(db, uid, ISS, "s2")
        assert exc.value.code == "issuer_already_linked"
        assert ids.find_user(db, ISS, "s2") is None
        assert _users(db) == before

    def test_relinking_the_same_pair_is_already_linked(self, db):
        uid = _user(db)
        ids.link(db, uid, ISS, "s1")
        with pytest.raises(ids.IssuerAlreadyLinked):
            ids.link(db, uid, ISS, "s1")
        assert _links(db) == 1

    def test_conflicts_are_not_value_errors(self):
        assert issubclass(ids.IdentityTaken, ids.IdentityConflict)
        assert issubclass(ids.IssuerAlreadyLinked, ids.IdentityConflict)
        assert not issubclass(ids.IdentityConflict, ValueError)

    def test_one_user_at_two_issuers(self, db):
        uid = _user(db)
        first = ids.link(db, uid, ISS, "s1")
        second = ids.link(db, uid, ISS2, "s1")
        assert first != second
        assert ids.find_user(db, ISS, "s1") == uid
        assert ids.find_user(db, ISS2, "s1") == uid

    @pytest.mark.parametrize("issuer, subject", [
        pytest.param("http://idp.example.com", "s1", id="http-issuer"),
        pytest.param("HTTPS://idp.example.com", "s1", id="upper-scheme"),
        pytest.param("https://", "s1", id="no-host"),
        pytest.param("https:///path", "s1", id="no-host-path"),
        pytest.param("https://idp.example.com/a b", "s1", id="space-in-issuer"),
        pytest.param("", "s1", id="empty-issuer"),
        pytest.param(ISS, "", id="empty-subject"),
        pytest.param("https://" + "a" * 248, "s1", id="256-char-issuer"),
        pytest.param(ISS, "s" * 256, id="256-char-subject"),
        pytest.param(ISS, "a\nb", id="newline"),
        pytest.param(ISS, "a\x00b", id="nul"),
        pytest.param(ISS, "a\x7fb", id="del"),
        pytest.param(ISS, "a\x85b", id="c1-nel"),
        pytest.param(ISS, 123, id="non-str-subject"),
        pytest.param(None, "s1", id="non-str-issuer"),
        pytest.param("https://@", "s1", id="userinfo-no-host"),
        pytest.param("https://:443", "s1", id="port-no-host"),
        pytest.param("https://user:pass@idp.example.com", "s1", id="userinfo"),
        pytest.param("https://idp.example.com:abc", "s1", id="bad-port"),
        pytest.param("https://idp.example.com:99999", "s1", id="port-out-of-range"),
        pytest.param("https://idp.example.com?q=1", "s1", id="query"),
        pytest.param("https://idp.example.com/?", "s1", id="empty-query"),
        pytest.param("https://idp.example.com#frag", "s1", id="fragment"),
    ])
    def test_refused_values_raise_value_error(self, db, issuer, subject):
        uid = _user(db)
        before = _users(db)
        with pytest.raises(ValueError):
            ids.link(db, uid, issuer, subject)
        assert _links(db) == 0
        assert _users(db) == before

    @pytest.mark.parametrize("bad", [None, "1", True, 1.0], ids=["none", "str", "bool", "float"])
    def test_non_int_user_id_raises_value_error(self, db, bad):
        _user(db)
        before = _users(db)
        with pytest.raises(ValueError, match="user_id must be an int"):
            ids.link(db, bad, ISS, "s1")
        assert _links(db) == 0
        assert _users(db) == before

    def test_unknown_user_raises_value_error(self, db):
        _user(db)
        before = _users(db)
        with pytest.raises(ValueError, match="no such user"):
            ids.link(db, 999_999, ISS, "s1")
        assert _links(db) == 0
        assert _users(db) == before

    def test_255_characters_are_accepted(self, db):
        uid = _user(db)
        issuer = "https://" + "a" * 247
        subject = "s" * 255
        assert len(issuer) == 255
        before = _users(db)
        new_id = ids.link(db, uid, issuer, subject)
        assert ids.find_user(db, issuer, subject) == uid
        assert new_id
        assert _users(db) == before


# ── unlink ───────────────────────────────────────────────────────────────


class TestUnlink:
    def test_another_users_identity_is_refused_and_stays(self, db):
        a, b = _user(db, "alice"), _user(db, "bob")
        ident = ids.link(db, a, ISS, "s1")
        assert ids.unlink(db, b, ident) is False
        assert ids.find_user(db, ISS, "s1") == a

    def test_owner_removes_the_row(self, db):
        uid = _user(db)
        ident = ids.link(db, uid, ISS, "s1")
        assert ids.unlink(db, uid, ident) is True
        assert ids.find_user(db, ISS, "s1") is None
        assert _links(db) == 0

    def test_missing_id_returns_false(self, db):
        uid = _user(db)
        ids.link(db, uid, ISS, "s1")
        assert ids.unlink(db, uid, 999_999) is False
        assert _links(db) == 1


# ── list_for_user ────────────────────────────────────────────────────────


class TestListForUser:
    def test_keys_are_exact_and_no_value_is_the_subject(self, db):
        uid = _user(db)
        ids.link(db, uid, ISS, "secret-subject-1")
        ids.link(db, uid, ISS2, "secret-subject-2")
        links = ids.list_for_user(db, uid)
        assert len(links) == 2
        for entry in links:
            assert set(entry) == {"id", "issuer", "created_at", "last_used_at"}
            for value in entry.values():
                assert "secret-subject" not in str(value)

    def test_ordered_by_creation(self, db):
        """The later-inserted link is stamped earlier, so `id` order alone
        would put it second."""
        uid = _user(db)
        first = ids.link(db, uid, ISS, "s1")
        second = ids.link(db, uid, ISS2, "s2")
        db.execute("UPDATE user_identities SET created_at = '2020-01-01 00:00:00' "
                   "WHERE id = ?", (second,))
        assert [e["id"] for e in ids.list_for_user(db, uid)] == [second, first]

    def test_ties_on_creation_fall_back_to_id(self, db):
        uid = _user(db)
        first = ids.link(db, uid, ISS, "s1")
        second = ids.link(db, uid, ISS2, "s2")
        db.execute("UPDATE user_identities SET created_at = '2020-01-01 00:00:00'")
        assert [e["id"] for e in ids.list_for_user(db, uid)] == [first, second]

    def test_another_users_links_are_absent(self, db):
        a, b = _user(db, "alice"), _user(db, "bob")
        mine = ids.link(db, a, ISS, "s1")
        ids.link(db, b, ISS, "s2")
        assert [e["id"] for e in ids.list_for_user(db, a)] == [mine]
        assert [e["issuer"] for e in ids.list_for_user(db, a)] == [ISS]


# ── touch ────────────────────────────────────────────────────────────────


class TestUserDeleteCascade:
    """Deleting a user removes their links and no one else's (G149: through db)."""

    def test_delete_user_cascades_to_that_users_links_only(self, db):
        from app.auth import TOKEN_VERSION_HIGH_WATER
        from app.services import membership
        gone, kept = _user(db, "gone"), _user(db, "kept")
        ids.link(db, gone, ISS, "gone-1")
        ids.link(db, gone, ISS2, "gone-2")
        ids.link(db, kept, ISS, "kept-1")
        db.commit()
        db.execute("BEGIN IMMEDIATE")
        membership.delete_user(db, gone, high_water_key=TOKEN_VERSION_HIGH_WATER)
        db.commit()
        assert db.execute(
            "SELECT COUNT(*) FROM user_identities WHERE user_id = ?", (gone,)
        ).fetchone()[0] == 0
        assert _links(db) == 1
        assert ids.find_user(db, ISS, "gone-1") is None
        assert ids.find_user(db, ISS2, "gone-2") is None
        assert ids.find_user(db, ISS, "kept-1") == kept


def test_touch_stamps_last_used_on_that_row_only(db):
    a, b = _user(db, "alice"), _user(db, "bob")
    mine = ids.link(db, a, ISS, "s1")
    other = ids.link(db, b, ISS, "s2")
    assert ids.touch(db, mine) is None
    rows = {r["id"]: r["last_used_at"] for r in
            db.execute("SELECT id, last_used_at FROM user_identities")}
    assert rows[mine] is not None
    assert rows[other] is None


# ── transaction and logging discipline ───────────────────────────────────


def test_link_does_not_commit(db):
    uid = _user(db)
    db.commit()
    ids.link(db, uid, ISS, "s1")
    db.rollback()
    assert _links(db) == 0


def test_module_neither_logs_nor_commits():
    """G3 by construction (D7): every function runs inside a caller's
    `with get_db()` block, so the module carries no logger and no commit."""
    src = Path(ids.__file__).read_text()
    assert "logging" not in src
    assert "logger" not in src
    assert "commit(" not in src
