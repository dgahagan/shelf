"""POST /api/digitization/items/{id} and the item page's Digitization section.

A refusal that keeps its 4xx is seen only as the error toast in `HX-Trigger`,
because htmx swaps no 4xx body (G145), so these tests pin that header. What was
written is read from the physical table, outside every scope.

One `TestClient` (G173): every user is created first, and each test switches
identity with `signed_in`.
"""

import json
import re
import sqlite3
from contextlib import contextmanager

import pytest

import app.config
from app import household
from app.database import get_db
from app.routers import digitization as route
from tests.conftest import _create_user, _insert_item, _insert_location, signed_in
from tests.test_features_gate import _set, off

REFUSED_ITEM = "Only owned DVDs, CDs, vinyl and cassettes can be marked as digitized."
REFUSED_STATE = "Choose one of the listed states."
TOO_LONG = "The note is too long (500 characters at most). Nothing was saved."
SECTION = 'data-testid="digitization-section"'


@pytest.fixture
def people(client):
    return {
        "owner": _create_user("owner", "password123", "Owner", "admin"),
        "editor": _create_user("editor", "password123", "Editor", "editor"),
        "viewer": _create_user("viewer", "password123", "Viewer", "viewer"),
    }


@pytest.fixture
def editor(client, people):
    """The client, signed in as an editor: the least role that may write."""
    signed_in(client, people["editor"])
    return client


def _item(title="Kind of Blue", media_type="cd", owned=1, **columns):
    with household.household_scope(None), get_db() as db:
        item_id = _insert_item(db, title=title, isbn=None, media_type=media_type,
                               owned=owned, **columns)
        db.commit()  # G48
    return item_id


def _sql(statement, *params):
    with household.household_scope(None), get_db() as db:
        rows = [tuple(r) for r in db.execute(statement, params)]
        db.commit()
    return rows


def _stored(item_id):
    [row] = _sql("SELECT digitization, digitization_note FROM items WHERE id = ?", item_id)
    return row


def _post(client, item_id, **data):
    return client.post(f"/api/digitization/items/{item_id}", data=data)


def _toast(resp):
    return json.loads(resp.headers["HX-Trigger"])["showToast"]


def _assert_refused(resp, status, message):
    assert resp.status_code == status
    assert _toast(resp) == {"message": message, "type": "error"}


def _tag(html, testid):
    """The opening tag of the element with this test id, which appears once."""
    [tag] = re.findall(rf'<[a-z]+\b[^>]*\bdata-testid="{testid}"[^>]*>', html)
    return tag


def _text(html, testid):
    [text] = re.findall(rf'data-testid="{testid}"[^>]*>([^<]*)<', html)
    return text.strip()


def _selected(html):
    return re.findall(r'<option value="([^"]+)" selected>', html)


# --- the write -------------------------------------------------------------------


@pytest.mark.parametrize("state,word", [
    ("done", "Digitized"), ("verified", "Digitized and checked"), ("skipped", "Skipped")])
def test_each_state_is_set_changed_and_cleared(editor, state, word):
    item_id = _item()
    resp = _post(editor, item_id, state=state, note="")
    assert resp.status_code == 200
    assert _toast(resp) == {"message": "Digitization saved", "type": "success"}
    assert _stored(item_id) == (state, None)
    assert _text(resp.text, "digitization-state") == word
    assert _selected(resp.text) == [state]
    assert _text(resp.text, "digitization-summary") == "Change"
    assert 'id="digitization-done"' not in resp.text

    other = "verified" if state != "verified" else "skipped"
    assert _post(editor, item_id, state=other, note="").status_code == 200
    assert _stored(item_id) == (other, None)

    resp = _post(editor, item_id, state="todo", note="")
    assert resp.status_code == 200
    assert _stored(item_id) == (None, None)
    assert 'data-testid="digitization-state"' not in resp.text
    assert _selected(resp.text) == ["todo"]
    assert _text(resp.text, "digitization-summary") == "More choices"
    assert 'id="digitization-done"' in resp.text


