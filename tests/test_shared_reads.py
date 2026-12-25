"""Whether a shared read counts for its reader (app/services/shared_reads.py).

The rows are real ones on purpose: the setting is text and `users.managed` is
an integer, so only a stored value shows whether the comparison is cast.
What the counts do with the rule is pinned in tests/test_finishes.py.
"""
import pytest

from app import household
from app.database import get_db
from app.services import shared_reads, user_settings
from app.services.shared_reads import KEY
from tests.conftest import _create_reader, _create_user, _insert_item


@pytest.fixture
def adult():
    return _create_user("adult", "password123", "Adult", "editor")["id"]


@pytest.fixture
def child(adult):
    return _create_reader("Mia", guardians=(adult,))


def _as(user_id, fn, *args):
    """`fn(db, ...)` on a committed connection of this reader."""
    with household.household_scope(1), household.user_scope(user_id), get_db() as db:
        return fn(db, *args)


def _stored(user_id):
    return _as(user_id, user_settings.raw, user_id, KEY)


def _seed_read(user_id, item_id, shared, outcome="finished"):
    with get_db() as db:
        db.execute("INSERT INTO user_reads (user_id, item_id, ended_at, outcome, shared) "
                   "VALUES (?, ?, '2025-03-01', ?, ?)", (user_id, item_id, outcome, shared))


def _book(title="Book"):
    with get_db() as db:
        return _insert_item(db, title=title, isbn=None)


def _counted(db):
    """`(user_id, shared)` of every read the rule lets count, whoever's it is."""
    return {tuple(r) for r in db.execute(
        "SELECT r.user_id, r.shared FROM user_reads r "
        f"WHERE {shared_reads.counts_sql('r')}")}


def test_a_managed_reader_counts_them_and_an_adult_does_not(adult, child):
    assert _as(child, shared_reads.counts) is True
    assert _as(adult, shared_reads.counts) is False
    assert (_stored(child), _stored(adult)) == ("", "")


def test_the_setting_turns_either_round(adult, child):
    _as(child, shared_reads.set_counts, False)
    _as(adult, shared_reads.set_counts, True)
    assert (_stored(child), _stored(adult)) == ("0", "1")
    assert _as(child, shared_reads.counts) is False
    assert _as(adult, shared_reads.counts) is True

    _as(child, shared_reads.set_counts, True)
    _as(adult, shared_reads.set_counts, False)
    assert _as(child, shared_reads.counts) is True
    assert _as(adult, shared_reads.counts) is False


def test_each_reads_own_reader_decides(adult, child):
    """The condition follows the read's user, not the user in scope."""
    item = _book()
    for user_id in (adult, child):
        _seed_read(user_id, item, 1)
        _seed_read(user_id, item, 0)
    ordinary = {(adult, 0), (child, 0)}
    for scope in (adult, child, None):
        assert _as(scope, _counted) == ordinary | {(child, 1)}

    _as(child, shared_reads.set_counts, False)
    _as(adult, shared_reads.set_counts, True)
    for scope in (adult, child, None):
        assert _as(scope, _counted) == ordinary | {(adult, 1)}


def test_no_reader_in_scope_counts_nothing(adult):
    _as(adult, shared_reads.set_counts, True)
    _seed_read(adult, _book(), 1)
    assert _as(None, shared_reads.counts) is False
    assert _as(None, shared_reads.any_shared) is False


def test_any_shared_is_the_readers_own_and_on_a_live_item(adult, child):
    item = _book()
    _seed_read(adult, item, 0)
    _seed_read(child, item, 1)
    assert _as(adult, shared_reads.any_shared) is False
    assert _as(child, shared_reads.any_shared) is True
    with get_db() as db:
        db.execute("UPDATE items SET deleted_at = datetime('now') WHERE id = ?", (item,))
    assert _as(child, shared_reads.any_shared) is False


@pytest.mark.parametrize("chosen, kept", [(None, "1"), (False, "0"), (True, "1")])
def test_keep_counting_stores_yes_only_where_nothing_was_chosen(adult, child, chosen, kept):
    if chosen is not None:
        _as(child, shared_reads.set_counts, chosen)
    _as(adult, shared_reads.keep_counting, child)
    assert _stored(child) == kept
    assert _stored(adult) == ""
