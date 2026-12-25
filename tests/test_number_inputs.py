"""Numbers typed into a form or an address: refused, never a 500, never stored.

Each route parses these from text itself, so the framework's own check does
not reach them.
"""

import json
from unittest.mock import patch

import pytest

from app.database import get_db, set_setting
from app.routers.checkouts import get_open_loans, get_overdue_loans
from app.services import copy_labels, item_copies
from tests.conftest import _insert_borrower, _insert_item, _insert_location

LONG = "9" * 30
HUGE = "9" * 5000
BAD = pytest.mark.parametrize("raw", ["²", LONG, HUGE], ids=["superscript", "30", "5000"])
TOO_LONG = pytest.mark.parametrize("raw", [LONG, HUGE], ids=["30", "5000"])


def _rows(table):
    with get_db() as conn:
        return [tuple(r) for r in conn.execute(f"SELECT * FROM {table} ORDER BY id")]


def _count(table):
    return len(_rows(table))


# --- the edit form -----------------------------------------------------------

_WHOLE_FIELDS = ("publish_year", "page_count", "duration_mins", "location_id",
                 "min_players", "max_players", "min_age")


def _edit(client, item, **data):
    return client.post(f"/api/items/{item}", data=data, follow_redirects=False)


@BAD
@pytest.mark.parametrize("field", _WHOLE_FIELDS)
def test_the_edit_form_refuses_a_whole_number(admin_client, db, field, raw):
    item = _insert_item(db, title="Kept")
    db.commit()
    before = _rows("items")
    r = _edit(admin_client, item, title="Changed", **{field: raw})
    assert (r.status_code, r.headers["location"]) == (
        303, f"/item/{item}/edit?error=invalid_number")
    assert _rows("items") == before


@pytest.mark.parametrize("raw", ["²", HUGE, "inf", "-inf", "nan", "1e400", "-500", "-1e-500"],
                         ids=lambda r: ascii(r)[:8])
def test_the_edit_form_refuses_a_value(admin_client, db, raw):
    item = _insert_item(db, title="Kept", manual_value=5)
    db.commit()
    before = _rows("items")
    r = _edit(admin_client, item, title="Changed", manual_value=raw)
    assert (r.status_code, r.headers["location"]) == (
        303, f"/item/{item}/edit?error=invalid_number")
    assert _rows("items") == before


def test_the_edit_form_says_what_is_wrong(admin_client, db):
    item = _insert_item(db)
    db.commit()
    page = admin_client.get(f"/item/{item}/edit?error=invalid_number").text
    assert "Values can&#39;t be negative" in page or "Values can't be negative" in page


@pytest.mark.parametrize("field,raw,stored", [
    ("manual_value", "", None), ("manual_value", "0", 0), ("manual_value", "12.50", 12.5),
    ("page_count", "", None), ("page_count", "-5", -5), ("publish_year", "1999", 1999)])
def test_the_edit_form_still_saves(admin_client, db, field, raw, stored):
    item = _insert_item(db, title="T", **{field: 7})
    db.commit()
    r = _edit(admin_client, item, title="T", **{field: raw})
    assert "error" not in r.headers["location"]
    with get_db() as conn:
        assert conn.execute(f"SELECT {field} FROM items WHERE id = ?", (item,)).fetchone()[0] == stored


# --- adding ------------------------------------------------------------------

@BAD
def test_manual_add_refuses_a_year(admin_client, raw):
    r = admin_client.post("/api/items/manual", data={"title": "X", "publish_year": raw})
    assert r.status_code == 200
    assert "Invalid publish year" in r.text
    assert _count("items") == 0


@TOO_LONG
def test_manual_add_never_drops_a_location(admin_client, raw):
    r = admin_client.post("/api/items/manual", data={"title": "X", "location_id": raw})
    assert r.status_code == 200
    assert "not found" in r.text
    assert _count("items") == 0


@pytest.mark.parametrize("raw", ["", " ", "0", None])
def test_manual_add_without_a_location(admin_client, raw):
    data = {"title": "X"} if raw is None else {"title": "X", "location_id": raw}
    assert admin_client.post("/api/items/manual", data=data).status_code == 200
    with get_db() as conn:
        assert conn.execute("SELECT location_id FROM items").fetchone()[0] is None


