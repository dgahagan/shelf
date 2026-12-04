"""The per-connection household scope (Households 1a, T2; design §1).

`get_db()` copies `current_household` into a TEMP `_scope` table once, when
the connection opens. These tests pin that contract and the transaction
behaviour around it.
"""

import threading

import pytest

from app import household
from app.database import get_db


def _scope_rows(conn):
    return [r[0] for r in conn.execute("SELECT household_id FROM temp._scope")]


def test_a_connection_inside_a_scope_reads_that_household():
    with household.household_scope(7):
        with get_db() as conn:
            assert _scope_rows(conn) == [7]
            assert household.scope_id(conn) == 7


def test_a_connection_with_no_scope_reads_an_empty_table():
    with household.household_scope(None):
        with get_db() as conn:
            assert _scope_rows(conn) == []
            with pytest.raises(household.HouseholdScopeMissing):
                household.scope_id(conn)


def test_scope_missing_is_not_an_integrity_error():
    """The add paths read IntegrityError as a lost duplicate race (decision 3)."""
    import sqlite3

    assert not issubclass(household.HouseholdScopeMissing, sqlite3.Error)


def test_scopes_nest_and_restore_the_outer_value():
    assert household.current_household.get() == 1  # the suite's ambient value
    with household.household_scope(2):
        with household.household_scope(3):
            assert household.current_household.get() == 3
        assert household.current_household.get() == 2
    assert household.current_household.get() == 1


def test_a_scope_is_restored_after_an_exception():
    with pytest.raises(ValueError):
        with household.household_scope(5):
            raise ValueError("boom")
    assert household.current_household.get() == 1


def test_the_scope_is_fixed_when_the_connection_opens():
    """Decision 2: a later household_scope() does not reach an open connection."""
    with household.household_scope(4):
        with get_db() as conn:
            with household.household_scope(7):
                assert _scope_rows(conn) == [4]


def test_a_thread_started_without_a_context_copy_has_no_scope():
    seen = {}

    def run():
        with get_db() as conn:
            seen["rows"] = _scope_rows(conn)

    with household.household_scope(9):
        t = threading.Thread(target=run)
        t.start()
        t.join()
    assert seen["rows"] == []


def test_the_ambient_value_does_not_leak_between_tests_part_one():
    household.current_household.set(42)  # deliberately not reset (G13)


def test_the_ambient_value_does_not_leak_between_tests_part_two():
    assert household.current_household.get() == 1


def test_a_scoped_connection_can_still_take_the_write_lock():
    """Without the commit after the scope insert, the insert holds an implicit
    transaction open and BEGIN IMMEDIATE raises (triage R2 / codex-R1)."""
    with household.household_scope(3):
        with get_db() as conn:
            assert not conn.in_transaction
            conn.execute("BEGIN IMMEDIATE")
            conn.rollback()
            assert _scope_rows(conn) == [3]


def test_a_rollback_does_not_erase_the_scope():
    with household.household_scope(3):
        with get_db() as conn:
            conn.execute("INSERT INTO settings (key, value) VALUES ('scope-probe', 'x')")
            conn.rollback()
            assert _scope_rows(conn) == [3]


def test_vacuum_into_works_on_a_scoped_connection(tmp_path):
    with household.household_scope(3):
        with get_db() as conn:
            conn.execute("VACUUM INTO ?", (str(tmp_path / "copy.db"),))
    assert (tmp_path / "copy.db").exists()


def test_set_scope_changes_the_scope_inside_an_open_transaction():
    with household.household_scope(None):
        with get_db() as conn:
            conn.execute("BEGIN IMMEDIATE")
            household.set_scope(conn, 6)
            assert conn.in_transaction
            assert household.scope_id(conn) == 6
            household.set_scope(conn, 8)
            assert _scope_rows(conn) == [8]
            assert conn.in_transaction
            conn.rollback()


def test_all_household_ids_lists_every_household(db):
    db.execute("INSERT INTO households (id, name) VALUES (2, 'Second')")
    assert household.all_household_ids(db) == [1, 2]


# --- The user rides in the scope (Households 2b, T1; plan D2) ---------------


def _user_rows(conn):
    return [r[0] for r in conn.execute("SELECT user_id FROM temp._scope")]


def test_a_connection_inside_a_user_scope_carries_that_user():
    with household.household_scope(1), household.user_scope(7):
        with get_db() as conn:
            assert _user_rows(conn) == [7]
            assert household.scope_user(conn) == 7
            assert conn.execute(f"SELECT {household.SCOPE_USER_SQL}").fetchone()[0] == 7


def test_a_household_with_no_user_has_a_null_user():
    with household.household_scope(1), household.user_scope(None):
        with get_db() as conn:
            assert _scope_rows(conn) == [1]
            assert _user_rows(conn) == [None]
            assert household.scope_user(conn) is None


def test_no_household_means_no_row_even_with_a_user():
    with household.household_scope(None), household.user_scope(7):
        with get_db() as conn:
            assert conn.execute("SELECT COUNT(*) FROM temp._scope").fetchone()[0] == 0
            assert household.scope_user(conn) is None


def test_set_scope_leaves_the_user_null():
    with household.household_scope(None), household.user_scope(7):
        with get_db() as conn:
            conn.execute("BEGIN IMMEDIATE")
            household.set_scope(conn, 6)
            assert _scope_rows(conn) == [6]
            assert _user_rows(conn) == [None]
            conn.rollback()


def test_a_thread_started_without_a_context_copy_has_no_user():
    seen = {}

    def run():
        with get_db() as conn:
            seen["rows"] = conn.execute(
                "SELECT household_id, user_id FROM temp._scope"
            ).fetchall()

    with household.household_scope(9), household.user_scope(7):
        t = threading.Thread(target=run)
        t.start()
        t.join()
    assert seen["rows"] == []


def test_a_user_scope_entered_after_the_connection_opened_does_not_reach_it():
    with household.household_scope(4), household.user_scope(3):
        with get_db() as conn:
            with household.user_scope(7):
                assert _user_rows(conn) == [3]


def test_user_scopes_nest_and_restore():
    assert household.current_user.get() is None  # the suite sets no default user
    with household.user_scope(2):
        with household.user_scope(3):
            assert household.current_user.get() == 3
        assert household.current_user.get() == 2
    assert household.current_user.get() is None


def test_the_ambient_user_does_not_leak_between_tests_part_one():
    household.current_user.set(42)  # deliberately not reset (G13)


def test_the_ambient_user_does_not_leak_between_tests_part_two():
    assert household.current_user.get() is None


def test_user_scope_missing_is_not_an_integrity_error():
    import sqlite3

    assert not issubclass(household.UserScopeMissing, sqlite3.Error)


def test_the_personal_columns_are_declared_once():
    assert household.PERSONAL_ITEM_COLUMNS == (
        "reading_status", "date_started", "date_finished", "hardcover_user_book_id",
        "rating",
    )
