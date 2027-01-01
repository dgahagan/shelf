"""Borrowed items in the rest of Shelf (#368, step 3): the Browse filter, the bulk
edit, the scan card, the API field, the archive and Trash."""

import json
import zipfile
from contextlib import contextmanager
from datetime import date, timedelta

import pytest

from app import household
from app.database import get_db
from app.services import archive, borrowings, item_write, lists
from tests.conftest import (
    _add_member, _create_user, _insert_borrower, _insert_item, _insert_location, signed_in,
)
from tests.test_features_gate import off

LATE = (date.today() - timedelta(days=1)).isoformat()
SOON = (date.today() + timedelta(days=10)).isoformat()
TODAY = date.today().isoformat()
BULK = "/api/borrowings/bulk"


@contextmanager
def _db():
    """Each step commits on its own connection before a request (G48)."""
    with get_db() as db:
        yield db


def _item(title="Dune", **kw):
    with _db() as db:
        return _insert_item(db, **{"title": title, "isbn": None, "owned": 0, **kw})


def _borrow(item_id, user, lender="City library", due=SOON):
    with _db() as db:
        borrowings.start(db, item_id, lender=lender, due_date=due, user_id=user["id"])
        return borrowings.open_loan(db, item_id)["id"]


def _loan(item_id):
    with _db() as db:
        return borrowings.open_loan(db, item_id)


def _terms(item_id):
    loan = _loan(item_id)
    return loan and (loan["lender"], loan["due_date"])


def _owned(item_id):
    with _db() as db:
        return db.execute("SELECT owned FROM items WHERE id = ?", (item_id,)).fetchone()[0]


def _bulk(client, ids, **body):
    return client.post(BULK, json={"item_ids": ids, **body})


# --- The Browse filter ---


@pytest.mark.parametrize("path", ["/browse", "/api/search"])
def test_the_filter_lists_what_is_borrowed_now_with_its_count(editor_client, editor_user, path):
    here, back, ours = _item("Here"), _item("Back"), _item("Ours", owned=1)
    _borrow(here, editor_user)
    loan = _borrow(back, editor_user)
    with _db() as db:
        borrowings.give_back(db, loan)
    page = editor_client.get(path).text
    assert 'id="borrowed-filter"' in page and "Borrowed (1)" in page
    page = editor_client.get(path, params={"borrowed": "1"}).text
    assert f'data-item-id="{here}"' in page
    assert f'data-item-id="{back}"' not in page and f'data-item-id="{ours}"' not in page
    assert '<option value="1" selected>Borrowed (1)</option>' in page


def test_the_count_follows_the_other_filters(editor_client, editor_user):
    _borrow(_item("A book"), editor_user)
    _borrow(_item("A film", media_type="dvd"), editor_user)
    assert "Borrowed (2)" in editor_client.get("/api/search").text
    assert "Borrowed (1)" in editor_client.get("/api/search?media_type_filter=dvd").text
    assert "Borrowed (0)" in editor_client.get("/api/search?media_type_filter=cd").text


def test_the_filter_shows_only_while_it_is_of_use(editor_client, editor_user):
    item = _item()
    page = editor_client.get("/browse").text
    assert 'id="borrowed-filter"' not in page and 'id="borrow-filter-control"' in page
    _borrow(item, editor_user)
    off("lending")
    assert 'id="borrowed-filter"' not in editor_client.get("/browse").text
    # A saved link still filters, and its control is there to clear it.
    page = editor_client.get("/browse?borrowed=1").text
    assert 'id="borrowed-filter"' in page and f'data-item-id="{item}"' in page


def test_the_filter_hides_a_private_item_and_another_library(client, editor_user, viewer_user):
    hidden = _item("Hidden")
    _borrow(hidden, editor_user)
    with _db() as db:
        item_write.update_item_fields(db, hidden, {"visibility": "private"})
    signed_in(client, viewer_user)
    page = client.get("/browse?borrowed=1").text
    assert f'data-item-id="{hidden}"' not in page and "Borrowed (0)" in page
    assert 'id="borrowed-filter"' not in client.get("/browse").text


# --- Bulk edit ---


def test_bulk_starts_a_loan_for_each_item(editor_client, editor_user):
    ids = [_item("One"), _item("Two", wishlisted=True)]
    answer = _bulk(editor_client, ids, lender="  City   library ", due_date=SOON).json()
    assert answer == {"ok": True, "updated": 2, "skipped_ids": [], "message": "Updated 2 items."}
    for item in ids:
        loan = _loan(item)
        assert (loan["lender"], loan["due_date"]) == ("City library", SOON)
        assert loan["borrowed_on"] == TODAY and loan["recorded_by"] == editor_user["id"]
    with _db() as db:
        assert lists.is_member(db, lists.WISHLIST, ids[1])


