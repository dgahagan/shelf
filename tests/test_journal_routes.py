"""The reading journal's item-page routes (reading life, part 3b, T6;
`app/routers/journal.py`, `fragments/journal_timeline.html`).

Reads are seeded straight into `user_reads`; entries go through the routes,
or through `journal.create` under the reader's scope where a test needs one
in place before its request. One `TestClient` (G173): every user is created
first, and each test switches identity with `signed_in`.
"""

import json
import re

import pytest

from app import household
from app.database import get_db
from app.services import journal
from tests.conftest import _create_user, _insert_item, signed_in
from tests.test_features_gate import _set, off


@pytest.fixture
def people(client):
    return {
        "owner": _create_user("owner", "password123", "Owner", "admin"),
        "viewer": _create_user("viewer", "password123", "Viewer", "viewer"),
    }


@pytest.fixture
def items(people, db):
    book = _insert_item(db, title="Journal Volume", isbn="9780000000101", owned=1, page_count=340)
    bare = _insert_item(db, title="Bare Volume", isbn="9780000000202", owned=1)
    trashed = _insert_item(db, title="Binned Volume", isbn="9780000000303", owned=1)
    db.execute("UPDATE items SET deleted_at = datetime('now') WHERE id = ?", (trashed,))
    db.commit()  # G48
    return {"book": book, "bare": bare, "trashed": trashed}


def _read(user, item_id, outcome=None, started="2026-11-01", ended=None):
    """One read of `user`'s, open by default. Returns its id."""
    with get_db() as db:
        return db.execute(
            "INSERT INTO user_reads (user_id, item_id, started_at, ended_at, outcome) "
            "VALUES (?, ?, ?, ?, ?) RETURNING id",
            (user["id"], item_id, started, ended, outcome)).fetchone()[0]


def _entries():
    """Every entry, physical, as `(id, read_id, progress, progress_unit, kind, body, quote_ref)`."""
    with get_db() as db:
        return [tuple(r) for r in db.execute(
            "SELECT id, read_id, progress, progress_unit, kind, body, quote_ref "
            "FROM reading_entries ORDER BY id")]


def _form(item_id, **fields):
    data = {"item_id": str(item_id), "entered_on": "2026-11-20", "progress": "",
            "progress_unit": "", "kind": "note", "body": "", "quote_ref": ""}
    data.update(fields)
    return data


def _create(client, item_id, **fields):
    return client.post("/api/journal/entries", data=_form(item_id, **fields))


def _edit(client, entry_id, **fields):
    data = _form(0, **fields)
    data.pop("item_id")
    return client.post(f"/api/journal/entries/{entry_id}", data=data)


def _delete(client, entry_id):
    return client.post(f"/api/journal/entries/{entry_id}/delete")


def _toast(resp):
    return json.loads(resp.headers["HX-Trigger"])["showToast"]


def _entry_ids(html):
    return [int(i) for i in re.findall(r'data-testid="journal-entry" data-entry-id="(\d+)"', html)]


def _tag(html, element_id):
    """The opening tag of the element with `id`, attributes and all."""
    m = re.search(r'<[a-z]+\b[^>]*\bid="%s"[^>]*>' % re.escape(element_id), html, re.S)
    assert m, f"no element #{element_id}"
    return m.group(0)


# --- the round trip ---------------------------------------------------------------


def test_a_viewer_creates_edits_and_deletes_an_entry(client, people, items):
    viewer, book = people["viewer"], items["book"]
    read_id = _read(viewer, book)
    signed_in(client, viewer)

    resp = _create(client, book, progress="120", progress_unit="page", body="Finally got going")
    assert resp.status_code == 200
    assert _toast(resp) == {"message": "Entry saved", "type": "success"}
    [(entry_id, on_read, progress, unit, kind, body, ref)] = _entries()
    assert (on_read, progress, unit, kind, body, ref) == (
        read_id, 120, "page", "note", "Finally got going", None)
    assert resp.text.lstrip().startswith('<section id="journal-section"')
    assert _entry_ids(resp.text) == [entry_id]
    assert "p. 120 of 340 · 35%" in resp.text
    # The form comes back empty under the new list.
    assert 'data-testid="journal-error"' not in resp.text
    assert re.search(r'<textarea[^>]*id="journal-body-new"[^>]*></textarea>', resp.text)

    resp = _edit(client, entry_id, progress="", progress_unit="", kind="quote",
                 body="A line worth keeping", quote_ref="ch. 3")
    assert resp.status_code == 200
    assert _toast(resp) == {"message": "Entry updated", "type": "success"}
    assert _entries() == [(entry_id, read_id, None, None, "quote", "A line worth keeping", "ch. 3")]
    # Edit answers only the list, so a note drafted in the form is kept.
    assert resp.text.lstrip().startswith('<div id="journal-timeline"')
    assert 'id="journal-section"' not in resp.text
    assert "— ch. 3" in resp.text

    resp = _delete(client, entry_id)
    assert resp.status_code == 200
    assert _toast(resp) == {"message": "Entry deleted", "type": "success"}
    assert _entries() == []
    assert resp.text.lstrip().startswith('<div id="journal-timeline"')
    assert 'data-testid="journal-empty"' in resp.text


