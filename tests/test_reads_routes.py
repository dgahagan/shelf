"""The item page's read controls: add a past read, edit a read's dates,
delete a read (reading life, part 3a, T6; `app/routers/items_reads.py`).

Reads and summaries are seeded straight into `user_reads` and
`user_item_state`, consistent with the invariant, so every date is the test's
own. The summary is then read back to check it follows the latest read only
when it should: the latest read changed, and the summary's status is one a
read projects to (codex-R5).

One `TestClient` (G173): every user is created first, and each test switches
identity with `signed_in`.
"""

import json
import re

from datetime import date, timedelta

import pytest

from app.database import get_db
from tests.conftest import _create_user, _insert_item, signed_in


@pytest.fixture
def people(client):
    return {
        "owner": _create_user("owner", "password123", "Owner", "admin"),
        "viewer": _create_user("viewer", "password123", "Viewer", "viewer"),
    }


@pytest.fixture
def items(people, db):
    book = _insert_item(db, title="Shown Volume", isbn="9780000000101", owned=1)
    hidden = _insert_item(db, title="Hidden Volume", isbn="9780000000202", owned=1,
                          visibility="private")
    trashed = _insert_item(db, title="Binned Volume", isbn="9780000000303", owned=1)
    db.execute("UPDATE items SET deleted_at = datetime('now') WHERE id = ?", (trashed,))
    db.commit()  # G48
    return {"book": book, "hidden": hidden, "trashed": trashed}


def _seed(user, item_id, status=None, started=None, finished=None, reads=()):
    """A summary row (when any of its values is set) and reads, each
    `(started_at, ended_at, outcome[, created_at])`. Returns the read ids."""
    ids = []
    with get_db() as db:
        if status or started or finished:
            db.execute(
                "INSERT INTO user_item_state (user_id, item_id, reading_status, date_started, "
                "date_finished) VALUES (?, ?, ?, ?, ?)",
                (user["id"], item_id, status, started, finished))
        for read in reads:
            started_at, ended_at, outcome, *created = read
            ids.append(db.execute(
                "INSERT INTO user_reads (user_id, item_id, started_at, ended_at, outcome, created_at) "
                "VALUES (?, ?, ?, ?, ?, COALESCE(?, datetime('now'))) RETURNING id",
                (user["id"], item_id, started_at, ended_at, outcome,
                 created[0] if created else None)).fetchone()[0])
    return ids


def _summary(user, item_id):
    with get_db() as db:
        row = db.execute(
            "SELECT reading_status, date_started, date_finished FROM user_item_state "
            "WHERE user_id = ? AND item_id = ?", (user["id"], item_id)).fetchone()
    return tuple(row) if row else (None, None, None)


def _reads(user, item_id):
    with get_db() as db:
        return [tuple(r) for r in db.execute(
            "SELECT id, started_at, ended_at, outcome FROM user_reads "
            "WHERE user_id = ? AND item_id = ? ORDER BY id", (user["id"], item_id))]


def _add(client, item_id, started="", ended=""):
    return client.post(f"/api/items/{item_id}/reads", data={"started": started, "ended": ended})


def _edit(client, item_id, read_id, started="", ended=""):
    return client.post(f"/api/items/{item_id}/reads/{read_id}",
                       data={"started": started, "ended": ended})


def _delete(client, item_id, read_id):
    return client.post(f"/api/items/{item_id}/reads/{read_id}/delete")


def _toast(resp):
    return json.loads(resp.headers["HX-Trigger"])["showToast"]


def _history_open(html):
    m = re.search(r'<details[^>]*data-testid="reading-history"[^>]*>', html)
    return m is not None and " open" in m.group(0)


# --- add -------------------------------------------------------------------------


def test_a_dated_past_read_appears_and_a_cleared_summary_stays_cleared(client, people, items):
    viewer, book = people["viewer"], items["book"]
    signed_in(client, viewer)
    resp = _add(client, book, "2019-01-05", "2019-02-10")

    assert resp.status_code == 200
    assert _toast(resp) == {"message": "Read added", "type": "success"}
    [(read_id, started, ended, outcome)] = _reads(viewer, book)
    assert (started, ended, outcome) == ("2019-01-05", "2019-02-10", "finished")
    assert f'data-read-id="{read_id}"' in resp.text
    assert _history_open(resp.text)
    # No status: a read added under no status projects nothing (codex-R5).
    assert _summary(viewer, book) == (None, None, None)


