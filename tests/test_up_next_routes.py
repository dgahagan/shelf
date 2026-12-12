"""The Up Next page, the routes that arrange the queue (Up Next, T3), and the
item page's control (T4).

The queue is seeded through the service, as the item page fills it, and
every seed commits before the first request (G48). What was written is read
from the physical table, outside every scope.
"""

import json
import re
import sqlite3
from html import unescape

import pytest

from app import household
from app.database import get_db
from app.services import item_write, up_next
from tests.conftest import _insert_item, signed_in
from tests.test_journal_refresh import _Ancestry

GONE = "That item is no longer in your Up Next list."
BUTTONS = ("up", "down", "top", "remove")


def _item(title, **columns):
    with household.household_scope(None), get_db() as db:
        item_id = _insert_item(db, title=title, isbn=None, **columns)
        db.commit()
    return item_id


def _queue(user, *item_ids):
    with household.household_scope(1), household.user_scope(user["id"]), get_db() as db:
        for item_id in item_ids:
            db.execute("BEGIN IMMEDIATE")
            item = db.execute("SELECT * FROM items_live WHERE id = ?", (item_id,)).fetchone()
            assert up_next.add(db, item) is None
            db.commit()


def _seed(user, *titles):
    """One queued book per title, in order. Their ids."""
    ids = [_item(title) for title in titles]
    _queue(user, *ids)
    return ids


def _stored():
    """Every physical row, every reader."""
    with household.household_scope(None), get_db() as db:
        return [tuple(r) for r in db.execute(
            "SELECT user_id, item_id, position FROM user_up_next ORDER BY user_id, position")]


def _sql(statement, *params):
    with household.household_scope(None), get_db() as db:
        db.execute(statement, params)


def _move(client, item_id, to, at=None):
    """`at` is the place the reader saw, sent for `up` and `down`; None sends none."""
    data = {"to": to} if at is None else {"to": to, "at": at}
    return client.post(f"/api/up-next/{item_id}/move", data=data)


def _remove(client, item_id):
    return client.post(f"/api/up-next/{item_id}/remove")


def _order(html):
    return [int(n) for n in re.findall(r'data-testid="up-next-row-(\d+)"', html)]


def _tag(html, element_id):
    """The opening tag of the element with this id, which appears once."""
    [tag] = re.findall(rf'<[a-z0-9]+\b[^>]*\bid="{element_id}"[^>]*>', html)
    return tag


def _focused(html):
    """The id of every element in the list that carries `autofocus`."""
    section = html[html.index('<section id="up-next-list"'):]
    return [re.search(r'\bid="([^"]+)"', tag).group(1)
            for tag in re.findall(r"<[a-z0-9]+\b[^>]*>", section)
            if re.search(r"\sautofocus[\s>]", tag)]


# --- The page ----------------------------------------------------------------

def test_the_page_lists_the_queue_in_order_with_places(admin_client, admin_user):
    dune = _item("Dune", authors="Frank Herbert")
    alien = _item("Alien", media_type="dvd", cover_path="covers/7.jpg")
    _queue(admin_user, alien, dune)
    resp = admin_client.get("/up-next")
    assert resp.status_code == 200
    assert resp.headers["Cache-Control"] == "no-store"
    html = resp.text
    assert _order(html) == [alien, dune]
    assert re.findall(r'data-testid="up-next-place">(\d+)<', html) == ["1", "2"]
    assert re.findall(r'<a href="([^"]+)"[^>]*data-testid="up-next-title">([^<]+)<', html) == [
        (f"/item/{alien}", "Alien"), (f"/item/{dune}", "Dune")]
    assert re.findall(r'data-testid="up-next-creators">([^<]+)<', html) == ["Frank Herbert"]
    assert 'src="/covers/7.jpg"' in html
    assert GONE not in html and 'data-testid="up-next-empty"' not in html