def test_a_note_alone_posts_no_unit_and_saves(client, people, items):
    """codex-R11: the unit list starts empty, so a note-only submit posts
    `progress_unit=""` and is accepted."""
    viewer, book = people["viewer"], items["book"]
    _read(viewer, book)
    signed_in(client, viewer)
    page = client.get(f"/item/{book}").text
    select = re.search(r'<select[^>]*id="journal-unit-new".*?</select>', page, re.S).group(0)
    options = re.findall(r'<option value="([^"]*)"( selected)?', select)
    assert options == [("", " selected"), ("page", ""), ("percent", "")]

    resp = _create(client, book, body="Just a thought")
    assert resp.status_code == 200
    assert 'data-testid="journal-error"' not in resp.text
    assert [e[3:6] for e in _entries()] == [(None, "note", "Just a thought")]


def test_an_edit_offers_the_entrys_unit_when_the_item_no_longer_does(client, people, items, db):
    viewer, book = people["viewer"], items["book"]
    _read(viewer, book)
    signed_in(client, viewer)
    _create(client, book, progress="12", progress_unit="page")
    [(entry_id, *_rest)] = _entries()
    db.execute("UPDATE items SET page_count = NULL WHERE id = ?", (book,))
    db.commit()  # G48

    html = client.get(f"/api/items/{book}/journal").text
    edit = re.search(r'<select[^>]*id="journal-unit-%d".*?</select>' % entry_id, html, re.S).group(0)
    assert re.findall(r'<option value="([^"]*)"', edit) == ["", "percent", "page"]
    new = client.get(f"/api/items/{book}/journal?part=section").text
    create = re.search(r'<select[^>]*id="journal-unit-new".*?</select>', new, re.S).group(0)
    assert re.findall(r'<option value="([^"]*)"', create) == ["", "percent"]

    resp = _edit(client, entry_id, progress="15", progress_unit="page")
    assert resp.status_code == 200 and 'data-testid="journal-error"' not in resp.text
    assert _entries()[0][2:4] == (15, "page")


def test_an_entry_lands_on_the_open_read(client, people, items):
    viewer, book = people["viewer"], items["book"]
    _read(viewer, book, "finished", "2020-01-01", "2020-02-01")
    open_id = _read(viewer, book)
    signed_in(client, viewer)
    _create(client, book, body="Second time through")
    assert [e[1] for e in _entries()] == [open_id]


# --- refusals the reader can correct ---------------------------------------------


def test_an_over_long_body_is_refused_inline_and_the_text_comes_back(client, people, items):
    viewer, book = people["viewer"], items["book"]
    _read(viewer, book)
    signed_in(client, viewer)
    text = "x" * (journal.MAX_BODY + 1)
    resp = _create(client, book, body=text, progress="7", progress_unit="page")

    assert resp.status_code == 200
    assert _entries() == []
    m = re.search(r'data-testid="journal-error">([^<]*)<', resp.text)
    assert m and m.group(1) == "The text is too long: at most 5000 characters"
    assert re.search(r'<textarea[^>]*id="journal-body-new"[^>]*>%s</textarea>' % text, resp.text)
    assert re.search(r'id="journal-progress-new"[^>]*value="7"', resp.text)
    assert "HX-Trigger" not in resp.headers


