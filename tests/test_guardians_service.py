"""The guardians service: every rule of managed readers design §2 and §4 (T5).

Each test drives `app.services.guardians` on a connection scoped to one
library, inside `BEGIN IMMEDIATE` for the writers, as a route will. Rows are
seeded on committed connections first (G48). A refusal is pinned by its typed
exception and by the rows it must leave alone.
"""

import pytest

from app import household
from app.auth import hash_password
from app.database import get_db
from app.live_user import UserGone
from app.row_ids import SQLITE_INT_MAX
from app.services import finishes, guardians, membership, shared_reads, user_settings
from tests.conftest import _add_member, _create_reader, _create_user, _insert_item

HASH = hash_password("thrown-away-bytes")


def _tx(fn, *args, hid=1, **kwargs):
    """`fn(db, ...)` inside BEGIN IMMEDIATE on a connection scoped to `hid`."""
    with household.household_scope(hid), get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        return fn(db, *args, **kwargs)


def _ro(fn, *args, hid=1, **kwargs):
    with household.household_scope(hid), get_db() as db:
        return fn(db, *args, **kwargs)


def _raw(sql, args=()):
    with household.household_scope(None), get_db() as db:
        return [tuple(r) for r in db.execute(sql, args).fetchall()]


def _guardian_ids(reader_id):
    return [r[0] for r in _raw(
        "SELECT guardian_id FROM reader_guardians WHERE reader_id = ? ORDER BY guardian_id",
        (reader_id,))]


def _user_row(user_id):
    rows = _raw(
        "SELECT username, password, display_name, managed, token_version, role "
        "FROM users WHERE id = ?", (user_id,))
    return rows[0] if rows else None


@pytest.fixture
def owner():
    return _create_user("own1", "password123", "Owner One", "admin")["id"]


@pytest.fixture
def member():
    return _create_user("mem1", "password123", "Member One", "editor")["id"]


@pytest.fixture
def member2():
    return _create_user("mem2", "password123", "Member Two", "editor")["id"]


@pytest.fixture
def viewer():
    return _create_user("view1", "password123", "Viewer One", "viewer")["id"]


@pytest.fixture
def library2():
    with household.household_scope(None), get_db() as db:
        db.execute("INSERT INTO households (id, name) VALUES (2, 'Second')")
    return 2


@pytest.fixture
def reader(owner, member):
    """A reader guarded by `member` alone; `owner` is not a guardian."""
    return _create_reader("Mia", guardians=(member,))


# --- the shared id parser (codex-R6) ----------------------------------------------

@pytest.mark.parametrize("raw, want", [
    ("1", 1), ("42", 42), (str(SQLITE_INT_MAX), SQLITE_INT_MAX),
    (str(SQLITE_INT_MAX + 1), None), ("0", None), ("-1", None), ("+1", None),
    (" 1", None), ("1 ", None), ("", None), (None, None), ("abc", None),
    ("1.0", None), ("１", None), ("9" * 5000, None), (7, None), (True, None),
])
def test_parse_id(raw, want):
    assert guardians.parse_id(raw) == want


# --- creating a reader ------------------------------------------------------------

def test_a_viewer_cannot_create_a_reader(viewer):
    with pytest.raises(guardians.NotAllowed):
        _tx(guardians.create_reader, viewer, "Mia", HASH)
    assert _raw("SELECT id FROM users WHERE managed = 1") == []


def test_someone_outside_the_library_cannot_create_a_reader(library2):
    outsider = _create_user("out1", "password123", "Out", "admin")["id"]
    with pytest.raises(guardians.NotAllowed):
        _tx(guardians.create_reader, outsider, "Mia", HASH, hid=library2)
    assert _raw("SELECT id FROM users WHERE managed = 1") == []


@pytest.mark.parametrize("role", ["owner", "member"])
def test_the_creator_is_the_first_guardian_and_the_reader_one_viewer(role, owner, member):
    creator = owner if role == "owner" else member
    rid = _tx(guardians.create_reader, creator, "  Mia  ", HASH)
    username, password, display_name, managed, _tv, legacy = _user_row(rid)
    assert username.startswith("~reader-") and len(username) == len("~reader-") + 16
    assert (password, display_name, managed, legacy) == (HASH, "Mia", 1, "viewer")
    assert _raw("SELECT household_id, role FROM household_members WHERE user_id = ?",
                (rid,)) == [(1, "viewer")]
    assert _raw("SELECT guardian_id, household_id FROM reader_guardians WHERE reader_id = ?",
                (rid,)) == [(creator, 1)]