def test_the_empty_page_says_what_to_do(viewer_client):
    html = viewer_client.get("/up-next").text
    assert "Nothing is queued. Open a book, film or game and choose Add to Up Next." in html
    assert re.search(r'<a href="/browse"[^>]*data-testid="up-next-browse"', html)
    assert _order(html) == [] and _focused(html) == []


def test_a_title_with_markup_is_escaped_everywhere(admin_client, admin_user):
    title = '<b>"Dune"</b> \'x\''
    [item_id] = _seed(admin_user, title)
    html = admin_client.get("/up-next").text
    assert "<b>" not in html
    label = re.search(r'aria-label="([^"]*)"', _tag(html, f"up-next-remove-{item_id}")).group(1)
    assert unescape(label) == f"Remove: {title}, 1 of 1"


def test_a_long_word_can_wrap(admin_client, admin_user):
    """A title or a creator with no space would widen the page (G195)."""
    _queue(admin_user, _item("T" * 300, authors="C" * 300))
    html = admin_client.get("/up-next").text
    for testid in ("up-next-title", "up-next-creators"):
        [tag] = re.findall(rf'<[a-z]+\b[^>]*data-testid="{testid}"[^>]*>', html)
        assert "wrap-anywhere" in tag


def test_a_viewer_sees_and_arranges_only_their_own_queue(client, admin_user, viewer_user):
    dune, emma = _seed(viewer_user, "Dune", "Emma")
    _queue(admin_user, dune)
    admin_rows = [r for r in _stored() if r[0] == admin_user["id"]]
    signed_in(client, viewer_user)
    assert _order(client.get("/up-next").text) == [dune, emma]
    assert _order(_move(client, emma, "up", "2").text) == [emma, dune]
    assert _order(_remove(client, dune).text) == [emma]
    assert [r for r in _stored() if r[0] == admin_user["id"]] == admin_rows
    assert _order(signed_in(client, admin_user).get("/up-next").text) == [dune]


def test_a_signed_out_visitor_goes_to_sign_in(client, admin_user):
    resp = client.get("/up-next", follow_redirects=False)
    assert (resp.status_code, resp.headers["location"]) == (303, "/login")


# --- Moving ------------------------------------------------------------------

@pytest.mark.parametrize("pressed, to, expected", [
    (0, "up", (0, 1, 2)), (1, "up", (1, 0, 2)), (2, "up", (0, 2, 1)),
    (0, "down", (1, 0, 2)), (1, "down", (0, 2, 1)), (2, "down", (0, 1, 2)),
    (0, "top", (0, 1, 2)), (1, "top", (1, 0, 2)), (2, "top", (2, 0, 1)),
])
def test_every_move(admin_client, admin_user, pressed, to, expected):
    """The moves at an end of the list have no button that sends them, and
    change nothing when a stale tab does (R4)."""
    ids = _seed(admin_user, "A", "B", "C")
    resp = _move(admin_client, ids[pressed], to, str(pressed + 1))
    assert resp.status_code == 200
    assert _order(resp.text) == [ids[n] for n in expected]
    assert _order(admin_client.get("/up-next").text) == [ids[n] for n in expected]
    assert GONE not in resp.text
    # The pressed button is still there, so htmx finds it by its id (G188).
    assert _focused(resp.text) == []
    _tag(resp.text, f"up-next-{to}-{ids[pressed]}")


def test_a_stale_press_writes_nothing_and_shows_the_current_order(admin_client, admin_user):
    """This tab still shows A, B, C when it presses Move down on C. Another tab
    has since put C first. The press writes nothing and answers the list as it
    is; a second press, from that list, moves C once."""
    a, b, c = _seed(admin_user, "A", "B", "C")
    _move(admin_client, c, "top")
    _move(admin_client, a, "down", "2")
    before = _stored()
    stale = _move(admin_client, c, "down", "3")
    assert stale.status_code == 200
    assert _order(stale.text) == [c, b, a]
    assert GONE not in stale.text
    assert _stored() == before
    assert _order(_move(admin_client, c, "down", "1").text) == [b, c, a]