@TOO_LONG
def test_another_copy_never_drops_a_location(admin_client, db, raw):
    item = _insert_item(db)
    db.commit()
    before = _rows("item_copies"), _rows("items")
    r = admin_client.post(f"/api/items/{item}/scan-copy", data={"location_id": raw, "code": "x"})
    assert r.status_code == 200
    assert "Could not add that copy." in r.text
    assert (_rows("item_copies"), _rows("items")) == before


@pytest.mark.parametrize("raw", ["", "0", None])
def test_another_copy_without_a_location(admin_client, db, raw):
    item = _insert_item(db)
    db.commit()
    before = _count("item_copies")
    r = admin_client.post(f"/api/items/{item}/scan-copy",
                          data={"code": "x"} if raw is None else {"location_id": raw, "code": "x"})
    assert "Copy #" in r.text
    assert _count("item_copies") > before


@BAD
def test_a_film_with_a_bad_year_is_refused(admin_client, raw):
    r = admin_client.post("/api/dvds/add", data={"title": "Film", "publish_year": raw})
    assert r.status_code == 200
    assert "Invalid publish year" in r.text
    assert _count("items") == 0


@BAD
def test_a_series_pick_ignores_a_bad_year(admin_client, db, raw):
    set_setting(db, "tmdb_api_key", "k")
    db.commit()
    seen = {}

    async def tv(kind, tmdb_id, season, base, client, api_key=None):
        seen.update(base)
        return {**base, "publish_year": 2001}

    with patch("app.services.title_lookup.tv_metadata", new=tv):
        r = admin_client.post("/api/dvds/add", data={
            "title": "Show", "kind": "tv", "tmdb_id": "5", "publish_year": raw})
    assert r.status_code == 200
    assert seen["publish_year"] is None
    assert [r["publish_year"] for r in db.execute("SELECT publish_year FROM items")] == [2001]


@BAD
def test_a_scanned_film_pick_ignores_a_bad_year(admin_client, db, raw):
    r = admin_client.post("/api/dvds/add", data={
        "title": "Film", "upc": "012345678905", "publish_year": raw})
    assert r.status_code == 200
    rows = db.execute("SELECT title, publish_year FROM items").fetchall()
    assert [tuple(x) for x in rows] == [("Film", None)]


@BAD
def test_a_season_number_is_refused(admin_client, raw):
    r = admin_client.post("/api/dvds/add", data={
        "title": "Show", "kind": "season", "season_number": raw})
    assert r.status_code == 200
    assert "Choose the season again" in r.text
    assert _count("items") == 0


@BAD
def test_a_scan_ignores_a_bad_audit(admin_client, db, raw):
    _insert_item(db, isbn="9780000000002")
    loc = _insert_location(db, "Shelf")
    db.commit()
    r = admin_client.post("/api/scan", data={
        "isbn": "9780000000002", "mode": "inventory", "location_id": str(loc), "audit_id": raw})
    assert r.status_code == 200
    assert _count("audit_entries") == 0


# --- overdue after -----------------------------------------------------------

@pytest.mark.parametrize("raw", ["²", LONG, HUGE, "36501", "-1", "soon"], ids=lambda r: ascii(r)[:8])
def test_overdue_after_is_refused(admin_client, db, raw):
    set_setting(db, "lending_overdue_days", "21")
    db.commit()
    r = admin_client.post("/api/settings/lending", data={"lending_overdue_days": raw},
                          follow_redirects=False)
    assert r.json() == {
        "ok": False, "message": "Overdue days must be a whole number from 0 to 36,500"}
    assert _stored_days() == "21"


def _stored_days():
    with get_db() as conn:
        return conn.execute(
            "SELECT value FROM settings WHERE key = 'lending_overdue_days'").fetchone()[0]


@pytest.mark.parametrize("raw,stored", [("36500", "36500"), ("0", "0"), (" 014 ", "14"), ("", "28")])
def test_overdue_after_is_saved_as_a_plain_number(admin_client, raw, stored):
    r = admin_client.post("/api/settings/lending", data={"lending_overdue_days": raw},
                          follow_redirects=False)
    assert r.status_code == 303
    assert _stored_days() == stored


@pytest.mark.parametrize("stored,overdue", [
    (LONG, False), (HUGE, False), ("²", False), ("junk", False), ("0", False),
    ("", True), ("28", True), ("36500", False)], ids=lambda r: ascii(r)[:8])
