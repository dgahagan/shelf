"""What the library borrowed (#368): the edit form, the item page, Returned, and
every road by which an item could become owned while it is borrowed."""

import json
from contextlib import contextmanager
from datetime import date, timedelta
from urllib.parse import unquote

import pytest

from app import household
from app.database import get_db
from app.services import audits, borrowings, item_copies, item_write, lists
from tests.conftest import (
    _add_member, _create_user, _insert_borrower, _insert_item, _insert_location, signed_in,
)
from tests.test_features_gate import off

ISBN = "9780306406157"
LATE = (date.today() - timedelta(days=1)).isoformat()
SOON = (date.today() + timedelta(days=10)).isoformat()
TODAY = date.today().isoformat()


@contextmanager
def _db():
    """Each step commits on its own connection before a request (G48)."""
    with get_db() as db:
        yield db


def _item(**kw):
    with _db() as db:
        return _insert_item(db, **{"title": "Dune", "isbn": ISBN, "owned": 0, **kw})


def _borrow(item_id, user, lender="City library", due=SOON):
    with _db() as db:
        borrowings.start(db, item_id, lender=lender, due_date=due, user_id=user["id"])
        return borrowings.open_loan(db, item_id)["id"]


def _state(item_id):
    """(owned, wished, open loan)"""
    with _db() as db:
        owned = db.execute("SELECT owned FROM items WHERE id = ?", (item_id,)).fetchone()[0]
        return owned, lists.is_member(db, lists.WISHLIST, item_id), borrowings.open_loan(db, item_id)


def _place(item_id):
    with _db() as db:
        return db.execute("SELECT location_id FROM items WHERE id = ?", (item_id,)).fetchone()[0]


def _shelf(name="Hall"):
    with _db() as db:
        return _insert_location(db, name)


def _place_in(item_id, location_id):
    with _db() as db:
        item_copies.add_copy(db, item_id, {"location_id": location_id})


def _places(item_id):
    """The location of each live copy, in order."""
    with _db() as db:
        return [c["location_id"] for c in item_copies.copies_for_item(db, item_id)]


def _form(item_id, **changes):
    """What the edit page posts, from the stored state, with `changes` on top."""
    with _db() as db:
        row = db.execute("SELECT * FROM items WHERE id = ?", (item_id,)).fetchone()
        loan, newest = borrowings.open_loan(db, item_id), borrowings.newest_id(db, item_id)
        wished = lists.is_member(db, lists.WISHLIST, item_id)
    drawn = {"lender": loan["lender"] if loan else "", "borrowed_due": (loan["due_date"] or "") if loan else ""}
    return {
        "title": row["title"], "owned": str(row["owned"]), "original_owned": str(row["owned"]),
        "wishlisted": "1" if wished else "0", "location_id": str(row["location_id"] or ""),
        "original_location_id": str(row["location_id"] or ""),
        "borrowed": "1" if loan else "0", "borrowing_id": str(loan["id"]) if loan else "",
        "newest_borrowing_id": str(newest),
        "original_lender": drawn["lender"], "original_borrowed_due": drawn["borrowed_due"], **drawn, **changes}


def _save(client, item_id, form):
    return client.post(f"/api/items/{item_id}", data=form, follow_redirects=False)


def _saved(client, item_id, form):
    resp = _save(client, item_id, form)
    assert resp.status_code == 303 and "error=" not in resp.headers["location"], resp.headers["location"]


# --- The edit form ---


def test_ticking_borrowed_records_the_loan_and_takes_ownership_off(editor_client, editor_user):
    item = _item(owned=1)
    _saved(editor_client, item, _form(item, owned="0", borrowed="1", lender="  City \n library ", borrowed_due=SOON))
    owned, _, loan = _state(item)
    assert owned == 0
    assert (loan["lender"], loan["due_date"], loan["borrowed_on"], loan["recorded_by"], loan["overdue"]) == (
        "City library", SOON, TODAY, editor_user["id"], 0)


def test_a_loan_needs_neither_a_name_nor_a_date(editor_client):
    item = _item()
    _saved(editor_client, item, _form(item, borrowed="1"))
    loan = _state(item)[2]
    assert (loan["lender"], loan["due_date"], loan["overdue"]) == ("", None, 0)
    page = editor_client.get(f"/item/{item}").text
    assert f"Borrowed on {TODAY}" in page


def test_a_borrowed_item_can_stay_on_the_wishlist(editor_client):
    item = _item(wishlisted=True)
    _saved(editor_client, item, _form(item, borrowed="1"))
    owned, wished, loan = _state(item)
    assert (owned, wished) == (0, True) and loan


@pytest.mark.parametrize("changes, code", [
    ({"owned": "1"}, "owned_borrowed"),
    ({"borrowed_due": "2027-02-30"}, "invalid_due_date"),
    ({"borrowed_due": "20270201"}, "invalid_due_date"),
    ({"lender": "x" * 101}, "lender_too_long"),
])
def test_a_refusal_saves_nothing_and_says_why(editor_client, changes, code):
    item = _item()
    resp = _save(editor_client, item, _form(item, title="Changed", borrowed="1", **changes))
    assert f"error={code}" in resp.headers["location"]
    with _db() as db:
        assert db.execute("SELECT title FROM items").fetchone()[0] == "Dune"
    assert _state(item)[2] is None
    page = editor_client.get(resp.headers["location"]).text
    assert 'data-testid="edit-error"' in page and "Nothing was saved." in page


