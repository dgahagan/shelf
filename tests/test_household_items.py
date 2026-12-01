"""Items behind the household scope (Households 1a, T5; design §1, §2).

`items_live` and `copies_live` filter on the connection's household, so a
connection with no scope reads nothing. `insert_item` stamps the scope, and
every request-path `UPDATE`/`DELETE` on `items` carries the household
predicate (decision 4, applied to `items`).
"""

import pytest

from app import household
from app.database import get_db, init_db
from app.services import item_write
from tests.conftest import _create_user, _insert_item


@pytest.fixture
def h2(db):
    db.execute("INSERT INTO households (id, name) VALUES (2, 'Second')")
    db.commit()
    return 2


def _item_in(db, hid, title, isbn, **kw):
    item_id = _insert_item(db, title=title, isbn=isbn, household_id=hid, **kw)
    db.execute(
        "INSERT INTO item_copies (item_id, copy_number, is_primary) VALUES (?, 1, 1)",
        (item_id,),
    )
    return item_id


def _row(item_id):
    with household.household_scope(None), get_db() as db:
        r = db.execute("SELECT * FROM items WHERE id = ?", (item_id,)).fetchone()
    return dict(r)


@pytest.fixture
def h2_client(client, h2):
    """A signed-in admin whose only library is household 2."""
    from app.auth import create_token

    user = _create_user("second", "password123", "Second", "admin")
    with get_db() as db:
        db.execute("UPDATE household_members SET household_id = 2 WHERE user_id = ?", (user["id"],))
    client.cookies.set("access_token", create_token(
        user["id"], user["username"], user["role"], user["display_name"]))
    return client


# --- the views ---------------------------------------------------------------

def test_an_unscoped_connection_reads_no_items_or_copies(db):
    _item_in(db, 1, "Mine", "9789000300011")
    db.commit()
    with household.household_scope(None), get_db() as conn:
        assert conn.execute("SELECT COUNT(*) FROM items").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM items_live").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM copies_live").fetchone()[0] == 0


def test_a_scoped_connection_reads_only_its_households_items(db, h2):
    one = _item_in(db, 1, "One", "9789000300028")
    two = _item_in(db, 2, "Two", "9789000300035")
    db.commit()
    with household.household_scope(2), get_db() as conn:
        assert [r[0] for r in conn.execute("SELECT id FROM items_live")] == [two]
        assert [r[0] for r in conn.execute("SELECT item_id FROM copies_live")] == [two]
    with household.household_scope(1), get_db() as conn:
        assert [r[0] for r in conn.execute("SELECT id FROM items_live")] == [one]


# --- the insert funnel -------------------------------------------------------

def test_insert_item_stamps_the_connections_household(h2):
    with household.household_scope(2), get_db() as conn:
        item_id = item_write.insert_item(conn, title="Stamped")
    assert _row(item_id)["household_id"] == 2


def test_insert_item_with_no_scope_raises_and_writes_nothing():
    with household.household_scope(None), get_db() as conn:
        with pytest.raises(household.HouseholdScopeMissing):
            item_write.insert_item(conn, title="Nowhere")
        assert conn.execute("SELECT COUNT(*) FROM items").fetchone()[0] == 0


def test_a_caller_cannot_choose_the_household(db):
    with pytest.raises(ValueError):
        item_write.insert_item(db, title="Chosen", household_id=2)


def test_another_households_trashed_twin_is_not_a_collision(db, h2):
    isbn = "9789000300044"
    theirs = _item_in(db, 1, "Theirs", isbn)
    db.execute("UPDATE items SET deleted_at = datetime('now') WHERE id = ?", (theirs,))
    db.commit()
    before = _row(theirs)
    with household.household_scope(2), get_db() as conn:
        item_id = item_write.insert_item(conn, title="Mine", isbn=isbn)
        assert not item_write.was_restored(item_id)
    assert item_id != theirs
    assert _row(item_id)["household_id"] == 2
    assert _row(theirs) == before
    assert _row(theirs)["deleted_at"] is not None


# --- writes under another household's scope ---------------------------------

def test_the_funnels_change_nothing_in_another_household(db, h2):
    theirs = _item_in(db, 1, "Theirs", "9789000300059")
    trashed = _item_in(db, 1, "Trashed", "9789000300066")
    db.execute("UPDATE items SET deleted_at = datetime('now') WHERE id = ?", (trashed,))
    db.commit()
    before = (_row(theirs), _row(trashed))
    with household.household_scope(2), get_db() as conn:
        item_write.update_item_fields(conn, theirs, {"title": "Hijacked"})
        item_write.update_items_fields(conn, [theirs], {"notes": "x"})
        assert item_write.trash_item(conn, theirs) is False
        assert item_write.restore_item(conn, trashed) is False
    assert (_row(theirs), _row(trashed)) == before


