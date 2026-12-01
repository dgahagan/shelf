"""The remaining tenant tables behind the household scope (Households 1a, T11; decision 4).

`valuation_history`, `audit_sessions` and `scan_log` carry `household_id`.
`authors` is a global row, visible through its view only where one of the
household's items uses it. `periodical_publications` is each household's own
(Households 1b).
"""

import pytest

from app import household
from app.database import get_db
from app.routers import items_common
from app.services import audits, author_index, periodical_records
from tests.conftest import _create_user, _insert_item


@pytest.fixture
def h2(db):
    db.execute("INSERT INTO households (id, name) VALUES (2, 'Second')")
    db.commit()
    return 2


@pytest.fixture
def h2_client(client, h2):
    from app.auth import create_token

    user = _create_user("second", "password123", "Second", "admin")
    with get_db() as db:
        db.execute("UPDATE household_members SET household_id = 2 WHERE user_id = ?", (user["id"],))
    client.cookies.set("access_token", create_token(
        user["id"], user["username"], user["role"], user["display_name"]))
    return client


def _raw(sql, params=()):
    with household.household_scope(None), get_db() as conn:
        return [tuple(r) for r in conn.execute(sql, params).fetchall()]


def _session(hid, name):
    with household.household_scope(hid), get_db() as db:
        return audits.create_session(db, scope="library", location_id=None)


# --- valuation history --------------------------------------------------------

def test_valuation_history_is_per_household(db, h2):
    for hid, total in ((1, 10.0), (2, 20.0)):
        db.execute(
            "INSERT INTO valuation_history (total_value, priced_count, household_id) VALUES (?, 1, ?)",
            (total, hid))
    db.commit()
    with household.household_scope(2), get_db() as conn:
        rows = conn.execute("SELECT total_value FROM valuation_history_live").fetchall()
    assert [r[0] for r in rows] == [20.0]


def test_the_stats_chart_reads_only_the_scoped_household(db, h2_client):
    for hid, total in ((1, 98765.0), (1, 87654.0), (2, 5.0), (2, 7.0)):
        db.execute(
            "INSERT INTO valuation_history (total_value, priced_count, household_id, created_at) "
            "VALUES (?, 1, ?, datetime('now', ?))", (total, hid, f"-{int(total) % 90 + 1} days"))
    db.commit()
    page = h2_client.get("/stats")
    assert page.status_code == 200
    assert "98765" not in page.text and "98,765" not in page.text
    assert "87654" not in page.text and "87,654" not in page.text


def test_a_valuation_snapshot_is_stamped_with_the_households_id(db, h2):
    from app.routers import valuation

    with household.household_scope(2):
        with get_db() as conn:
            _insert_item(conn, title="Owned", isbn="9780000000118", household_id=2,
                         estimated_value=9.0, owned=1)
        valuation._snapshot_valuation()
    assert _raw("SELECT household_id FROM valuation_history") == [(2,)]


# --- audits -------------------------------------------------------------------

def test_the_audit_list_and_report_show_only_the_scoped_household(db, h2):
    one = _session(1, "one")
    two = _session(2, "two")
    with household.household_scope(2), get_db() as conn:
        assert [s["id"] for s in audits.list_sessions(conn)] == [two]
        assert [s["id"] for s in audits.open_sessions(conn)] == [two]
        assert audits.get_session(conn, one) is None
        assert audits.get_session(conn, two) is not None


def test_the_audit_pages_are_per_household(db, h2_client):
    one = _session(1, "one")
    two = _session(2, "two")
    listing = h2_client.get("/audits")
    assert f"/audits/{two}" in listing.text
    assert f"/audits/{one}" not in listing.text
    report = h2_client.get(f"/audits/{two}")
    assert report.status_code == 200
    assert h2_client.get(f"/audits/{one}", follow_redirects=False).status_code in (303, 404)


def test_finishing_annotating_or_deleting_another_households_audit_changes_nothing(db, h2_client):
    one = _session(1, "one")
    before = _raw("SELECT * FROM audit_sessions WHERE id = ?", (one,))
    responses = [
        h2_client.post(f"/api/audits/{one}/finish"),
        h2_client.post(f"/api/audits/{one}/notes", data={"notes": "hijacked"}),
        h2_client.delete(f"/api/audits/{one}"),
    ]
    assert all(r.status_code not in (401, 403) for r in responses)
    assert _raw("SELECT * FROM audit_sessions WHERE id = ?", (one,)) == before


def test_the_audit_service_writes_refuse_a_foreign_id(db, h2):
    one = _session(1, "one")
    before = _raw("SELECT * FROM audit_sessions WHERE id = ?", (one,))
    with household.household_scope(2), get_db() as conn:
        assert audits.finish_session(conn, one) is False
        assert audits.set_notes(conn, one, "x") is False
        assert audits.delete_session(conn, one) is False
    assert _raw("SELECT * FROM audit_sessions WHERE id = ?", (one,)) == before


# --- scan log -----------------------------------------------------------------