def test_bulk_leaves_an_owned_item_alone_and_says_so(editor_client):
    ours, other = _item("Ours", owned=1), _item("Other")
    answer = _bulk(editor_client, [ours, other], lender="Anna").json()
    assert answer["ok"] and answer["updated"] == 1 and answer["skipped_ids"] == [ours]
    assert answer["message"] == (
        'Updated 1 item. Left alone, because you own it: "Ours". '
        "If it is not yours, tick “I do not own them”.")
    assert _owned(ours) == 1 and _loan(ours) is None and _terms(other) == ("Anna", None)


def test_bulk_takes_ownership_off_only_when_a_person_says_so(editor_client):
    with _db() as db:
        hall = _insert_location(db, "Hall")
    ours = _item("Ours", owned=1, location_id=hall)
    for not_owned in ("1", 1, "true", None):  # only a real `true` counts
        assert not _bulk(editor_client, [ours], lender="Anna", not_owned=not_owned).json()["ok"]
    assert _owned(ours) == 1
    assert _bulk(editor_client, [ours], lender="Anna", not_owned=True).json()["ok"]
    assert _owned(ours) == 0 and _terms(ours) == ("Anna", None)
    with _db() as db:
        assert db.execute("SELECT location_id FROM items WHERE id = ?", (ours,)).fetchone()[0] == hall


def _lend(item_id):
    with _db() as db:
        db.execute("INSERT INTO checkouts (item_id, borrower_id) VALUES (?, ?)",
                   (item_id, _insert_borrower(db, f"Borrower {item_id}")))


def test_the_answer_says_how_many_are_no_longer_ours(editor_client):
    ids = [_item("One", owned=1), _item("Two", owned=1), _item("Three")]
    answer = _bulk(editor_client, ids, lender="Anna", not_owned=True).json()
    assert answer["message"] == "Updated 3 items. 2 items no longer count as yours."
    assert [_owned(item) for item in ids] == [0, 0, 0]


def test_what_is_ours_and_lent_out_stays_ours(editor_client, editor_user):
    out, both, back = (_item(title, owned=1) for title in ("Out", "Both", "Back"))
    _borrow(both, editor_user, due=LATE)
    for item in (out, both, back):
        _lend(item)
    with _db() as db:
        db.execute("UPDATE items SET owned = 1 WHERE id = ?", (both,))
        db.execute("UPDATE checkouts SET checked_in = datetime('now') WHERE item_id = ?", (back,))
    answer = _bulk(editor_client, [out, both, back], lender="City library", due_date=SOON, not_owned=True).json()
    assert answer["message"] == (
        "Updated 1 item. 1 item no longer counts as yours. "
        'Left alone, because it is yours and lent out at the moment: "Both", "Out".')
    assert [_owned(item) for item in (out, both, back)] == [1, 1, 0]
    assert _loan(out) is None and _terms(both) == ("City library", LATE)


def test_what_is_not_ours_can_be_lent_on(editor_client):
    """As in the edit form: both marks show."""
    item = _item()
    _lend(item)
    assert _bulk(editor_client, [item], lender="Anna").json()["updated"] == 1


def test_the_box_holds_for_an_owned_item_that_is_borrowed_already(editor_client, editor_user):
    item, annas = _item("Merged"), _item("Annas")
    _borrow(item, editor_user)
    _borrow(annas, editor_user, lender="Anna")
    with _db() as db:
        db.execute("UPDATE items SET owned = 1")
    answer = _bulk(editor_client, [item, annas], lender="City library", due_date=SOON, not_owned=True).json()
    assert answer["message"] == (
        "Updated 1 item. 1 item no longer counts as yours. "
        'Left alone, because it is borrowed from somebody else: "Annas".')
    assert _owned(item) == 0 and _terms(item) == ("City library", SOON) and _owned(annas) == 1


def test_a_second_press_reports_no_change(editor_client):
    item = _item()
    _bulk(editor_client, [item], lender="Anna", due_date=SOON)
    answer = _bulk(editor_client, [item], lender="Anna", due_date=SOON).json()
    assert answer == {"ok": True, "updated": 0, "skipped_ids": [],
                      "message": "Nothing was changed. 1 item was already noted like this."}