@pytest.mark.parametrize("surface", ["item", "home", "edit"])
def test_a_progress_past_pythons_digit_limit_is_refused_not_a_500(client, people, items, surface):
    """codex-D3: 4,301 digits overflow `int()`; every write path answers the
    ceiling refusal and changes no row."""
    viewer, book = people["viewer"], items["book"]
    _read(viewer, book)
    signed_in(client, viewer)
    digits = "9" * 4301
    if surface == "edit":
        assert _create(client, book, body="existing").status_code == 200
        before = _entries()
        resp = _edit(client, before[0][0], progress=digits, progress_unit="percent")
    else:
        before = _entries()
        resp = _create(client, book, progress=digits, progress_unit="percent", view=surface)
    assert resp.status_code == 200
    assert "A percent is at most 100" in resp.text
    assert _entries() == before


def test_no_read_refuses_inline_and_keeps_the_draft(client, people, items):
    """codex-R8: the form comes back with what was typed and the message,
    never the placeholder that would discard it."""
    viewer, book = people["viewer"], items["book"]
    signed_in(client, viewer)
    resp = _create(client, book, body="A first thought")

    assert resp.status_code == 200
    assert _entries() == []
    m = re.search(r'data-testid="journal-error">([^<]*)<', resp.text)
    assert m and m.group(1) == "Start it first: there is no read to add this to"
    assert 'data-testid="journal-no-read"' not in resp.text
    assert re.search(r'<textarea[^>]*id="journal-body-new"[^>]*>A first thought</textarea>', resp.text)


def test_an_edit_refusal_reopens_that_entrys_form_with_what_was_typed(client, people, items):
    viewer, book = people["viewer"], items["book"]
    _read(viewer, book)
    signed_in(client, viewer)
    _create(client, book, body="Kept")
    _create(client, book, body="Also kept")
    first, second = [e[0] for e in _entries()]

    resp = _edit(client, second, progress="150", progress_unit="percent", body="Typed")
    assert resp.status_code == 200
    assert [e[5] for e in _entries()] == ["Kept", "Also kept"]
    m = re.search(r'data-testid="journal-error">([^<]*)<', resp.text)
    assert m and m.group(1) == "A percent is at most 100"
    assert re.search(r'<textarea[^>]*id="journal-body-%d"[^>]*>Typed</textarea>' % second, resp.text)
    edits = re.findall(r'<details data-testid="journal-entry-edit"( open)?>', resp.text)
    # Newest first: the second entry's form is the open one.
    assert _entry_ids(resp.text) == [second, first]
    assert edits == [" open", ""]


# --- what the viewer may reach -----------------------------------------------------


def test_another_members_entry_is_404_and_untouched_under_both_members(client, people, items):
    viewer, owner, book = people["viewer"], people["owner"], items["book"]
    _read(viewer, book)
    _read(owner, book)
    ids = {}
    for who in (viewer, owner):
        signed_in(client, who)
        _create(client, book, body=f"{who['username']} only")
        ids[who["username"]] = _entries()[-1][0]
    before = _entries()

    for who, other in ((viewer, "owner"), (owner, "viewer")):
        signed_in(client, who)
        for resp in (_edit(client, ids[other], body="Taken"), _delete(client, ids[other])):
            assert resp.status_code == 404
            assert _toast(resp) == {"message": "Not found", "type": "error"}
        # Nor does their timeline show it.
        assert _entry_ids(client.get(f"/api/items/{book}/journal").text) == [ids[who["username"]]]
    assert _entries() == before


def test_an_unknown_entry_a_trashed_item_and_another_households_item_are_404(
        client, people, items):
    viewer = people["viewer"]
    with household.household_scope(None), get_db() as db:
        db.execute("INSERT INTO households (id, name) VALUES (2, 'Second')")
        foreign = db.execute(
            "INSERT INTO items (title, isbn, household_id) VALUES ('Elsewhere', "
            "'9780000000505', 2) RETURNING id").fetchone()[0]
    _read(viewer, items["trashed"])
    signed_in(client, viewer)

    for item_id in (items["trashed"], foreign, 999999):
        resp = _create(client, item_id, body="Nowhere")
        assert resp.status_code == 404
        assert _toast(resp) == {"message": "Not found", "type": "error"}
        assert client.get(f"/api/items/{item_id}/journal").status_code == 404
    for resp in (_edit(client, 999999, body="x"), _delete(client, 999999)):
        assert resp.status_code == 404
    assert _entries() == []


