"""The invite service: hashed, single-use library invites (Households 2a, T7)."""

import pytest

from app import household
from app.database import get_db
from app.services import invites, membership
from app.services.api_tokens import hash_token
from tests.conftest import _create_user


def _tx(fn, *args, **kwargs):
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        return fn(db, *args, **kwargs)


def _create(household_id=2, role="member", **kwargs):
    with get_db() as db:
        return invites.create(db, household_id, role, **kwargs)


def _members(household_id):
    with get_db() as db:
        return {r[0]: r[1] for r in db.execute(
            "SELECT user_id, role FROM household_members WHERE household_id = ?",
            (household_id,))}


def _row(invite_id):
    with get_db() as db:
        return db.execute("SELECT * FROM household_invites WHERE id = ?", (invite_id,)).fetchone()


@pytest.fixture
def library2():
    with household.household_scope(None), get_db() as db:
        db.execute("INSERT INTO households (id, name) VALUES (2, 'Second')")
    return 2


@pytest.fixture
def library3():
    with household.household_scope(None), get_db() as db:
        db.execute("INSERT INTO households (id, name) VALUES (3, 'Third')")
    return 3


@pytest.fixture
def owner():
    return _create_user("own1", "password123", "Owner One", "admin")


@pytest.fixture
def alice():
    return _create_user("alice", "password123", "Alice", "viewer")


@pytest.fixture
def bob():
    return _create_user("bob", "password123", "Bob", "viewer")


# --- create ------------------------------------------------------------------

def test_the_stored_row_holds_no_raw_token(library2, owner):
    inv = _create(label="For Sam", created_by=owner["id"])
    row = _row(inv["id"])
    assert row["token_hash"] == hash_token(inv["token"])
    assert all(inv["token"] not in str(v) for v in tuple(row))
    assert row["household_id"] == 2 and row["role"] == "member"
    assert row["label"] == "For Sam" and row["created_by"] == owner["id"]
    assert row["used_at"] is None and row["used_by"] is None
    assert set(inv) == {"id", "token", "role", "label", "expires_at"}


def test_two_invites_get_different_tokens(library2):
    assert _create()["token"] != _create()["token"]


@pytest.mark.parametrize("days", [1, 3, 7])
def test_expiry_is_now_plus_the_days(library2, days):
    inv = _create(expiry_days=days)
    with get_db() as db:
        expected = db.execute("SELECT datetime('now', ?)", (f"+{days} days",)).fetchone()[0]
        diff = db.execute(
            "SELECT ABS(strftime('%s', ?) - strftime('%s', ?))", (inv["expires_at"], expected)
        ).fetchone()[0]
    assert diff <= 2
    assert _row(inv["id"])["expires_at"] == inv["expires_at"]


def test_the_default_expiry_is_a_week(library2):
    inv = _create()
    with get_db() as db:
        days = db.execute("SELECT julianday(?) - julianday('now')", (inv["expires_at"],)).fetchone()[0]
    assert 6.99 < days <= 7.0


@pytest.mark.parametrize("days", [0, 8, -1, "7", 7.0, True, None])
def test_an_expiry_outside_the_bounds_is_refused_not_clamped(library2, days):
    with pytest.raises(invites.BadInvite):
        _create(expiry_days=days)
    assert _outstanding(2) == []


def test_a_label_over_100_characters_is_refused(library2):
    with pytest.raises(invites.BadInvite):
        _create(label="x" * 101)
    assert _create(label="x" * 100)["label"] == "x" * 100


def test_a_blank_label_is_stored_as_null(library2):
    inv = _create(label="   ")
    assert inv["label"] is None and _row(inv["id"])["label"] is None


@pytest.mark.parametrize("role", ["admin", "editor", "", None])
def test_an_unknown_role_is_refused(library2, role):
    with pytest.raises(invites.BadInvite):
        _create(role=role)


@pytest.mark.parametrize("role", ["owner", "member", "viewer"])
def test_every_library_role_can_be_invited(library2, role):
    assert peek(_create(role=role)["token"])["role"] == role


def test_the_26th_unused_invite_is_refused_and_a_second_library_is_not(library2, library3):
    for _ in range(invites.MAX_UNUSED):
        _create(household_id=2)
    with pytest.raises(invites.TooManyInvites):
        _create(household_id=2)
    with get_db() as db:
        assert db.execute(
            "SELECT COUNT(*) FROM household_invites WHERE household_id = 2").fetchone()[0] == 25
    assert _create(household_id=3)["id"]


def test_a_used_invite_does_not_count_toward_the_cap(library2, alice):
    first = _create()
    for _ in range(invites.MAX_UNUSED - 1):
        _create()
    _tx(invites.consume, first["token"], alice["id"])
    assert _create()["id"]


# --- peek --------------------------------------------------------------------

def peek(raw):
    with get_db() as db:
        return invites.peek(db, raw)


def test_peek_names_the_library_and_the_role(library2):
    inv = _create(role="viewer")
    assert peek(inv["token"]) == {"household_id": 2, "household_name": "Second", "role": "viewer"}