@pytest.mark.parametrize("at", [
    None, "", "0", "99", "abc", "\u00b2", "02", "9" * 5000])
@pytest.mark.parametrize("to", ["up", "down"])
def test_a_direction_that_names_no_true_place_writes_nothing(admin_client, admin_user, to, at):
    """B is at place 2. `at` stays a string, so each of these is "not the
    place" and answers 200 with the list: no 422, which htmx would not swap."""
    a, b, c = _seed(admin_user, "A", "B", "C")
    before = _stored()
    resp = _move(admin_client, b, to, at)
    assert resp.status_code == 200
    assert _order(resp.text) == [a, b, c]
    assert GONE not in resp.text
    assert _stored() == before


@pytest.mark.parametrize("name", ["up", "down"])
def test_the_place_on_a_rendered_button_moves_the_item(admin_client, admin_user, name):
    a, b, c = _seed(admin_user, "A", "B", "C")
    page = admin_client.get("/up-next").text
    vals = json.loads(re.search(r"hx-vals='([^']*)'", _tag(page, f"up-next-{name}-{b}")).group(1))
    assert vals == {"to": name, "at": "2"}
    resp = admin_client.post(f"/api/up-next/{b}/move", data=vals)
    assert _order(resp.text) == ([b, a, c] if name == "up" else [a, c, b])


@pytest.mark.parametrize("data", [
    {}, {"to": ""}, {"to": "bottom"}, {"to": "UP"}, {"to": "1"}])
def test_an_unknown_direction_writes_nothing(admin_client, admin_user, data):
    a, b = _seed(admin_user, "A", "B")
    before = _stored()
    resp = admin_client.post(f"/api/up-next/{b}/move", data=data)
    assert resp.status_code == 200
    assert _order(resp.text) == [a, b]
    assert GONE not in resp.text
    assert _stored() == before


# --- Removing ----------------------------------------------------------------

def test_remove_focuses_the_row_that_followed_or_the_heading(admin_client, admin_user):
    a, b, c = _seed(admin_user, "A", "B", "C")
    resp = _remove(admin_client, b)
    assert _order(resp.text) == [a, c]
    assert _focused(resp.text) == [f"up-next-remove-{c}"]
    assert json.loads(resp.headers["HX-Trigger"]) == {
        "showToast": {"message": "Removed from Up Next", "type": "success"}}
    # The last row has nothing after it, though a row is left.
    resp = _remove(admin_client, c)
    assert _order(resp.text) == [a] and _focused(resp.text) == ["up-next-heading"]
    resp = _remove(admin_client, a)
    assert 'data-testid="up-next-empty"' in resp.text
    assert _focused(resp.text) == ["up-next-heading"]
    assert _stored() == []


# --- An item that is not in the list -----------------------------------------

def _removed_elsewhere(viewer, admin):
    [item_id] = _seed(viewer, "Elsewhere")
    _sql("DELETE FROM user_up_next WHERE item_id = ?", item_id)
    return item_id


def _trashed(viewer, admin):
    [item_id] = _seed(viewer, "Trashed")
    with household.household_scope(1), get_db() as db:
        item_write.trash_item(db, item_id)
    return item_id


def _made_private(viewer, admin):
    [item_id] = _seed(viewer, "Hidden")
    _sql("UPDATE items SET visibility = 'private' WHERE id = ?", item_id)
    return item_id


def _someone_elses(viewer, admin):
    return _seed(admin, "Theirs")[0]


def _another_librarys(viewer, admin):
    _sql("INSERT INTO households (id, name) VALUES (2, 'Second')")
    item_id = _item("Far", household_id=2)
    _sql("INSERT INTO user_up_next (user_id, item_id, position) VALUES (?, ?, 50)",
         viewer["id"], item_id)
    return item_id


def _never_queued(viewer, admin):
    return _item("Unqueued")


def _unknown(viewer, admin):
    return 999999


@pytest.mark.parametrize("make", [
    _removed_elsewhere, _trashed, _made_private, _someone_elses, _another_librarys,
    _never_queued, _unknown])