def test_a_date_alone_moves_open_loans_and_starts_none(editor_client, editor_user):
    here, plain, ours = _item("Here"), _item("Plain"), _item("Ours", owned=1)
    _borrow(here, editor_user, due=LATE)
    answer = _bulk(editor_client, [here, plain, ours], due_date=SOON, not_owned=True).json()
    assert answer["updated"] == 1 and sorted(answer["skipped_ids"]) == sorted([plain, ours])
    assert ('Left alone, because it is not borrowed: "Ours", "Plain". '
            "To note a loan, fill in Borrowed from.") in answer["message"]
    assert _terms(here) == ("City library", SOON)
    assert _loan(plain) is None and _owned(ours) == 1


def test_bulk_never_changes_the_lender_of_an_open_loan(editor_client, editor_user):
    annas, nobodys, same = _item("Annas"), _item("Nobodys"), _item("Same")
    _borrow(annas, editor_user, lender="Anna", due=LATE)
    _borrow(nobodys, editor_user, lender="", due=LATE)
    first = _borrow(same, editor_user, lender="city library", due=LATE)
    answer = _bulk(editor_client, [annas, nobodys, same], lender="City library", due_date=SOON).json()
    assert answer["updated"] == 2 and answer["skipped_ids"] == [annas]
    assert 'Left alone, because it is borrowed from somebody else: "Annas".' in answer["message"]
    assert _terms(annas) == ("Anna", LATE)
    assert _terms(nobodys) == ("City library", SOON)
    # The same loan, not a second one, in the spelling it had.
    assert _loan(same)["id"] == first and _terms(same) == ("city library", SOON)


def test_a_name_alone_keeps_the_date(editor_client, editor_user):
    item = _item()
    _borrow(item, editor_user, lender="", due=SOON)
    assert _bulk(editor_client, [item], lender="Anna").json()["ok"]
    assert _terms(item) == ("Anna", SOON)


def test_bulk_changes_the_loan_of_an_item_that_is_owned_too(editor_client, editor_user):
    """A merge can leave one. Its date is a date like any other, and it stays ours."""
    item = _item()
    _borrow(item, editor_user, due=LATE)
    with _db() as db:
        db.execute("UPDATE items SET owned = 1 WHERE id = ?", (item,))
    assert _bulk(editor_client, [item], due_date=SOON).json()["ok"]
    assert _terms(item) == ("City library", SOON) and _owned(item) == 1


def test_bulk_counts_what_is_gone_and_names_no_more_than_three(editor_client, editor_user):
    ours = [_item(f"Ours {n}", owned=1) for n in range(5)]
    trashed, other = _item("Trashed"), _item("Other")
    with _db() as db:
        item_write.trash_item(db, trashed)
    message = _bulk(editor_client, [*ours, trashed, other, other], lender="Anna").json()["message"]
    assert '"Ours 0", "Ours 1", "Ours 2" and 2 more' in message and "Ours 3" not in message
    assert "1 is no longer in this library." in message and "Trashed" not in message
    with _db() as db:
        assert db.execute("SELECT COUNT(*) FROM borrowings").fetchone()[0] == 1


@pytest.mark.parametrize("body, message", [
    ({}, "Fill in Borrowed from or Due back."),
    ({"lender": "  ", "not_owned": True}, "Fill in Borrowed from or Due back."),
    ({"lender": "x" * 101}, "Borrowed from can have at most 100 characters. Nothing was saved."),
    ({"lender": "Anna", "due_date": "2027-02-30"}, "Enter a valid date."),
    ({"lender": ["Anna"]}, "Invalid request"),
    ({"lender": "Anna", "item_ids": [True]}, "Invalid item IDs"),
    ({"lender": "Anna", "item_ids": []}, "No items selected"),
])
def test_a_refused_bulk_edit_saves_nothing(editor_client, body, message):
    item = _item()
    answer = editor_client.post(BULK, json={"item_ids": [item], **body})
    assert (answer.status_code, answer.json()) == (400, {"ok": False, "message": message})
    assert _loan(item) is None


def test_bulk_needs_a_member_and_the_feature(client, editor_user, viewer_user):
    item = _item()
    signed_in(client, viewer_user)
    assert _bulk(client, [item], lender="Anna").status_code == 403
    assert 'data-testid="bulk-borrowed"' not in client.get("/browse").text
    signed_in(client, editor_user)
    assert 'data-testid="bulk-borrowed"' in client.get("/browse").text
    off("lending")
    assert _bulk(client, [item], lender="Anna").status_code == 403
    assert 'data-testid="bulk-borrowed"' not in client.get("/browse").text
    assert _loan(item) is None


