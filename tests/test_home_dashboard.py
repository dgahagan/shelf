"""Tests for the presentation-neutral Home dashboard summary."""

import pytest

from app import household
from app.database import get_db
from app.services import home_dashboard, journal
from app.services.item_write import insert_item, trash_item
from tests.conftest import _create_user, _insert_item, _write_state
from tests.test_features_gate import off


def test_empty_library_summary_is_zeroed(db):
    summary = home_dashboard.dashboard_summary(db)
    assert summary["total_count"] == 0
    assert summary["owned_count"] == 0
    assert summary["wishlist_count"] == 0
    assert summary["lent_out_count"] == 0
    assert summary["missing_cover_count"] == 0
    assert summary["media_types"] == []
    assert summary["recent_items"] == []


def test_summary_counts_owned_wishlist_and_missing_covers(db):
    insert_item(db, title="Owned Book", media_type="book", owned=1, cover_path="covers/1.jpg")
    insert_item(db, title="Wishlist Book", media_type="book", owned=0, wishlisted=True)
    insert_item(db, title="Disc", media_type="dvd", owned=1)

    summary = home_dashboard.dashboard_summary(db)
    assert summary["total_count"] == 3
    assert summary["owned_count"] == 2
    assert summary["wishlist_count"] == 1
    assert summary["missing_cover_count"] == 2


def test_media_type_breakdown_is_data_driven(db):
    insert_item(db, title="Book A", media_type="book", owned=1)
    insert_item(db, title="Book B", media_type="book", owned=0, wishlisted=True)
    insert_item(db, title="DVD", media_type="dvd", owned=1)

    breakdown = home_dashboard.dashboard_summary(db)["media_types"]
    assert breakdown == [
        {"media_type": "book", "item_count": 2, "owned_count": 1, "wishlist_count": 1},
        {"media_type": "dvd", "item_count": 1, "owned_count": 1, "wishlist_count": 0},
    ]


def test_lent_out_counts_items_not_checkout_rows(db):
    item_id = insert_item(db, title="Borrowed", media_type="book")
    borrower_id = db.execute(
        "INSERT INTO borrowers (name) VALUES ('Alice') RETURNING id"
    ).fetchone()["id"]
    db.execute(
        "INSERT INTO checkouts (item_id, borrower_id) VALUES (?, ?)",
        (item_id, borrower_id),
    )
    db.execute(
        "INSERT INTO checkouts (item_id, borrower_id, checked_in) "
        "VALUES (?, ?, datetime('now'))",
        (item_id, borrower_id),
    )

    assert home_dashboard.dashboard_summary(db)["lent_out_count"] == 1


def test_recent_items_have_deterministic_id_tiebreak(db):
    first = insert_item(db, title="First", media_type="book")
    second = insert_item(db, title="Second", media_type="dvd")
    db.execute(
        "UPDATE items SET created_at = '2026-01-01 12:00:00' WHERE id IN (?, ?)",
        (first, second),
    )

    recent = home_dashboard.dashboard_summary(db, recent_limit=2)["recent_items"]
    assert [row["id"] for row in recent] == [second, first]


def test_recent_limit_is_bounded(db):
    for number in range(60):
        insert_item(db, title=f"Item {number}", media_type="book")

    assert len(home_dashboard.dashboard_summary(db, recent_limit=500)["recent_items"]) == 50
    assert home_dashboard.dashboard_summary(db, recent_limit=-1)["recent_items"] == []


def test_a_dismissed_item_is_not_counted_as_missing_a_cover(db):
    """Home's tile and Settings' figure must be the same number.

    Before the cover review queue they always agreed. Once a reviewer can mark
    an item "not available", a tile that still counted it would show a
    different number from Settings for what reads as the same thing — and the
    tile is not a link, so nobody could drill in to find out why.
    """
    insert_item(db, title="Still Needs One", media_type="book")
    dismissed = insert_item(db, title="No Cover Exists", media_type="book")
    db.execute("UPDATE items SET cover_review_dismissed = 1 WHERE id = ?",
               (dismissed,))

    assert home_dashboard.dashboard_summary(db)["missing_cover_count"] == 1