def test_an_item_not_in_the_list_gets_one_answer_and_writes_nothing(
        client, admin_user, viewer_user, make):
    a, b = _seed(viewer_user, "A", "B")
    item_id = make(viewer_user, admin_user)
    signed_in(client, viewer_user)
    before = _stored()
    answers = [_move(client, item_id, to) for to in ("up", "down", "top")]
    answers.append(_remove(client, item_id))
    for resp in answers:
        assert resp.status_code == 200
        assert re.search(r'<p role="alert"[^>]*>' + re.escape(GONE), resp.text)
        assert _order(resp.text) == [a, b]
        assert _focused(resp.text) == ["up-next-heading"]
        assert "HX-Trigger" not in resp.headers
    # The answer says nothing about which of the seven it was.
    unknown = _remove(client, 888888)
    assert {resp.text for resp in answers} == {unknown.text}
    assert _stored() == before


# --- The markup --------------------------------------------------------------

def test_each_button_has_its_id_name_and_request(admin_client, admin_user):
    ids = _seed(admin_user, "A", "B", "C")
    page = admin_client.get("/up-next").text
    assert _focused(page) == []
    labels = {"up": "Move up", "down": "Move down", "top": "To top", "remove": "Remove"}
    for place, (item_id, title) in enumerate(zip(ids, "ABC"), start=1):
        for name in BUTTONS:
            tag = _tag(page, f"up-next-{name}-{item_id}")
            assert f'aria-label="{labels[name]}: {title}, {place} of 3"' in tag
            assert not re.search(r"\sdisabled[\s=>]", tag)
            at_end = (name in ("up", "top") and place == 1) or (name == "down" and place == 3)
            assert ('aria-disabled="true"' in tag) is at_end
            if at_end:
                assert "hx-" not in tag
                continue
            action = "remove" if name == "remove" else "move"
            assert f'hx-post="/api/up-next/{item_id}/{action}"' in tag
            vals = {"up": "{\"to\": \"up\", \"at\": \"%d\"}" % place,
                    "down": "{\"to\": \"down\", \"at\": \"%d\"}" % place,
                    "top": "{\"to\": \"top\"}"}.get(name)
            assert (vals is not None and "hx-vals='%s'" % vals in tag) or (
                vals is None and "hx-vals" not in tag)
            for attribute in ('hx-sync="#up-next-actions:drop"', 'hx-target="#up-next-list"',
                              'hx-swap="outerHTML focus-scroll:true"', "data-busy-keep-enabled"):
                assert attribute in tag
    assert 'tabindex="-1"' in _tag(page, "up-next-heading")


def test_the_sync_wrapper_is_on_the_page_and_in_no_answer(admin_client, admin_user):
    """Every button syncs on `#up-next-actions`. An answer that carried it
    would nest a second one, and one that replaced it would drop the lock (G212)."""
    a, b = _seed(admin_user, "A", "B")
    page = admin_client.get("/up-next").text
    assert re.search(r'<div id="up-next-actions">\s*<section id="up-next-list"', page)
    for resp in (_move(admin_client, b, "up", "2"), _remove(admin_client, a), _remove(admin_client, a)):
        assert resp.text.lstrip().startswith('<section id="up-next-list"')
        assert resp.text.count(' id="up-next-list"') == 1
        assert 'id="up-next-actions"' not in resp.text


# --- The transaction ---------------------------------------------------------

@pytest.mark.parametrize("post", [lambda c, i: _move(c, i, "up", "2"), _remove], ids=["move", "remove"])
def test_a_deleted_reader_gets_the_expired_session_answer(
        client, admin_user, viewer_user, ghost_user, post):
    """`admin_user` stays, or an instance with no user left answers with setup."""
    _, item_id = _seed(viewer_user, "A", "B")
    signed_in(client, viewer_user)
    ghost_user(viewer_user)
    resp = post(client, item_id)
    assert (resp.status_code, resp.text) == (401, "Unauthorized")
    assert _stored() == []