def test_the_name_and_the_date_can_be_changed(editor_client, editor_user):
    item = _item()
    _borrow(item, editor_user)
    _saved(editor_client, item, _form(item, lender="Anna", borrowed_due=""))
    loan = _state(item)[2]
    assert (loan["lender"], loan["due_date"]) == ("Anna", None)


def test_unticking_returns_it_today_and_clears_the_location(editor_client, editor_user):
    shelf = _shelf()
    item = _item(location_id=shelf)
    _borrow(item, editor_user)
    _saved(editor_client, item, _form(item, borrowed="0"))
    with _db() as db:
        assert [h["returned_on"] for h in borrowings.history(db, item)] == [TODAY]
    assert _state(item)[2] is None and _place(item) is None


def test_a_location_chosen_in_the_same_save_stays(editor_client, editor_user):
    old, new = _shelf(), _shelf("Attic")
    item = _item(location_id=old)
    _borrow(item, editor_user)
    _saved(editor_client, item, _form(item, borrowed="0", location_id=str(new)))
    assert _state(item)[2] is None and _place(item) == new


def test_ticking_i_own_this_ends_the_loan_and_keeps_the_location(editor_client, editor_user):
    shelf = _shelf()
    item = _item(location_id=shelf)
    _borrow(item, editor_user)
    _saved(editor_client, item, _form(item, owned="1", borrowed="0"))
    owned, _, loan = _state(item)
    assert owned == 1 and loan is None and _place(item) == shelf


def test_an_old_form_opens_no_new_loan_after_the_return(editor_client, editor_user):
    item = _item()
    loan = _borrow(item, editor_user)
    old = _form(item, notes="typed before")
    editor_client.post(f"/api/borrowings/{loan}/return")
    _saved(editor_client, item, old)
    with _db() as db:
        assert db.execute("SELECT COUNT(*) FROM borrowings").fetchone()[0] == 1
        assert db.execute("SELECT notes FROM items").fetchone()[0] == "typed before"
    assert _state(item)[2] is None


@pytest.mark.parametrize("again", [False, True])
def test_an_old_form_that_still_says_borrowed_tells_that_the_loan_ended(editor_client, editor_user, again):
    """A tab that stood open, or a page that Back brought whole out of the browser's
    memory. What was typed is saved, and no loan is opened or changed."""
    item = _item()
    loan = _borrow(item, editor_user)
    old = _form(item, notes="typed before", lender="Typed before", borrowed_due=SOON)
    editor_client.post(f"/api/borrowings/{loan}/return")
    if again:
        _borrow(item, editor_user, due=LATE)
    before = _state(item)
    said = []
    for form in (old, {**old, "borrowed": "0"}, _form(item)):
        resp = editor_client.post(f"/api/items/{item}", data=form, headers={"HX-Request": "true"})
        assert resp.headers["HX-Redirect"] == f"/item/{item}"
        said.append(unquote(resp.headers["set-cookie"]))
    assert "the loan that this page showed has ended in the meantime" in said[0] and "&error" in said[0]
    assert all("=Saved;" in one for one in said[1:]), said  # nothing of theirs was left out
    assert _state(item) == before
    with _db() as db:
        assert db.execute("SELECT notes FROM items").fetchone()[0] == "typed before"


def test_an_old_form_neither_ends_nor_buys_a_loan_opened_since(editor_client, editor_user):
    item = _item(owned=1)
    old = _form(item, notes="typed before")
    _saved(editor_client, item, _form(item, owned="0", borrowed="1", lender="Anna"))
    _saved(editor_client, item, old)  # it says "I own this" and "not borrowed", as it was drawn
    owned, _, loan = _state(item)
    assert owned == 0 and loan["lender"] == "Anna"


def test_an_old_form_does_not_take_back_a_purchase(editor_client, editor_user):
    item = _item(wishlisted=True)
    _borrow(item, editor_user)
    old = _form(item)
    _saved(editor_client, item, _form(item, owned="1", borrowed="0", wishlisted="0"))
    _saved(editor_client, item, old)
    assert _state(item) == (1, False, None)


def test_an_old_form_keeps_a_date_that_was_moved_since(editor_client, editor_user):
    item = _item()
    loan = _borrow(item, editor_user, due=LATE)
    old = _form(item, lender="Anna")
    editor_client.post(f"/api/borrowings/{loan}/due", data={"due_date": SOON})
    _saved(editor_client, item, old)
    now = _state(item)[2]
    assert (now["lender"], now["due_date"]) == ("Anna", SOON)


def test_a_form_without_the_box_changes_nothing(editor_client, editor_user):
    item = _item()
    _borrow(item, editor_user)
    _saved(editor_client, item, {"title": "Dune", "owned": "0"})
    assert _state(item)[2]


