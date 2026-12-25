"""Writers that name the signed-in user, with that user deleted mid-request.

Each test signs a user in, arms `ghost_user` so the account is deleted after
the request authenticates and before the route's write (decision 7), and
asserts the expired-session answer: 401 `Unauthorized` on `/api/` (no HX
header), or a 303 to `/login` on a page (`/join/…`). The affected table is
unchanged, and the call returns: TestClient re-raises a server exception, so
"no 500" is the request coming back at all.

The library-side writers (T9): invite create (both routes), invite accept,
checkout, scan Lend, approve and decline a borrow request, and the hidden-item
decline that trashing an item makes (`decline_pending_for_items`, codex-R1).

The personal writers (T10): ask to borrow, cancel a request (404, see its
test), mint an API token, save the Hardcover token and the notify settings,
set a reading status, turn on finished sharing, import finished Audiobookshelf books, rate an item (the funnel's `_personal_user`), a CSV
import (checked once, before the first row, codex-R3), and an archive import,
direct and staged (checked once, at the top of the apply, codex-B1).

The client fixtures share one TestClient (G173): a test seeds through its own
committed connection before the first request (G48), and a second user stands
in for the fixture admin wherever the deleted user would otherwise be the only
one left.
"""

import io
from contextlib import contextmanager

import pytest

from app import household
from app.database import get_db
from app.services import invites
from tests.conftest import (
    _create_user,
    _insert_borrow_request,
    _insert_borrower,
    _insert_item,
    signed_in,
)


@contextmanager
def _seed(hid=1):
    """A committed connection in library `hid`, no user scope."""
    with household.household_scope(hid), household.user_scope(None), get_db() as db:
        yield db


def _rows(table, where="1", params=()):
    with household.household_scope(None), get_db() as db:
        return [dict(r) for r in db.execute(f"SELECT * FROM {table} WHERE {where} ORDER BY rowid", params)]


def _count(table):
    return len(_rows(table))


def _gone(user):
    return not _rows("users", "id = ?", (user["id"],))


def _assert_expired_api(resp):
    assert resp.status_code == 401
    assert resp.text == "Unauthorized"


# --- invites ----------------------------------------------------------------

def test_invite_create_by_a_deleted_owner_answers_401_and_writes_nothing(client, admin_user, ghost_user):
    owner = _create_user("owner2", "password123", "Owner Two", "admin")
    signed_in(client, owner)
    ghost_user(owner)
    before = _count("household_invites")
    resp = client.post("/api/library/invites", data={"role": "viewer", "label": "x"},
                       follow_redirects=False)
    _assert_expired_api(resp)
    assert _count("household_invites") == before
    assert _gone(owner)


def test_library_create_by_a_deleted_server_admin_answers_401_and_writes_nothing(
        client, admin_user, ghost_user):
    root = _create_user("root2", "password123", "Root Two", "admin")
    signed_in(client, root)
    ghost_user(root)
    libraries, invites_before = _count("households"), _count("household_invites")
    resp = client.post("/api/libraries", data={"name": "Ghost Library"}, follow_redirects=False)
    _assert_expired_api(resp)
    # The library row written before the invite rolls back with it.
    assert _count("households") == libraries
    assert _count("household_invites") == invites_before
    assert _gone(root)


def test_a_creator_less_invite_still_mints(admin_user):
    """`created_by=None` (a script, a test seed) skips the re-read (codex-R5)."""
    with _seed(None) as db:
        created = invites.create(db, 1, "viewer")
    assert _rows("household_invites", "id = ?", (created["id"],))[0]["created_by"] is None


def test_invite_accept_by_a_deleted_user_redirects_to_login_and_spends_nothing(
        client, admin_user, ghost_user):
    with _seed(None) as db:
        db.execute("INSERT INTO households (id, name) VALUES (2, 'Second Shelf')")
        token = invites.create(db, 2, "member", created_by=admin_user["id"])["token"]
    joiner = _create_user("joiner", "password123", "Joiner", "viewer")
    signed_in(client, joiner)
    ghost_user(joiner)
    resp = client.post(f"/join/{token}", follow_redirects=False)
    assert resp.status_code == 303
    assert resp.headers["location"] == "/login"
    [invite] = _rows("household_invites", "household_id = 2")
    assert invite["used_at"] is None and invite["used_by"] is None
    assert _rows("household_members", "household_id = 2") == []
    assert _gone(joiner)


# --- loans ------------------------------------------------------------------

@pytest.fixture
def editor():
    return _create_user("eddie", "password123", "Eddie", "editor")