def test_peek_writes_nothing(library2):
    inv = _create()
    before = tuple(_row(inv["id"]))
    peek(inv["token"])
    assert tuple(_row(inv["id"])) == before


def test_an_over_length_token_is_refused_before_any_query(library2, monkeypatch):
    def boom(*_a, **_k):
        raise AssertionError("queried")
    monkeypatch.setattr(invites, "_live_invite", boom)
    assert peek("a" * (invites.MAX_TOKEN_LEN + 1)) is None
    assert peek("") is None and peek(None) is None
    with pytest.raises(invites.Invalid):
        _tx(invites.consume, "a" * (invites.MAX_TOKEN_LEN + 1), 1)


def test_a_minted_token_fits_the_length_bound():
    assert len(invites.generate()) <= invites.MAX_TOKEN_LEN


# --- one invalid answer ------------------------------------------------------

@pytest.fixture
def four_dead_tokens(library2, alice):
    """An unknown, a used, an expired and a revoked token, by name."""
    used = _create()
    _tx(invites.consume, used["token"], alice["id"])
    expired = _create()
    with get_db() as db:
        db.execute("UPDATE household_invites SET expires_at = datetime('now', '-1 second') "
                   "WHERE id = ?", (expired["id"],))
    revoked = _create()
    with get_db() as db:
        assert invites.revoke(db, 2, revoked["id"]) is True
    return {
        "unknown": invites.generate(),
        "used": used["token"],
        "expired": expired["token"],
        "revoked": revoked["token"],
    }


def test_every_dead_token_peeks_the_same(four_dead_tokens):
    assert {k: peek(t) for k, t in four_dead_tokens.items()} == dict.fromkeys(four_dead_tokens)


def test_every_dead_token_consumes_to_the_same_error(four_dead_tokens, bob):
    answers = {}
    for kind, token in four_dead_tokens.items():
        with pytest.raises(invites.InviteError) as exc:
            _tx(invites.consume, token, bob["id"])
        answers[kind] = (type(exc.value), str(exc.value), exc.value.args)
    assert len(set(answers.values())) == 1, answers
    assert answers["unknown"][0] is invites.Invalid
    assert 2 not in {h for h in _households_of(bob["id"])}


def _households_of(user_id):
    with get_db() as db:
        return [r[0] for r in db.execute(
            "SELECT household_id FROM household_members WHERE user_id = ?", (user_id,))]


def _outstanding(household_id):
    with get_db() as db:
        return invites.outstanding(db, household_id)


# --- consume -----------------------------------------------------------------

def test_consume_adds_the_membership_and_marks_the_invite_used(library2, alice):
    inv = _create(role="viewer")
    got = _tx(invites.consume, inv["token"], alice["id"])
    assert got == {"household_id": 2, "household_name": "Second", "role": "viewer"}
    assert _members(2) == {alice["id"]: "viewer"}
    row = _row(inv["id"])
    assert row["used_at"] is not None and row["used_by"] == alice["id"]


def test_consume_outside_a_transaction_raises(library2, alice):
    inv = _create()
    with get_db() as db:
        with pytest.raises(RuntimeError, match="BEGIN IMMEDIATE"):
            invites.consume(db, inv["token"], alice["id"])
    assert _row(inv["id"])["used_at"] is None and _members(2) == {}


def test_single_use_the_second_consume_is_invalid_and_adds_nobody(library2, alice, bob):
    inv = _create()
    _tx(invites.consume, inv["token"], alice["id"])
    with pytest.raises(invites.Invalid):
        _tx(invites.consume, inv["token"], bob["id"])
    assert _members(2) == {alice["id"]: "member"}
    assert _row(inv["id"])["used_by"] == alice["id"]


def test_an_existing_member_is_answered_without_consuming(library2, alice):
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        membership.add_member(db, 2, alice["id"], "viewer")
    inv = _create(role="owner")
    # The caller catches the answer and its block commits: the invite must
    # still be unconsumed, so the check has to come before the UPDATE rather
    # than rely on add_member's own refusal and a rollback (G31, two layers).
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        with pytest.raises(membership.AlreadyMember):
            invites.consume(db, inv["token"], alice["id"])
    row = _row(inv["id"])
    assert row["used_at"] is None and row["used_by"] is None
    assert _members(2) == {alice["id"]: "viewer"}
    assert peek(inv["token"]) is not None


def test_the_race_both_past_the_read_only_one_joins(library2, alice, bob, monkeypatch):
    """Two consumers that both read the invite as live before either writes.

    The second consumer's read is the snapshot taken before the first one
    committed, handed back through the named read (G31). The consuming
    UPDATE's ``used_at IS NULL`` is then the only defence, and it must leave
    exactly one membership.
    """
    inv = _create()
    with get_db() as db:
        stale = invites._live_invite(db, hash_token(inv["token"]))
    assert stale is not None

    _tx(invites.consume, inv["token"], alice["id"])  # the first one wins

    monkeypatch.setattr(invites, "_live_invite", lambda _db, _h: stale)
    with pytest.raises(invites.Invalid):
        _tx(invites.consume, inv["token"], bob["id"])

    assert _members(2) == {alice["id"]: "member"}
    assert _row(inv["id"])["used_by"] == alice["id"]