def test_with_lending_off_the_loan_is_hidden_and_kept(editor_client, editor_user):
    item = _item()
    loan = _borrow(item, editor_user, due=LATE)
    form = _form(item, borrowed="0")
    off("lending")
    for page in (f"/item/{item}", f"/item/{item}/edit", "/browse"):
        text = editor_client.get(page).text
        assert "borrowed-" not in text and "edit-borrowed" not in text, page
    _saved(editor_client, item, form)
    assert editor_client.post(f"/api/borrowings/{loan}/return").status_code == 403
    assert _state(item)[2]


def test_the_form_suggests_the_names_used_before(editor_client, editor_user):
    a, b = _item(), _item(title="Emma", isbn="9780000000118")
    _borrow(a, editor_user, lender="City library")
    _borrow(b, editor_user, lender="city library")
    page = editor_client.get(f"/item/{a}/edit").text
    names = page.split('<datalist id="lenders">')[1].split("</datalist>")[0]
    assert names.lower().count("city library") == 1


# --- The item page, the Borrowing page and Browse ---


def test_the_page_shows_the_loan_and_a_viewer_gets_no_buttons(client, editor_user, viewer_user):
    item = _item()
    _borrow(item, editor_user, due=LATE)
    editor = signed_in(client, editor_user).get(f"/item/{item}").text
    assert f"Borrowed from City library on {TODAY}" in editor
    assert f"due back {LATE} · Overdue" in editor
    assert 'data-testid="borrowed-return"' in editor and 'data-testid="borrowed-badge"' in editor
    viewer = signed_in(client, viewer_user).get(f"/item/{item}").text
    assert f"Borrowed from City library on {TODAY}" in viewer
    assert "/api/borrowings/" not in viewer


def test_a_viewer_may_change_nothing(client, editor_user, viewer_user):
    loan = _borrow(_item(), editor_user)
    signed_in(client, viewer_user)
    for what in ("return", "due", "delete"):
        assert client.post(f"/api/borrowings/{loan}/{what}").status_code == 403


def test_returned_then_borrowed_again_keeps_both(editor_client, editor_user):
    item = _item()
    first = _borrow(item, editor_user)
    resp = editor_client.post(f"/api/borrowings/{first}/return", follow_redirects=False)
    assert (resp.status_code, resp.headers["location"]) == (303, f"/item/{item}")
    _borrow(item, editor_user, lender="Anna")
    page = editor_client.get(f"/item/{item}").text
    assert "Borrowed before" in page and "Borrowed from Anna" in page
    # The first loan has ended: a second press changes nothing.
    assert editor_client.post(f"/api/borrowings/{first}/return", follow_redirects=False).status_code == 303
    assert _state(item)[2]["lender"] == "Anna"


def test_change_date_goes_back_to_the_page_it_stands_on(editor_client, editor_user):
    item = _item()
    loan = _borrow(item, editor_user, due=LATE)
    url = f"/api/borrowings/{loan}/due"
    resp = editor_client.post(url, data={"due_date": SOON, "back": "borrowing"}, follow_redirects=False)
    assert resp.headers["location"] == "/borrowing"
    assert _state(item)[2]["due_date"] == SOON
    resp = editor_client.post(url, data={"due_date": "soon", "back": "https://x.example"},
                              headers={"accept": "text/html"}, follow_redirects=False)
    assert resp.headers["location"] == f"/item/{item}" and "error" in resp.headers["set-cookie"]
    assert _state(item)[2]["due_date"] == SOON
    editor_client.post(url, data={"due_date": ""})
    assert _state(item)[2]["due_date"] is None


def test_it_was_never_borrowed_deletes_the_row(editor_client, editor_user):
    item = _item()
    editor_client.post(f"/api/borrowings/{_borrow(item, editor_user)}/delete")
    with _db() as db:
        assert db.execute("SELECT COUNT(*) FROM borrowings").fetchone()[0] == 0


def test_the_borrowing_page_lists_by_date_and_the_menu_has_the_link(editor_client, editor_user):
    assert 'data-testid="account-menu-borrowing"' not in editor_client.get("/borrowing").text
    for title, isbn, due in (("No date", ISBN, None), ("Later", "9780000000118", SOON), ("Late", "9780000000125", LATE)):
        _borrow(_item(title=title, isbn=isbn), editor_user, due=due)
    page = editor_client.get("/borrowing").text
    assert 'data-testid="account-menu-borrowing"' in page
    assert page.index(">Late</a>") < page.index(">Later</a>") < page.index(">No date</a>")
    assert "borrowing-empty" not in page
    assert 'aria-label="Returned: Later"' in page and 'aria-label="Change date: Later"' in page


def test_browse_marks_it_on_the_card_and_on_the_row(editor_client, editor_user):
    _borrow(_item(), editor_user)
    _borrow(_item(title="Emma", isbn="9780000000118", wishlisted=True), editor_user, due=LATE)
    page = editor_client.get("/api/search").text
    marks = [part.split("</")[0] for part in page.split('data-testid="borrowed-badge"')[1:]]
    assert sorted(m.split(">")[1] for m in marks) == ["Borrowed"] * 2 + ["Bring back"] * 2
    assert f"Borrowed from City library · due back {SOON}" in page
    assert "Wishlist" in page


