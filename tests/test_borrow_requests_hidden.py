"""Hiding an item declines its pending borrow requests.

An item is hidden when it is made private or moved to Trash. Its pending
requests used to stay `pending`: the library's page and badge drop them
(`ACTIONABLE_CONDITION`), the requester's Borrowing page drops them too, and
nobody could act on them. Now every transition that hides an item declines
them in the same transaction (`borrow_requests.decline_pending_for_items`).

One test per transition. Each asserts the row (declined, the actor as
`decided_by`, no reply), the requester's Borrowing page (declined, no title),
and one notice with the generic text. `send_notification` is replaced by a
recorder (G115). The requester, Vic, views library 1 and owns library 2, so
`borrow_notify` treats him as a notice target.
"""

from contextlib import contextmanager
from unittest.mock import patch

import pytest

from app import household
from app.database import get_db
from app.services import borrow_notify, item_write, user_settings
from app.services import borrow_requests as br
from tests.conftest import (
    _create_user,
    _insert_borrow_request,
    _insert_item,
    signed_in,
)
from tests.test_archive_fidelity import _library, _post_zip

SECRET = "SECRETTITLE-MARKER"
VIC_URL = "https://vic.example/topic"
GENERIC = "an item — declined"


@contextmanager
def _seed(hid=1):
    with household.household_scope(hid), household.user_scope(None), get_db() as db:
        yield db


def _row(request_id):
    with get_db() as db:
        return dict(db.execute(
            "SELECT status, reply, decided_by, decided_at FROM borrow_requests WHERE id = ?",
            (request_id,)).fetchone())


@pytest.fixture
def people(client):
    p = {
        "olive": _create_user("olive", "password123", "Olive", "admin"),
        "mia": _create_user("mia", "password123", "Mia", "editor"),
        "vic": _create_user("vic", "password123", "Vic", "viewer"),
    }
    with get_db() as db:
        db.execute("INSERT INTO households (id, name) VALUES (2, 'Vic home')")
        db.execute("INSERT INTO household_members (household_id, user_id, role) "
                   "VALUES (2, ?, 'owner')", (p["vic"]["id"],))
        user_settings.put(db, p["vic"]["id"], "notify_url", VIC_URL)
    return p


@pytest.fixture
def sent():
    calls = []

    async def recorder(url, title, message, fmt="ntfy"):
        calls.append({"url": url, "title": title, "body": message})
        return True

    with patch("app.services.notify.send_notification", new=recorder):
        yield calls


@pytest.fixture
def asked(people):
    """A secret-titled item in library 1 with Vic's pending request on it."""
    with _seed() as db:
        item = _insert_item(db, title=SECRET, isbn="9780000000101")
        rid = _insert_borrow_request(db, item, people["vic"]["id"])
    return {"item": item, "request": rid}


def _assert_declined(client, people, sent, rid, decided_by, n_notices=1):
    """The three halves of the remedy, in consequence order (G31)."""
    row = _row(rid)
    assert row["status"] == "declined"
    assert row["reply"] is None
    assert row["decided_by"] == decided_by
    assert row["decided_at"] is not None

    signed_in(client, people["vic"])
    html = client.get("/borrowing").text
    assert SECRET not in html
    li = html.split(f'data-request-id="{rid}"', 1)[1].split("</li>", 1)[0]
    assert li.lstrip().startswith('data-status="declined"')
    assert 'data-testid="borrowing-hidden-item"' in li
    assert "Declined" in li

    assert len(sent) == n_notices
    assert all(c["url"] == VIC_URL for c in sent)
    assert all(c["body"] == GENERIC for c in sent)
    assert all(c["title"] == "Shelf · Library: borrow request declined" for c in sent)


# --- one test per transition ---------------------------------------------------