def test_the_race_an_invite_that_expires_after_the_read_is_invalid(library2, alice, monkeypatch):
    inv = _create()
    with get_db() as db:
        stale = invites._live_invite(db, hash_token(inv["token"]))
        db.execute("UPDATE household_invites SET expires_at = datetime('now', '-1 second') "
                   "WHERE id = ?", (inv["id"],))
    monkeypatch.setattr(invites, "_live_invite", lambda _db, _h: stale)
    with pytest.raises(invites.Invalid):
        _tx(invites.consume, inv["token"], alice["id"])
    assert _members(2) == {} and _row(inv["id"])["used_at"] is None


def test_a_failed_membership_write_rolls_back_the_consumption(library2, alice, monkeypatch):
    """G118: the consumption and the membership commit together or not at all."""
    inv = _create()

    def refuse(*_a, **_k):
        raise RuntimeError("membership write failed")
    monkeypatch.setattr(membership, "add_member", refuse)
    with pytest.raises(RuntimeError, match="membership write failed"):
        _tx(invites.consume, inv["token"], alice["id"])
    assert _row(inv["id"])["used_at"] is None and _members(2) == {}


def test_consume_keeps_the_legacy_role_mirror(library2, alice):
    """add_member runs sync_legacy_role on the same connection (D6)."""
    inv = _create(role="owner")
    _tx(invites.consume, inv["token"], alice["id"])
    with get_db() as db:
        # alice's lowest membership is still library 1, as a viewer.
        assert db.execute("SELECT role FROM users WHERE id = ?", (alice["id"],)).fetchone()[0] == "viewer"


# --- revoke and outstanding --------------------------------------------------

def test_revoke_deletes_an_unused_invite_of_its_own_library_only(library2, library3):
    inv = _create(household_id=2)
    with get_db() as db:
        assert invites.revoke(db, 3, inv["id"]) is False
    assert _row(inv["id"]) is not None
    with get_db() as db:
        assert invites.revoke(db, 2, inv["id"]) is True
        assert invites.revoke(db, 2, inv["id"]) is False
    assert _row(inv["id"]) is None and peek(inv["token"]) is None


def test_a_used_invite_cannot_be_revoked(library2, alice):
    inv = _create()
    _tx(invites.consume, inv["token"], alice["id"])
    with get_db() as db:
        assert invites.revoke(db, 2, inv["id"]) is False
    assert _row(inv["id"])["used_by"] == alice["id"]


def test_revoke_role_deletes_only_that_roles_unused_invites_of_its_library(
        library2, library3, alice):
    owner_a = _create(role="owner")
    owner_b = _create(role="owner")
    used = _create(role="owner")
    _tx(invites.consume, used["token"], alice["id"])
    member = _create(role="member")
    elsewhere = _create(household_id=3, role="owner")
    with get_db() as db:
        assert invites.revoke_role(db, 2, "owner") == 2
        assert invites.revoke_role(db, 2, "owner") == 0
    assert _row(owner_a["id"]) is None and _row(owner_b["id"]) is None
    assert _row(used["id"])["used_by"] == alice["id"]
    assert peek(member["token"])["role"] == "member"
    assert peek(elsewhere["token"])["household_id"] == 3


def test_revoke_role_refuses_an_unknown_role(library2):
    inv = _create(role="owner")
    with get_db() as db, pytest.raises(invites.BadInvite):
        invites.revoke_role(db, 2, "admin")
    assert _row(inv["id"]) is not None


def test_outstanding_lists_unused_invites_and_flags_the_expired(library2, library3, alice):
    live = _create(label="live")
    expired = _create(label="old")
    used = _create(label="used")
    _create(household_id=3, label="elsewhere")
    with get_db() as db:
        db.execute("UPDATE household_invites SET expires_at = datetime('now', '-1 day') "
                   "WHERE id = ?", (expired["id"],))
    _tx(invites.consume, used["token"], alice["id"])
    rows = _outstanding(2)
    assert [(r["id"], r["label"], r["expired"]) for r in rows] == [
        (live["id"], "live", False), (expired["id"], "old", True)]
    assert all(set(r) == {"id", "role", "label", "created_at", "expires_at", "expired"}
               for r in rows)
    assert live["token"] not in str(rows)


def test_a_deleted_creator_or_user_leaves_the_invite_state_alone(library2, owner, alice):
    """G146/D9: consumed is used_at, not used_by — a NULL used_by stays used."""
    inv = _create(created_by=owner["id"])
    _tx(invites.consume, inv["token"], alice["id"])
    with get_db() as db:
        db.execute("DELETE FROM users WHERE id = ?", (alice["id"],))
    row = _row(inv["id"])
    assert row["used_by"] is None and row["used_at"] is not None
    assert peek(inv["token"]) is None
    assert [r["id"] for r in _outstanding(2)] == []