@pytest.mark.parametrize("item_id", [str(2 ** 63), str(-(2 ** 63) - 1)])
def test_an_item_id_sqlite_cannot_hold_is_422_not_500(client, people, items, item_id):
    """The form id is bounded as a path id is; a form number out of range is a 422."""
    signed_in(client, people["viewer"])
    resp = client.post("/api/journal/entries", data={"item_id": item_id, "body": "x"})
    assert resp.status_code == 422
    assert _entries() == []


def test_a_view_other_than_item_or_home_is_refused(client, people, items):
    """`view` is `item` or `home` (T9); anything else is a 400."""
    viewer, book = people["viewer"], items["book"]
    _read(viewer, book)
    signed_in(client, viewer)
    resp = _create(client, book, body="x", view="strip")
    assert resp.status_code == 400
    assert _entries() == []


def test_the_feature_off_refuses_every_route_hides_the_section_and_keeps_the_data(
        client, people, items):
    viewer, book = people["viewer"], items["book"]
    _read(viewer, book)
    signed_in(client, viewer)
    _create(client, book, body="Still here")
    [(entry_id, *_rest)] = _entries()
    before = _entries()

    off("journal")
    assert client.get(f"/api/items/{book}/journal").status_code == 403
    for resp in (_create(client, book, body="No"), _edit(client, entry_id, body="No"),
                 _delete(client, entry_id)):
        assert resp.status_code == 403
    page = client.get(f"/item/{book}").text
    assert 'data-testid="reading-status-section"' in page or 'id="reading-status-section"' in page
    assert 'id="journal-section"' not in page
    assert "Still here" not in page
    assert _entries() == before

    _set("journal", True)
    page = client.get(f"/item/{book}").text
    assert 'id="journal-section"' in page
    assert _entry_ids(page) == [entry_id]


def test_a_post_without_the_csrf_header_is_refused(client, people, items):
    viewer, book = people["viewer"], items["book"]
    _read(viewer, book)
    signed_in(client, viewer)
    client.headers.pop("X-CSRF-Token")
    assert _create(client, book, body="x").status_code == 403
    assert _entries() == []


@pytest.mark.parametrize("action", ["create", "edit", "delete"])
def test_a_deleted_reader_gets_the_expired_session_answer_and_nothing_is_written(
        client, people, items, ghost_user, action):
    """codex-R13: the user is re-checked under the lock before any branch, so
    a reader deleted after auth (their reads and entries cascaded away) is a
    401, not "Start it first" or a 404."""
    viewer, owner, book = people["viewer"], people["owner"], items["book"]
    _read(viewer, book)
    _read(owner, book)
    signed_in(client, owner)
    _create(client, book, body="The owner's")
    signed_in(client, viewer)
    _create(client, book, body="The viewer's")
    [(owner_entry, *_o), (viewer_entry, *_v)] = _entries()
    ghost_user(viewer)
    if action == "create":
        resp = _create(client, book, body="After the end")
    elif action == "edit":
        resp = _edit(client, viewer_entry, body="After the end")
    else:
        resp = _delete(client, viewer_entry)
    assert resp.status_code == 401
    assert resp.text == "Unauthorized"
    assert [e[0] for e in _entries()] == [owner_entry]


# --- rendering ---------------------------------------------------------------------


def test_text_renders_escaped(client, people, items):
    viewer, book = people["viewer"], items["book"]
    _read(viewer, book)
    signed_in(client, viewer)
    resp = _create(client, book, kind="quote", body="<script>x</script>", quote_ref="<b>p</b>")
    assert "<script>x</script>" not in resp.text
    assert "&lt;script&gt;x&lt;/script&gt;" in resp.text
    assert "&lt;b&gt;p&lt;/b&gt;" in resp.text
    page = client.get(f"/item/{book}").text
    assert "<script>x</script>" not in page
    assert "&lt;script&gt;x&lt;/script&gt;" in page


def test_with_no_read_the_section_refreshes_whole_and_offers_no_form(client, people, items):
    viewer, book = people["viewer"], items["book"]
    signed_in(client, viewer)
    page = client.get(f"/item/{book}").text
    section = _tag(page, "journal-section")
    assert f'hx-get="/api/items/{book}/journal?part=section"' in section
    assert 'hx-trigger="reads-changed from:body"' in section
    assert 'data-testid="journal-no-read"' in page
    assert 'data-testid="journal-form"' not in page
    assert 'id="journal-timeline"' not in page