def test_a_stored_overdue_number_never_breaks_a_page(admin_client, db, stored, overdue):
    item = _insert_item(db, title="Lent")
    who = _insert_borrower(db, "Kim")
    db.execute("INSERT INTO checkouts (item_id, borrower_id, checked_out) "
               "VALUES (?, ?, datetime('now', '-400 days'))", (item, who))
    db.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('lending_overdue_days', ?)",
               (stored,))
    db.commit()
    for path in ("/browse", "/api/search", "/api/checkouts/overdue", "/api/v1/loans"):
        assert admin_client.get(path).status_code == 200, path
    with get_db() as conn:
        assert [x["overdue"] for x in get_open_loans(conn)] == [overdue]
        assert bool(get_overdue_loans(conn)) is overdue


# --- readers -----------------------------------------------------------------

@BAD
@pytest.mark.parametrize("name", ["page", "per_page"])
def test_the_api_refuses_a_page(admin_client, name, raw):
    r = admin_client.get("/api/v1/items", params={name: raw})
    assert r.status_code == 422
    assert r.json()["parameter"] == name


@pytest.mark.parametrize("raw", ["0", "-1"])
def test_the_api_still_refuses_a_page_below_one(admin_client, raw):
    assert admin_client.get("/api/v1/items", params={"page": raw}).status_code == 422


@pytest.mark.parametrize("raw", ["²", "abc", LONG, HUGE], ids=["superscript", "text", "30", "5000"])
@pytest.mark.parametrize("name", ["pos", "total"])
def test_a_cover_review_upload_survives_its_counters(admin_client, db, name, raw):
    item = _insert_item(db, cover_path=None)
    db.commit()
    r = admin_client.post(f"/api/covers/review/{item}/cover-upload",
                          data={"pos": "3", "total": "5", name: raw},
                          files={"cover": ("c.jpg", b"not an image", "image/jpeg")})
    assert r.status_code == 200
    counter = r.text.split('data-testid="cover-review-counter">')[1].split("</p>")[0].strip()
    assert counter == {"pos": "1 of 5", "total": "3 of 0"}[name]


@BAD
def test_the_scan_page_opens_without_a_prefill(admin_client, raw):
    r = admin_client.get("/scan", params={"add": "manual", "from": raw})
    assert r.status_code == 200


# --- audits ------------------------------------------------------------------

@BAD
def test_the_audit_strip_ignores_a_bad_audit(admin_client, raw):
    r = admin_client.get("/api/audits/summary", params={"audit_id": raw})
    assert r.status_code == 200
    assert "audit" in r.text.lower()


@BAD
def test_an_audit_is_not_started_at_a_bad_location(admin_client, raw):
    r = admin_client.post("/api/audits", data={"scope": "location", "location_id": raw})
    assert r.status_code == 200
    assert "Pick a location to audit" in r.text
    assert _count("audit_sessions") == 0


@BAD
@pytest.mark.parametrize("name,message", [
    ("entry_id", "That scan is no longer in this audit"), ("copy_id", "That copy no longer exists")])
def test_resolving_refuses_a_bad_id(admin_client, db, name, message, raw):
    here, there = _insert_location(db, "Here"), _insert_location(db, "There")
    item = _insert_item(db)
    db.execute("DELETE FROM item_copies WHERE item_id = ?", (item,))
    copy = item_copies.insert_copy(
        db, {"item_id": item, "copy_number": 1, "is_primary": 1, "location_id": there})
    session = db.execute("INSERT INTO audit_sessions (scope, location_id, location_name) "
                         "VALUES ('location', ?, 'Here')", (here,)).lastrowid
    entry = db.execute(
        "INSERT INTO audit_entries (session_id, item_id, location_id, result, raw_code) "
        "VALUES (?, ?, ?, 'elsewhere', 'x')", (session, item, here)).lastrowid
    db.commit()
    before = _rows("audit_entries"), _rows("item_copies")
    r = admin_client.post(f"/api/audits/{session}/resolve",
                          data={"entry_id": str(entry), "copy_id": str(copy), name: raw})
    assert r.status_code == 404
    assert message in json.loads(r.headers["HX-Trigger"])["showToast"]["message"]
    assert (_rows("audit_entries"), _rows("item_copies")) == before