def test_the_links_carry_the_base_path(editor_client, editor_user, with_base_path):
    item = _item()
    loan = _borrow(item, editor_user)
    for page in ("/borrowing", f"/item/{item}"):
        text = editor_client.get(page).text
        assert f'action="{with_base_path}/api/borrowings/{loan}/return"' in text
        assert f'action="{with_base_path}/api/borrowings/{loan}/due"' in text


# --- Nothing makes it owned by itself ---


def _scan(client, **data):
    return client.post("/api/scan", data={"isbn": ISBN, "media_type": "book", "mode": "add", **data})


@pytest.mark.parametrize("wished", [True, False])
def test_an_add_scan_leaves_it_borrowed_and_says_so(editor_client, editor_user, wished):
    shelf = _shelf()
    item = _item(wishlisted=wished)
    _borrow(item, editor_user)
    resp = _scan(editor_client, location_id=shelf)
    assert 'data-scan-status="duplicate"' in resp.text
    assert "Borrowed from City library" in resp.text and "It was not marked as owned." in resp.text
    owned, still_wished, loan = _state(item)
    assert (owned, still_wished) == (0, wished) and loan and _place(item) is None


def test_check_before_adding_does_not_offer_to_buy_it(editor_client, editor_user):
    _borrow(_item(wishlisted=True), editor_user)
    resp = _scan(editor_client, check="1")
    assert "scan-check-add" not in resp.text and "Borrowed from City library" in resp.text


def test_a_check_card_drawn_before_the_loan_buys_nothing(editor_client, editor_user):
    item = _item(wishlisted=True)
    ticket = _scan(editor_client, check="1").text.split('name="ticket" value="')[1].split('"')[0]
    _borrow(item, editor_user)
    resp = editor_client.post("/api/scan/add", data={"ticket": ticket})
    assert "Borrowed from City library" in resp.text
    owned, wished, loan = _state(item)
    assert (owned, wished) == (0, True) and loan


def test_an_add_of_a_borrowed_book_in_trash_restores_it_as_borrowed(editor_client, editor_user):
    item = _item(wishlisted=True)
    _borrow(item, editor_user)
    with _db() as conn:
        item_write.trash_item(conn, item)
    with _db() as conn:
        assert item_write.insert_item(conn, title="Dune again", isbn=ISBN) == item
    owned, wished, loan = _state(item)
    assert (owned, wished) == (0, True) and loan
    from app.services import restore_report
    assert restore_report.restored_card(item)["borrowed"]["lender"] == "City library"


def test_answer_holder_does_not_buy_a_borrowed_item(editor_client, editor_user):
    from app.services import item_add
    item = _item(wishlisted=True)
    _borrow(item, editor_user)
    with _db() as db:
        item_write.trash_item(db, item)
    for outcome in ("restored", "duplicate"):
        with _db() as db:
            db.execute("BEGIN IMMEDIATE")
            assert item_add.answer_holder(db, item, owned=True, location_id=None) == (outcome, False)
        assert _state(item)[0] == 0


@pytest.mark.parametrize("copies", [0, 1, 2])
def test_shelf_fill_gives_it_a_shelf_and_nothing_more(editor_client, editor_user, copies):
    """No copy, its first copy, and the label of a second copy."""
    old, shelf = _shelf(), _shelf("Attic")
    item = _item(wishlisted=True)
    code = ISBN
    with _db() as db:
        ids = [item_copies.add_copy(db, item, {"location_id": old}) for _ in range(copies)]
        if copies == 2:
            code = f"SHELF-C-{ids[1]}"
            db.execute("UPDATE item_copies SET copy_barcode = ? WHERE id = ?", (code, ids[1]))
    _borrow(item, editor_user)
    resp = editor_client.post("/api/shelf-fill/scan", data={
        "isbn": code, "location_id": shelf, "media_type": "book"})
    assert "Borrowed from City library" in resp.text, resp.text
    assert "Moved from wishlist" not in resp.text
    owned, wished, loan = _state(item)
    assert (owned, wished) == (0, True) and loan
    with _db() as db:
        places = [r["location_id"] for r in db.execute("SELECT location_id FROM copies_live ORDER BY copy_number")]
    assert places == {0: [], 1: [shelf], 2: [old, shelf]}[copies]
    if copies < 2:
        assert _place(item) == shelf


def test_shelf_fill_still_buys_a_wish_that_is_not_borrowed(editor_client):
    shelf = _shelf()
    item = _item(wishlisted=True)
    resp = editor_client.post("/api/shelf-fill/scan", data={
        "isbn": ISBN, "location_id": shelf, "media_type": "book"})
    assert "Moved from wishlist" in resp.text
    assert f'href="/item/{item}/edit#edit-borrowed"' in resp.text  # "Borrowed, not bought?"
    assert _state(item)[:2] == (1, False)


# --- A person says that it is theirs ---