def test_the_button_marks_it_digitized_and_leaves_the_note(editor):
    item_id = _item(digitization_note="disc 2 missing")
    page = editor.get(f"/item/{item_id}").text
    assert _text(page, "digitization-state") == "Not digitized"
    assert 'hx-vals=\'{"state": "done"}\'' in _tag(page, "digitization-done")

    resp = _post(editor, item_id, state="done")
    assert _toast(resp) == {"message": "Marked as digitized", "type": "success"}
    assert _stored(item_id) == ("done", "disc 2 missing")
    assert _text(resp.text, "digitization-note") == "disc 2 missing"


def test_the_form_with_a_blank_note_clears_the_note(editor):
    """A blank field is not a missing one (G87)."""
    item_id = _item(digitization="done", digitization_note="disc 2 missing")
    resp = _post(editor, item_id, state="done", note="")
    assert _toast(resp)["message"] == "Digitization saved"
    assert _stored(item_id) == ("done", None)


def test_the_form_with_not_digitized_keeps_its_note(editor):
    item_id = _item(digitization="done")
    resp = _post(editor, item_id, state="todo", note=" disc 2\r\nmissing ")
    assert resp.status_code == 200
    assert _stored(item_id) == (None, "disc 2\nmissing")
    assert _text(resp.text, "digitization-state") == "Not digitized"
    assert 'id="digitization-done"' in resp.text


def test_nothing_else_about_the_item_changes(editor, people):
    """Its readers' state, its reads, its copies and its tags."""
    reader = people["editor"]["id"]
    with household.household_scope(1), household.user_scope(reader), get_db() as db:
        item_id = _insert_item(db, title="Alien", isbn=None, media_type="dvd", owned=1,
                               reading_status="read", date_finished="2026-03-04",
                               rating=8, state_user=reader)
        place = _insert_location(db, "Film shelf")
        db.execute("INSERT INTO item_copies (item_id, copy_number, is_primary, location_id) "
                   "VALUES (?, 1, 1, ?)", (item_id, place))
        tag = db.execute("INSERT INTO tags (household_id, name) VALUES (1, 'Scary') "
                         "RETURNING id").fetchone()[0]
        db.execute("INSERT INTO item_tags (item_id, tag_id) VALUES (?, ?)", (item_id, tag))
        db.commit()

    def rest():
        return {table: _sql(f"SELECT * FROM {table} WHERE item_id = ? ORDER BY 1, 2", item_id)
                for table in ("user_item_state", "user_reads", "item_copies", "item_tags")}

    before = rest()
    assert all(before.values()), before
    assert _post(editor, item_id, state="verified", note="box 3").status_code == 200
    assert _stored(item_id) == ("verified", "box 3")
    assert rest() == before


# --- refusals ----------------------------------------------------------------------


def test_a_note_over_the_limit_keeps_the_typed_text_and_writes_nothing(editor):
    item_id = _item(digitization="done", digitization_note="old")
    typed = "<b>" + "x" * 498
    assert len(typed) == 501
    resp = _post(editor, item_id, state="skipped", note=typed)

    assert resp.status_code == 200
    assert "HX-Trigger" not in resp.headers
    assert _tag(resp.text, "digitization-more").endswith(" open>")
    assert _text(resp.text, "digitization-note-text") == "&lt;b&gt;" + "x" * 498
    assert _selected(resp.text) == ["skipped"]
    assert 'role="alert"' in _tag(resp.text, "digitization-error")
    assert _text(resp.text, "digitization-error") == TOO_LONG
    # The stored pair is still what the section says.
    assert _text(resp.text, "digitization-state") == "Digitized"
    assert _text(resp.text, "digitization-note") == "old"
    assert _stored(item_id) == ("done", "old")


def test_a_note_at_the_limit_is_saved(editor):
    item_id = _item()
    assert _post(editor, item_id, state="todo", note="x" * 500).status_code == 200
    assert _stored(item_id) == (None, "x" * 500)


@pytest.mark.parametrize("data", [
    {"state": "ripped"}, {"state": ""}, {"state": "Done"}, {"note": "new"}, {}],
    ids=["unknown", "blank", "case", "missing", "empty"])