@pytest.fixture
def lendable(admin_user):
    with _seed() as db:
        item_id = _insert_item(db, title="Lendable", isbn="9780000000125")
        borrower_id = _insert_borrower(db, "Alice")
    return item_id, borrower_id


def test_checkout_by_a_deleted_editor_answers_401_and_writes_no_loan(
        client, editor, lendable, ghost_user):
    item_id, borrower_id = lendable
    signed_in(client, editor)
    ghost_user(editor)
    resp = client.post(f"/api/items/{item_id}/checkout",
                       data={"borrower_id": str(borrower_id), "due_days": "14"},
                       follow_redirects=False)
    _assert_expired_api(resp)
    assert _count("checkouts") == 0
    assert _gone(editor)


def test_scan_lend_by_a_deleted_editor_answers_401_and_writes_no_loan(
        client, editor, lendable, ghost_user):
    _, borrower_id = lendable
    signed_in(client, editor)
    ghost_user(editor)
    resp = client.post("/api/scan", data={"isbn": "9780000000125", "mode": "lend",
                                          "borrower_id": str(borrower_id)},
                       follow_redirects=False)
    _assert_expired_api(resp)
    assert _count("checkouts") == 0
    assert _gone(editor)


# --- borrow requests --------------------------------------------------------

@pytest.fixture
def pending(admin_user):
    viewer = _create_user("vic", "password123", "Vic", "viewer")
    with _seed() as db:
        book = _insert_item(db, title="Dune", isbn="9780000000101")
        request_id = _insert_borrow_request(db, book, viewer["id"], note="please")
    return {"id": request_id, "item_id": book, "viewer": viewer}


def _request_row(request_id):
    return _rows("borrow_requests", "id = ?", (request_id,))[0]


@pytest.mark.parametrize("action", ["approve", "decline"])
def test_a_deleted_owner_deciding_a_request_answers_401_and_leaves_it_pending(
        client, pending, ghost_user, action):
    owner = _create_user(f"owner_{action}", "password123", "Owner", "admin")
    signed_in(client, owner)
    ghost_user(owner)
    borrowers = _count("borrowers")
    resp = client.post(f"/api/borrow-requests/{pending['id']}/{action}",
                       data={"due_days": "7"} if action == "approve" else {"reply": "no"},
                       follow_redirects=False)
    _assert_expired_api(resp)
    row = _request_row(pending["id"])
    assert (row["status"], row["decided_by"], row["checkout_id"]) == ("pending", None, None)
    assert _count("checkouts") == 0
    # Approve's borrower get-or-create rolls back too.
    assert _count("borrowers") == borrowers
    assert _gone(owner)


def test_trashing_an_item_with_a_pending_request_by_a_deleted_editor_answers_401(
        client, editor, pending, ghost_user):
    """Trash declines the item's pending requests with `decided_by` = the scope
    user (`decline_pending_for_items`, codex-R1). A deleted editor's trash
    answers as an expired session; the item stays live and the request pending."""
    signed_in(client, editor)
    ghost_user(editor)
    resp = client.delete(f"/api/items/{pending['item_id']}", follow_redirects=False)
    _assert_expired_api(resp)
    [item] = _rows("items", "id = ?", (pending["item_id"],))
    assert item["deleted_at"] is None
    row = _request_row(pending["id"])
    assert (row["status"], row["decided_by"]) == ("pending", None)
    assert _gone(editor)


# --- personal writers (T10) -------------------------------------------------

@pytest.fixture
def book(admin_user):
    with _seed() as db:
        return _insert_item(db, title="Personal Copy", isbn="9780000000132", owned=1)


def test_a_borrow_request_by_a_deleted_viewer_answers_401_and_writes_nothing(
        client, book, ghost_user):
    """The re-read runs first under the lock (codex-R4): a deleted viewer has
    lost their membership too, so a later re-read would answer the role
    check's 403 instead of the expired session."""
    viewer = _create_user("asker", "password123", "Asker", "viewer")
    signed_in(client, viewer)
    ghost_user(viewer)
    resp = client.post(f"/api/items/{book}/borrow-request", data={"note": "please"},
                       follow_redirects=False)
    _assert_expired_api(resp)
    assert _count("borrow_requests") == 0
    assert _gone(viewer)


def test_cancelling_a_request_as_a_deleted_viewer_answers_404_and_writes_nothing(
        client, pending, ghost_user):
    """Accepted as 404, not 401 (codex-R4): deleting the user cascades away
    their memberships and their requests, so the cross-library lookup finds
    nothing and the route answers as for a missing request, before any
    write. No 500, and nothing is cancelled."""
    viewer = pending["viewer"]
    signed_in(client, viewer)
    ghost_user(viewer)
    resp = client.post(f"/api/borrow-requests/{pending['id']}/cancel", follow_redirects=False)
    assert resp.status_code == 404
    assert _rows("borrow_requests", "status = 'cancelled'") == []
    assert _gone(viewer)