def test_edit_to_private_declines(client, people, asked, sent):
    signed_in(client, people["mia"])
    resp = client.post(f"/api/items/{asked['item']}",
                       data={"visibility": "private", "original_visibility": "household"},
                       follow_redirects=False)
    assert resp.status_code == 303
    _assert_declined(client, people, sent, asked["request"], people["mia"]["id"])


def test_bulk_visibility_declines(client, people, asked, sent):
    signed_in(client, people["mia"])
    resp = client.post("/api/items/bulk-visibility",
                       json={"item_ids": [asked["item"]], "visibility": "private"})
    assert resp.json()["ok"] is True
    _assert_declined(client, people, sent, asked["request"], people["mia"]["id"])


def test_trash_declines(client, people, asked, sent):
    signed_in(client, people["mia"])
    assert client.delete(f"/api/items/{asked['item']}").status_code == 200
    _assert_declined(client, people, sent, asked["request"], people["mia"]["id"])


def test_bulk_trash_declines_each(client, people, asked, sent):
    """Browse's bulk Delete is one DELETE per item (`browse.js` bulkDelete)."""
    with _seed() as db:
        other = _insert_item(db, title=SECRET + " 2", isbn="9780000000118")
        rid2 = _insert_borrow_request(db, other, people["vic"]["id"])
    signed_in(client, people["mia"])
    for item in (asked["item"], other):
        assert client.delete(f"/api/items/{item}").status_code == 200
    _assert_declined(client, people, sent, asked["request"], people["mia"]["id"], n_notices=2)
    assert _row(rid2)["status"] == "declined"


def test_merge_that_tightens_the_kept_row_declines(client, people, asked, sent):
    """The merged-away row is private, so `merge_fill` makes the kept row
    private through the update funnel."""
    with _seed() as db:
        other = _insert_item(db, title="Dup", isbn="9780000000118")
        db.execute("UPDATE items SET visibility = 'private' WHERE id = ?", (other,))
    signed_in(client, people["olive"])
    resp = client.post("/api/items/merge", json={"keep_id": asked["item"], "merge_ids": [other]})
    assert resp.json()["ok"] is True
    _assert_declined(client, people, sent, asked["request"], people["olive"]["id"])


def test_merge_onto_a_kept_row_already_private_declines_what_moved(client, people, sent):
    """The request rides `_reparent_requests` onto a private kept row; no
    visibility is written, so the funnel hook never runs."""
    with _seed() as db:
        keep = _insert_item(db, title=SECRET, isbn="9780000000101")
        db.execute("UPDATE items SET visibility = 'private' WHERE id = ?", (keep,))
        other = _insert_item(db, title="Visible dup", isbn="9780000000118")
        rid = _insert_borrow_request(db, other, people["vic"]["id"])
    signed_in(client, people["olive"])
    resp = client.post("/api/items/merge", json={"keep_id": keep, "merge_ids": [other]})
    assert resp.json()["ok"] is True
    _assert_declined(client, people, sent, rid, people["olive"]["id"])


def test_archive_import_that_tightens_declines(client, people, asked, sent, tmp_path):
    path = _library(tmp_path, items=[{"id": 1, "title": SECRET, "media_type": "book",
                                      "isbn": "9780000000101", "visibility": "private"}])
    signed_in(client, people["olive"])
    report = _post_zip(client, "/api/import/archive", path, mode="update").json()
    assert report["updated"] == 1 and report["errors"] == [], report
    _assert_declined(client, people, sent, asked["request"], people["olive"]["id"])


# --- what it does not do --------------------------------------------------------


def test_restore_or_unhide_reopens_nothing(client, people, asked, sent):
    signed_in(client, people["mia"])
    client.delete(f"/api/items/{asked['item']}")
    client.post("/api/trash/items/restore", data={"item_id": [str(asked["item"])]})
    client.post("/api/items/bulk-visibility",
                json={"item_ids": [asked["item"]], "visibility": "private"})
    client.post("/api/items/bulk-visibility",
                json={"item_ids": [asked["item"]], "visibility": "household"})
    with get_db() as db:
        assert tuple(db.execute("SELECT deleted_at, visibility FROM items WHERE id = ?",
                          (asked["item"],)).fetchone()) == (None, "household")
    assert _row(asked["request"])["status"] == "declined"
    assert len(sent) == 1
    with household.household_scope(1), household.user_scope(people["mia"]["id"]), \
            get_db() as db:
        assert br.pending_count(db) == 0