def test_a_bulk_edit_to_owned_ends_the_loan(admin_client, admin_user):
    a, b = _item(), _item(title="Emma", isbn="9780000000118")
    _borrow(a, admin_user), _borrow(b, admin_user)
    admin_client.post("/api/items/bulk-update", json={"item_ids": [a], "updates": {"owned": 1}})
    assert _state(a)[0] == 1 and _state(a)[2] is None
    assert _state(b)[2]


def test_a_csv_update_to_owned_ends_the_loan(admin_client, admin_user):
    item = _item()
    _borrow(item, admin_user)
    resp = admin_client.post("/api/import/csv", data={"mode": "update"}, files={
        "file": ("shelf.csv", f"title,isbn,media_type,owned\nDune,{ISBN},book,1\n".encode(), "text/csv")})
    assert resp.status_code == 200
    with _db() as db:
        assert borrowings.history(db, item)[0]["returned_on"] == TODAY
    assert _state(item)[2] is None


def test_an_edit_of_an_item_that_is_owned_already_ends_nothing(editor_client, editor_user):
    """A merge can leave an owned item with an open loan: the friend's copy."""
    item = _item(owned=1)
    _borrow(item, editor_user)
    _saved(editor_client, item, _form(item, notes="x"))
    owned, _, loan = _state(item)
    assert owned == 1 and loan


def test_returned_leaves_the_location_of_an_item_that_is_owned_too(editor_client, editor_user):
    shelf = _shelf()
    item = _item(owned=1, location_id=shelf)
    editor_client.post(f"/api/borrowings/{_borrow(item, editor_user)}/return")
    assert _state(item)[2] is None and _place(item) == shelf


# --- Audit, merge, Trash, deletion ---


@pytest.mark.parametrize("with_copy", [False, True])
def test_an_audit_expects_it_until_it_is_returned(editor_client, editor_user, with_copy):
    shelf = _shelf()
    item = _item()
    with _db() as db:
        if with_copy:
            item_copies.add_copy(db, item, {"location_id": None})
        item_write.update_item_fields(db, item, {"location_id": shelf})
    loan = _borrow(item, editor_user)
    with _db() as db:
        assert [r["item_id"] for r in audits.expected_rows(db, shelf)] == [item]
    editor_client.post(f"/api/borrowings/{loan}/return")
    with _db() as db:
        assert audits.expected_rows(db, shelf) == []
        assert db.execute("SELECT COUNT(*) FROM copies_live").fetchone()[0] == int(with_copy)


def test_a_merge_moves_the_loans_and_refuses_two_open_ones(admin_client, admin_user):
    a, b = _item(), _item(title="Dune (paperback)", isbn="9780000000118")
    old = _borrow(a, admin_user, lender="Anna")
    _borrow(b, admin_user, lender="Ben")
    ask = {"keep_id": a, "merge_ids": [b]}
    refused = admin_client.post("/api/items/merge", json=ask).json()
    assert refused["ok"] is False and "both borrowed" in refused["message"]
    assert "Dune (paperback)" in refused["message"]
    assert _state(b)[2]
    admin_client.post(f"/api/borrowings/{old}/return")
    assert admin_client.post("/api/items/merge", json=ask).json() == {"ok": True, "merged": 1}
    assert _state(a)[2]["lender"] == "Ben"
    with _db() as db:
        assert [h["lender"] for h in borrowings.history(db, a)] == ["Anna"]


def test_a_merge_with_an_owned_record_keeps_the_loan_open(admin_client, admin_user):
    a, b = _item(), _item(title="Mine", isbn="9780000000118", owned=1)
    _borrow(a, admin_user)
    admin_client.post("/api/items/merge", json={"keep_id": a, "merge_ids": [b]})
    owned, _, loan = _state(a)
    assert owned == 1 and loan


@pytest.mark.parametrize("keep_mine", [True, False])
@pytest.mark.parametrize("more", [0, 1])
def test_a_borrowed_record_with_a_copy_waits_for_returned_before_a_merge(
        admin_client, admin_user, keep_mine, more):
    """No column says which copy of the merged item is the borrowed one."""
    hall, attic = _shelf(), _shelf("Attic")
    a = _item()
    mine = [_item(title=f"Mine {n}", isbn=f"978000000011{n}", owned=1) for n in range(1 + more)]
    _place_in(a, hall)
    _place_in(mine[0], attic)
    loan = _borrow(a, admin_user)
    ids = [*mine, a] if keep_mine else [a, *mine]
    ask = {"keep_id": ids[0], "merge_ids": ids[1:]}
    refused = admin_client.post("/api/items/merge", json=ask).json()
    assert refused["ok"] is False and 'Cannot merge "Dune" while it is borrowed' in refused["message"]
    assert "Press Returned first." in refused["message"]
    assert _places(a) == [hall] and _places(mine[0]) == [attic]

    admin_client.post(f"/api/borrowings/{loan}/return")
    assert admin_client.post("/api/items/merge", json=ask).json()["ok"] is True
    # The kept borrowed record had no place left, so only ours has one.
    assert sorted(_places(ids[0]), key=str) == sorted([attic, None], key=str)