@pytest.mark.parametrize("name", ["", "   ", "x" * 41, "\u200b", "\u200b\u200d\ufeff", " \u200b "])
def test_a_name_must_be_1_to_40_characters(name, member):
    with pytest.raises(guardians.BadName):
        _tx(guardians.create_reader, member, name, HASH)
    assert _tx(guardians.create_reader, member, "x" * 40, HASH)


def test_a_username_clash_is_drawn_again_once(member, monkeypatch):
    first = _tx(guardians.create_reader, member, "Mia", HASH)
    taken = _user_row(first)[0][len("~reader-"):]
    draws = iter([taken, "0123456789abcdef"])
    monkeypatch.setattr(guardians.secrets, "token_hex", lambda n: next(draws))
    second = _tx(guardians.create_reader, member, "Leo", HASH)
    assert _user_row(second)[0] == "~reader-0123456789abcdef"


def test_writers_need_the_callers_transaction(reader, member):
    with household.household_scope(1), get_db() as db:
        with pytest.raises(RuntimeError):
            guardians.rename(db, reader, member, "Max")


# --- the owner who is not a guardian ----------------------------------------------

def test_an_owner_who_is_not_a_guardian_can_add_one(reader, owner, member2):
    assert _tx(guardians.add_guardian, reader, owner, member2) is True
    assert member2 in _guardian_ids(reader) and owner not in _guardian_ids(reader)
    # Adding the same person again writes nothing.
    assert _tx(guardians.add_guardian, reader, owner, member2) is False


def test_a_member_who_is_not_a_guardian_cannot_add_one(reader, member2, owner):
    with pytest.raises(guardians.NotAllowed):
        _tx(guardians.add_guardian, reader, member2, member2)
    assert member2 not in _guardian_ids(reader)


def test_an_owner_who_is_not_a_guardian_cannot_rename_promote_or_remove(
        reader, owner, member):
    before = _user_row(reader), _guardian_ids(reader)
    with pytest.raises(guardians.NotAllowed):
        _tx(guardians.rename, reader, owner, "Max")
    with pytest.raises(guardians.NotAllowed):
        _tx(guardians.promote, reader, owner, "mia", HASH)
    with pytest.raises(guardians.NotAllowed):
        _tx(guardians.remove_guardian, reader, owner, member)
    assert (_user_row(reader), _guardian_ids(reader)) == before


def test_a_guardian_can_rename(reader, member):
    assert _tx(guardians.rename, reader, member, " Max ") == "Max"
    assert _user_row(reader)[2] == "Max"


@pytest.mark.parametrize("kind", ["viewer", "managed", "outsider", "unknown"])
def test_a_viewer_or_a_managed_row_cannot_be_added_as_a_guardian(
        kind, reader, member, viewer, library2):
    target = {
        "viewer": lambda: viewer,
        "managed": lambda: _create_reader("Leo", guardians=(member,)),
        "outsider": lambda: _outsider(library2),
        "unknown": lambda: 999999,
    }[kind]()
    with pytest.raises(guardians.NotEligible):
        _tx(guardians.add_guardian, reader, member, target)
    assert _guardian_ids(reader) == [member]


def _outsider(library2):
    """An adult of library 2 only."""
    uid = _create_user("out1", "password123", "Out", "editor")["id"]
    with household.household_scope(None), get_db() as db:
        db.execute("DELETE FROM household_members WHERE user_id = ?", (uid,))
        _add_member(db, uid, household_id=library2, role="member")
    return uid


# --- the last guardian, and guardians who go away ---------------------------------

def test_the_last_guardian_cannot_be_removed(reader, member):
    with pytest.raises(guardians.LastGuardian):
        _tx(guardians.remove_guardian, reader, member, member)
    assert _guardian_ids(reader) == [member]


def test_a_guardian_can_remove_another_who_is_not_the_last(reader, member, member2):
    _tx(guardians.add_guardian, reader, member, member2)
    _tx(guardians.remove_guardian, reader, member, member2)
    assert _guardian_ids(reader) == [member]


def test_removing_someone_who_is_not_a_guardian_is_refused(reader, member, member2):
    with pytest.raises(guardians.NoSuchGuardian):
        _tx(guardians.remove_guardian, reader, member, member2)


