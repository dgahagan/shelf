"""Deleting an empty library: `membership.delete_household` (issue #292, T2).

Service level. Every call runs the way the route will: `household_scope(lib)`
enclosing `get_db()` (G174), `BEGIN IMMEDIATE` first (G18). Every seed is
committed on its own connection before the call (G48), and every "writes
nothing" pin compares a snapshot of every table, library 1's control rows
included.
"""

import inspect
import sqlite3

import pytest

import app.config
from app import household
from app.database import get_db
from app.services import membership
from tests.conftest import _add_member, _create_user, _insert_item

# Today's swept set (R3): every table with `household_id` and no foreign key
# on it, less `items`. A new tenant table is a deliberate edit here.
TODAY = [
    "audit_sessions", "borrow_requests", "borrowers", "fill_entries", "fill_sessions",
    "item_contents", "locations", "periodical_publications", "release_watches", "saved_searches",
    "scan_log", "series_meta", "series_tags", "share_links", "tags", "trip_items",
    "valuation_history", "wishlist_claims",
]

# Tables whose rows go with the `households` row by ON DELETE CASCADE.
CASCADED = ["household_members", "household_invites", "api_tokens", "reader_guardians"]


def _snapshot() -> dict[str, list[tuple]]:
    """Every row of every table, read physically on a plain connection."""
    conn = sqlite3.connect(str(app.config.DATABASE_PATH))
    try:
        names = [r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' "
            "AND substr(name, 1, 7) != 'sqlite_' ORDER BY name"
        )]
        return {n: sorted(conn.execute(f'SELECT * FROM "{n}"').fetchall(), key=repr)
                for n in names}
    finally:
        conn.close()


def _count(table: str, column: str, value: int) -> int:
    conn = sqlite3.connect(str(app.config.DATABASE_PATH))
    try:
        return conn.execute(
            f'SELECT COUNT(*) FROM "{table}" WHERE "{column}" = ?', (value,)
        ).fetchone()[0]
    finally:
        conn.close()


def _new_library(name="Doomed") -> int:
    with household.household_scope(None), get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        return membership.create_household(db, name)


def _delete(lib: int, *, scope: int | None = None) -> None:
    with household.household_scope(lib if scope is None else scope), get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        membership.delete_household(db, lib)


@pytest.fixture
def user():
    return _create_user("claimant", "password123", "Claimant", "editor")


def _seed_every_table(hid: int, item_id: int, user_id: int) -> None:
    """One row per swept table for `hid` (two in `locations`, the parent first)."""
    with household.household_scope(None), get_db() as db:
        parent = db.execute(
            "INSERT INTO locations (name, household_id) VALUES (?, ?)", (f"Room {hid}", hid)
        ).lastrowid
        db.execute(
            "INSERT INTO locations (name, parent_id, household_id) VALUES (?, ?, ?)",
            (f"Shelf {hid}", parent, hid),
        )
        db.execute(
            "INSERT INTO audit_sessions (scope, location_name, location_id, household_id) "
            "VALUES ('location', ?, ?, ?)", (f"Room {hid}", parent, hid),
        )
        db.execute(
            "INSERT INTO borrow_requests (household_id, item_id, requester_id) VALUES (?, ?, ?)",
            (hid, item_id, user_id),
        )
        db.execute("INSERT INTO borrowers (name, household_id) VALUES (?, ?)", (f"B{hid}", hid))
        session = db.execute(
            "INSERT INTO fill_sessions (household_id, name, location_id, location_name, "
            "started_by) VALUES (?, ?, ?, ?, ?) RETURNING id",
            (hid, f"Room {hid} fill", parent, f"Room {hid}", user_id),
        ).fetchone()[0]
        db.execute(
            "INSERT INTO fill_entries (household_id, session_id, request_key, barcode, "
            "location_id, location_name, result, scanned_by) "
            "VALUES (?, ?, ?, '0123456789012', ?, ?, 'deferred', ?)",
            (hid, session, f"req-{hid}", parent, f"Room {hid}", user_id),
        )
        db.execute(
            "INSERT INTO periodical_publications (title, household_id) VALUES (?, ?)",
            (f"Mag {hid}", hid),
        )
        db.execute(
            "INSERT INTO release_watches (series_name, household_id) VALUES (?, ?)",
            (f"Series {hid}", hid),
        )
        db.execute(
            "INSERT INTO saved_searches (household_id, user_id, name, query) "
            "VALUES (?, ?, 'Bedtime', 'q=moon&sort=newest')", (hid, user_id),
        )
        db.execute("INSERT INTO scan_log (result, household_id) VALUES ('added', ?)", (hid,))
        db.execute(
            "INSERT INTO series_meta (name, household_id) VALUES (?, ?)", (f"Series {hid}", hid)
        )
        db.execute(
            "INSERT INTO share_links (token, household_id) VALUES (?, ?)", (f"tok-{hid}", hid)
        )
        tag = db.execute("INSERT INTO tags (name, household_id) VALUES (?, ?) RETURNING id",
                         (f"tag{hid}", hid)).fetchone()[0]
        db.execute("INSERT INTO series_tags (household_id, series_name, tag_id) VALUES (?, ?, ?)",
                   (hid, f"Series {hid}", tag))
        db.execute(
            "INSERT INTO valuation_history (total_value, priced_count, household_id) "
            "VALUES (12.5, 1, ?)", (hid,),
        )
        db.execute(
            "INSERT INTO wishlist_claims (household_id, item_id, claimed_by) VALUES (?, ?, ?)",
            (hid, item_id, user_id),
        )
        db.execute(
            "INSERT INTO trip_items (item_id, household_id, packed) VALUES (?, ?, 1)", (item_id, hid),
        )
        db.execute(
            "INSERT INTO item_contents (household_id, item_id, position, title, search_text) "
            "VALUES (?, ?, 1, 'Article', ' article ')", (hid, item_id),
        )
        db.execute(
            "INSERT INTO household_invites (household_id, token_hash, role, expires_at) "
            "VALUES (?, ?, 'owner', datetime('now', '+7 days'))", (hid, f"hash-{hid}"),
        )
        db.execute(
            "INSERT INTO api_tokens (user_id, name, token_hash, prefix, household_id) "
            "VALUES (?, 'sync', ?, 'shf_', ?)", (user_id, f"api-{hid}", hid),
        )
        # A reader of its own per library, a raw users row with no membership
        # here, so the doomed library still holds no member (codex-R11).
        reader = db.execute(
            "INSERT INTO users (username, password, display_name, managed) "
            "VALUES (?, 'x', ?, 1) RETURNING id", (f"~reader-{hid}", f"Kid {hid}"),
        ).fetchone()[0]
        db.execute(
            "INSERT INTO reader_guardians (reader_id, guardian_id, household_id) "
            "VALUES (?, ?, ?)", (reader, user_id, hid),
        )