def test_minting_an_api_token_as_a_deleted_viewer_answers_401_and_writes_nothing(
        client, admin_user, ghost_user):
    viewer = _create_user("minter", "password123", "Minter", "viewer")
    signed_in(client, viewer)
    ghost_user(viewer)
    resp = client.post("/api/tokens", data={"name": "homepage"}, follow_redirects=False)
    _assert_expired_api(resp)
    assert _count("api_tokens") == 0
    assert _gone(viewer)


@pytest.mark.parametrize("path, data", [
    ("/api/account/hardcover", {"hardcover_token": "hc-personal-secret-0123456789"}),
    ("/api/account/notify", {"notify_url": "https://ntfy.example/personal-topic-0123",
                             "notify_format": "ntfy"}),
    ("/api/account/start-page", {"start_page": "browse"}),
    ("/api/account/audiobookshelf", {"abs_token": "abs-personal-secret-0123456789"}),
    ("/api/account/theme", {"theme": "light"}),
], ids=["hardcover", "notify", "start-page", "audiobookshelf", "theme"])
def test_saving_account_settings_as_a_deleted_user_answers_401_and_writes_nothing(
        client, admin_user, ghost_user, monkeypatch, path, data):
    # With no Audiobookshelf address its route refuses, and would write nothing anyway.
    monkeypatch.setenv("ABS_URL", "http://abs.example")
    # An owner: only an owner or member may set a notify URL.
    owner = _create_user("settler", "password123", "Settler", "admin")
    signed_in(client, owner)
    ghost_user(owner)
    resp = client.post(path, data=data, follow_redirects=False)
    _assert_expired_api(resp)
    assert _count("user_settings") == 0
    assert _gone(owner)


def test_importing_finished_books_as_a_deleted_reader_answers_401_and_writes_nothing(
        client, book, monkeypatch):
    """Deleted while Audiobookshelf answers: `ghost_user` would delete the
    reader's key with them, and the route would refuse before its writes."""
    from app.services import audiobookshelf, user_settings
    monkeypatch.setenv("ABS_URL", "http://abs.example")
    reader = _create_user("listener", "password123", "Listener", "viewer")
    with _seed(None) as db:
        db.execute("UPDATE items SET abs_id = 'li_1' WHERE id = ?", (book,))
        user_settings.put(db, reader["id"], "abs_token", "abs-personal-secret-0123456789")
        user_settings.put(db, reader["id"], "abs_token_url", "http://abs.example")

    async def answer(url, key):
        with _seed(None) as db:
            db.execute("DELETE FROM users WHERE id = ?", (reader["id"],))
        return audiobookshelf.FinishedListens("usr_1", "listener", [
            audiobookshelf.Finish("p-1:1000", "li_1", 1000, "2026-03-14", None)], 0)

    monkeypatch.setattr(audiobookshelf, "finished_listens", answer)
    signed_in(client, reader)
    resp = client.post("/api/account/audiobookshelf/import", follow_redirects=False,
                       data={"account_id": "usr_1", "pick": f"5:{book}:0:p-1:1000"})
    _assert_expired_api(resp)
    assert _count("user_reads") == 0
    assert _count("user_item_state") == 0
    assert _gone(reader)


def test_sharing_finished_items_as_a_deleted_member_answers_401(client, admin_user, ghost_user):
    """The membership goes with the account (G210), so the row count proves
    nothing here: only the sign-in answer does."""
    member = _create_user("sharer", "password123", "Sharer", "editor")
    signed_in(client, member)
    ghost_user(member)
    resp = client.post("/api/account/share-finished/1", data={"on": "1"}, follow_redirects=False)
    _assert_expired_api(resp)
    assert _gone(member)
    assert not _rows("household_members", "share_finished = 1")


def test_marking_an_item_read_as_a_deleted_viewer_answers_401_and_writes_nothing(
        client, book, ghost_user):
    viewer = _create_user("reader", "password123", "Reader", "viewer")
    signed_in(client, viewer)
    ghost_user(viewer)
    [before] = _rows("items", "id = ?", (book,))
    resp = client.post(f"/api/items/{book}/reading-status", data={"status": "read"},
                       follow_redirects=False)
    _assert_expired_api(resp)
    assert _count("user_reads") == 0
    assert _count("user_item_state") == 0
    assert _rows("items", "id = ?", (book,)) == [before]
    assert _gone(viewer)