def _orphan(reader_id):
    return [r["orphan"] for r in _ro(guardians.readers) if r["id"] == reader_id][0]


def test_a_guardian_removed_from_the_library_loses_the_row(reader, owner, member):
    assert _orphan(reader) is False
    _tx(membership.remove_member, 1, member)
    assert _guardian_ids(reader) == []
    assert _orphan(reader) is True


def test_leaving_another_library_removes_only_that_librarys_rows(
        owner, member, library2):
    with household.household_scope(None), get_db() as db:
        _add_member(db, owner, household_id=library2, role="owner")
        _add_member(db, member, household_id=library2, role="member")
    here = _create_reader("Mia", guardians=(member,))
    there = _create_reader("Leo", household_id=library2, guardians=(member,))
    # Scoped to library 1, as `libraries.leave_library` is for another library.
    _tx(membership.remove_member, library2, member, hid=1)
    assert _guardian_ids(there) == []
    assert _guardian_ids(here) == [member]


def test_a_deleted_guardian_loses_the_row(reader, member):
    with household.household_scope(None), get_db() as db:
        db.execute("DELETE FROM users WHERE id = ?", (member,))
    assert _guardian_ids(reader) == []
    assert _orphan(reader) is True


# --- orphans ----------------------------------------------------------------------

@pytest.fixture
def orphan(owner, member):
    rid = _create_reader("Mia", guardians=())
    return rid


def test_an_owner_can_adopt_an_orphan(orphan, owner):
    assert _tx(guardians.add_guardian, orphan, owner, owner) is True
    assert _guardian_ids(orphan) == [owner]
    assert _orphan(orphan) is False


def test_an_owner_can_delete_an_orphan(orphan, owner):
    _tx(guardians.delete_reader, orphan, owner)
    assert _user_row(orphan) is None


def test_a_member_cannot_delete_an_orphan(orphan, member):
    with pytest.raises(guardians.NotAllowed):
        _tx(guardians.delete_reader, orphan, member)
    assert _user_row(orphan) is not None


def test_an_owner_cannot_delete_a_reader_that_has_a_guardian(reader, owner):
    with pytest.raises(guardians.NotAllowed):
        _tx(guardians.delete_reader, reader, owner)
    assert _user_row(reader) is not None


def test_a_guardian_can_delete_their_reader(reader, member):
    _tx(guardians.delete_reader, reader, member)
    assert _user_row(reader) is None


def test_delete_reader_never_deletes_an_account(owner, member):
    """A full member has no guardian rows, so only `managed = 1` stops the
    owner's orphan path from deleting them."""
    with pytest.raises(guardians.NoSuchReader):
        _tx(guardians.delete_reader, member, owner)
    assert _user_row(member) is not None


# --- reading data -----------------------------------------------------------------

def _seed_history(user_id):
    with get_db() as db:
        item = _insert_item(db, title="Book", isbn="9780000000033")
        db.execute("INSERT INTO user_item_state (user_id, item_id, reading_status) "
                   "VALUES (?, ?, 'reading')", (user_id, item))
        read = db.execute("INSERT INTO user_reads (user_id, item_id, started_at) "
                          "VALUES (?, ?, '2026-01-01') RETURNING id",
                          (user_id, item)).fetchone()[0]
        db.execute("INSERT INTO reading_entries (read_id, entered_on, body) "
                   "VALUES (?, '2026-01-02', 'note')", (read,))
        db.execute("INSERT INTO user_up_next (user_id, item_id, position) VALUES (?, ?, 1)",
                   (user_id, item))
        db.execute("INSERT INTO user_settings (user_id, key, value) VALUES (?, 'k', 'v')",
                   (user_id,))
    return read


def _history(user_id):
    return {
        t: _raw(f"SELECT COUNT(*) FROM {t} WHERE user_id = ?", (user_id,))[0][0]
        for t in ("user_item_state", "user_reads", "user_up_next", "user_settings")
    } | {"reading_entries": _raw(
        "SELECT COUNT(*) FROM reading_entries e JOIN user_reads r ON r.id = e.read_id "
        "WHERE r.user_id = ?", (user_id,))[0][0]}