def test_a_past_read_behind_an_open_read_is_not_latest(client, people, items):
    viewer, book = people["viewer"], items["book"]
    [open_id] = _seed(viewer, book, "reading", "2026-11-01", None,
                      [("2026-11-01", None, None)])
    signed_in(client, viewer)
    resp = _add(client, book, "2019-01-05", "2019-02-10")

    assert resp.status_code == 200
    assert _summary(viewer, book) == ("reading", "2026-11-01", None)
    rows = re.findall(r'data-testid="read-row" data-read-id="(\d+)"', resp.text)
    assert len(rows) == 2 and rows[0] == str(open_id)


def test_a_past_read_behind_an_undated_read_is_not_latest(client, people, items):
    """R2: an undated read sorts by when its row was made, so a dated past
    read added later does not move the summary to its dates."""
    viewer, book = people["viewer"], items["book"]
    [undated] = _seed(viewer, book, "read", None, None, [(None, None, "finished")])
    signed_in(client, viewer)
    resp = _add(client, book, "2019-01-05", "2019-02-10")

    assert resp.status_code == 200
    assert _summary(viewer, book) == ("read", None, None)
    assert len(_reads(viewer, book)) == 2
    rows = re.findall(r'data-testid="read-row" data-read-id="(\d+)"', resp.text)
    assert rows[0] == str(undated)


def test_a_past_read_newer_than_the_latest_moves_a_read_summary(client, people, items):
    viewer, book = people["viewer"], items["book"]
    _seed(viewer, book, "read", "2019-01-01", "2019-02-01",
          [("2019-01-01", "2019-02-01", "finished")])
    signed_in(client, viewer)
    _add(client, book, "2024-05-01", "2024-06-01")

    assert _summary(viewer, book) == ("read", "2024-05-01", "2024-06-01")
    assert len(_reads(viewer, book)) == 2


# --- edit ------------------------------------------------------------------------


def test_editing_the_latest_finished_read_moves_the_summary_and_no_read(client, people, items):
    """G96: the write-back re-enters the funnel's hook, which must be a no-op."""
    viewer, book = people["viewer"], items["book"]
    [read_id] = _seed(viewer, book, "read", "2020-01-01", "2020-02-01",
                      [("2020-01-01", "2020-02-01", "finished")])
    signed_in(client, viewer)
    resp = _edit(client, book, read_id, "2021-03-01", "2021-04-01")

    assert resp.status_code == 200
    assert _toast(resp) == {"message": "Read updated", "type": "success"}
    assert _history_open(resp.text)
    assert _summary(viewer, book) == ("read", "2021-03-01", "2021-04-01")
    assert _reads(viewer, book) == [(read_id, "2021-03-01", "2021-04-01", "finished")]


def test_an_edited_end_that_moves_another_read_to_the_top_projects_that_read(
        client, people, items):
    """The re-projection reads the latest read *after* the edit (T2's R2 edge)."""
    viewer, book = people["viewer"], items["book"]
    older, newer = _seed(viewer, book, "read", "2021-01-01", "2021-02-01",
                         [("2020-01-01", "2020-02-01", "finished"),
                          ("2021-01-01", "2021-02-01", "finished")])
    signed_in(client, viewer)
    _edit(client, book, newer, "2019-05-01", "2019-06-01")

    assert _summary(viewer, book) == ("read", "2020-01-01", "2020-02-01")
    assert [r[0] for r in _reads(viewer, book)] == [older, newer]


def test_editing_a_dnf_end_leaves_the_summary_finish_alone(client, people, items):
    """G211: a DNF read's ended_at is outside the projection."""
    viewer, book = people["viewer"], items["book"]
    [read_id] = _seed(viewer, book, "dnf", "2020-01-01", "2018-08-08",
                      [("2020-01-01", "2020-03-01", "dnf")])
    signed_in(client, viewer)
    resp = _edit(client, book, read_id, "2020-01-01", "2020-05-05")

    assert resp.status_code == 200
    assert _reads(viewer, book) == [(read_id, "2020-01-01", "2020-05-05", "dnf")]
    assert _summary(viewer, book) == ("dnf", "2020-01-01", "2018-08-08")


