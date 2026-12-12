"""Who schedules a Hardcover push, and who does not (reading life v2, T7).

`items_common.schedule_hardcover_push` is the one scheduler. The star control,
Quick Rate and the edit form call it; bulk edit and the read editor do not.
`hardcover.push_reading_state` is replaced with an `AsyncMock`, so nothing
leaves the machine; the mock is called when the task is created, so its call
list is what was scheduled.

The second half pins the month- and year-precise dates (R7, codex-R3): a
browser shows `2024-05` in a date input as empty and posts `""`, so the two
forms that render a stored date render a stored non-day as text.
"""

import re
from unittest.mock import AsyncMock, patch

import pytest

from app import household
from app.database import get_db
from tests.conftest import _create_user, _insert_item
from tests.test_items import _rendered_form


@pytest.fixture
def push():
    with patch("app.services.hardcover.push_reading_state", new=AsyncMock()) as mock:
        yield mock


def _linked(db, **kwargs):
    kwargs.setdefault("title", "Linked Book")
    kwargs.setdefault("isbn", "9780000000996")
    item_id = _insert_item(db, hardcover_book_id=7, hardcover_user_book_id=8, **kwargs)
    db.commit()
    return item_id


def _rate(client, item_id, rating):
    return client.post(f"/api/items/{item_id}/rating", data={"rating": rating})


def _edit(client, item_id, **changes):
    fields, _html = _rendered_form(client, item_id)
    fields.update(changes)
    resp = client.post(f"/api/items/{item_id}", data=fields, follow_redirects=False)
    assert resp.status_code == 303, resp.text
    return resp


# --- the star control ------------------------------------------------------------

class TestStarControl:
    def test_rating_a_linked_book_pushes_once_with_the_rating_flag(self, admin_client, db, push):
        item_id = _linked(db)
        assert _rate(admin_client, item_id, "8").status_code == 200
        push.assert_called_once_with(item_id, rating_changed=True)

    def test_clearing_pushes_with_the_flag(self, admin_client, db, push):
        item_id = _linked(db, rating=8)
        assert _rate(admin_client, item_id, "").status_code == 200
        push.assert_called_once_with(item_id, rating_changed=True)

    def test_an_unlinked_book_pushes_nothing(self, admin_client, db, push):
        item_id = _insert_item(db, title="Unlinked", isbn="9780000000989")
        db.commit()
        assert _rate(admin_client, item_id, "8").status_code == 200
        assert push.call_count == 0

    def test_a_retyped_dvd_with_a_stale_link_pushes_nothing(self, admin_client, db, push):
        item_id = _linked(db, media_type="dvd", title="A Disc", isbn="9780000000972")
        assert _rate(admin_client, item_id, "8").status_code == 200
        assert push.call_count == 0

    def test_a_refused_rating_pushes_nothing(self, admin_client, db, push):
        item_id = _linked(db)
        assert _rate(admin_client, item_id, "0").status_code == 400
        assert push.call_count == 0


# --- Quick Rate ------------------------------------------------------------------

class TestQuickRate:
    def test_a_linked_book_pushes_once(self, admin_client, db, push):
        item_id = _linked(db)
        resp = admin_client.post("/api/scan", data={"isbn": "9780000000996", "mode": "quick_rate"})
        assert b"Marked as read" in resp.content
        push.assert_called_once_with(item_id, rating_changed=False)

    def test_the_reader_link_decides_not_the_barcode_match(self, admin_client, admin_user, db, push):
        """The barcode match is the physical row; a link another reader holds
        on it is not this reader's (codex-R7)."""
        item_id = _insert_item(db, title="Not Mine", isbn="9780000000965")
        db.commit()  # G48: the user insert below opens its own connection
        other = _create_user("someone", "password123", "Someone", "viewer")["id"]
        db.execute(
            "INSERT INTO user_item_state (user_id, item_id, hardcover_user_book_id) VALUES (?, ?, 5)",
            (other, item_id))
        db.commit()
        admin_client.post("/api/scan", data={"isbn": "9780000000965", "mode": "quick_rate"})
        assert push.call_count == 0

    def test_an_unlinked_book_pushes_nothing(self, admin_client, db, push):
        _insert_item(db, title="Unlinked", isbn="9780000000958")
        db.commit()
        admin_client.post("/api/scan", data={"isbn": "9780000000958", "mode": "quick_rate"})
        assert push.call_count == 0


# --- the edit form ---------------------------------------------------------------