def test_promotion_keeps_the_id_and_history_and_ends_guardianship(reader, member):
    read = _seed_history(reader)
    tv = _user_row(reader)[4]
    new_hash = hash_password("a-real-password")
    _tx(guardians.promote, reader, member, " mia ", new_hash)
    username, password, _name, managed, token_version, _legacy = _user_row(reader)
    assert (username, password, managed, token_version) == ("mia", new_hash, 0, tv + 1)
    assert _raw("SELECT id FROM user_reads WHERE user_id = ?", (reader,)) == [(read,)]
    # One more setting: the promotion stores that shared reads keep counting.
    assert _history(reader) == {"user_item_state": 1, "user_reads": 1, "user_up_next": 1,
                                "user_settings": 2, "reading_entries": 1}
    assert _guardian_ids(reader) == []
    assert _raw("SELECT household_id, role FROM household_members WHERE user_id = ?",
                (reader,)) == [(1, "viewer")]
    # A promoted reader is an account now: the service no longer knows it.
    with pytest.raises(guardians.NoSuchReader):
        _tx(guardians.rename, reader, member, "Max")


@pytest.mark.parametrize("chosen, count, stored", [(None, 1, "1"), (False, 0, "0"),
                                                   (True, 1, "1")])
def test_promotion_keeps_the_count_of_shared_reads(reader, member, chosen, count, stored):
    with get_db() as db:
        item = _insert_item(db, title="Together", isbn=None)
        db.execute("INSERT INTO user_reads (user_id, item_id, ended_at, outcome, shared) "
                   "VALUES (?, ?, '2026-01-02', 'finished', 1)", (reader, item))
    with household.user_scope(reader):
        if chosen is not None:
            _tx(shared_reads.set_counts, chosen)
        assert _ro(finishes.books_in_year, 2026) == count
    _tx(guardians.promote, reader, member, "mia", HASH)
    with household.user_scope(reader):
        assert _ro(finishes.books_in_year, 2026) == count
    assert _ro(user_settings.raw, reader, shared_reads.KEY) == stored


def test_a_taken_username_writes_nothing(reader, member):
    before = _user_row(reader), _guardian_ids(reader)
    # Caught inside the block, so the connection commits what was written.
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        with pytest.raises(guardians.UsernameTaken):
            guardians.promote(db, reader, member, "MEM1", HASH)
    assert (_user_row(reader), _guardian_ids(reader)) == before
    assert _raw("SELECT key FROM user_settings WHERE user_id = ?", (reader,)) == []


def test_a_short_username_is_refused(reader, member):
    with pytest.raises(guardians.BadUsername):
        _tx(guardians.promote, reader, member, " m ", HASH)
    assert _user_row(reader)[3] == 1


def test_deleting_a_reader_removes_its_history(reader, member):
    _seed_history(reader)
    assert set(_history(reader).values()) == {1}
    _tx(guardians.delete_reader, reader, member)
    assert set(_history(reader).values()) == {0}


# --- listings and the acting reader -----------------------------------------------

def test_readers_lists_names_only(reader, member, member2, owner):
    _tx(guardians.add_guardian, reader, member, member2)
    orphan = _create_reader("Abe")
    rows = _ro(guardians.readers)
    assert [set(r) for r in rows] == [{"id", "name", "guardians", "orphan"}] * 2
    assert [(r["id"], r["name"], r["orphan"]) for r in rows] == [
        (orphan, "Abe", True), (reader, "Mia", False)]
    assert rows[1]["guardians"] == [
        {"id": member, "name": "Member One"}, {"id": member2, "name": "Member Two"}]


def test_guarded_by(reader, member, member2):
    other = _create_reader("Abe", guardians=(member2,))
    assert _ro(guardians.guarded_by, member) == [{"id": reader, "name": "Mia"}]
    assert _ro(guardians.guarded_by, member2) == [{"id": other, "name": "Abe"}]


def test_is_and_require_guardian(reader, member, owner):
    assert _ro(guardians.is_guardian, reader, member) is True
    assert _ro(guardians.is_guardian, reader, owner) is False
    assert _ro(guardians.require_guardian, reader, member) == {"id": reader, "name": "Mia"}
    with pytest.raises(guardians.NotAllowed):
        _ro(guardians.require_guardian, reader, owner)
    with pytest.raises(guardians.NoSuchReader):
        _ro(guardians.require_guardian, 999999, member)