def test_with_a_read_the_list_refreshes_and_the_form_sits_outside_it(client, people, items):
    viewer, book = people["viewer"], items["book"]
    _read(viewer, book)
    signed_in(client, viewer)
    page = client.get(f"/item/{book}").text
    assert "hx-get" not in _tag(page, "journal-section")
    listed = _tag(page, "journal-timeline")
    assert f'hx-get="/api/items/{book}/journal?part=list"' in listed
    assert 'hx-trigger="reads-changed from:body"' in listed and 'hx-swap="outerHTML"' in listed
    form = re.search(r'<form[^>]*data-testid="journal-form"[^>]*>', page).group(0)
    assert 'hx-post="/api/journal/entries"' in form
    assert 'hx-target="#journal-section"' in form and 'hx-swap="outerHTML"' in form
    # G116: a real submit button, so Enter in a one-line field submits.
    assert re.search(r'<button type="submit" id="journal-save-%d"' % book, page)
    # G35: the integer grid from min.
    assert re.search(r'<input type="number" step="1" min="0" name="progress" id="journal-progress-new"', page)


def test_the_entry_controls_carry_stable_ids_targets_and_the_confirm(client, people, items):
    viewer, book = people["viewer"], items["book"]
    _read(viewer, book)
    signed_in(client, viewer)
    resp = _create(client, book, body="Mine")
    [(entry_id, *_rest)] = _entries()
    delete = _tag(resp.text, f"entry-delete-{entry_id}")
    assert 'hx-confirm="Delete this entry?"' in delete
    assert 'hx-target="#journal-timeline"' in delete and 'hx-swap="outerHTML"' in delete
    edit = re.search(r'<form hx-post="/api/journal/entries/%d"[^>]*>' % entry_id, resp.text).group(0)
    assert 'hx-target="#journal-timeline"' in edit and 'hx-swap="outerHTML"' in edit
    assert f'id="entry-edit-{entry_id}"' in resp.text


# --- the read's delete confirmation stays true (codex-R1) -------------------------


def _oob_confirm(html, read_id):
    tag = _tag(html, f"read-delete-{read_id}")
    assert 'hx-swap-oob="outerHTML"' in tag
    return re.search(r'hx-confirm="([^"]*)"', tag).group(1)


def test_create_and_delete_answer_the_reads_delete_button_with_its_new_count(
        client, people, items):
    viewer, book = people["viewer"], items["book"]
    read_id = _read(viewer, book)
    signed_in(client, viewer)
    page = client.get(f"/item/{book}").text
    assert re.search(r'hx-confirm="([^"]*)"', _tag(page, f"read-delete-{read_id}")).group(1) \
        == "Delete this read?"

    first = _create(client, book, body="One")
    assert _oob_confirm(first.text, read_id) == "Delete this read and its 1 journal entry?"
    second = _create(client, book, body="Two")
    assert _oob_confirm(second.text, read_id) == "Delete this read and its 2 journal entries?"
    entry_id = _entries()[0][0]
    gone = _delete(client, entry_id)
    assert _oob_confirm(gone.text, read_id) == "Delete this read and its 1 journal entry?"
    # The button keeps its route and target, so it still works once swapped.
    tag = _tag(gone.text, f"read-delete-{read_id}")
    assert f'hx-post="/api/items/{book}/reads/{read_id}/delete"' in tag
    assert 'hx-target="#reading-status-section"' in tag
    # A refusal changes no count, so it answers no button.
    refused = _create(client, book, body="x" * (journal.MAX_BODY + 1))
    assert f'id="read-delete-{read_id}"' not in refused.text


def _delete_read(client, item_id, read_id, **data):
    return client.post(f"/api/items/{item_id}/reads/{read_id}/delete", data=data)


def test_the_reads_delete_button_sends_the_count_its_confirm_names(client, people, items):
    """codex-D1: the count the reader confirmed travels with the delete, on
    the rendered button and on the journal's out-of-band one."""
    viewer, book = people["viewer"], items["book"]
    read_id = _read(viewer, book)
    signed_in(client, viewer)
    page = client.get(f"/item/{book}").text
    assert """hx-vals='{"entries": "0"}'""" in _tag(page, f"read-delete-{read_id}")
    first = _create(client, book, body="One")
    assert """hx-vals='{"entries": "1"}'""" in _tag(first.text, f"read-delete-{read_id}")