def test_other_items_and_libraries_are_untouched(client, people, asked, sent):
    with _seed() as db:
        visible = _insert_item(db, title="Visible", isbn="9780000000118")
        rid_visible = _insert_borrow_request(db, visible, people["vic"]["id"])
    mia_home = _create_user("max", "password123", "Max", "viewer")
    with _seed(2) as db:
        theirs = _insert_item(db, title="Theirs", isbn="9780000000125", household_id=2)
        db.execute("INSERT INTO household_members (household_id, user_id, role) "
                   "VALUES (2, ?, 'viewer')", (mia_home["id"],))
        rid_theirs = _insert_borrow_request(db, theirs, mia_home["id"], household_id=2)
        # Library 2's item is trashed, so only the household predicate keeps
        # a library-1 call from declining its request.
        db.execute("UPDATE items SET deleted_at = datetime('now') WHERE id = ?", (theirs,))

    signed_in(client, people["mia"])
    client.post("/api/items/bulk-visibility",
                json={"item_ids": [asked["item"]], "visibility": "private"})
    with household.household_scope(1), household.user_scope(None), get_db() as db:
        assert br.decline_pending_for_items(db, [theirs, visible]) == []

    assert _row(asked["request"])["status"] == "declined"
    assert _row(rid_visible)["status"] == "pending"
    assert _row(rid_theirs)["status"] == "pending"


def test_a_hide_with_no_user_records_no_decider(people, asked):
    """A sync trashes with no user in scope: `decided_by` stays NULL."""
    queued = []
    with patch.object(borrow_notify, "dispatch", new=queued.extend):
        with household.household_scope(1), household.user_scope(None), get_db() as db:
            db.execute("BEGIN IMMEDIATE")
            assert item_write.trash_item(db, asked["item"]) is True
            assert queued == []  # nothing is handed off before the commit
            db.commit()
    assert _row(asked["request"])["decided_by"] is None
    assert [r.info["request_id"] for r in queued] == [asked["request"]]
    assert queued[0].info["item_title"] is None


def test_a_rolled_back_hide_sends_nothing_and_declines_nothing(people, asked):
    queued = []
    with patch.object(borrow_notify, "dispatch", new=queued.extend):
        with household.household_scope(1), household.user_scope(None), get_db() as db:
            db.execute("BEGIN IMMEDIATE")
            item_write.trash_item(db, asked["item"])
            db.rollback()
    assert queued == []
    assert _row(asked["request"])["status"] == "pending"


def test_a_notice_for_a_decline_undone_since_is_not_sent(people, asked, sent):
    """A savepoint rollback leaves `after_commit`'s callback in place, so
    `plan` re-reads the row before a hidden decline is sent."""
    result = br.Result(br.DECLINED, {
        "request_id": asked["request"], "household_id": 1, "item_id": asked["item"],
        "item_title": None, "requester_id": people["vic"]["id"],
        "requester_name": "Vic", "reply": None, "hidden": True,
    })
    assert borrow_notify.plan(result) == []


def test_a_failing_notifier_never_fails_the_hide(client, people, asked, sent):
    def boom(results):
        raise RuntimeError("notifier down")

    signed_in(client, people["mia"])
    with patch.object(borrow_notify, "dispatch", new=boom):
        assert client.delete(f"/api/items/{asked['item']}").status_code == 200
    assert _row(asked["request"])["status"] == "declined"
    with get_db() as db:
        assert db.execute("SELECT deleted_at FROM items WHERE id = ?",
                          (asked["item"],)).fetchone()[0] is not None