# --- In progress / Up next strips (issue #143) --------------------------------
#
# `items_live` reads the scope user's `user_item_state` row (G187), so each
# test seeds state for a named user and reads the summary inside
# `household.user_scope(<uid>)`. A bare `db` fixture has no user in scope.

@pytest.fixture
def alice():
    return _create_user("alice", "password123", "Alice", "editor")


def _summary_as(user_id, **kwargs):
    with household.user_scope(user_id):
        with get_db() as conn:
            return home_dashboard.dashboard_summary(conn, **kwargs)


def _ids(rows):
    return [row["id"] for row in rows]


def test_strips_show_only_the_scope_users_reading_and_want_to_read_rows(alice):
    with get_db() as conn:
        reading = _insert_item(conn, title="Reading", isbn=None)
        wanted = _insert_item(conn, title="Wanted", isbn=None)
        done = _insert_item(conn, title="Done", isbn=None)
        _insert_item(conn, title="No status", isbn=None)
        _write_state(conn, alice["id"], reading, {"reading_status": "reading"})
        _write_state(conn, alice["id"], wanted, {"reading_status": "want_to_read"})
        _write_state(conn, alice["id"], done, {"reading_status": "read"})

    summary = _summary_as(alice["id"])
    assert _ids(summary["in_progress_items"]) == [reading]
    assert _ids(summary["want_to_items"]) == [wanted]
    assert summary["in_progress_items"][0]["reading_status"] == "reading"
    assert summary["want_to_items"][0]["reading_status"] == "want_to_read"
    strip_keys = {
        "id", "title", "authors", "media_type", "cover_path", "owned",
        "created_at", "wishlisted", "reading_status", "page_count", "duration_mins",
    }
    # The journal (on by default) adds its two keys to In progress only (T9).
    assert set(summary["in_progress_items"][0]) == strip_keys | {"progress", "journal_units"}
    assert set(summary["want_to_items"][0]) == strip_keys


def test_a_household_co_members_status_never_appears(alice):
    bob = _create_user("bob", "password123", "Bob", "viewer")
    with get_db() as conn:
        bobs_reading = _insert_item(conn, title="Bob reads", isbn=None)
        bobs_wanted = _insert_item(conn, title="Bob wants", isbn=None)
        _write_state(conn, bob["id"], bobs_reading, {"reading_status": "reading"})
        _write_state(conn, bob["id"], bobs_wanted, {"reading_status": "want_to_read"})

    mine = _summary_as(alice["id"])
    assert mine["in_progress_items"] == []
    assert mine["want_to_items"] == []
    theirs = _summary_as(bob["id"])
    assert _ids(theirs["in_progress_items"]) == [bobs_reading]
    assert _ids(theirs["want_to_items"]) == [bobs_wanted]


def test_a_trashed_item_never_appears(alice):
    with get_db() as conn:
        kept = _insert_item(conn, title="Kept", isbn=None)
        gone = _insert_item(conn, title="Trashed", isbn=None)
        kept_next = _insert_item(conn, title="Kept next", isbn=None)
        gone_next = _insert_item(conn, title="Trashed next", isbn=None)
        for item_id, status in ((kept, "reading"), (gone, "reading"),
                                (kept_next, "want_to_read"), (gone_next, "want_to_read")):
            _write_state(conn, alice["id"], item_id, {"reading_status": status})
        assert trash_item(conn, gone)
        assert trash_item(conn, gone_next)

    summary = _summary_as(alice["id"])
    assert _ids(summary["in_progress_items"]) == [kept]
    assert _ids(summary["want_to_items"]) == [kept_next]


def test_any_media_type_is_included(alice):
    with get_db() as conn:
        disc = _insert_item(conn, title="A Film", isbn=None, media_type="dvd")
        game = _insert_item(conn, title="A Game", isbn=None, media_type="video_game")
        _write_state(conn, alice["id"], disc, {"reading_status": "reading"})
        _write_state(conn, alice["id"], game, {"reading_status": "want_to_read"})

    summary = _summary_as(alice["id"])
    assert [(r["id"], r["media_type"]) for r in summary["in_progress_items"]] == [(disc, "dvd")]
    assert [(r["id"], r["media_type"]) for r in summary["want_to_items"]] == [(game, "video_game")]