@pytest.mark.parametrize("shown", ["0", "", "2", "abc", pytest.param("9" * 4301, id="4301-nines")])
def test_a_stale_read_delete_count_deletes_nothing_and_asks_again(client, people, items, shown):
    """codex-D1: an entry saved in another tab since the confirm was drawn.
    Nothing is deleted; the status section comes back with the fresh count on
    the button and a sentence saying why, at 200 so htmx swaps it."""
    viewer, book = people["viewer"], items["book"]
    read_id = _read(viewer, book)
    signed_in(client, viewer)
    assert _create(client, book, body="written in the second tab").status_code == 200
    before = _entries()

    data = {"entries": shown} if shown else {}
    resp = _delete_read(client, book, read_id, **data)
    assert resp.status_code == 200
    assert _entries() == before
    with get_db() as db:
        assert db.execute("SELECT 1 FROM user_reads WHERE id = ?", (read_id,)).fetchone()
    assert resp.text.lstrip().startswith('<div id="reading-status-section"')
    tag = _tag(resp.text, f"read-delete-{read_id}")
    assert re.search(r'hx-confirm="([^"]*)"', tag).group(1) == \
        "Delete this read and its 1 journal entry?"
    assert """hx-vals='{"entries": "1"}'""" in tag
    assert " autofocus" in tag  # keyboard focus lands back on the fresh button
    m = re.search(r'data-testid="read-delete-stale"[^>]*>([^<]*)<', resp.text)
    assert m and m.group(1) == ("This read's journal entries changed since you asked, "
                                "so nothing was deleted. Check the count and delete again.")
    # Nothing changed, so nothing is signalled.
    assert "HX-Trigger" not in resp.headers


def test_the_confirmed_count_deletes_the_read_and_its_entries(client, people, items):
    viewer, book = people["viewer"], items["book"]
    read_id = _read(viewer, book)
    signed_in(client, viewer)
    _create(client, book, body="One")
    resp = _delete_read(client, book, read_id, entries="1")
    assert resp.status_code == 200
    assert _entries() == []
    assert 'data-testid="read-delete-stale"' not in resp.text
    assert _toast(resp) == {"message": "Read deleted", "type": "success"}


# --- wiring ------------------------------------------------------------------------


def test_the_static_delete_path_reaches_the_delete_handler():
    """G119: `/entries/{entry_id}/delete` beside `/entries/{entry_id}`."""
    from starlette.routing import Match

    from app.main import app
    from app.routers import journal as journal_routes

    def first(path):
        scope = {"type": "http", "method": "POST", "path": path, "root_path": ""}
        for route in app.router.routes:
            if route.matches(scope)[0] == Match.FULL:
                return route.endpoint
        return None

    assert first("/api/journal/entries") is journal_routes.create_entry
    assert first("/api/journal/entries/9") is journal_routes.edit_entry
    assert first("/api/journal/entries/9/delete") is journal_routes.delete_entry


def test_an_entry_past_the_items_size_shows_the_value_without_of_n(client, people, items):
    """A merge can carry "p. 150" onto a 144-page item; "p. 150 of 144" is
    impossible, so the value shows alone (percent stays capped)."""
    viewer, book = people["viewer"], items["book"]
    _read(viewer, book)
    signed_in(client, viewer)
    assert _create(client, book, progress="400", progress_unit="page").status_code == 200
    html = client.get(f"/api/items/{book}/journal").text
    assert "p. 400 · 100%" in html
    assert "of 340" not in html


def test_a_paused_reads_header_names_paused_not_reading(client, people, items, db):
    from tests.conftest import _write_state
    viewer, book = people["viewer"], items["book"]
    _read(viewer, book)
    signed_in(client, viewer)
    assert _create(client, book, progress="10", progress_unit="page").status_code == 200
    _write_state(db, viewer["id"], book, {"reading_status": "paused"})
    db.commit()  # G48
    html = client.get(f"/item/{book}").text
    header = re.search(r'<summary[^>]*>(.*?)</summary>', html.split('data-testid="journal-read"')[1], re.S).group(1)
    assert "Paused" in header and "Reading" not in header