# --- labels ------------------------------------------------------------------

def _bare_copy(db):
    item = _insert_item(db, title="Labelled")
    db.execute("DELETE FROM item_copies WHERE item_id = ?", (item,))
    return item, item_copies.insert_copy(
        db, {"item_id": item, "copy_number": 1, "is_primary": 1})


@TOO_LONG
@pytest.mark.parametrize("end", ["from", "to"])
def test_a_label_range_with_a_long_number(admin_client, db, end, raw):
    p = copy_labels.prefix(db)
    db.commit()
    assert admin_client.get("/labels/sheet", params={end: f"{p}-{raw}"}).status_code == 200


def _coded_copy(db, code):
    other = _insert_item(db, title="Other", isbn=None)
    db.execute("DELETE FROM item_copies WHERE item_id = ?", (other,))
    item_copies.insert_copy(db, {"item_id": other, "copy_number": 1, "is_primary": 1,
                                 "copy_barcode": code})


ASSIGN_ROUTES = pytest.mark.parametrize("bulk", [False, True], ids=["one", "bulk"])


def _assign(client, item, copy, bulk):
    if bulk:
        return client.post("/api/labels/assign", data={"scope": "all"})
    return client.post(f"/api/items/{item}/copies/{copy}/assign-code")


@ASSIGN_ROUTES
@pytest.mark.parametrize("digits", [13, 4300, 5000])
def test_a_long_stored_code_does_not_block_assigning(admin_client, db, digits, bulk):
    """A hand-typed code can have any number of digits under the prefix. 4,300
    is the most `int()` reads, and one more than that number has 4,301."""
    p = copy_labels.prefix(db)
    _coded_copy(db, f"{p}-{'9' * digits}")
    item, copy = _bare_copy(db)
    db.commit()
    r = _assign(admin_client, item, copy, bulk)
    assert r.status_code == 200
    assert f"{p}-000001" in r.text


@ASSIGN_ROUTES
def test_the_last_code_can_be_assigned_and_no_code_after_it(admin_client, db, bulk):
    p = copy_labels.prefix(db)
    _coded_copy(db, f"{p}-999999999998")
    item, copy = _bare_copy(db)
    db.commit()
    r = _assign(admin_client, item, copy, bulk)
    assert r.status_code == 200
    assert f"{p}-999999999999" in r.text

    second = item_copies.insert_copy(db, {"item_id": item, "copy_number": 2, "is_primary": 0})
    db.commit()
    before = _rows("item_copies")
    r = _assign(admin_client, item, second, bulk)
    assert r.status_code == 409
    message = json.loads(r.headers["HX-Trigger"])["showToast"]["message"]
    assert message == (f"There are no codes left after the highest {p} code. "
                       "Change that barcode, or choose another prefix in Settings.")
    assert _rows("item_copies") == before


def test_a_batch_that_would_pass_the_last_code_assigns_nothing(admin_client, db):
    p = copy_labels.prefix(db)
    _coded_copy(db, f"{p}-999999999998")
    item, _copy = _bare_copy(db)
    item_copies.insert_copy(db, {"item_id": item, "copy_number": 2, "is_primary": 0})
    db.commit()
    before = _rows("item_copies")
    assert _assign(admin_client, item, None, True).status_code == 409
    assert _rows("item_copies") == before


@BAD
def test_assigning_a_code_with_a_bad_location(admin_client, db, raw):
    assert _insert_location(db, "Shelf") == 1
    item, copy = _bare_copy(db)
    db.commit()
    r = admin_client.post(f"/api/items/{item}/copies/{copy}/assign-code", data={"location_id": raw})
    assert r.status_code == 200
    options = r.text.split('name="location_id"')[1].split("</select>")[0]
    assert '<option value="1" >Shelf</option>' in options
    assert "selected" not in options


def test_assigning_a_code_keeps_the_location_not_saved_yet(admin_client, db):
    loc = _insert_location(db, "Shelf")
    item, copy = _bare_copy(db)
    db.commit()
    r = admin_client.post(f"/api/items/{item}/copies/{copy}/assign-code",
                          data={"location_id": str(loc)})
    assert f'<option value="{loc}" selected>Shelf</option>' in r.text