def test_strips_are_ordered_and_capped_at_eight(alice):
    with get_db() as conn:
        # In progress: latest start first, undated last, id breaks ties.
        reading = [_insert_item(conn, title=f"R{n}", isbn=None) for n in range(10)]
        starts = ["2026-01-05", "2026-03-01", None, "2026-02-10", "2026-03-01",
                  "2025-12-31", None, "2026-01-20", "2026-02-28", "2025-06-01"]
        for item_id, started in zip(reading, starts):
            _write_state(conn, alice["id"], item_id,
                         {"reading_status": "reading", "date_started": started})
        # Up next: newest-added first, id breaks ties.
        wanted = [_insert_item(conn, title=f"W{n}", isbn=None) for n in range(10)]
        added = ["2026-01-01 00:00:00", "2026-05-01 00:00:00", "2026-03-01 00:00:00",
                 "2026-05-01 00:00:00", "2025-01-01 00:00:00", "2026-04-01 00:00:00",
                 "2026-02-01 00:00:00", "2026-06-01 00:00:00", "2024-01-01 00:00:00",
                 "2026-01-15 00:00:00"]
        for item_id, created in zip(wanted, added):
            conn.execute("UPDATE items SET created_at = ? WHERE id = ?", (created, item_id))
            _write_state(conn, alice["id"], item_id, {"reading_status": "want_to_read"})

    summary = _summary_as(alice["id"])
    r = reading
    assert _ids(summary["in_progress_items"]) == [
        r[4], r[1], r[8], r[3], r[7], r[0], r[5], r[9],   # r[6], r[2] (undated) cut
    ]
    w = wanted
    assert _ids(summary["want_to_items"]) == [
        w[7], w[3], w[1], w[5], w[2], w[6], w[9], w[0],   # w[4], w[8] (oldest) cut
    ]
    # A larger limit shows the undated tail, highest id first.
    wide = _summary_as(alice["id"], strip_limit=20)
    assert _ids(wide["in_progress_items"])[-2:] == [r[6], r[2]]


def test_strip_limit_zero_returns_empty_lists(alice):
    with get_db() as conn:
        reading = _insert_item(conn, title="Reading", isbn=None)
        wanted = _insert_item(conn, title="Wanted", isbn=None)
        _write_state(conn, alice["id"], reading, {"reading_status": "reading"})
        _write_state(conn, alice["id"], wanted, {"reading_status": "want_to_read"})

    summary = _summary_as(alice["id"], strip_limit=0)
    assert summary["in_progress_items"] == []
    assert summary["want_to_items"] == []
    assert summary["total_count"] == 2
    assert _summary_as(alice["id"], strip_limit=-3)["in_progress_items"] == []


# --- Reading journal progress (reading life 3b, T9) ---------------------------

def _progress_entry(user_id, item_id, progress, unit):
    """An open read for `user_id` on `item_id` with one progress entry."""
    fields = {"entered_on": "2026-11-05", "progress": progress, "progress_unit": unit,
              "kind": "note", "body": None, "quote_ref": None}
    with household.user_scope(user_id), get_db() as conn:
        read_id = conn.execute(
            "INSERT INTO user_reads (user_id, item_id, started_at) VALUES (?, ?, '2026-11-01') "
            "RETURNING id", (user_id, item_id)).fetchone()[0]
        journal.create(conn, user_id, read_id, fields)


def test_in_progress_rows_carry_their_latest_progress_and_units(alice):
    with get_db() as conn:
        paged = _insert_item(conn, title="Paged", isbn=None, page_count=200)
        bare = _insert_item(conn, title="Bare", isbn=None)
        for item_id in (paged, bare):
            _write_state(conn, alice["id"], item_id, {"reading_status": "reading"})
    _progress_entry(alice["id"], paged, 50, "page")

    rows = {r["id"]: r for r in _summary_as(alice["id"])["in_progress_items"]}
    assert rows[paged]["progress"]["progress"] == 50
    assert rows[paged]["progress"]["percent"] == 25
    assert rows[paged]["journal_units"] == ("page", "percent")
    assert rows[bare]["progress"] is None
    assert rows[bare]["journal_units"] == ("percent",)