def test_bulk_writes_nothing_in_another_library(client, editor_user):
    item = _item()
    stranger = _create_user("olga", "password123", "Olga", "editor")
    with household.household_scope(None), get_db() as db:
        db.execute("INSERT INTO households (id, name) VALUES (2, 'Riverside')")
        db.execute("DELETE FROM household_members WHERE user_id = ?", (stranger["id"],))
        _add_member(db, stranger["id"], household_id=2, role="owner")
    signed_in(client, stranger)
    answer = _bulk(client, [item], lender="Anna").json()
    assert not answer["ok"] and answer["skipped_ids"] == []
    assert answer["message"] == "Nothing was changed. 1 is no longer in this library."
    assert _loan(item) is None


def test_bulk_reaches_a_private_item_of_a_member(editor_client):
    item = _item("Secret")
    with _db() as db:
        item_write.update_item_fields(db, item, {"visibility": "private"})
    assert _bulk(editor_client, [item], lender="Anna").json()["ok"]
    assert _terms(item) == ("Anna", None)


# --- The scan card ---


def test_a_wish_that_a_scan_bought_offers_the_way_back(editor_client):
    isbn = "9780306406157"
    item = _item(isbn=isbn, wishlisted=True)
    card = editor_client.post("/api/scan", data={"isbn": isbn, "mode": "add"}).text
    assert f'href="/item/{item}/edit#edit-borrowed"' in card and "Borrowed, not bought?" in card
    assert 'id="edit-borrowed"' in editor_client.get(f"/item/{item}/edit").text
    # A second scan reports an item we own: nothing was bought just now.
    assert "Borrowed, not bought?" not in editor_client.post(
        "/api/scan", data={"isbn": isbn, "mode": "add"}).text


def test_without_lending_the_card_has_no_link(editor_client):
    off("lending")
    isbn = "9780306406157"
    _item(isbn=isbn, wishlisted=True)
    card = editor_client.post("/api/scan", data={"isbn": isbn, "mode": "add"}).text
    assert 'data-scan-status="promoted"' in card and "Borrowed, not bought?" not in card


# --- The API ---


def test_the_api_names_the_loan(editor_client, editor_user):
    late, unnamed, plain = _item("Late"), _item("Unnamed"), _item("Plain")
    _borrow(late, editor_user, due=LATE)
    _borrow(unnamed, editor_user, lender="", due=None)
    found = {i["id"]: i["borrowed"] for i in editor_client.get("/api/v1/items").json()["items"]}
    assert found == {
        late: {"from": "City library", "since": TODAY, "due_date": LATE, "overdue": True},
        unnamed: {"from": None, "since": TODAY, "due_date": None, "overdue": False},
        plain: None,
    }
    assert editor_client.get(f"/api/v1/items/{late}").json()["borrowed"] == found[late]
    only = editor_client.get("/api/v1/items?borrowed=1").json()
    assert only["total"] == 2
    off("lending")
    assert editor_client.get(f"/api/v1/items/{late}").json()["borrowed"] is None


# --- Trash ---


def test_trash_says_that_it_must_still_go_back(editor_client, editor_user):
    late, soon, ours = _item("Late"), _item("Soon"), _item("Ours", owned=1)
    _borrow(late, editor_user, due=LATE)
    loan = _borrow(soon, editor_user, lender="")
    with _db() as db:
        for item in (late, soon, ours):
            item_write.trash_item(db, item)
    page = editor_client.get("/trash").text
    assert "Bring back</span>" in page and f"Borrowed from City library · due back {LATE}." in page
    assert page.count("It still has to go back, and Shelf does not remind you while it is in Trash.") == 2
    assert f"trash-borrowed-{ours}" not in page
    # A live loan, and one that ended, are no matter of this page.
    with _db() as db:
        item_write.restore_item(db, late)
        db.execute("UPDATE borrowings SET returned_on = ? WHERE id = ?", (TODAY, loan))
    assert "trash-borrowed-" not in editor_client.get("/trash").text
    off("lending")
    with _db() as db:
        item_write.trash_item(db, late)
    assert "trash-borrowed-" not in editor_client.get("/trash").text


# --- The archive ---