def test_the_list_renders_after_the_write_lock_is_released(admin_client, admin_user, monkeypatch):
    """A log made while rendering writes on its own connection, so it must not
    meet this route's lock (G3). The probe takes the lock itself."""
    a, b = _seed(admin_user, "A", "B")
    templates = admin_client.app.state.templates
    real, free = templates.TemplateResponse, []

    def probe(*args, **kwargs):
        with get_db() as db:
            db.execute("PRAGMA busy_timeout = 0")
            try:
                db.execute("BEGIN IMMEDIATE")
                free.append(True)
            except sqlite3.OperationalError:
                free.append(False)
        return real(*args, **kwargs)

    monkeypatch.setattr(templates, "TemplateResponse", probe)
    _move(admin_client, b, "up", "2")
    _remove(admin_client, a)
    _remove(admin_client, a)
    assert free == [True, True, True]


@pytest.mark.parametrize("name, post", [
    ("move", lambda c, i: _move(c, i, "up", "2")), ("remove", _remove)])
def test_the_write_lock_is_held_before_the_queue_is_read(
        admin_client, admin_user, monkeypatch, name, post):
    """The service reads the order and then writes it, so the route takes the
    lock first (G18). The probe is a rival writer that must be locked out."""
    _, item_id = _seed(admin_user, "A", "B")
    real, locked = getattr(up_next, name), []

    def probe(db, *args, **kwargs):
        with get_db() as rival:
            rival.execute("PRAGMA busy_timeout = 0")
            try:
                rival.execute("BEGIN IMMEDIATE")
                locked.append(False)
            except sqlite3.OperationalError:
                locked.append(True)
        return real(db, *args, **kwargs)

    monkeypatch.setattr(up_next, name, probe)
    assert post(admin_client, item_id).status_code == 200
    assert locked == [True]


# --- The item page's control -------------------------------------------------

ALREADY = "This is already in progress, so it was not added."
WRONG_TYPE = "Up Next is for things you read, watch or play."
FULL = "Your Up Next list is full (20 items). Remove one first."


def _control(client, item_id):
    return client.get(f"/api/items/{item_id}/up-next")


def _set(client, item_id, queued):
    return client.post(f"/api/items/{item_id}/up-next", data={"queued": queued})


def _status(user, item_id, status):
    _sql("INSERT INTO user_item_state (user_id, item_id, reading_status) VALUES (?, ?, ?) "
         "ON CONFLICT (user_id, item_id) DO UPDATE SET reading_status = excluded.reading_status",
         user["id"], item_id, status)


def _button(html):
    """(label, the `queued` it sends), or None where there is no button."""
    found = re.findall(r'<button\b([^>]*\bid="up-next-toggle"[^>]*)>([^<]+)</button>', html)
    if not found:
        return None
    [(tag, label)] = found
    return label.strip(), json.loads(re.search(r"hx-vals='([^']*)'", tag).group(1))["queued"]


ADD, REMOVE = ("Add to Up Next", "1"), ("Remove from Up Next", "0")


def _sentences(html):
    """(testid, opening tag, text) of every sentence the control shows."""
    return [(testid, tag, unescape(re.sub(r"<[^>]+>", "", body)).strip()) for tag, testid, body in
            re.findall(r'(<p\b[^>]*data-testid="(up-next-(?:refusal|removed))"[^>]*>)(.*?)</p>',
                       html, re.S)]


def _takes_focus(tag):
    return 'tabindex="-1"' in tag and bool(re.search(r"\sautofocus[\s>]", tag))


def test_a_viewer_adds_and_removes_from_the_item_page(viewer_client, viewer_user):
    item_id = _item("Dune")
    assert _button(_control(viewer_client, item_id).text) == ADD
    resp = _set(viewer_client, item_id, "1")
    assert resp.status_code == 200
    assert _button(resp.text) == REMOVE
    assert _stored() == [(viewer_user["id"], item_id, 1)]
    resp = _set(viewer_client, item_id, "0")
    assert _button(resp.text) == ADD
    # The button is still there, so nothing else is said or takes focus.
    assert _sentences(resp.text) == [] and "autofocus" not in resp.text
    assert _stored() == []