def test_with_the_journal_off_no_progress_is_read(alice, monkeypatch):
    with get_db() as conn:
        paged = _insert_item(conn, title="Paged", isbn=None, page_count=200)
        _write_state(conn, alice["id"], paged, {"reading_status": "reading"})
    off("journal")
    monkeypatch.setattr(journal, "latest_progress", _refuse)
    row = _summary_as(alice["id"])["in_progress_items"][0]
    assert "progress" not in row and "journal_units" not in row


def _refuse(*args, **kwargs):
    raise AssertionError("latest_progress must not run here")


def test_api_v1_stats_reads_no_progress_and_its_document_is_unchanged(alice, client, monkeypatch):
    """G187: `/api/v1/stats` calls `dashboard_summary(strip_limit=0)`; the
    progress read must not run for it, and its hand-listed document gains no
    key (T9)."""
    from tests.conftest import signed_in
    with get_db() as conn:
        paged = _insert_item(conn, title="Paged", isbn=None, page_count=200)
        _write_state(conn, alice["id"], paged, {"reading_status": "reading"})
    _progress_entry(alice["id"], paged, 50, "page")
    monkeypatch.setattr(journal, "latest_progress", _refuse)

    resp = signed_in(client, alice).get("/api/v1/stats")
    assert resp.status_code == 200
    doc = resp.json()
    assert set(doc) == {"items", "loans", "value", "upcoming", "generated_at"}
    assert set(doc["items"]) == {"total", "owned", "wishlist", "by_media_type"}
    assert "progress" not in resp.text


# --- Up next is the queue; Want to read is the rest (Up Next, T5) ---------------

def _queue(user_id, *item_ids):
    from app.services import up_next
    with household.household_scope(1), household.user_scope(user_id), get_db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        for item_id in item_ids:
            item = conn.execute("SELECT * FROM items_live WHERE id = ?", (item_id,)).fetchone()
            assert up_next.add(conn, item) is None
        conn.commit()


def test_up_next_is_the_queue_in_order_and_includes_an_item_with_no_status(alice):
    with get_db() as conn:
        first = _insert_item(conn, title="First", isbn=None)
        second = _insert_item(conn, title="Second", isbn=None)
        third = _insert_item(conn, title="Third", isbn=None)
        _write_state(conn, alice["id"], second, {"reading_status": "want_to_read"})
    _queue(alice["id"], third, first, second)

    summary = _summary_as(alice["id"])
    assert _ids(summary["up_next_items"]) == [third, first, second]
    assert summary["up_next_items"][1]["reading_status"] is None
    assert summary["want_to_items"] == []


def test_up_next_is_empty_when_nothing_is_queued(alice):
    with get_db() as conn:
        wanted = _insert_item(conn, title="Wanted", isbn=None)
        _write_state(conn, alice["id"], wanted, {"reading_status": "want_to_read"})
    summary = _summary_as(alice["id"])
    assert summary["up_next_items"] == []
    assert _ids(summary["want_to_items"]) == [wanted]


def test_up_next_holds_at_most_eight(alice):
    with get_db() as conn:
        ids = [_insert_item(conn, title=f"Q{n}", isbn=None) for n in range(10)]
    _queue(alice["id"], *ids)
    assert _ids(_summary_as(alice["id"])["up_next_items"]) == ids[:8]


def test_another_members_queue_never_shows(alice):
    bob = _create_user("bob", "password123", "Bob", "editor")
    with get_db() as conn:
        item = _insert_item(conn, title="Bob queued", isbn=None)
    _queue(bob["id"], item)
    assert _summary_as(alice["id"])["up_next_items"] == []
    assert _ids(_summary_as(bob["id"])["up_next_items"]) == [item]


def test_a_trashed_queued_item_does_not_show(alice):
    with get_db() as conn:
        kept = _insert_item(conn, title="Kept", isbn=None)
        gone = _insert_item(conn, title="Gone", isbn=None)
    _queue(alice["id"], gone, kept)
    with get_db() as conn:
        assert trash_item(conn, gone)
    assert _ids(_summary_as(alice["id"])["up_next_items"]) == [kept]