def test_an_end_on_an_open_read_is_an_inline_error_and_writes_nothing(client, people, items):
    viewer, book = people["viewer"], items["book"]
    [read_id] = _seed(viewer, book, "reading", "2026-01-01", None,
                      [("2026-01-01", None, None)])
    signed_in(client, viewer)
    resp = _edit(client, book, read_id, "2025-12-12", "2026-02-01")

    assert resp.status_code == 200
    assert 'data-testid="read-error"' in resp.text
    assert "A read in progress has no end date" in resp.text
    assert _history_open(resp.text)
    # The start the reader typed is kept in the input.
    assert f'id="read-started-{read_id}" class="' in resp.text
    assert 'value="2025-12-12"' in resp.text
    assert _reads(viewer, book) == [(read_id, "2026-01-01", None, None)]
    assert _summary(viewer, book) == ("reading", "2026-01-01", None)


@pytest.mark.parametrize("started,ended,message", [
    ("2021-05-01", "2021-04-01", "The start date is after the end date"),
    ("2021-13-01", "", "Enter dates as YYYY-MM-DD"),
    ("yesterday", "", "Enter dates as YYYY-MM-DD"),
    ("2021-05-01", "2099-01-01", "The date cannot be in the future"),
])
def test_a_bad_date_on_an_edit_is_an_inline_error_and_writes_nothing(
        client, people, items, started, ended, message):
    viewer, book = people["viewer"], items["book"]
    [read_id] = _seed(viewer, book, "read", "2020-01-01", "2020-02-01",
                      [("2020-01-01", "2020-02-01", "finished")])
    signed_in(client, viewer)
    resp = _edit(client, book, read_id, started, ended)

    assert resp.status_code == 200
    assert message in resp.text and 'data-testid="read-error"' in resp.text
    assert f'value="{started}"' in resp.text
    assert _history_open(resp.text)
    assert _reads(viewer, book) == [(read_id, "2020-01-01", "2020-02-01", "finished")]
    assert _summary(viewer, book) == ("read", "2020-01-01", "2020-02-01")


def test_a_start_after_the_end_on_an_add_is_an_inline_error_with_the_dates_kept(
        client, people, items):
    viewer, book = people["viewer"], items["book"]
    [read_id] = _seed(viewer, book, "read", "2020-01-01", "2020-02-01",
                      [("2020-01-01", "2020-02-01", "finished")])
    signed_in(client, viewer)
    resp = _add(client, book, "2019-09-09", "2019-08-08")

    assert resp.status_code == 200
    add_form = re.search(r'<form[^>]*data-testid="read-add-form".*?</form>', resp.text, re.S).group(0)
    assert 'data-testid="read-error"' in add_form
    assert 'value="2019-09-09"' in add_form and 'value="2019-08-08"' in add_form
    assert _history_open(resp.text)
    assert [r[0] for r in _reads(viewer, book)] == [read_id]


def test_a_past_read_with_no_end_is_an_inline_error_with_the_start_kept(client, people, items):
    """An undated added read would sort by when it was added and become the
    latest closed read, blanking a read book's summary dates."""
    viewer, book = people["viewer"], items["book"]
    [read_id] = _seed(viewer, book, "read", "2020-01-01", "2020-02-01",
                      [("2020-01-01", "2020-02-01", "finished")])
    signed_in(client, viewer)
    resp = _add(client, book, "2019-09-09", "")

    assert resp.status_code == 200
    add_form = re.search(r'<form[^>]*data-testid="read-add-form".*?</form>', resp.text, re.S).group(0)
    assert 'data-testid="read-error"' in add_form
    assert "A past read needs an end date" in add_form
    assert 'value="2019-09-09"' in add_form
    assert _history_open(resp.text)
    assert [r[0] for r in _reads(viewer, book)] == [read_id]
    assert _summary(viewer, book) == ("read", "2020-01-01", "2020-02-01")


def _add_form(html):
    m = re.search(r'<form[^>]*data-testid="read-add-form".*?</form>', html, re.S)
    return m.group(0) if m else None


def test_an_item_with_no_reads_offers_the_add_form_and_shows_its_error(client, people, items):
    """codex-B5: the add form is not gated on having a read. With none, it
    sits in its own disclosure, and a refused add renders its error there."""
    viewer, book = people["viewer"], items["book"]
    signed_in(client, viewer)
    page = client.get(f"/item/{book}").text

    assert _add_form(page) is not None
    assert 'data-testid="reading-history"' not in page

    resp = _add(client, book, "2019-09-09", "")
    assert resp.status_code == 200
    form = _add_form(resp.text)
    assert form is not None and 'data-testid="read-error"' in form
    assert "A past read needs an end date" in form
    assert 'value="2019-09-09"' in form
    assert re.search(r'<details[^>]*data-testid="read-add-disclosure"[^>]* open', resp.text)
    assert _reads(viewer, book) == []