def test_a_borrowed_record_with_only_a_location_does_not_give_it_to_ours(admin_client, admin_user):
    a, mine = _item(), _item(title="Mine", isbn="9780000000118", owned=1)
    hall = _shelf()
    with _db() as db:
        item_write.set_location_without_copy(db, a, hall)
    _borrow(a, admin_user)
    refused = admin_client.post("/api/items/merge", json={"keep_id": mine, "merge_ids": [a]}).json()
    assert refused["ok"] is False and "Press Returned first." in refused["message"]


def test_a_returned_merged_item_leaves_our_own_place(admin_client, admin_user):
    a, mine, hall = _item(), _item(title="Mine", isbn="9780000000118", owned=1), _shelf()
    _place_in(mine, hall)
    loan = _borrow(a, admin_user)
    assert admin_client.post("/api/items/merge", json={"keep_id": mine, "merge_ids": [a]}).json()["ok"] is True
    admin_client.post(f"/api/borrowings/{loan}/return")
    assert _state(mine)[2] is None and _places(mine) == [hall] and _place(mine) == hall


def _remove(item_id, how):
    """The item's first copy goes to Trash, or leaves."""
    with _db() as db:
        copy = item_copies.copies_for_item(db, item_id)[0]["id"]
        if how == "trash":
            item_copies.trash_copy(db, copy)
        else:
            item_copies.depart_copy(db, copy, on=TODAY, reason="lost", note=None)
    return copy


def _bring_back(copy_id, how):
    with _db() as db:
        (item_copies.restore_copy if how == "trash" else item_copies.return_copy)(db, copy_id)


@pytest.mark.parametrize("how", ["trash", "left"])
def test_a_borrowed_copy_that_is_gone_does_not_come_back_as_ours_after_a_merge(admin_client, admin_user, how):
    a, mine, hall, attic = _item(), _item(title="Mine", isbn="9780000000118", owned=1), _shelf(), _shelf("Attic")
    _place_in(a, hall)
    _place_in(mine, attic)
    loan = _borrow(a, admin_user)
    copy = _remove(a, how)
    ask = {"keep_id": mine, "merge_ids": [a]}
    refused = admin_client.post("/api/items/merge", json=ask).json()
    assert refused["ok"] is False and "Press Returned first." in refused["message"]
    admin_client.post(f"/api/borrowings/{loan}/return")
    assert admin_client.post("/api/items/merge", json=ask).json()["ok"] is True
    _bring_back(copy, how)
    assert _places(mine) == [attic, None]


@pytest.mark.parametrize("how", ["trash", "left"])
def test_a_copy_that_was_gone_before_the_loan_keeps_its_place(admin_client, admin_user, how):
    """It is no borrowed one: our old copy, and later a friend's."""
    a, mine, hall = _item(), _item(title="Mine", isbn="9780000000118", owned=1), _shelf()
    _place_in(a, hall)
    copy = _remove(a, how)
    with _db() as db:
        db.execute("UPDATE item_copies SET deleted_at = datetime(deleted_at, '-3 days'), "
                   "left_on = date(left_on, '-3 days') WHERE id = ?", (copy,))
    loan = _borrow(a, admin_user)
    admin_client.post(f"/api/borrowings/{loan}/return")
    _borrow(a, admin_user)
    assert admin_client.post("/api/items/merge", json={"keep_id": mine, "merge_ids": [a]}).json()["ok"] is True
    _bring_back(copy, how)
    assert _places(mine) == [hall]


def test_two_records_that_nobody_owns_merge_while_one_is_borrowed(admin_client, admin_user):
    """Then the whole item goes back, so Returned clears every place."""
    a, b, hall, attic = _item(), _item(title="Twin", isbn="9780000000118"), _shelf(), _shelf("Attic")
    _place_in(a, hall)
    _place_in(b, attic)
    loan = _borrow(a, admin_user)
    assert admin_client.post("/api/items/merge", json={"keep_id": a, "merge_ids": [b]}).json()["ok"] is True
    assert _places(a) == [hall, attic]
    admin_client.post(f"/api/borrowings/{loan}/return")
    assert _places(a) == [None, None]


# --- Returned, and the place ---


def test_returned_clears_the_place_of_every_copy(editor_client, editor_user):
    item, hall, attic = _item(), _shelf(), _shelf("Attic")
    _place_in(item, hall)
    with _db() as db:
        item_copies.add_copy(db, item, {"location_id": attic})
    loan = _borrow(item, editor_user)
    with _db() as db:
        assert len([r for r in audits.expected_rows(db, None) if r["item_id"] == item]) == 2
    page = editor_client.get(f"/item/{item}").text
    assert "Hall" in page and "Attic" in page
    editor_client.post(f"/api/borrowings/{loan}/return")
    assert _places(item) == [None, None] and _place(item) is None
    with _db() as db:
        for place in (hall, attic):
            assert [r for r in audits.expected_rows(db, place) if r["item_id"] == item] == []


@pytest.mark.parametrize("how", ["trash", "left"])
@pytest.mark.parametrize("by_form", [True, False])
def test_a_copy_that_comes_back_after_returned_has_no_place(editor_client, editor_user, how, by_form):
    item, hall = _item(), _shelf()
    _place_in(item, hall)
    loan = _borrow(item, editor_user)
    copy = _remove(item, how)
    if by_form:
        _saved(editor_client, item, _form(item, borrowed="0"))
    else:
        editor_client.post(f"/api/borrowings/{loan}/return")
    _bring_back(copy, how)
    assert _places(item) == [None] and _place(item) is None