def test_a_queued_item_links_to_the_queue(viewer_client):
    """The nav exemption of `/up-next` names this test."""
    item_id = _item("Dune")
    link = r'<a href="/up-next"[^>]*data-testid="up-next-link">Added to Up Next</a>'
    assert not re.search(link, viewer_client.get(f"/item/{item_id}").text)
    assert re.search(link, _set(viewer_client, item_id, "1").text)
    assert re.search(link, viewer_client.get(f"/item/{item_id}").text)


def test_a_repeated_press_changes_nothing(admin_client, admin_user):
    item_id = _item("Dune")
    _set(admin_client, item_id, "1")
    before = _stored()
    assert _button(_set(admin_client, item_id, "1").text) == REMOVE
    assert _stored() == before and len(before) == 1
    _set(admin_client, item_id, "0")
    assert _button(_set(admin_client, item_id, "0").text) == ADD


@pytest.mark.parametrize("data", [{}, {"queued": ""}, {"queued": "2"}, {"queued": "true"}])
def test_a_missing_or_odd_queued_writes_nothing(admin_client, admin_user, data):
    queued, other = _seed(admin_user, "A")[0], _item("B")
    before = _stored()
    for item_id, button in ((queued, REMOVE), (other, ADD)):
        resp = admin_client.post(f"/api/items/{item_id}/up-next", data=data)
        assert resp.status_code == 200
        assert _button(resp.text) == button
        assert _sentences(resp.text) == []
    assert _stored() == before


def _in_progress(user):
    item_id = _item("Started")
    _status(user, item_id, "reading")
    return item_id


def _music(user):
    return _item("Kind of Blue", media_type="cd")


def _one_too_many(user):
    _seed(user, *(f"Book {n}" for n in range(up_next.CAP)))
    return _item("One more")


@pytest.mark.parametrize("make, sentence, button", [
    (_in_progress, ALREADY, None), (_music, WRONG_TYPE, None), (_one_too_many, FULL, ADD)])
def test_each_refusal_says_why_and_writes_nothing(
        viewer_client, viewer_user, make, sentence, button):
    item_id = make(viewer_user)
    before = _stored()
    resp = _set(viewer_client, item_id, "1")
    assert resp.status_code == 200
    [(testid, tag, text)] = _sentences(resp.text)
    assert (testid, text) == ("up-next-refusal", sentence)
    assert 'role="alert"' in tag
    assert _button(resp.text) == button
    # The sentence takes the focus only where the press left no button (G188).
    assert _takes_focus(tag) is (button is None)
    assert resp.text.count("autofocus") == (button is None)
    assert ('href="/up-next"' in resp.text) is (sentence == FULL)
    assert _stored() == before
    # A refresh says nothing and takes no focus.
    refreshed = _control(viewer_client, item_id).text
    assert _sentences(refreshed) == [] and "autofocus" not in refreshed


def test_the_full_sentence_takes_its_number_from_the_cap(admin_client, admin_user, monkeypatch):
    monkeypatch.setattr(up_next, "CAP", 2)
    _seed(admin_user, "A", "B")
    [(_, _, text)] = _sentences(_set(admin_client, _item("C"), "1").text)
    assert text == "Your Up Next list is full (2 items). Remove one first."


def test_a_queued_item_retyped_to_music_can_be_removed(admin_client, admin_user):
    """On both surfaces, though the status block is not rendered for it."""
    [item_id] = _seed(admin_user, "Kind of Blue")
    _sql("UPDATE items SET media_type = 'cd' WHERE id = ?", item_id)
    page = admin_client.get(f"/item/{item_id}").text
    assert 'id="reading-status-section"' not in page
    assert _button(page) == _button(_control(admin_client, item_id).text) == REMOVE
    resp = _set(admin_client, item_id, "0")
    assert _stored() == []
    assert _button(resp.text) is None
    [(testid, tag, text)] = _sentences(resp.text)
    assert (testid, text) == ("up-next-removed", "Removed from Up Next")
    assert _takes_focus(tag)
    assert _control(admin_client, item_id).text == ""