def test_after_deleting_the_last_read_a_first_read_can_be_added(client, people, items):
    viewer, book = people["viewer"], items["book"]
    [read_id] = _seed(viewer, book, "read", "2020-01-01", "2020-02-01",
                      [("2020-01-01", "2020-02-01", "finished")])
    signed_in(client, viewer)
    removed = _delete(client, book, read_id)

    assert removed.status_code == 200
    assert _reads(viewer, book) == []
    assert _add_form(removed.text) is not None

    added = _add(client, book, "2019-01-01", "2019-01-05")
    assert added.status_code == 200
    assert _toast(added) == {"message": "Read added", "type": "success"}
    assert [r[1:] for r in _reads(viewer, book)] == [("2019-01-01", "2019-01-05", "finished")]
    assert 'data-testid="reading-history"' in added.text
    assert _add_form(added.text) is not None


def test_a_paused_book_stays_paused_when_its_open_read_is_edited(client, people, items):
    viewer, book = people["viewer"], items["book"]
    open_id, _older = _seed(viewer, book, "paused", "2026-01-01", None,
                            [("2026-01-01", None, None), ("2019-01-01", "2019-02-01", "finished")])
    signed_in(client, viewer)
    _edit(client, book, open_id, "2025-12-01", "")

    assert _summary(viewer, book) == ("paused", "2025-12-01", None)


# --- delete ----------------------------------------------------------------------


def test_deleting_the_only_read_clears_the_status(client, people, items):
    viewer, book = people["viewer"], items["book"]
    [read_id] = _seed(viewer, book, "read", "2020-01-01", "2020-02-01",
                      [("2020-01-01", "2020-02-01", "finished")])
    signed_in(client, viewer)
    resp = _delete(client, book, read_id)

    assert resp.status_code == 200
    assert _toast(resp) == {"message": "Read deleted", "type": "success"}
    assert _reads(viewer, book) == []
    assert _summary(viewer, book) == (None, None, None)


def test_deleting_an_open_read_projects_the_finished_read_behind_it(client, people, items):
    """R3 step 0: the summary moves to `read`, and no new read is made."""
    viewer, book = people["viewer"], items["book"]
    open_id, finished = _seed(viewer, book, "reading", "2026-01-01", None,
                              [("2026-01-01", None, None), ("2019-01-01", "2019-02-01", "finished")])
    signed_in(client, viewer)
    _delete(client, book, open_id)

    assert _summary(viewer, book) == ("read", "2019-01-01", "2019-02-01")
    assert _reads(viewer, book) == [(finished, "2019-01-01", "2019-02-01", "finished")]


def test_deleting_a_past_read_that_is_not_latest_leaves_the_summary(client, people, items):
    viewer, book = people["viewer"], items["book"]
    older, newer = _seed(viewer, book, "read", "2021-01-01", "2021-02-01",
                         [("2020-01-01", "2020-02-01", "finished"),
                          ("2021-01-01", "2021-02-01", "finished")])
    signed_in(client, viewer)
    _delete(client, book, older)

    assert _summary(viewer, book) == ("read", "2021-01-01", "2021-02-01")
    assert [r[0] for r in _reads(viewer, book)] == [newer]


def test_a_paused_book_stays_paused_when_an_older_read_is_deleted(client, people, items):
    viewer, book = people["viewer"], items["book"]
    open_id, older = _seed(viewer, book, "paused", "2026-01-01", None,
                           [("2026-01-01", None, None), ("2019-01-01", "2019-02-01", "finished")])
    signed_in(client, viewer)
    _delete(client, book, older)

    assert _summary(viewer, book) == ("paused", "2026-01-01", None)
    assert [r[0] for r in _reads(viewer, book)] == [open_id]


def test_clear_the_status_then_delete_an_older_read_keeps_it_cleared(client, people, items):
    """codex-R5: a cleared summary keeps closed reads as history; deleting one
    must not bring `read` back."""
    viewer, book = people["viewer"], items["book"]
    older, newer = _seed(viewer, book, "read", "2021-01-01", "2021-02-01",
                         [("2020-01-01", "2020-02-01", "finished"),
                          ("2021-01-01", "2021-02-01", "finished")])
    signed_in(client, viewer)
    cleared = client.post(f"/api/items/{book}/reading-status", data={"status": ""})
    assert cleared.status_code == 200
    assert _summary(viewer, book) == (None, None, None)

    _delete(client, book, older)

    assert _summary(viewer, book) == (None, None, None)
    assert [r[0] for r in _reads(viewer, book)] == [newer]


