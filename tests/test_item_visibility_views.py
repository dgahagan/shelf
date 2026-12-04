"""The visibility rule in the live views (row 14d, impl plan T2, R5, R10).

`items_live`, `copies_live`, `checkouts_live` and `authors_live` each take
`household.visible_sql`: a `private` item, and its copies, loans and
only-private authors, appear only where `_scope.sees_private` is 1.

The seed is one `household` item and one `private` item in library 1, each
with a copy, a loan and an author no other item uses, plus an author shared
by both, a trashed private item, and a private item in library 2. Every read
opens its connection through `get_db()` *inside* the context it means (G174).
"""

import sqlite3
from contextlib import contextmanager, nullcontext

import pytest

import app.config as config
import app.database as database
from app import household
from app.database import get_db, init_db
from tests.conftest import _create_user, _insert_borrower, _insert_item
from tests.legacy_v78 import build_v78

_SEES = ("owner", "member", "no-user")
_BLIND = ("viewer", "public")


def _author(db, item_id, name, position=1):
    author_id = db.execute(
        "INSERT INTO authors (name, name_key) VALUES (?, ?) "
        "ON CONFLICT(name_key) DO UPDATE SET name = name RETURNING id",
        (name, name.lower()),
    ).fetchone()[0]
    db.execute(
        "INSERT INTO item_authors (item_id, author_id, position) VALUES (?, ?, ?)",
        (item_id, author_id, position),
    )
    return author_id


def _copy(db, item_id):
    return db.execute(
        "INSERT INTO item_copies (item_id, copy_number, is_primary) VALUES (?, 1, 1)",
        (item_id,),
    ).lastrowid


def _loan(db, item_id, borrower_id):
    return db.execute(
        "INSERT INTO checkouts (item_id, borrower_id) VALUES (?, ?)", (item_id, borrower_id)
    ).lastrowid


@pytest.fixture
def seed():
    """Users of every role in library 1, and the items the module docstring names."""
    users = {
        "owner": _create_user("owner", "password123", "Owner", "admin")["id"],
        "member": _create_user("member", "password123", "Member", "editor")["id"],
        "viewer": _create_user("viewer", "password123", "Viewer", "viewer")["id"],
    }
    with get_db() as db:
        db.execute("INSERT INTO households (id, name) VALUES (2, 'Second')")
        borrower = _insert_borrower(db)
        shown = _insert_item(db, title="Shown", isbn="9780000000101")
        hidden = _insert_item(db, title="Hidden", isbn="9780000000202", visibility="private")
        trashed = _insert_item(db, title="Trashed", isbn="9780000000303", visibility="private",
                               deleted_at="2026-12-01T00:00:00")
        elsewhere = _insert_item(db, title="Elsewhere", isbn="9780000000404",
                                 visibility="private", household_id=2)
        ids = {
            "shown": shown, "hidden": hidden, "trashed": trashed, "elsewhere": elsewhere,
            "shown_copy": _copy(db, shown), "hidden_copy": _copy(db, hidden),
            "shown_loan": _loan(db, shown, borrower), "hidden_loan": _loan(db, hidden, borrower),
            "shown_author": _author(db, shown, "Shown Author"),
            "hidden_author": _author(db, hidden, "Hidden Author"),
            "shared_author": _author(db, shown, "Shared Author", 2),
        }
        _author(db, hidden, "Shared Author", 2)
    return users, ids


@contextmanager
def _context(name, users):
    """Enter the ambient context `name` for library 1."""
    user = users.get(name)
    with household.household_scope(1), household.user_scope(user), (
        household.public_scope() if name == "public" else nullcontext()
    ):
        yield


def _ids(sql, name, users):
    with _context(name, users), get_db() as conn:
        return {row[0] for row in conn.execute(sql)}


_VIEWS = {
    "items_live": ("SELECT id FROM items_live", "shown", "hidden"),
    "copies_live": ("SELECT id FROM copies_live", "shown_copy", "hidden_copy"),
    "checkouts_live": ("SELECT id FROM checkouts_live", "shown_loan", "hidden_loan"),
    "authors_live": ("SELECT id FROM authors_live", "shown_author", "hidden_author"),
}


@pytest.mark.parametrize("view", sorted(_VIEWS))
@pytest.mark.parametrize("context", _SEES + _BLIND)
def test_each_view_shows_a_private_row_only_where_the_connection_sees_private(seed, view, context):
    users, ids = seed
    sql, shown, hidden = _VIEWS[view]
    rows = _ids(sql, context, users)
    assert ids[shown] in rows, "a household row must appear in every context"
    if context in _SEES:
        assert ids[hidden] in rows
    else:
        assert ids[hidden] not in rows


@pytest.mark.parametrize("context", _SEES + _BLIND)
def test_an_author_shared_with_a_visible_item_stays_visible(seed, context):
    users, ids = seed
    assert ids["shared_author"] in _ids("SELECT id FROM authors_live", context, users)


def test_another_librarys_private_item_stays_hidden_from_this_owner(seed):
    users, ids = seed
    assert ids["elsewhere"] not in _ids("SELECT id FROM items_live", "owner", users)


def test_a_trashed_private_item_stays_out_of_items_live_for_the_owner(seed):
    users, ids = seed
    assert ids["trashed"] not in _ids("SELECT id FROM items_live", "owner", users)


# --- R10: both items_live bodies name `visibility`; a pre-89 upgrade boots --


def test_a_pre_89_database_upgrades_and_its_views_then_apply_the_rule(tmp_path, monkeypatch):
    """The boot connection's views name a column migration 89 has not added
    yet. Nothing reads them before the rebuild, so the upgrade must succeed."""
    path = tmp_path / "v78.db"
    conn = build_v78(path)
    assert "visibility" not in {r[1] for r in conn.execute("PRAGMA table_info(items)")}
    conn.execute("INSERT INTO items (title, isbn, media_type) VALUES ('Old', '9780000000505', 'book')")
    conn.commit()
    conn.close()
    monkeypatch.setattr(config, "DATABASE_PATH", path)
    monkeypatch.setattr(database, "DATABASE_PATH", path)

    init_db()

    viewer = _create_user("viewer", "password123", "Viewer", "viewer")["id"]
    raw = sqlite3.connect(path)
    raw.execute("UPDATE items SET visibility = 'private' WHERE title = 'Old'")
    item_id = raw.execute("SELECT id FROM items WHERE title = 'Old'").fetchone()[0]
    raw.commit()
    raw.close()
    with household.household_scope(1), household.user_scope(viewer), get_db() as db:
        assert db.execute("SELECT COUNT(*) FROM items_live").fetchone()[0] == 0
    with household.household_scope(1), household.user_scope(None), get_db() as db:
        assert [r[0] for r in db.execute("SELECT id FROM items_live")] == [item_id]