class TestEditForm:
    def test_a_status_change_pushes_once(self, admin_client, db, push):
        item_id = _linked(db)
        _edit(admin_client, item_id, reading_status="reading")
        push.assert_called_once_with(item_id, rating_changed=False)

    def test_a_date_change_pushes_once(self, admin_client, db, push):
        item_id = _linked(db, reading_status="read", date_finished="2024-02-03")
        _edit(admin_client, item_id, date_finished="2024-03-04")
        push.assert_called_once_with(item_id, rating_changed=False)

    def test_a_start_date_change_pushes_once(self, admin_client, db, push):
        item_id = _linked(db, reading_status="reading", date_started="2024-02-03")
        _edit(admin_client, item_id, date_started="2024-02-04")
        assert push.call_count == 1

    @pytest.mark.parametrize("started, finished", [
        ("2026-12-11", "2026-12-05"),   # full days
        ("2026-12-11", "2026-11"),      # a month-precise finish: compared at the month
        ("2027", "2026-12-05"),         # a year-precise start
    ])
    def test_a_finish_before_the_start_is_refused(self, admin_client, db, push, started, finished):
        item_id = _linked(db, reading_status="read", date_started="2026-01-01",
                          date_finished="2026-02-01")
        fields, _html = _rendered_form(admin_client, item_id)
        fields.update(date_started=started, date_finished=finished)
        resp = admin_client.post(f"/api/items/{item_id}", data=fields, follow_redirects=False)
        assert resp.status_code == 303 and "error=date_order" in resp.headers["location"]
        page = admin_client.get(resp.headers["location"]).text
        assert "The start date is after the end date" in page
        assert _summary_and_read(item_id)[0] == ("2026-01-01", "2026-02-01")
        assert push.call_count == 0

    def test_the_same_month_is_not_a_refusal(self, admin_client, db, push):
        item_id = _linked(db, reading_status="read", date_started="2026-01-01",
                          date_finished="2026-02-01")
        _edit(admin_client, item_id, date_started="2026-12-11", date_finished="2026-12")

    def test_an_already_inverted_row_still_saves_an_unrelated_edit(self, admin_client, db, push):
        item_id = _linked(db, reading_status="read", date_started="2026-12-11",
                          date_finished="2026-12-05")
        _edit(admin_client, item_id, title="Still Saves")

    def test_a_rating_change_pushes_once_with_the_flag(self, admin_client, db, push):
        item_id = _linked(db)
        _edit(admin_client, item_id, rating="6")
        push.assert_called_once_with(item_id, rating_changed=True)

    def test_a_title_only_edit_pushes_nothing(self, admin_client, db, push):
        item_id = _linked(db, reading_status="read", date_finished="2024-02-03", rating=6)
        _edit(admin_client, item_id, title="A Better Title")
        assert push.call_count == 0

    def test_an_unlinked_book_pushes_nothing(self, admin_client, db, push):
        item_id = _insert_item(db, title="Unlinked", isbn="9780000000941")
        db.commit()
        _edit(admin_client, item_id, reading_status="reading")
        assert push.call_count == 0

    def test_the_status_snapshot_reads_under_the_write_lock(self, admin_client, db, push,
                                                            monkeypatch):
        """codex-B6, G18/G217: the snapshot that decides the push is read
        inside the write's transaction, so a rival write cannot land between
        them and hide a real change. *Mutation:* dropping the route's
        `BEGIN IMMEDIATE` lets the probe's rival take the lock."""
        from app.routers import items as items_router
        from tests.test_intake import _install_lock_probe

        item_id = _linked(db, reading_status="reading")
        probe_results = []
        _install_lock_probe(
            monkeypatch, items_router,
            lambda sql: "reading_status, date_started" in sql and "FROM items_live" in sql,
            probe_results)
        _edit(admin_client, item_id, reading_status="paused")
        assert probe_results, "the snapshot query never ran — the probe did not fire"
        assert all(r.startswith("locked") for r in probe_results), probe_results
        push.assert_called_once_with(item_id, rating_changed=False)


# --- the callers that stay silent ------------------------------------------------

class TestSilentCallers:
    def test_bulk_status_edit_pushes_nothing(self, admin_client, db, push):
        item_id = _linked(db)
        resp = admin_client.post("/api/items/bulk-update", json={
            "item_ids": [item_id], "updates": {"reading_status": "read"}})
        assert resp.json()["ok"] is True
        assert push.call_count == 0

    def test_the_read_editor_pushes_nothing(self, admin_client, db, push):
        item_id = _linked(db, reading_status="read", date_started="2024-01-01",
                          date_finished="2024-02-02")
        added = admin_client.post(f"/api/items/{item_id}/reads",
                                  data={"started": "2023-01-01", "ended": "2023-02-02"})
        assert added.status_code == 200
        with get_db() as check:
            read_id = check.execute(
                "SELECT id FROM user_reads WHERE item_id = ? ORDER BY id LIMIT 1", (item_id,)
            ).fetchone()["id"]
        edited = admin_client.post(f"/api/items/{item_id}/reads/{read_id}",
                                   data={"started": "2023-01-02", "ended": "2023-02-02"})
        assert edited.status_code == 200
        deleted = admin_client.post(f"/api/items/{item_id}/reads/{read_id}/delete")
        assert deleted.status_code == 200
        assert push.call_count == 0


# --- month- and year-precise dates -----------------------------------------------