def test_want_to_read_then_delete_the_latest_read_keeps_want_to_read(client, people, items):
    viewer, book = people["viewer"], items["book"]
    older, newer = _seed(viewer, book, "want_to_read", None, None,
                         [("2020-01-01", "2020-02-01", "finished"),
                          ("2021-01-01", "2021-02-01", "finished")])
    signed_in(client, viewer)
    _delete(client, book, newer)

    assert _summary(viewer, book) == ("want_to_read", None, None)
    assert [r[0] for r in _reads(viewer, book)] == [older]


# --- access ----------------------------------------------------------------------


@pytest.mark.parametrize("action", ["edit", "delete"])
def test_another_members_read_is_404_under_both_sessions(client, people, items, action):
    owner, viewer, book = people["owner"], people["viewer"], items["book"]
    [owner_read] = _seed(owner, book, "read", "2020-01-01", "2020-02-01",
                         [("2020-01-01", "2020-02-01", "finished")])
    [viewer_read] = _seed(viewer, book, "read", "2022-01-01", "2022-02-01",
                          [("2022-01-01", "2022-02-01", "finished")])
    before = (_reads(owner, book), _summary(owner, book), _reads(viewer, book), _summary(viewer, book))

    for me, theirs in ((viewer, owner_read), (owner, viewer_read)):
        signed_in(client, me)
        if action == "edit":
            resp = _edit(client, book, theirs, "2023-01-01", "2023-02-01")
        else:
            resp = _delete(client, book, theirs)
        assert resp.status_code == 404, me["username"]
        assert _toast(resp) == {"message": "Not found", "type": "error"}

    assert (_reads(owner, book), _summary(owner, book),
            _reads(viewer, book), _summary(viewer, book)) == before


@pytest.mark.parametrize("which", ["hidden", "trashed"])
def test_an_item_the_reader_cannot_see_is_404_for_every_action(client, people, items, which):
    owner, viewer = people["owner"], people["viewer"]
    item_id = items[which]
    # The reader's own read of it, so a 404 is the item gate, not the lookup.
    reader = viewer if which == "hidden" else owner
    [read_id] = _seed(reader, item_id, "read", "2020-01-01", "2020-02-01",
                      [("2020-01-01", "2020-02-01", "finished")])
    signed_in(client, reader)
    for resp in (_add(client, item_id, "2019-01-01", "2019-02-01"),
                 _edit(client, item_id, read_id, "2021-01-01", "2021-02-01"),
                 _delete(client, item_id, read_id)):
        assert resp.status_code == 404
        assert _toast(resp) == {"message": "Not found", "type": "error"}
    assert _reads(reader, item_id) == [(read_id, "2020-01-01", "2020-02-01", "finished")]


def test_an_unknown_read_id_or_another_items_read_is_404(client, people, items, db):
    viewer, book = people["viewer"], items["book"]
    other = _insert_item(db, title="Other Volume", isbn="9780000000404", owned=1)
    db.commit()  # G48
    [elsewhere] = _seed(viewer, other, "read", "2020-01-01", "2020-02-01",
                        [("2020-01-01", "2020-02-01", "finished")])
    signed_in(client, viewer)
    for read_id in (999999, elsewhere):
        assert _edit(client, book, read_id, "2021-01-01", "2021-02-01").status_code == 404
        assert _delete(client, book, read_id).status_code == 404
    # A bad date on an unknown read is still a 404, not an inline error.
    assert _edit(client, book, 999999, "nope", "").status_code == 404
    assert _reads(viewer, other) == [(elsewhere, "2020-01-01", "2020-02-01", "finished")]


def test_a_post_without_the_csrf_header_is_refused(client, people, items):
    viewer, book = people["viewer"], items["book"]
    signed_in(client, viewer)
    client.headers.pop("X-CSRF-Token")
    resp = _add(client, book, "2019-01-01", "2019-02-01")
    assert resp.status_code == 403
    assert _reads(viewer, book) == []