@pytest.mark.parametrize("copies, owned, lost", [
    (["Hall", "Attic"], 0, 2), (["Hall", None], 0, 2), ([None, None], 0, 0), (["Hall"], 0, 0), ([], 0, 0),
    (["Hall", "Attic"], 1, 0),
])
def test_returned_asks_before_the_places_of_several_copies_go(editor_client, editor_user, copies, owned, lost):
    """A book of ours that was ticked by mistake would lose them all at one press."""
    item, rooms = _item(), {"Hall": _shelf(), "Attic": _shelf("Attic")}
    for name in copies:
        _place_in(item, rooms.get(name))
    _borrow(item, editor_user)
    with _db() as db:
        db.execute("UPDATE items SET owned = ? WHERE id = ?", (owned, item))
    for page, mark in ((f"/item/{item}", "data-confirm"), ("/borrowing", "data-confirm"),
                       (f"/item/{item}/edit", "data-return-confirm")):
        text = editor_client.get(page).text
        assert (f'{mark}="Returned? All 2 copies of this item lose their location.' in text) is bool(lost), page


def test_a_form_that_returns_it_keeps_only_a_place_that_was_chosen(editor_client, editor_user):
    item, hall, attic = _item(), _shelf(), _shelf("Attic")
    _place_in(item, hall)
    with _db() as db:
        item_copies.add_copy(db, item, {"location_id": attic})
    _borrow(item, editor_user)
    _saved(editor_client, item, _form(item, borrowed="0", location_id=str(attic)))
    assert _places(item) == [attic, None]


@pytest.mark.parametrize("again", [False, True])
def test_an_old_form_does_not_put_the_place_back(editor_client, editor_user, again):
    item, hall = _item(), _shelf()
    _place_in(item, hall)
    loan = _borrow(item, editor_user)
    old = _form(item, title="Typed in the old form")
    editor_client.post(f"/api/borrowings/{loan}/return")
    if again:
        _borrow(item, editor_user)
    _saved(editor_client, item, old)
    assert _place(item) is None and _places(item) == [None]
    with _db() as db:
        assert db.execute("SELECT title FROM items").fetchone()[0] == "Typed in the old form"


@pytest.mark.parametrize("again", [False, True])
def test_a_form_from_before_a_whole_loan_does_not_make_it_ours_again(editor_client, editor_user, again):
    item, hall = _item(owned=1), _shelf()
    _place_in(item, hall)
    old = _form(item, title="Typed in the old form")
    _saved(editor_client, item, _form(item, owned="0", borrowed="1"))
    editor_client.post(f"/api/borrowings/{_state(item)[2]['id']}/return")
    if again:
        _borrow(item, editor_user)
    _saved(editor_client, item, old)
    owned, _, loan = _state(item)
    assert (owned, bool(loan), _place(item), _places(item)) == (0, again, None, [None])
    with _db() as db:
        assert db.execute("SELECT title FROM items WHERE id = ?", (item,)).fetchone()[0] == "Typed in the old form"
    # A form drawn now makes it ours, and so does a choice in the old one.
    if not again:
        _saved(editor_client, item, _form(item, owned="1", location_id=str(hall)))
        assert _state(item)[0] == 1 and _places(item) == [hall]


def test_the_edit_page_names_the_newest_loan(editor_client, editor_user):
    item = _item()
    assert 'name="newest_borrowing_id" value="0"' in editor_client.get(f"/item/{item}/edit").text
    loan = _borrow(item, editor_user)
    editor_client.post(f"/api/borrowings/{loan}/return")
    assert f'name="newest_borrowing_id" value="{loan}"' in editor_client.get(f"/item/{item}/edit").text


def test_an_old_form_writes_a_place_that_was_chosen_in_it(editor_client, editor_user):
    item, hall, attic = _item(), _shelf(), _shelf("Attic")
    _place_in(item, hall)
    loan = _borrow(item, editor_user)
    old = _form(item, location_id=str(attic))
    editor_client.post(f"/api/borrowings/{loan}/return")
    _saved(editor_client, item, old)
    assert _place(item) == attic


def test_an_old_form_that_unticks_borrowed_clears_the_place_it_was_moved_to(editor_client, editor_user):
    item, hall, attic = _item(), _shelf(), _shelf("Attic")
    _place_in(item, hall)
    _borrow(item, editor_user)
    old = _form(item, borrowed="0")
    _saved(editor_client, item, _form(item, location_id=str(attic)))
    _saved(editor_client, item, old)
    assert _place(item) is None


def test_an_item_never_borrowed_takes_the_place_of_the_last_form(editor_client):
    """As before: two people edit it, and the second save writes what its form says."""
    item, hall, attic = _item(owned=1), _shelf(), _shelf("Attic")
    _place_in(item, hall)
    old = _form(item)
    _saved(editor_client, item, _form(item, location_id=str(attic)))
    assert _place(item) == attic
    _saved(editor_client, item, old)
    assert _place(item) == hall