def test_rating_an_item_as_a_deleted_viewer_answers_401_and_writes_nothing(
        client, book, ghost_user):
    """The rating reaches the update funnel, whose `_personal_user` re-reads
    the user before the item UPDATE and the `user_item_state` upsert (codex-R3)."""
    viewer = _create_user("rater", "password123", "Rater", "viewer")
    signed_in(client, viewer)
    ghost_user(viewer)
    [before] = _rows("items", "id = ?", (book,))
    resp = client.post(f"/api/items/{book}/rating", data={"rating": "8"},
                       follow_redirects=False)
    _assert_expired_api(resp)
    assert _count("user_item_state") == 0
    # The item statement before the upsert is not written either (updated_at).
    assert _rows("items", "id = ?", (book,)) == [before]
    assert _gone(viewer)


def test_a_csv_import_by_a_deleted_owner_answers_401_and_imports_no_row(
        client, admin_user, ghost_user):
    """Checked once, before the first row (codex-R3). The first row carries no
    personal field and the second a rating: checked inside the loop only, the
    per-row `except Exception` would record the second as an error and commit
    the first."""
    owner = _create_user("importer", "password123", "Importer", "admin")
    signed_in(client, owner)
    ghost_user(owner)
    items_before = _count("items")
    content = ("title,authors,media_type,rating\n"
               "Plain Row,Someone,book,\n"
               "Rated Row,Someone Else,book,8\n")
    resp = client.post("/api/import/csv",
                       files={"file": ("import.csv", io.BytesIO(content.encode()), "text/csv")},
                       data={"mode": "skip"}, follow_redirects=False)
    _assert_expired_api(resp)
    assert _count("items") == items_before
    assert _count("user_item_state") == 0
    assert _gone(owner)


def test_a_saved_search_by_a_deleted_reader_answers_401_and_writes_nothing(
        client, admin_user, viewer_user, ghost_user):
    signed_in(client, viewer_user)
    ghost_user(viewer_user)
    resp = client.post("/api/saved-searches", data={
        "household_id": "1", "name": "Moon", "q": "moon", "sort": "newest"})
    _assert_expired_api(resp)
    assert _count("saved_searches") == 0
    assert _gone(viewer_user)


def test_a_saved_search_rename_by_a_deleted_reader_answers_401(
        client, admin_user, viewer_user, ghost_user):
    with _seed(None) as db:
        search = db.execute(
            "INSERT INTO saved_searches (household_id, user_id, name, query) "
            "VALUES (1, ?, 'Moon', 'q=moon&sort=newest') RETURNING id",
            (viewer_user["id"],)).fetchone()[0]
    signed_in(client, viewer_user)
    ghost_user(viewer_user)
    _assert_expired_api(client.post(
        f"/api/saved-searches/{search}/rename", data={"household_id": "1", "name": "Sun"}))
    # The row goes with its reader (the foreign key), so the 401 is the pin.
    assert _count("saved_searches") == 0
    assert _gone(viewer_user)


# --- archive imports (codex-B1) -----------------------------------------------

@pytest.mark.parametrize("staged", [False, True], ids=["direct", "staged"])
def test_an_archive_import_by_a_deleted_owner_answers_401_and_imports_nothing(
        client, admin_user, ghost_user, tmp_path, staged):
    """Checked once, under the apply's lock and before any write, on both
    entry points (`/api/import/archive` and `/plan` then `/apply`). The first
    record carries reading history and the second a rating: checked only in
    the writers, the per-record `except Exception` would report each as an
    error and commit the first. The preview runs while the owner still
    exists, so the staged path reaches apply with a real plan."""
    from tests.test_archive import _preview, _zip_for
    owner = _create_user("archiver", "password123", "Archiver", "admin")
    signed_in(client, owner)
    archive = _zip_for(tmp_path, {
        "items": [
            {"id": 1, "title": "Ordinary archive row", "media_type": "book",
             "isbn": "9780000000125"},
            {"id": 2, "title": "Personal archive row", "media_type": "book",
             "isbn": "9780000000309", "rating": 8},
        ],
        "reads": [{"item_id": 1, "outcome": "finished"}],
    }).read_bytes()
    form = {"mode": "skip"}
    if staged:
        form["upload_id"] = _preview(client, archive)
    items_before = _count("items")
    ghost_user(owner)

    if staged:
        resp = client.post("/api/import/archive/apply", data=form, follow_redirects=False)
    else:
        resp = client.post("/api/import/archive", data=form, follow_redirects=False,
                           files={"file": ("a.zip", io.BytesIO(archive), "application/zip")})

    _assert_expired_api(resp)
    assert _count("items") == items_before
    assert _count("user_reads") == 0
    assert _count("user_item_state") == 0
    assert _gone(owner)