def test_acting_reader_answers_only_for_a_guarded_reader(reader, member, member2, owner):
    other = _create_reader("Abe", guardians=(member2,))
    assert _ro(guardians.acting_reader, member, str(reader)) == {"id": reader, "name": "Mia"}
    assert _ro(guardians.acting_reader, member, str(other)) is None
    assert _ro(guardians.acting_reader, owner, str(reader)) is None
    assert _ro(guardians.acting_reader, member, str(member2)) is None


@pytest.mark.parametrize("raw", ["", "abc", "0", "-1", " 1", str(SQLITE_INT_MAX + 1), None])
def test_acting_reader_ignores_a_value_that_is_not_an_id(raw, reader, member):
    assert _ro(guardians.acting_reader, member, raw) is None


def test_acting_reader_ignores_a_promoted_reader(reader, member):
    with get_db() as db:
        # A stale row left behind would still not make an account a reader.
        db.execute("UPDATE users SET managed = 0 WHERE id = ?", (reader,))
    assert _guardian_ids(reader) == [member]
    assert _ro(guardians.acting_reader, member, str(reader)) is None


# --- another library --------------------------------------------------------------

def test_another_librarys_reader_answers_as_an_unknown_id(owner, member, member2, library2):
    """`member` guards a reader of library 2 and belongs to both libraries;
    from library 1 every function answers as for an id that does not exist."""
    with household.household_scope(None), get_db() as db:
        _add_member(db, owner, household_id=library2, role="owner")
        _add_member(db, member, household_id=library2, role="member")
        _add_member(db, member2, household_id=library2, role="member")
    there = _create_reader("Leo", household_id=library2, guardians=(member,))
    before = _user_row(there), _guardian_ids(there)

    assert _ro(guardians.readers) == []
    assert _ro(guardians.guarded_by, member) == []
    assert _ro(guardians.is_guardian, there, member) is False
    assert _ro(guardians.acting_reader, member, str(there)) is None
    with pytest.raises(guardians.NoSuchReader):
        _ro(guardians.require_guardian, there, member)
    for call in (
        lambda: _tx(guardians.add_guardian, there, member, member2),
        lambda: _tx(guardians.add_guardian, there, owner, owner),
        lambda: _tx(guardians.remove_guardian, there, member, member),
        lambda: _tx(guardians.rename, there, member, "Max"),
        lambda: _tx(guardians.promote, there, member, "leo", HASH),
        lambda: _tx(guardians.delete_reader, there, member),
    ):
        with pytest.raises(guardians.NoSuchReader):
            call()
    assert (_user_row(there), _guardian_ids(there)) == before
    # The same calls from its own library see it.
    assert _ro(guardians.acting_reader, member, str(there), hid=library2) == {
        "id": there, "name": "Leo"}


# --- the actor deleted mid-request (G209, G210) -----------------------------------

@pytest.mark.parametrize("call", [
    lambda db, r, a, o: guardians.create_reader(db, a, "Abe", HASH),
    lambda db, r, a, o: guardians.add_guardian(db, r, a, o),
    lambda db, r, a, o: guardians.remove_guardian(db, r, a, o),
    lambda db, r, a, o: guardians.rename(db, r, a, "Max"),
    lambda db, r, a, o: guardians.promote(db, r, a, "mia", HASH),
    lambda db, r, a, o: guardians.delete_reader(db, r, a),
], ids=["create", "add", "remove", "rename", "promote", "delete"])
def test_a_deleted_actor_answers_user_gone(call, reader, member, member2):
    """The route's gate admitted the actor; the row went before the write.
    The service answers `UserGone`, never a refusal (G210), and writes nothing."""
    _tx(guardians.add_guardian, reader, member, member2)
    before = _user_row(reader), _guardian_ids(reader)
    with household.household_scope(1), get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("DELETE FROM users WHERE id = ?", (member,))
        with pytest.raises(UserGone):
            call(db, reader, member, member2)
        db.rollback()
    assert (_user_row(reader), _guardian_ids(reader)) == before


def test_a_name_with_one_visible_character_is_taken(member):
    assert _tx(guardians.create_reader, member, "\u200bA\u200b", HASH)


@pytest.mark.parametrize("username,ok", [("u" * 64, True), ("u" * 65, False)])
def test_a_promoted_username_is_capped_at_64(reader, member, username, ok):
    if ok:
        _tx(guardians.promote, reader, member, username, HASH)
    else:
        with pytest.raises(guardians.BadUsername):
            _tx(guardians.promote, reader, member, username, HASH)
