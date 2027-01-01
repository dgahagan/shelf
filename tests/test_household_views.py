"""The sixteen direct tenant views `get_db()` creates (Households 1a, T6).

Each reads nothing with no scope and only its household's rows under one.
New views filter on household only, never on `deleted_at` (decision 10).
"""

import pytest

from app import household
from app.database import get_db

DIRECT = (
    "locations", "tags", "borrowers", "series_meta", "share_links",
    "release_watches", "audit_sessions", "valuation_history", "scan_log",
    "periodical_publications", "borrow_requests", "fill_sessions",
    "fill_entries", "reader_guardians", "trip_items", "series_tags",
    "item_contents",
)


def _seed_row(conn, table, hid, n):
    """One row per (table, household), filling the NOT NULL columns."""
    values = {"household_id": hid}
    for col in conn.execute(f"PRAGMA table_info({table})"):
        name, ctype, notnull, default, pk = col[1], col[2].upper(), col[3], col[4], col[5]
        if name in values or pk or not notnull or default is not None:
            continue
        values[name] = n if ("INT" in ctype or "REAL" in ctype) else f"{table}-{hid}-{n}"
    if table == "audit_sessions":
        values["scope"] = "library"
    if table == "series_meta":
        values["name"] = f"series-{hid}-{n}"
    if table == "borrow_requests":
        # Two NOT NULL references, and get_db() enforces foreign keys.
        values["item_id"] = conn.execute(
            "INSERT INTO items (title, household_id) VALUES (?, ?) RETURNING id",
            (f"Requested {hid}-{n}", hid),
        ).fetchone()[0]
        values["requester_id"] = conn.execute(
            "INSERT INTO users (username, password, display_name, role)"
            " VALUES (?, 'x', ?, 'viewer') RETURNING id",
            (f"asker-{hid}-{n}", f"asker-{hid}-{n}"),
        ).fetchone()[0]
    if table == "fill_entries":
        # A real session of the same household: get_db() enforces foreign keys.
        values["result"] = "deferred"
        values["session_id"] = conn.execute(
            "INSERT INTO fill_sessions (household_id, name, location_name)"
            " VALUES (?, ?, 'Shelf') RETURNING id",
            (hid, f"fill-{hid}-{n}"),
        ).fetchone()[0]
    if table == "series_tags":
        # The loop skips the key columns, and tag_id is a foreign key.
        values["series_name"] = f"series-{hid}-{n}"
        values["tag_id"] = conn.execute(
            "INSERT INTO tags (name, household_id) VALUES (?, ?) RETURNING id",
            (f"series-tag-{hid}-{n}", hid),
        ).fetchone()[0]
    if table == "trip_items":
        # The key is the item, which the loop skips as a key column.
        values["item_id"] = conn.execute(
            "INSERT INTO items (title, household_id) VALUES (?, ?) RETURNING id",
            (f"Packed {hid}-{n}", hid),
        ).fetchone()[0]
    if table == "item_contents":
        values["item_id"] = conn.execute(
            "INSERT INTO items (title, household_id) VALUES (?, ?) RETURNING id",
            (f"Issue {hid}-{n}", hid),
        ).fetchone()[0]
    if table == "reader_guardians":
        # Both key columns are users ids, which the loop above skips as key
        # columns, and get_db() enforces foreign keys: seed two users.
        for column in ("reader_id", "guardian_id"):
            values[column] = conn.execute(
                "INSERT INTO users (username, password, role) VALUES (?, 'x', 'viewer')"
                " RETURNING id",
                (f"{column}-{hid}-{n}",),
            ).fetchone()[0]
    cols = ", ".join(values)
    conn.execute(
        f"INSERT INTO {table} ({cols}) VALUES ({', '.join('?' for _ in values)})",
        tuple(values.values()),
    )


@pytest.fixture
def seeded():
    with household.household_scope(None), get_db() as conn:
        conn.execute("INSERT INTO households (id, name) VALUES (2, 'Second')")
        for i, table in enumerate(DIRECT):
            _seed_row(conn, table, 1, 10 + i)
            _seed_row(conn, table, 2, 20 + i)