def test_a_state_that_is_not_a_choice_is_refused(editor, data):
    item_id = _item(digitization="done", digitization_note="old")
    _assert_refused(_post(editor, item_id, **data), 400, REFUSED_STATE)
    assert _stored(item_id) == ("done", "old")


@pytest.mark.parametrize("field", ["state", "note"])
def test_a_file_in_place_of_text_is_refused(editor, field):
    item_id = _item(digitization="verified", digitization_note="old")
    resp = editor.post(f"/api/digitization/items/{item_id}", data={"state": "done"},
                       files={field: ("a.txt", b"done")})
    _assert_refused(resp, 400, REFUSED_STATE)
    assert _stored(item_id) == ("verified", "old")


@pytest.mark.parametrize("columns", [
    {"media_type": "book"}, {"media_type": "digital_music"},
    {"owned": 0, "wishlisted": True}, {"owned": 0}],
    ids=["book", "digital", "wishlist", "sold"])
def test_an_item_that_takes_no_state_is_refused(editor, columns):
    item_id = _item(digitization="verified", digitization_note="old", **columns)
    _assert_refused(_post(editor, item_id, state="done", note=""), 400, REFUSED_ITEM)
    assert _stored(item_id) == ("verified", "old")


def test_a_trashed_missing_or_other_library_item_is_not_found(editor):
    trashed = _item("Binned")
    _sql("UPDATE items SET deleted_at = datetime('now') WHERE id = ?", trashed)
    _sql("INSERT INTO households (id, name) VALUES (2, 'Second')")
    elsewhere = _item("Elsewhere", household_id=2)
    for item_id in (trashed, elsewhere, 987654):
        _assert_refused(_post(editor, item_id, state="done"), 404, "Not found")
        # The item is looked up first, so a bad field answers the same.
        _assert_refused(_post(editor, item_id), 404, "Not found")
    assert _stored(trashed) == _stored(elsewhere) == (None, None)


# --- who sees and writes what --------------------------------------------------------


def test_a_viewer_reads_the_state_and_cannot_write_it(client, people):
    item_id = _item(digitization="verified", digitization_note="box 3 <i>")
    blank = _item("Nothing recorded")
    private = _item("Hidden", visibility="private")
    signed_in(client, people["viewer"])

    page = client.get(f"/item/{item_id}").text
    assert _text(page, "digitization-state") == "Digitized and checked"
    assert _text(page, "digitization-note") == "box 3 &lt;i&gt;"
    assert "/api/digitization/" not in page
    assert 'data-testid="digitization-more"' not in page
    assert SECTION not in client.get(f"/item/{blank}").text

    for target in (item_id, blank, private):
        assert _post(client, target, state="done").status_code == 403
    assert _stored(item_id) == ("verified", "box 3 <i>")
    assert _stored(blank) == _stored(private) == (None, None)


def test_the_gate_hides_a_private_item_from_a_reader_made_a_viewer(client, people, monkeypatch):
    """The role check alone must not carry it: the read goes through the view."""
    private = _item("Hidden", visibility="private")
    signed_in(client, people["editor"])
    real_get_db = route.get_db

    @contextmanager
    def as_a_viewer_sees_it():
        with household.public_scope(), real_get_db() as db:
            yield db

    monkeypatch.setattr(route, "get_db", as_a_viewer_sees_it)
    _assert_refused(_post(client, private, state="done"), 404, "Not found")
    assert _stored(private) == (None, None)


@pytest.mark.parametrize("media_type,owned,shown", [
    ("cd", 1, True), ("dvd", 1, True), ("vinyl", 1, True), ("cassette", 1, True),
    ("book", 1, False), ("digital_music", 1, False), ("cd", 0, False)])
def test_the_section_is_on_owned_discs_and_tapes_only(editor, media_type, owned, shown):
    item_id = _item(media_type=media_type, owned=owned, digitization="done")
    assert (SECTION in editor.get(f"/item/{item_id}").text) is shown