@pytest.mark.parametrize("status, button", [
    (None, ADD), ("want_to_read", ADD), ("paused", ADD), ("read", ADD), ("dnf", ADD),
    ("reading", None)])
def test_only_an_item_in_progress_has_no_button(admin_client, admin_user, status, button):
    item_id = _item("Dune")
    if status:
        _status(admin_user, item_id, status)
    assert _button(admin_client.get(f"/item/{item_id}").text) == button
    resp = _control(admin_client, item_id)
    assert resp.status_code == 200
    assert _button(resp.text) == button


def test_a_status_press_is_followed_by_a_refresh_with_no_button(admin_client, admin_user):
    [item_id] = _seed(admin_user, "Dune")
    resp = admin_client.post(f"/api/items/{item_id}/reading-status", data={"status": "reading"})
    assert json.loads(resp.headers["HX-Trigger"])["reads-changed"] is True
    resp = _control(admin_client, item_id)
    # 200, because htmx would keep the old button on a 204.
    assert (resp.status_code, resp.text) == (200, "")


def _ancestors(html, testid):
    """The ids around each element with this testid, outermost first."""
    parsed = _Ancestry()
    parsed.feed(html)
    return parsed.found.get(testid, [])


@pytest.mark.parametrize("media_type, gated", [("book", True), ("dvd", True), ("cd", False)])
def test_the_item_page_holds_one_root_that_listens(admin_client, media_type, gated):
    """In both branches of the status gate, and outside what the status and
    the journal routes replace."""
    item_id = _item("Dune", media_type=media_type)
    page = admin_client.get(f"/item/{item_id}").text
    assert ('id="reading-status-section"' in page) is gated
    root = _tag(page, "up-next-control")
    for attribute in (f'hx-get="/api/items/{item_id}/up-next"', 'hx-trigger="reads-changed from:body"',
                      'hx-sync="this:queue last"', 'hx-swap="innerHTML"'):
        assert attribute in root
    [around] = _ancestors(page, "up-next-control")
    assert not {"reading-status-section", "journal-section"} & set(around)
    assert page.count(' id="up-next-toggle"') == gated
    if gated:
        assert page.index('id="reading-status-section"') < page.index(root) \
            < page.index('id="journal-section"')
        [around] = _ancestors(page, "up-next-toggle")
        assert "up-next-control" in around
        assert "autofocus" not in _tag(page, "up-next-toggle")
    else:
        assert page[page.index(root) + len(root):].startswith("</div>")
        resp = _control(admin_client, item_id)
        assert (resp.status_code, resp.text) == (200, "")


def test_no_answer_holds_the_root(admin_client, admin_user):
    """The answers go inside it, so one that carried it would nest a second."""
    item_id, music = _item("Dune"), _item("Kind of Blue", media_type="cd")
    answers = [_control(admin_client, item_id), _set(admin_client, item_id, "1"),
               _control(admin_client, item_id), _set(admin_client, item_id, "0"),
               _set(admin_client, music, "1"), _control(admin_client, music)]
    for resp in answers:
        assert resp.status_code == 200
        assert 'id="up-next-control"' not in resp.text
        assert "hx-trigger" not in resp.text


def test_the_button_settles_its_own_request(admin_client):
    """The root's `hx-sync` is inherited, so the button states its own."""
    item_id = _item("Dune")
    for html in (_control(admin_client, item_id).text, _set(admin_client, item_id, "1").text):
        tag = _tag(html, "up-next-toggle")
        for attribute in (f'hx-post="/api/items/{item_id}/up-next"', "data-busy-keep-enabled",
                          'hx-sync="#up-next-control:drop"', 'hx-target="#up-next-control"',
                          'hx-swap="innerHTML"'):
            assert attribute in tag