def test_the_routes_change_nothing_in_another_household(db, h2_client):
    theirs = _item_in(db, 1, "Theirs", "9789000300073")
    trashed = _item_in(db, 1, "Trashed", "9789000300080")
    db.execute("UPDATE items SET deleted_at = datetime('now') WHERE id = ?", (trashed,))
    db.commit()
    before = (_row(theirs), _row(trashed))

    responses = [
        h2_client.delete(f"/api/items/{theirs}"),
        h2_client.post(f"/api/trash/items/{trashed}/restore", follow_redirects=False),
        h2_client.post("/api/items/bulk-update",
                       json={"item_ids": [theirs], "updates": {"series_name": "Hijacked"}}),
    ]
    # Each request got past auth as household 2's admin, so the write path ran.
    assert all(r.status_code not in (401, 403) for r in responses), [
        (r.request.url.path, r.status_code) for r in responses]

    assert (_row(theirs), _row(trashed)) == before


# --- the boot-time merge -----------------------------------------------------

def test_the_boot_merge_runs_under_each_rows_household(db, h2):
    """Triage R1: an unscoped boot connection, a twin with two primaries, an
    owned keeper, a scan_log row and a loan. Before the per-row scope,
    `reparent_children` read the views as empty and the one-primary index
    raised inside init_db()."""
    isbn = "9789000300097"
    twin = _item_in(db, 2, "The Book", isbn, owned=1)
    kid = _item_in(db, 2, "The Kids Book", isbn, media_type="kids_book")
    db.execute("INSERT INTO scan_log (isbn, result, item_id, household_id) VALUES (?, 'added', ?, 2)",
               (isbn, kid))
    borrower = db.execute(
        "INSERT INTO borrowers (name, household_id) VALUES ('Reader', 2) RETURNING id"
    ).fetchone()[0]
    db.execute("INSERT INTO checkouts (item_id, borrower_id) VALUES (?, ?)", (kid, borrower))
    db.commit()

    with household.household_scope(None):
        init_db()

    with household.household_scope(2), get_db() as conn:
        assert [r[0] for r in conn.execute("SELECT id FROM items_live")] == [twin]
        assert conn.execute(
            "SELECT COUNT(*) FROM copies_live WHERE item_id = ? AND is_primary = 1", (twin,)
        ).fetchone()[0] == 1
        assert conn.execute(
            "SELECT COUNT(*) FROM copies_live WHERE item_id = ?", (twin,)
        ).fetchone()[0] == 2
        assert conn.execute(
            "SELECT COUNT(*) FROM scan_log WHERE item_id = ?", (twin,)
        ).fetchone()[0] == 1
        assert conn.execute(
            "SELECT COUNT(*) FROM checkouts WHERE item_id = ?", (twin,)
        ).fetchone()[0] == 1


# --- the query plan ----------------------------------------------------------

def test_a_scoped_isbn_read_uses_the_per_household_key(db):
    """Households 1b (decision 14): the ISBN key now leads with household_id,
    so the scoped read searches it on all three columns."""
    plan = " ".join(r[3] for r in db.execute(
        "EXPLAIN QUERY PLAN SELECT id FROM items_live WHERE isbn = ? AND media_type = 'book'",
        ("9789000300110",)))
    assert "sqlite_autoindex_items_1 (household_id=? AND isbn=? AND media_type=?)" in plan, plan


def test_a_browse_read_keeps_its_ordered_index_once_analyzed(db):
    """With one household, household_id narrows nothing. The statistics
    init_db() gathers say so, and the title-ordered read scans its index
    rather than walking the household key and sorting."""
    db.executemany("INSERT INTO items (title, isbn) VALUES (?, ?)",
                   [(f"Title {i:04d}", f"97890009{i:05d}") for i in range(400)])
    db.commit()
    db.execute("ANALYZE")
    plan = " ".join(r[3] for r in db.execute(
        "EXPLAIN QUERY PLAN SELECT id FROM items_live ORDER BY title COLLATE NOCASE LIMIT 50"))
    assert "idx_items_title" in plan and "TEMP B-TREE" not in plan, plan


def test_init_db_gathers_planner_statistics(db):
    """G180: the boot runs ANALYZE after the migrations; the test above
    assumes statistics exist, and this is what makes that true in production."""
    assert db.execute("SELECT 1 FROM sqlite_master WHERE name = 'sqlite_stat1'").fetchone()