def test_want_to_leaves_out_what_up_next_shows_and_still_fills_to_eight(alice):
    """Ten want-to-read items; the oldest queued. Excluding after the LIMIT
    would leave seven. Excluding in SQL pulls the ninth newest up."""
    with get_db() as conn:
        wanted = [_insert_item(conn, title=f"W{n}", isbn=None) for n in range(10)]
        for n, item_id in enumerate(wanted):
            conn.execute("UPDATE items SET created_at = ? WHERE id = ?",
                         (f"2026-01-{n + 1:02d} 00:00:00", item_id))
            _write_state(conn, alice["id"], item_id, {"reading_status": "want_to_read"})
    newest_first = wanted[::-1]
    # Queue the newest (it would otherwise lead the strip).
    _queue(alice["id"], newest_first[0])

    summary = _summary_as(alice["id"])
    assert _ids(summary["up_next_items"]) == [newest_first[0]]
    assert _ids(summary["want_to_items"]) == newest_first[1:9]
    assert len(summary["want_to_items"]) == 8


def test_a_want_to_item_queued_ninth_still_shows_in_want_to(alice):
    with get_db() as conn:
        ids = [_insert_item(conn, title=f"Q{n}", isbn=None) for n in range(9)]
        _write_state(conn, alice["id"], ids[8], {"reading_status": "want_to_read"})
    _queue(alice["id"], *ids)
    summary = _summary_as(alice["id"])
    assert _ids(summary["up_next_items"]) == ids[:8]
    assert _ids(summary["want_to_items"]) == [ids[8]]


def test_both_strips_are_empty_at_strip_limit_zero_with_a_queue(alice):
    with get_db() as conn:
        item = _insert_item(conn, title="Q", isbn=None)
    _queue(alice["id"], item)
    summary = _summary_as(alice["id"], strip_limit=0)
    assert summary["up_next_items"] == [] and summary["want_to_items"] == []


def test_home_links_arrange_and_see_all_and_captions_the_media_type(alice, monkeypatch):
    from tests.conftest import signed_in
    from fastapi.testclient import TestClient
    from app.main import app
    with get_db() as conn:
        queued = _insert_item(conn, title="Queued Film", isbn=None, media_type="dvd")
        wanted = _insert_item(conn, title="Wanted Book", isbn=None)
        _write_state(conn, alice["id"], wanted, {"reading_status": "want_to_read"})
    _queue(alice["id"], queued)
    monkeypatch.setenv("SHELF_DISABLE_COVER_ENRICH", "1")  # lifespan runs here: no live cover lookup
    with TestClient(app) as client:
        html = signed_in(client, alice).get("/").text
    up = html.split('data-testid="home-up-next"')[1].split("</section>")[0]
    want = html.split('data-testid="home-want-to"')[1].split("</section>")[0]
    assert "Queued Film" in up and "Wanted Book" not in up
    assert "DVD / Blu-ray" in up
    assert "Wanted Book" in want and "Queued Film" not in want
    assert 'href="/up-next"' in html
    assert 'href="/browse?reading_status=want_to_read"' in html


class TestOneSnapshot:
    def test_a_book_paused_and_queued_between_the_reads_shows_once(self, alice, monkeypatch):
        """In progress is read first. If the book is then paused and queued, a
        page without one snapshot lists it there and in Up next (G228)."""
        from tests.conftest import signed_in
        from fastapi.testclient import TestClient
        from app.main import app
        with get_db() as conn:
            book = _insert_item(conn, title="Echo Mid Book", isbn=None)
            _write_state(conn, alice["id"], book, {"reading_status": "reading"})
        real = journal.latest_progress

        def read_then_pause_and_queue(db, ids):
            rows = real(db, ids)
            with get_db() as writer:
                _write_state(writer, alice["id"], book, {"reading_status": "paused"})
            _queue(alice["id"], book)
            return rows

        monkeypatch.setattr(journal, "latest_progress", read_then_pause_and_queue)
        monkeypatch.setenv("SHELF_DISABLE_COVER_ENRICH", "1")  # lifespan runs here: no live cover lookup
        with TestClient(app) as client:
            html = signed_in(client, alice).get("/").text
        assert 'data-testid="home-in-progress"' in html
        assert 'data-testid="home-up-next"' not in html