def test_a_long_word_in_the_item_title_can_wrap(admin_client):
    page = admin_client.get(f"/item/{_item('T' * 300)}").text
    [tag] = re.findall(r"<h1\b[^>]*>(?=T{300})", page)
    assert "wrap-anywhere" in tag


@pytest.mark.parametrize("make", [_trashed, _made_private, _another_librarys, _unknown])
def test_an_unseen_item_is_a_404_and_writes_nothing(client, admin_user, viewer_user, make):
    item_id = make(viewer_user, admin_user)
    signed_in(client, viewer_user)
    before = _stored()
    resp = _control(client, item_id)
    assert (resp.status_code, resp.text) == (404, "Not found")
    assert "HX-Trigger" not in resp.headers
    for queued in ("1", "0", ""):
        resp = _set(client, item_id, queued)
        assert (resp.status_code, resp.text) == (404, "Not found")
        assert json.loads(resp.headers["HX-Trigger"]) == {
            "showToast": {"message": "Not found", "type": "error"}}
    assert _stored() == before


@pytest.mark.parametrize("queued", ["1", "0"])
def test_a_reader_deleted_before_the_press_gets_the_expired_session_answer(
        client, admin_user, viewer_user, ghost_user, queued):
    item_id = _item("Dune")
    signed_in(client, viewer_user)
    ghost_user(viewer_user)
    resp = _set(client, item_id, queued)
    assert (resp.status_code, resp.text) == (401, "Unauthorized")
    assert _stored() == []


def test_the_control_reads_the_item_under_the_lock_and_renders_after_it(
        admin_client, admin_user, monkeypatch):
    """G18: the status that decides the refusal is read under the lock. G3: a
    log made while rendering must not meet it. Each probe is a rival writer."""
    item_id = _item("Dune")
    seen = {"add": [], "remove": [], "render": []}

    def probed(name, real):
        def probe(*args, **kwargs):
            with get_db() as rival:
                rival.execute("PRAGMA busy_timeout = 0")
                try:
                    rival.execute("BEGIN IMMEDIATE")
                    seen[name].append("free")
                except sqlite3.OperationalError:
                    seen[name].append("held")
            return real(*args, **kwargs)
        return probe

    templates = admin_client.app.state.templates
    monkeypatch.setattr(templates, "TemplateResponse", probed("render", templates.TemplateResponse))
    monkeypatch.setattr(up_next, "add", probed("add", up_next.add))
    monkeypatch.setattr(up_next, "remove", probed("remove", up_next.remove))
    _set(admin_client, item_id, "1")
    _set(admin_client, item_id, "0")
    assert seen == {"add": ["held"], "remove": ["held"], "render": ["free", "free"]}


class TestOneSnapshot:
    """The status and the queue on one page describe one moment (G228). The
    book is being read. It is paused and queued elsewhere between the two
    reads, so an answer that mixed them would offer Remove beside Reading."""

    @pytest.mark.parametrize("path", ("/item/{}", "/api/items/{}/up-next"))
    def test_paused_and_queued_between_the_reads(self, admin_client, admin_user,
                                                  monkeypatch, path):
        book = _item("Echo Mid Book")

        def set_status(status):
            with household.household_scope(1), household.user_scope(admin_user["id"]), get_db() as db:
                item_write.update_item_fields(db, book, {"reading_status": status})
                db.commit()

        set_status("reading")
        real, raced = up_next.control, []

        def control_after_a_rival(db, item):
            if not raced:
                raced.append(item["reading_status"])
                set_status("paused")
                _queue(admin_user, book)
            return real(db, item)

        monkeypatch.setattr(up_next, "control", control_after_a_rival)
        first = admin_client.get(path.format(book))
        assert raced == ["reading"] and first.status_code == 200
        assert "Remove from Up Next" not in first.text
        # The rival did commit: the next answer shows it.
        assert "Remove from Up Next" in admin_client.get(path.format(book)).text