def test_feature_off_hides_refuses_and_keeps(editor):
    item_id = _item(digitization="verified", digitization_note="box 3")
    off("digitization")
    page = editor.get(f"/item/{item_id}").text
    assert SECTION not in page and "box 3" not in page
    resp = _post(editor, item_id, state="done", note="")
    assert resp.status_code == 403
    assert _stored(item_id) == ("verified", "box 3")

    _set("digitization", True)
    page = editor.get(f"/item/{item_id}").text
    assert _text(page, "digitization-state") == "Digitized and checked"
    assert _text(page, "digitization-note") == "box 3"


# --- the markup htmx and the keyboard rely on -------------------------------------------


def test_both_controls_swap_inside_a_root_that_stays(editor):
    """Each names its own target and sync, and no reply carries the root (G212)."""
    item_id = _item()
    page = editor.get(f"/item/{item_id}").text
    answer = _post(editor, item_id, state="todo", note="").text
    assert page.count('id="digitization-control"') == 1
    assert 'id="digitization-control"' not in answer
    for html in (page, answer):
        controls = re.findall(
            rf'<[a-z]+\b[^>]*hx-post="/api/digitization/items/{item_id}"[^>]*>', html)
        assert len(controls) == 2
        for tag in controls:
            assert 'hx-target="#digitization-control"' in tag
            assert 'hx-swap="innerHTML"' in tag
            assert 'hx-sync="#digitization-control:drop"' in tag


def test_the_browser_never_holds_back_a_note_that_is_too_long(editor):
    """htmx drops a submit the browser calls invalid and shows nothing, so a
    refused note that is still too long after an edit could not be sent."""
    page = editor.get(f"/item/{_item()}").text
    [form] = re.findall(r'<form\b[^>]*hx-post="/api/digitization/[^>]*>', page)
    assert " novalidate " in form
    # The browser would cut a long paste without a word; the server refuses it.
    assert "maxlength" not in _tag(page, "digitization-note-text")


def test_focus_goes_to_the_summary_after_a_save_only(editor):
    item_id = _item()
    page = editor.get(f"/item/{item_id}").text
    saved = _post(editor, item_id, state="done").text
    refused = _post(editor, item_id, state="done", note="x" * 501).text
    for html in (page, refused):
        assert " autofocus" not in _tag(html, "digitization-summary")
    assert " autofocus" in _tag(saved, "digitization-summary")
    # One id each, and never disabled while busy, or focus falls to the body (G188).
    assert 'id="digitization-done"' in _tag(page, "digitization-done")
    assert "data-busy-keep-enabled" in _tag(page, "digitization-done")
    for html in (page, saved, refused):
        assert 'id="digitization-save"' in _tag(html, "digitization-save")
        assert "data-busy-keep-enabled" in _tag(html, "digitization-save")


# --- the write lock ---------------------------------------------------------------------


def test_the_item_is_read_under_the_write_lock(editor, monkeypatch):
    """G18: a rival writer is already locked out when the item is first read."""
    item_id = _item()
    probes = []
    real_get_db = route.get_db

    class LockProbingConnection:
        def __init__(self, conn):
            self._conn = conn

        def __getattr__(self, name):
            return getattr(self._conn, name)

        def execute(self, sql, *args, **kwargs):
            result = self._conn.execute(sql, *args, **kwargs)
            if sql.startswith("SELECT * FROM items_live"):
                rival = sqlite3.connect(str(app.config.DATABASE_PATH), timeout=0)
                try:
                    rival.execute("BEGIN IMMEDIATE")
                    probes.append("acquired")
                    rival.rollback()
                except sqlite3.OperationalError as exc:
                    probes.append(f"locked: {exc}")
                finally:
                    rival.close()
            return result

    @contextmanager
    def probing_get_db():
        with real_get_db() as conn:
            yield LockProbingConnection(conn)

    monkeypatch.setattr(route, "get_db", probing_get_db)
    assert _post(editor, item_id, state="done").status_code == 200
    assert probes, "the item was never read: the probe did not fire"
    assert probes[0].startswith("locked"), probes