def test_recent_scans_show_only_the_scoped_household(db, h2_client):
    for hid, isbn in ((1, "9780000000011"), (2, "9780000000022")):
        db.execute(
            "INSERT INTO scan_log (isbn, media_type, result, mode, household_id) "
            "VALUES (?, 'book', 'not_found', 'add', ?)", (isbn, hid))
    db.commit()
    page = h2_client.get("/api/recent-scans?mode=add")
    assert page.status_code == 200
    assert "9780000000022" in page.text
    assert "9780000000011" not in page.text


def test_a_logged_scan_is_stamped_and_the_prune_is_per_household(db, h2):
    import time

    for hid in (1, 2):
        db.execute(
            "INSERT INTO scan_log (isbn, media_type, result, mode, household_id, created_at) "
            "VALUES (?, 'book', 'added', 'add', ?, datetime('now', '-91 days'))",
            (f"old-{hid}", hid))
    db.commit()
    # Household 1 pruned a moment ago; household 2 never has.
    items_common._scan_log_pruned_at[1] = time.monotonic()
    with household.household_scope(2):
        items_common._log_scan("new-2", "book", "added")
    rows = dict(_raw("SELECT isbn, household_id FROM scan_log"))
    assert rows == {"old-1": 1, "new-2": 2}  # 2 pruned its own old row at once
    # Household 1 still waits on its own timer, whatever household 2 did.
    with household.household_scope(1):
        items_common._log_scan("new-1", "book", "added")
    assert dict(_raw("SELECT isbn, household_id FROM scan_log"))["old-1"] == 1


# --- authors ------------------------------------------------------------------

def test_an_author_only_household_1_uses_is_absent_under_scope_2(db, h2):
    one = _insert_item(db, title="One", isbn="9780000000033", authors="Ann Alpha", household_id=1)
    db.commit()
    # The write funnels index under the item's own household; so does this.
    with household.household_scope(1), get_db() as conn:
        author_index.reindex_item(conn, one, "Ann Alpha")
    aid = _raw("SELECT id FROM authors WHERE name = 'Ann Alpha'")[0][0]
    with household.household_scope(2), get_db() as conn:
        assert author_index.name_for(conn, aid) is None
        assert conn.execute("SELECT COUNT(*) FROM authors_live").fetchone()[0] == 0
    two = _insert_item(db, title="Two", isbn="9780000000044", authors="Ann Alpha", household_id=2)
    db.commit()
    with household.household_scope(2), get_db() as conn:
        author_index.reindex_item(conn, two, "Ann Alpha")
        assert author_index.name_for(conn, aid) == "Ann Alpha"
        assert [a[1] for a in author_index.authors_for(conn, two)] == ["Ann Alpha"]


def test_the_author_filter_chip_is_per_household(db, h2_client):
    one = _insert_item(db, title="One", isbn="9780000000055", authors="Bob Beta", household_id=1)
    db.commit()
    # The write funnels index under the item's own household; so does this.
    with household.household_scope(1), get_db() as conn:
        author_index.reindex_item(conn, one, "Bob Beta")
    aid = _raw("SELECT id FROM authors WHERE name = 'Bob Beta'")[0][0]
    page = h2_client.get(f"/browse?author={aid}")
    assert page.status_code == 200
    assert "Bob Beta" not in page.text


# --- periodicals --------------------------------------------------------------

def _publication(title, hid, isbn):
    with household.household_scope(hid), get_db() as conn:
        pid = periodical_records.upsert_publication(conn, title=title)
        item = _insert_item(conn, title=f"{title} 1", isbn=isbn, household_id=hid)
        periodical_records.link_issue(conn, item_id=item, publication_id=pid)
    return pid


def test_the_periodicals_list_shows_only_the_scoped_household(db, h2):
    one = _publication("Only One Monthly", 1, "9780000000066")
    two = _publication("Second Weekly", 2, "9780000000077")
    with household.household_scope(2), get_db() as conn:
        rows = conn.execute("SELECT id FROM periodical_publications_live").fetchall()
    assert [r[0] for r in rows] == [two]
    assert one != two


def test_a_publication_appears_once_a_household_2_item_links_to_it(db, h2):
    one = _publication("Shared Quarterly", 1, "9780000000088")
    with household.household_scope(2), get_db() as conn:
        assert conn.execute("SELECT COUNT(*) FROM periodical_publications_live").fetchone()[0] == 0
        item = _insert_item(conn, title="SQ 2", isbn="9780000000099", household_id=2)
        # Households 1b: publications are each household's own, so household 2
        # gets its own row rather than household 1's.
        pid = periodical_records.upsert_publication(conn, title="Shared Quarterly")
        assert pid != one
        periodical_records.link_issue(conn, item_id=item, publication_id=pid)
        assert conn.execute("SELECT COUNT(*) FROM periodical_publications_live").fetchone()[0] == 1
        # Household 1's row is not reachable from household 2.
        with pytest.raises(ValueError):
            periodical_records.link_issue(conn, item_id=item, publication_id=one)