@pytest.mark.parametrize("action", ["add", "edit", "delete"])
def test_a_deleted_reader_gets_the_expired_session_answer_and_nothing_is_written(
        client, people, items, ghost_user, action):
    """The read functions re-check the user before their view lookup, so a
    reader deleted after auth is a 401, not a 404 (G209/G210)."""
    viewer, owner, book = people["viewer"], people["owner"], items["book"]
    [owner_read] = _seed(owner, book, "read", "2020-01-01", "2020-02-01",
                         [("2020-01-01", "2020-02-01", "finished")])
    [read_id] = _seed(viewer, book, "read", "2020-01-01", "2020-02-01",
                      [("2020-01-01", "2020-02-01", "finished")])
    signed_in(client, viewer)
    ghost_user(viewer)
    if action == "add":
        resp = _add(client, book, "2019-01-01", "2019-02-01")
    elif action == "edit":
        resp = _edit(client, book, read_id, "2021-01-01", "2021-02-01")
    else:
        resp = _delete(client, book, read_id)
    assert resp.status_code == 401
    assert resp.text == "Unauthorized"
    with get_db() as db:
        assert [tuple(r) for r in db.execute("SELECT id FROM user_reads ORDER BY id")] == [(owner_read,)]


# --- wiring ----------------------------------------------------------------------


def test_the_static_delete_path_reaches_the_delete_handler():
    """G119: `/reads/{read_id}/delete` beside `/reads/{read_id}`."""
    from starlette.routing import Match

    from app.main import app
    from app.routers import items_reads

    def first(path):
        scope = {"type": "http", "method": "POST", "path": path, "root_path": ""}
        for route in app.router.routes:
            if route.matches(scope)[0] == Match.FULL:
                return route.endpoint
        return None

    assert first("/api/items/7/reads") is items_reads.add_read
    assert first("/api/items/7/reads/9") is items_reads.edit_read
    assert first("/api/items/7/reads/9/delete") is items_reads.delete_read


def test_every_history_control_swaps_the_section_and_keeps_a_stable_id(client, people, items):
    viewer, book = people["viewer"], items["book"]
    open_id, done_id = _seed(viewer, book, "reading", "2026-01-01", None,
                             [("2026-01-01", None, None), ("2019-01-01", "2019-02-01", "finished")])
    signed_in(client, viewer)
    html = client.get(f"/item/{book}").text
    history = re.search(r'<details[^>]*data-testid="reading-history".*?</details>', html, re.S).group(0)

    # The item page renders it closed; only a read route opens it.
    assert not _history_open(html)
    tags = re.findall(r'<(?:form|button)\b[^>]*hx-post="[^"]*/reads[^"]*"[^>]*>', history, re.S)
    assert len(tags) == 2 + 2 + 1  # an edit form and a delete per read, one add form
    for tag in tags:
        assert 'hx-target="#reading-status-section"' in tag and 'hx-swap="outerHTML"' in tag, tag
    for read_id in (open_id, done_id):
        assert f'id="read-edit-{read_id}"' in history
        delete = re.search(rf'<button[^>]*id="read-delete-{read_id}"[^>]*>', history, re.S).group(0)
        assert 'hx-confirm="Delete this read?"' in delete
    assert f'id="read-add-{book}"' in history
    # An open read offers no end date; a closed one does.
    assert f'id="read-ended-{open_id}"' not in history
    assert f'id="read-ended-{done_id}"' in history
    assert history.count('type="submit"') == 3


def test_a_past_finish_may_not_be_in_the_future(client, people, items):
    viewer, book = people["viewer"], items["book"]
    signed_in(client, viewer)
    today = date.today()
    # A reader ahead of the server's clock has tomorrow's date already.
    for days, message in ((2, "The date cannot be in the future"), (1, None)):
        resp = _add(client, book, "", (today + timedelta(days=days)).isoformat())
        assert ("read-error" in resp.text) is bool(message)
        assert (message or "Read added") in resp.text + resp.headers.get("HX-Trigger", "")
    assert len(_reads(viewer, book)) == 1


def test_a_future_finish_stored_before_does_not_block_an_edit_of_the_start(client, people, items):
    viewer, book = people["viewer"], items["book"]
    [read_id] = _seed(viewer, book, "read", "2020-01-01", "2099-02-01",
                      [("2020-01-01", "2099-02-01", "finished")])
    signed_in(client, viewer)
    assert "read-error" not in _edit(client, book, read_id, "2020-01-05", "2099-02-01").text
    assert _reads(viewer, book) == [(read_id, "2020-01-05", "2099-02-01", "finished")]