def _exported(db):
    path = archive.build_archive(db)
    with zipfile.ZipFile(path) as zf:
        manifest, library = json.loads(zf.read("manifest.json")), json.loads(zf.read("library.json"))
    return path, manifest, library


def _archive(tmp_path, borrowed, **item):
    path = tmp_path / "a.zip"
    library = {"items": [{"id": 1, "title": "Arrived", "media_type": "book", "owned": 0, **item}],
               "borrowings": borrowed}
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("manifest.json", json.dumps({"format": "shelf-archive", "version": 3}))
        zf.writestr("library.json", json.dumps(library))
    return path


def _rows(db):
    return [tuple(r) for r in db.execute(
        "SELECT i.title, b.lender, b.borrowed_on, b.due_date, b.returned_on, b.created_at, b.recorded_by, "
        "b.soon_sent_for FROM borrowings b JOIN items i ON i.id = b.item_id ORDER BY b.id")]


def test_loans_travel_to_another_library(editor_user, tmp_path):
    here, gone = _item("Here"), _item("Gone")
    first = _borrow(here, editor_user, lender="Anna", due=None)
    with _db() as db:
        borrowings.give_back(db, first)
        db.execute("UPDATE borrowings SET borrowed_on = '2026-11-02', created_at = '2026-11-02 10:00:00' "
                   "WHERE id = ?", (first,))
    _borrow(here, editor_user)
    _borrow(gone, editor_user)
    with _db() as db:
        item_write.trash_item(db, gone)
        db.execute("UPDATE borrowings SET soon_sent_for = due_date")
        before = _rows(db)
        path, manifest, library = _exported(db)
        db.execute("INSERT INTO households (id, name) VALUES (2, 'Riverside')")
        _add_member(db, editor_user["id"], household_id=2, role="owner")
    assert manifest["counts"]["borrowings"] == 3
    assert all(set(loan) == {"item_id", "lender", "borrowed_on", "due_date", "returned_on", "created_at"}
               for loan in library["borrowings"])
    with household.household_scope(2), household.user_scope(editor_user["id"]), get_db() as db:
        with archive.read_archive(path) as reader:
            plan = archive.plan_archive(db, reader)
            assert plan["summary"]["checkouts"] == 3
            report = archive.merge_archive(db, reader)
        assert report["errors"] == []
        # The same loans, recorded by nobody here, and not announced yet.
        assert sorted(_rows(db)[3:]) == sorted((*row[:6], None, None) for row in before)
        assert [loan["title"] for loan in borrowings.open_loans(db)] == ["Here"]
        # A second import finds the items and adds no loan.
        with archive.read_archive(path) as reader:
            archive.merge_archive(db, reader, mode="update")
        assert len(_rows(db)) == 6


def test_loans_can_be_left_out_of_an_import(admin_user, tmp_path):
    path = _archive(tmp_path, [{"item_id": 1, "lender": "Anna"}])
    with household.user_scope(admin_user["id"]), get_db() as db, archive.read_archive(path) as reader:
        report = archive.apply_plan(db, reader, archive.plan_archive(db, reader), {"checkouts": False})
        assert report["deselected"]["checkouts"] == 1 and _rows(db) == []


def test_a_bad_loan_is_one_line_of_the_report(admin_user, tmp_path):
    path = _archive(tmp_path, [
        {"item_id": 1, "lender": "x" * 101},
        {"item_id": 1, "lender": "Anna", "due_date": "soon"},
        {"item_id": 1, "lender": "Anna", "created_at": "never"},
        {"item_id": 1, "lender": "Ben"},
        {"item_id": 7, "lender": "Nobody"},
    ])
    with household.user_scope(admin_user["id"]), get_db() as db, archive.read_archive(path) as reader:
        report = archive.merge_archive(db, reader)
        assert report["imported"] == 1
        assert report["errors"] == [
            "Borrowed item, archive item 1 ('Arrived'): the name has more than 100 characters",
            "Borrowed item, archive item 1 ('Arrived'): one of its dates is not valid",
            "Borrowed item, archive item 1 ('Arrived'): it has another open loan already",
        ]
        [(title, lender, since, due, *_rest)] = _rows(db)
        assert (title, lender, since, due) == ("Arrived", "Anna", TODAY, None)


def test_an_archive_from_before_has_no_loans(admin_user, tmp_path):
    path = _archive(tmp_path, None)
    with household.user_scope(admin_user["id"]), get_db() as db, archive.read_archive(path) as reader:
        assert archive.merge_archive(db, reader)["imported"] == 1
        assert _rows(db) == []