@pytest.fixture
def seeded(user):
    """Library 1 and a doomed library, each with a row in every swept table.

    Borrow requests and claims point at items; the doomed library may hold no
    item, so both libraries' rows point at library 1's items (one each, as a
    claim is unique per item).
    """
    lib = _new_library()
    with household.household_scope(None), get_db() as db:
        mine = _insert_item(db, title="Ours", isbn="9780000000026", household_id=1)
        theirs = _insert_item(db, title="Lent", isbn="9780000000033", household_id=1)
    _seed_every_table(1, mine, user["id"])
    _seed_every_table(lib, theirs, user["id"])
    return lib


def _assert_seeded(lib: int) -> None:
    for table in TODAY + ["household_invites", "api_tokens", "reader_guardians"]:
        assert _count(table, "household_id", lib) >= 1, table
    assert _count("locations", "household_id", lib) == 2


# --- the swept set ------------------------------------------------------------

def test_the_swept_set_is_todays_tables():
    with get_db() as db:
        assert membership.tenant_tables(db) == TODAY


# --- the sweep ------------------------------------------------------------------

def test_every_row_of_the_library_goes(seeded):
    lib = seeded
    _assert_seeded(lib)
    _delete(lib)
    for table in TODAY + CASCADED:
        assert _count(table, "household_id", lib) == 0, table
    assert _count("households", "id", lib) == 0


def test_library_ones_rows_are_untouched(seeded):
    lib = seeded
    before = _snapshot()
    _delete(lib)
    after = _snapshot()
    for table in TODAY + CASCADED:
        # Rows of library 1 (and every household other than `lib`), unchanged.
        cols = _columns(table)
        hid = cols.index("household_id")
        kept_before = [r for r in before[table] if r[hid] != lib]
        assert after[table] == kept_before, table
        assert kept_before, f"no control row in {table}"
    assert [r for r in after["households"] if r[0] == 1] == \
        [r for r in before["households"] if r[0] == 1]


def _columns(table: str) -> list[str]:
    conn = sqlite3.connect(str(app.config.DATABASE_PATH))
    try:
        return [r[1] for r in conn.execute(f'PRAGMA table_info("{table}")')]
    finally:
        conn.close()


def test_a_tenant_table_added_later_is_swept_with_no_edit():
    lib = _new_library()
    with household.household_scope(None), get_db() as db:
        db.execute(
            "CREATE TABLE census_extra (id INTEGER PRIMARY KEY, household_id INTEGER NOT NULL)"
        )
        db.execute("INSERT INTO census_extra (household_id) VALUES (?)", (lib,))
        db.execute("INSERT INTO census_extra (household_id) VALUES (1)")
    with get_db() as db:
        assert "census_extra" in membership.tenant_tables(db)
    _delete(lib)
    assert _snapshot()["census_extra"] == [(2, 1)]
    assert "census_extra" not in inspect.getsource(membership)


# --- refusals: each writes nothing ----------------------------------------------

def _refused(lib: int, exc: type, *, scope: int | None = None):
    before = _snapshot()
    with pytest.raises(exc) as caught:
        _delete(lib, scope=scope)
    assert _snapshot() == before
    return caught.value


def test_library_one_is_refused(seeded):
    _refused(1, membership.FirstLibrary)


def test_a_library_with_a_member_is_refused(seeded, user):
    lib = seeded
    with household.household_scope(None), get_db() as db:
        _add_member(db, user["id"], household_id=lib, role="viewer")
    err = _refused(lib, membership.HasMembers)
    assert err.household_name == "Doomed"


def test_a_library_with_a_live_item_is_refused(seeded):
    lib = seeded
    with household.household_scope(None), get_db() as db:
        _insert_item(db, title="Kept", isbn="9780000000040", household_id=lib)
    err = _refused(lib, membership.HasItems)
    assert err.household_name == "Doomed"


def test_a_library_whose_only_item_is_in_trash_is_refused(seeded):
    """Trash is restorable, so a trashed item is still the library's data —
    the probe reads physical `items`, which `items_live` would hide."""
    lib = seeded
    with household.household_scope(None), get_db() as db:
        _insert_item(db, title="Binned", isbn="9780000000040", household_id=lib,
                     deleted_at="2026-12-01 00:00:00")
    _refused(lib, membership.HasItems)


def test_an_unknown_library_is_refused(seeded):
    _refused(999, membership.NoSuchLibrary)


def test_a_connection_scoped_to_another_library_raises(seeded):
    lib = seeded
    err = _refused(lib, RuntimeError, scope=1)
    assert "household_scope" in str(err)
    _assert_seeded(lib)