def _input(html, name):
    m = re.search(r'<input type="([^"]*)"[^>]*\bname="%s"[^>]*>' % re.escape(name), html)
    assert m, f"no input named {name}"
    return m


def _summary_and_read(item_id):
    with household.household_scope(None), get_db() as db:
        state = db.execute(
            "SELECT date_started, date_finished FROM user_item_state WHERE item_id = ?",
            (item_id,)).fetchone()
        reads = [tuple(r) for r in db.execute(
            "SELECT started_at, ended_at FROM user_reads WHERE item_id = ? ORDER BY id",
            (item_id,))]
    return tuple(state), reads


class TestPreciseDatesSurviveTheEditForm:
    def test_a_month_precise_finish_renders_as_text_and_round_trips(self, admin_client, db, push):
        item_id = _insert_item(db, title="Month Read", isbn="9780000000934",
                               reading_status="read", date_finished="2024-05")
        db.commit()
        before = _summary_and_read(item_id)
        assert before[0][1] == "2024-05" and before[1][0][1] == "2024-05"

        fields, html = _rendered_form(admin_client, item_id)
        assert fields["date_finished"] == "2024-05"
        assert _input(html, "date_finished").group(1) == "text"
        assert 'inputmode="numeric"' in _input(html, "date_finished").group(0)

        resp = admin_client.post(f"/api/items/{item_id}", data={**fields, "title": "Month Read 2"},
                                 follow_redirects=False)
        assert resp.status_code == 303
        assert _summary_and_read(item_id) == before
        assert push.call_count == 0

    def test_a_full_day_still_renders_as_a_date_input(self, admin_client, db):
        item_id = _insert_item(db, title="Day Read", isbn="9780000000927",
                               reading_status="read", date_started="2024-05-01",
                               date_finished="2024-05-09")
        db.commit()
        html = admin_client.get(f"/item/{item_id}/edit").text
        assert _input(html, "date_started").group(1) == "date"
        assert _input(html, "date_finished").group(1) == "date"

    def test_no_date_renders_as_a_date_input(self, admin_client, db):
        item_id = _insert_item(db, title="No Date", isbn="9780000000910")
        db.commit()
        html = admin_client.get(f"/item/{item_id}/edit").text
        assert _input(html, "date_finished").group(1) == "date"

    def test_the_reader_can_type_a_full_day_over_it(self, admin_client, db):
        item_id = _insert_item(db, title="Month Read", isbn="9780000000903",
                               reading_status="read", date_finished="2024-05")
        db.commit()
        _edit(admin_client, item_id, date_finished="2024-05-17")
        assert _summary_and_read(item_id)[0][1] == "2024-05-17"


class TestPreciseDatesSurviveTheReadEditor:
    def test_editing_the_start_keeps_a_month_precise_end(self, admin_client, admin_user, db):
        item_id = _insert_item(db, title="History", isbn="9780000000896")
        db.commit()
        with get_db() as seed:
            read_id = seed.execute(
                "INSERT INTO user_reads (user_id, item_id, started_at, ended_at, outcome) "
                "VALUES (?, ?, '2024-05-01', '2024-05', 'finished') RETURNING id",
                (admin_user["id"], item_id)).fetchone()[0]

        html = admin_client.get(f"/item/{item_id}").text
        form = re.search(r'<form[^>]*/reads/%d"[^>]*>(.*?)</form>' % read_id, html, re.S).group(1)
        ended = re.search(r'<input type="([^"]*)" name="ended"[^>]*value="([^"]*)"', form)
        assert ended.groups() == ("text", "2024-05")
        assert re.search(r'<input type="date" name="started"', form)

        resp = admin_client.post(f"/api/items/{item_id}/reads/{read_id}",
                                 data={"started": "2024-05-02", "ended": ended.group(2)})
        assert resp.status_code == 200
        with get_db() as check:
            row = check.execute("SELECT started_at, ended_at FROM user_reads WHERE id = ?",
                                (read_id,)).fetchone()
        assert tuple(row) == ("2024-05-02", "2024-05")

    def test_a_new_malformed_date_is_still_refused(self, admin_client, admin_user, db):
        item_id = _insert_item(db, title="History", isbn="9780000000896")
        db.commit()
        with get_db() as seed:
            read_id = seed.execute(
                "INSERT INTO user_reads (user_id, item_id, started_at, ended_at, outcome) "
                "VALUES (?, ?, '2024-05-01', '2024-05', 'finished') RETURNING id",
                (admin_user["id"], item_id)).fetchone()[0]
        resp = admin_client.post(f"/api/items/{item_id}/reads/{read_id}",
                                 data={"started": "2024-05-01", "ended": "2024-06"})
        assert "YYYY-MM-DD" in resp.text
        with get_db() as check:
            assert check.execute("SELECT ended_at FROM user_reads WHERE id = ?",
                                 (read_id,)).fetchone()[0] == "2024-05"