def test_inside_a_route_the_notice_is_the_responses_background_task(client, people, asked, sent):
    """`collect_response_tasks` hands the route's tasks to `dispatch`; the
    detached-thread path is for work with no request."""
    def no_thread(results):
        raise AssertionError("a route's notice took the no-request path")

    signed_in(client, people["mia"])
    with patch.object(borrow_notify, "_send_now", new=no_thread):
        assert client.delete(f"/api/items/{asked['item']}").status_code == 200
    assert [c["body"] for c in sent] == [GENERIC]


def test_with_no_request_the_notice_is_sent_from_a_thread(people, asked, sent):
    import threading

    with household.household_scope(1), household.user_scope(None), get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        item_write.trash_item(db, asked["item"])
        db.commit()
    for t in threading.enumerate():
        if t.name == "borrow-notify":
            t.join(timeout=10)
    assert [c["body"] for c in sent] == [GENERIC]


# --- review minors: one notice per requester per hide, no duplicate, no loss ---


def _join_notify_threads():
    import threading

    for t in threading.enumerate():
        if t.name == "borrow-notify":
            t.join(timeout=10)


def test_a_bulk_hide_sends_one_notice_per_requester_naming_the_count(client, people, asked, sent):
    """Review minor 1: a bulk hide used to queue one identical push per request."""
    with _seed() as db:
        more = [_insert_item(db, title=f"{SECRET} {n}", isbn=f"97800000001{n}{n}")
                for n in (1, 2)]
        rids = [asked["request"]] + [_insert_borrow_request(db, i, people["vic"]["id"])
                                     for i in more]
    signed_in(client, people["mia"])
    resp = client.post("/api/items/bulk-visibility",
                       json={"item_ids": [asked["item"], *more], "visibility": "private"})
    assert resp.json()["ok"] is True
    assert [_row(r)["status"] for r in rids] == ["declined"] * 3
    assert [(c["url"], c["body"]) for c in sent] == [(VIC_URL, "3 requests declined")]


def test_a_decline_undone_by_a_savepoint_and_redone_sends_one_notice(people, asked, sent):
    """Review minor 2: `after_commit` dedupes callbacks by identity only, and
    `ROLLBACK TO` does not drop one, so the redo used to queue a second."""
    with household.household_scope(1), household.user_scope(None), get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("SAVEPOINT a")
        assert item_write.trash_item(db, asked["item"]) is True
        db.execute("ROLLBACK TO a")
        db.execute("RELEASE a")
        assert item_write.trash_item(db, asked["item"]) is True
        db.commit()
    _join_notify_threads()
    assert [c["body"] for c in sent] == [GENERIC]


def test_a_task_spawned_by_a_request_still_sends_after_the_response(client, people, asked, sent):
    """Review minor 3: a task created inside a request runs in a copy of the
    request's context, so it saw that response's background tasks after they
    had already run, and its notice was lost. Running the hide in a context
    copied inside the route, after the response, is what such a task does."""
    import contextvars

    captured = []

    async def spawn():
        captured.append(contextvars.copy_context())
        return {"ok": True}

    client.app.add_api_route("/api/__test_spawn_hide", spawn, methods=["GET"])
    try:
        signed_in(client, people["mia"])
        assert client.get("/api/__test_spawn_hide").status_code == 200
    finally:
        client.app.router.routes[:] = [
            r for r in client.app.router.routes
            if getattr(r, "path", None) != "/api/__test_spawn_hide"]
    [ctx] = captured

    def hide():
        with household.household_scope(1), household.user_scope(people["mia"]["id"]), \
                get_db() as db:
            db.execute("BEGIN IMMEDIATE")
            item_write.trash_item(db, asked["item"])
            db.commit()

    ctx.run(hide)
    _join_notify_threads()
    assert _row(asked["request"])["status"] == "declined"
    assert [c["body"] for c in sent] == [GENERIC]