@pytest.mark.parametrize("table", DIRECT)
def test_a_direct_view_fails_closed_and_filters(seeded, table):
    view = f"{table}_live"
    with household.household_scope(None), get_db() as conn:
        assert conn.execute(f"SELECT COUNT(*) FROM {view}").fetchone()[0] == 0
    for hid in (1, 2):
        with household.household_scope(hid), get_db() as conn:
            got = {r[0] for r in conn.execute(f"SELECT household_id FROM {view}")}
            assert got == {hid}, (table, hid)


def _item(conn, hid, title, isbn):
    return conn.execute(
        "INSERT INTO items (title, isbn, household_id) VALUES (?, ?, ?) RETURNING id",
        (title, isbn, hid),
    ).fetchone()[0]


def test_checkouts_follow_their_items_household_including_trashed():
    with household.household_scope(None), get_db() as conn:
        conn.execute("INSERT INTO households (id, name) VALUES (2, 'Second')")
        a = _item(conn, 1, "One", "9789000400018")
        b = _item(conn, 2, "Two", "9789000400025")
        conn.execute("UPDATE items SET deleted_at = datetime('now') WHERE id = ?", (a,))
        bor = conn.execute("INSERT INTO borrowers (name) VALUES ('R') RETURNING id").fetchone()[0]
        for item in (a, b):
            conn.execute("INSERT INTO checkouts (item_id, borrower_id) VALUES (?, ?)", (item, bor))
    with household.household_scope(None), get_db() as conn:
        assert conn.execute("SELECT COUNT(*) FROM checkouts_live").fetchone()[0] == 0
    with household.household_scope(1), get_db() as conn:
        # A loan of a trashed item is still a loan (decision 10).
        assert [r[0] for r in conn.execute("SELECT item_id FROM checkouts_live")] == [a]
    with household.household_scope(2), get_db() as conn:
        assert [r[0] for r in conn.execute("SELECT item_id FROM checkouts_live")] == [b]


def test_authors_follow_the_items_that_use_them():
    with household.household_scope(None), get_db() as conn:
        conn.execute("INSERT INTO households (id, name) VALUES (2, 'Second')")
        a = _item(conn, 1, "One", "9789000400032")
        b = _item(conn, 2, "Two", "9789000400049")
        auth = {}
        for name in ("Shared", "Only One", "Unlinked"):
            auth[name] = conn.execute(
                "INSERT INTO authors (name, name_key) VALUES (?, ?) RETURNING id",
                (name, name.lower()),
            ).fetchone()[0]
        conn.execute("INSERT INTO item_authors (item_id, author_id, position) VALUES (?, ?, 0)", (a, auth["Shared"]))
        conn.execute("INSERT INTO item_authors (item_id, author_id, position) VALUES (?, ?, 1)", (a, auth["Only One"]))
        conn.execute("INSERT INTO item_authors (item_id, author_id, position) VALUES (?, ?, 0)", (b, auth["Shared"]))
    with household.household_scope(None), get_db() as conn:
        assert conn.execute("SELECT COUNT(*) FROM authors_live").fetchone()[0] == 0
    with household.household_scope(2), get_db() as conn:
        assert {r[0] for r in conn.execute("SELECT name FROM authors_live")} == {"Shared"}
    with household.household_scope(1), get_db() as conn:
        assert {r[0] for r in conn.execute("SELECT name FROM authors_live")} == {"Shared", "Only One"}


def test_the_settings_share_list_shows_only_its_households_links(admin_client, db):
    admin_client.post("/api/share", data={"scope": "collection", "label": "mine"})
    db.execute("INSERT INTO households (id, name) VALUES (2, 'Second')")
    db.execute(
        "INSERT INTO share_links (token, scope, label, household_id) "
        "VALUES ('their-token-xyz', 'collection', 'theirs', 2)"
    )
    db.commit()
    page = admin_client.get("/settings").text
    assert "their-token-xyz" not in page