def test_the_edit_page_says_which_place_it_was_drawn_with(editor_client):
    item, hall = _item(), _shelf()
    _place_in(item, hall)
    assert f'name="original_location_id" value="{hall}"' in editor_client.get(f"/item/{item}/edit").text


def test_a_wishlist_scan_does_not_talk_about_owning(editor_client, editor_user):
    _borrow(_item(), editor_user)
    for mode, said in (("wishlist", False), ("add", True)):
        text = editor_client.post("/api/scan", data={"isbn": ISBN, "media_type": "book", "mode": mode}).text
        assert "City library" in text, mode
        assert ("It was not marked as owned" in text) is said, mode


def test_the_duplicates_page_names_a_borrowed_record(admin_client, admin_user):
    a = _item(title="Same", authors="A", isbn=None)
    _item(title="Same", authors="A", isbn=None)
    _borrow(a, admin_user)
    assert admin_client.get("/duplicates").text.count("data-dup-borrowed") == 1


def test_the_duplicates_page_opens_with_nothing_to_show(admin_client):
    assert admin_client.get("/duplicates").status_code == 200


def test_trash_hides_it_and_a_restore_brings_the_loan_back(editor_client, editor_user):
    item = _item()
    loan = _borrow(item, editor_user, due=LATE)
    with _db() as db:
        item_write.trash_item(db, item)
        assert borrowings.open_loans(db) == [] and not borrowings.has_open(db)
    assert editor_client.post(f"/api/borrowings/{loan}/return").status_code == 404
    with _db() as db:
        item_write.restore_item(db, item)
        assert len(borrowings.open_loans(db)) == 1
        db.execute("DELETE FROM items WHERE id = ?", (item,))
        assert db.execute("SELECT COUNT(*) FROM borrowings").fetchone()[0] == 0


def test_a_deleted_account_leaves_the_loan(editor_client, editor_user):
    item = _item()
    _borrow(item, editor_user)
    with _db() as db:
        db.execute("DELETE FROM users WHERE id = ?", (editor_user["id"],))
    assert _state(item)[2]["recorded_by"] is None


# --- Who sees it ---


def test_a_private_items_loan_is_hidden_from_a_viewer(client, editor_user, viewer_user):
    _borrow(_item(visibility="private"), editor_user, lender="SECRETLENDER")
    assert "SECRETLENDER" in signed_in(client, editor_user).get("/borrowing").text
    signed_in(client, viewer_user)
    for page in ("/borrowing", "/browse", "/api/search"):
        assert "SECRETLENDER" not in client.get(page).text, page


def test_another_library_sees_and_changes_nothing(client, editor_user):
    item = _item()
    loan = _borrow(item, editor_user, lender="SECRETLENDER")
    other = _create_user("olga", "password123", "Olga", "viewer")
    with household.household_scope(None), get_db() as db:
        db.execute("INSERT INTO households (id, name) VALUES (2, 'Riverside')")
        db.execute("DELETE FROM household_members WHERE user_id = ?", (other["id"],))
        _add_member(db, other["id"], household_id=2, role="owner")
    signed_in(client, other)
    assert "SECRETLENDER" not in client.get("/borrowing").text
    for what in ("return", "due", "delete"):
        assert client.post(f"/api/borrowings/{loan}/{what}").status_code == 404
    with household.household_scope(2), get_db() as db:
        assert borrowings.lenders(db) == []
        assert not borrowings.give_back(db, loan) and not borrowings.forget(db, loan)
        assert not borrowings.change(db, loan, due_date=None)
        borrowings.end_bought(db, [item])
    assert _state(item)[2]["due_date"] == SOON


# --- It does not count as ours ---


def test_it_counts_nowhere_as_owned(admin_client, admin_user):
    """A second look at rules that read `owned = 1` and know nothing of loans: a
    change there that asks for "in the house" instead must fail here."""
    from app.services import collection_value, home_dashboard
    form = _form(_item(owned=1, manual_value=50), owned="0", borrowed="1")
    with _db() as db:
        item = db.execute("SELECT id FROM items").fetchone()[0]
        assert collection_value.owned_total(db) == 50
        db.execute("INSERT INTO share_links (token, scope) VALUES ('tok', 'collection')")
    assert "Dune" in admin_client.get("/share/tok").text
    _saved(admin_client, item, form)
    with _db() as db:
        assert collection_value.owned_total(db) == 0
        assert home_dashboard.dashboard_summary(db)["owned_count"] == 0
    assert "Dune" not in admin_client.get("/share/tok").text
    store = admin_client.get("/api/store/data").json()
    assert ISBN not in json.dumps(store)


def test_it_can_be_lent_on_and_shows_both_marks(editor_client, editor_user):
    item = _item()
    _borrow(item, editor_user)
    with _db() as db:
        borrower = _insert_borrower(db)
    editor_client.post(f"/api/items/{item}/checkout", data={"borrower_id": borrower})
    page = editor_client.get(f"/item/{item}").text
    assert "Lent to" in page and "Borrowed from City library" in page
