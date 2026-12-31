"""**Record a finish** on the item page: `POST /api/items/{id}/finish` and the
panel it is sent from (`app/routers/items_reads.py`).

What is written is pinned in tests/test_finish_together.py. These tests pin
what the person sees: a sentence in a 200 body, or the exact `HX-Trigger`
(G145). Seeds are committed first (G48).
"""

import html
import json
import re
from datetime import date, timedelta

import pytest

from app import household
from app.database import get_db
from app.services import finish_together, item_write
from tests.conftest import _create_reader, _create_user, _insert_item, signed_in

DAY = "2026-03-10"
KEY = "k" * 22
CHANGED = ("The people you can record for have changed. "
           "Check who is ticked and send it again.")


# --- helpers ------------------------------------------------------------------


def _raw(sql, args=()):
    with household.household_scope(None), get_db() as db:
        return [tuple(r) for r in db.execute(sql, args).fetchall()]


def _run(sql, args=()):
    with household.household_scope(None), get_db() as db:
        db.execute(sql, args)


def _book(**kwargs):
    with get_db() as db:
        return _insert_item(db, **{"title": "Goose Diary", "isbn": None, **kwargs})


def _written():
    return _raw("SELECT user_id, ended_at, shared FROM user_reads ORDER BY id")


def _send(client, item, who, ended=DAY, how="together", key=KEY):
    return client.post(f"/api/items/{item}/finish",
                       data={"who": [str(w) for w in who], "ended": ended, "how": how, "key": key},
                       follow_redirects=False)


def _tag(page, pattern):
    """The one opening tag that matches."""
    [tag] = [t for t in re.findall(r"<[a-z]+\b[^>]*>", page) if re.search(pattern, t)]
    return tag


def _panel(page):
    """What the panel shows, read from its markup, or None when it is absent."""
    if 'data-testid="finish-panel"' not in page:
        return None
    part = page[page.index('<details class="mt-2" data-testid="finish-panel"'):]
    part = part[:part.index("</details>")]
    tags = re.findall(r"<[a-z]+\b[^>]*>", part)
    boxes = [t for t in tags if 'name="who"' in t]
    error = re.search(r'data-testid="finish-error">([^<]*)<', part)
    value = lambda t: re.search(r'value="([^"]*)"', t).group(1)  # noqa: E731
    return {
        "open": " open" in tags[0],
        "people": [int(value(t)) for t in boxes],
        "ticked": [int(value(t)) for t in boxes if " checked" in t],
        "how": [value(t) for t in tags if 'name="how"' in t and " checked" in t],
        "ended": value(_tag(part, 'name="ended"')),
        "key": value(_tag(part, 'name="key"')),
        "error": html.unescape(error.group(1)) if error else None,
        "focus": [re.search(r'id="([a-z-]+?)-\d', t).group(1) for t in tags if " autofocus" in t],
    }


def _history_open(page):
    return " open" in _tag(page, 'data-testid="(reading-history|read-add-disclosure)"')


def _toast(message, kind="success", **events):
    return {"showToast": {"message": message, "type": kind}, **events}


def _trigger(resp):
    raw = resp.headers.get("HX-Trigger")
    return json.loads(raw) if raw else None


@pytest.fixture
def world(client):
    """Olive (owner, signed in) looks after Mia and Theo."""
    owner = _create_user("olive", "password123", "Olive", "admin")
    mia = _create_reader("Mia", guardians=(owner["id"],))
    theo = _create_reader("Theo", guardians=(owner["id"],))
    signed_in(client, owner)
    return {"owner": owner, "me": owner["id"], "mia": mia, "theo": theo, "book": _book()}


def _refused_in_place(resp, sentence, *, focus, key=KEY, ticked, ended=DAY, how="together"):
    """200, the panel open with the sentence, what was sent kept, the history
    left closed, and no toast."""
    assert resp.status_code == 200, resp.text
    panel = _panel(resp.text)
    assert (panel["open"], panel["error"], panel["focus"]) == (True, sentence, [focus])
    assert (panel["ticked"], panel["ended"], panel["how"]) == (ticked, ended, [how])
    if key is not None:
        assert panel["key"] == key
    assert not _history_open(resp.text)
    return panel


# --- recorded -----------------------------------------------------------------


def test_a_finish_is_recorded_and_the_panel_closes_with_a_new_key(client, world):
    resp = _send(client, world["book"], [world["me"], world["mia"]])
    assert resp.status_code == 200
    assert _written() == [(world["mia"], DAY, 1), (world["me"], DAY, 1)]
    assert _trigger(resp) == _toast("Finish recorded for Mia, Olive", **{"reads-changed": True})
    panel = _panel(resp.text)
    assert (panel["open"], panel["error"], panel["focus"]) == (False, None, ["finish-summary"])
    assert finish_together.is_key(panel["key"]) and panel["key"] != KEY
    assert resp.text.count("autofocus") == 1
    # The history opens on the new read.
    assert _history_open(resp.text) and 'data-testid="read-together"' in resp.text


def test_the_history_stays_closed_when_only_a_reader_was_recorded(client, world):
    resp = _send(client, world["book"], [world["mia"]])
    assert _written() == [(world["mia"], DAY, 0)]
    assert _trigger(resp) == _toast("Finish recorded for Mia", **{"reads-changed": True})
    assert not _history_open(resp.text)


def test_the_same_form_twice_says_already_recorded(client, world):
    who = [world["me"], world["mia"]]
    _send(client, world["book"], who)
    resp = _send(client, world["book"], who)
    assert len(_written()) == 2
    assert resp.status_code == 200 and _trigger(resp) == _toast("Already recorded")
    panel = _panel(resp.text)
    assert (panel["open"], panel["focus"]) == (False, ["finish-summary"])
    assert panel["key"] != KEY


def test_each_on_their_own_carries_no_mark(client, world):
    resp = _send(client, world["book"], [world["me"], world["mia"]], how="own")
    assert _written() == [(world["mia"], DAY, 0), (world["me"], DAY, 0)]
    assert 'data-testid="read-together"' not in resp.text


def test_the_mark_is_only_on_the_shared_read(client, world):
    _send(client, world["book"], [world["me"], world["mia"]])
    client.post(f"/api/items/{world['book']}/reads", data={"ended": "2025-01-01"})
    page = client.get(f"/item/{world['book']}").text
    rows = page.split('data-testid="read-row"')[1:]
    assert ['data-testid="read-together"' in row for row in rows] == [True, False]
    assert ">Together<" in rows[0]


def test_a_viewer_may_record_for_their_reader(client, world):
    viewer = _create_user("vic", "password123", "Vic", "viewer")
    kit = _create_reader("Kit", guardians=(viewer["id"],))
    signed_in(client, viewer)
    _send(client, world["book"], [viewer["id"], kit])
    assert _written() == [(kit, DAY, 1), (viewer["id"], DAY, 1)]


def test_today_is_accepted(client, world):
    today = date.today().isoformat()
    _send(client, world["book"], [world["me"]], ended=today)
    assert _written() == [(world["me"], today, 0)]


def test_nothing_is_pushed_to_hardcover(client, world, monkeypatch):
    from app.routers import items as items_router
    from app.routers import items_common
    from app.services import hardcover

    calls = []

    async def push(*args, **kwargs):
        calls.append(args)

    monkeypatch.setattr(hardcover, "push_reading_state", push)
    monkeypatch.setattr(items_router, "_push_status_to_hardcover", push)
    monkeypatch.setattr(items_common, "schedule_hardcover_push", lambda *a, **k: calls.append(a))
    with get_db() as db:
        db.execute("INSERT INTO user_item_state (user_id, item_id, hardcover_user_book_id) "
                   "VALUES (?, ?, 77)", (world["me"], world["book"]))
    _send(client, world["book"], [world["me"], world["mia"]])
    assert len(_written()) == 2 and calls == []


# --- refusals the person can correct --------------------------------------------


def test_nobody_ticked(client, world):
    resp = _send(client, world["book"], [], how="own")
    _refused_in_place(resp, "Tick at least one person", focus="finish-who", ticked=[], how="own")
    assert _trigger(resp) is None and _written() == []


@pytest.mark.parametrize("ended, sentence", [
    ("", "Enter the date it was finished"),
    ("  ", "Enter the date it was finished"),
    ("last night", "Enter dates as YYYY-MM-DD"),
    ("2026-02-30", "Enter dates as YYYY-MM-DD"),
    ("20260310", "Enter dates as YYYY-MM-DD"),
    ("in two days", "The date cannot be in the future"),
])
def test_a_date_that_will_not_do(client, world, ended, sentence):
    if ended == "in two days":  # tomorrow is today for a reader east of the server
        ended = (date.today() + timedelta(days=2)).isoformat()
    resp = _send(client, world["book"], [world["mia"], world["theo"]], ended=ended)
    _refused_in_place(resp, sentence, focus="finish-ended", ended=ended.strip(),
                      ticked=[world["mia"], world["theo"]])
    assert _trigger(resp) is None and _written() == []


@pytest.mark.parametrize("bad", [{"key": ""}, {"key": "short"}, {"key": "k" * 23},
                                 {"how": ""}, {"how": "both"}])
def test_a_malformed_form_is_offered_again(client, world, bad):
    resp = _send(client, world["book"], [world["mia"]], **bad)
    panel = _refused_in_place(resp, "Something was missing from the form. Try again.",
                              focus="finish-submit", key=None, ticked=[world["mia"]])
    assert finish_together.is_key(panel["key"])
    assert _trigger(resp) is None and _written() == []


def test_a_bare_post_is_answered_not_422(client, world):
    resp = client.post(f"/api/items/{world['book']}/finish")
    assert resp.status_code == 200
    assert _panel(resp.text)["error"] == "Something was missing from the form. Try again."


@pytest.mark.parametrize("stranger", ["9999", "abc", "-1", "", "9" * 40])
def test_someone_who_is_not_theirs(client, world, stranger):
    resp = _send(client, world["book"], [world["me"], world["mia"], stranger])
    panel = _refused_in_place(resp, CHANGED, focus="finish-who",
                              ticked=[world["me"], world["mia"]])
    assert panel["people"] == [world["me"], world["mia"], world["theo"]]
    assert _trigger(resp) is None and _written() == []


def test_the_people_are_drawn_as_they_are_now(client, world):
    _run("DELETE FROM reader_guardians WHERE reader_id = ?", (world["mia"],))
    resp = _send(client, world["book"], [world["me"], world["mia"]])
    panel = _refused_in_place(resp, CHANGED, focus="finish-who", ticked=[world["me"]])
    assert panel["people"] == [world["me"], world["theo"]]
    assert _written() == []


# --- half-done submissions --------------------------------------------------------


def _between(monkeypatch, person, act):
    """Run `act()` once, after the first check and just before `person`'s
    own transaction."""
    real = finish_together._record_one
    done = []

    def then(item_id, person_id, *args):
        if person_id == person and not done:
            done.append(1)
            act()
        return real(item_id, person_id, *args)

    monkeypatch.setattr(finish_together, "_record_one", then)


def test_a_reader_lost_halfway_is_named_and_the_same_key_fills_in_the_rest(
        client, world, monkeypatch):
    _between(monkeypatch, world["theo"], lambda: _run(
        "DELETE FROM reader_guardians WHERE reader_id = ?", (world["theo"],)))
    resp = _send(client, world["book"], [world["me"], world["mia"], world["theo"]])
    panel = _refused_in_place(
        resp, "Already recorded for Mia. The people you can record for have changed. "
        "Leave Mia ticked and send it again to fill in the rest. Nobody is recorded twice.",
        focus="finish-who", ticked=[world["me"], world["mia"]])
    assert _trigger(resp) == {"reads-changed": True}
    assert _written() == [(world["mia"], DAY, 1)]

    resp = _send(client, world["book"], panel["ticked"], key=panel["key"])
    assert _trigger(resp) == _toast("Finish recorded for Olive", **{"reads-changed": True})
    assert _written() == [(world["mia"], DAY, 1), (world["me"], DAY, 1)]


# --- the last reader gone: no panel to put the sentence in (gemini-R1) --------------


def test_the_last_reader_gone_before_the_first_write_is_an_error_toast(client, world):
    _run("DELETE FROM reader_guardians")
    resp = _send(client, world["book"], [world["me"], world["mia"]])
    assert resp.status_code == 200 and _panel(resp.text) is None
    assert 'id="reading-status-section"' in resp.text
    assert _trigger(resp) == _toast(
        "Nothing was recorded. You can no longer record for anyone else.", "error")
    assert _written() == []


def test_the_last_reader_gone_halfway_is_an_error_toast_that_names_who_was_recorded(
        client, world, monkeypatch):
    _between(monkeypatch, world["theo"], lambda: _run("DELETE FROM reader_guardians"))
    resp = _send(client, world["book"], [world["me"], world["mia"], world["theo"]])
    assert resp.status_code == 200 and _panel(resp.text) is None
    assert _trigger(resp) == _toast(
        "Recorded for Mia. You can no longer record for anyone else.", "error",
        **{"reads-changed": True})
    assert _written() == [(world["mia"], DAY, 1)]


def test_a_bad_date_with_no_reader_left_is_an_error_toast(client, world):
    _run("DELETE FROM reader_guardians")
    resp = _send(client, world["book"], [world["me"]], ended="")
    assert resp.status_code == 200 and _panel(resp.text) is None
    assert _trigger(resp) == _toast("Enter the date it was finished", "error")


# --- refused outright -----------------------------------------------------------


def _not_found(resp):
    assert resp.status_code == 404
    assert _trigger(resp) == _toast("Not found", "error")
    assert _written() == []


@pytest.mark.parametrize("bad", [{}, {"ended": "", "key": "x"}])
def test_an_item_that_is_not_there_answers_404_whatever_the_form_says(client, world, bad):
    trashed, film = _book(), _book(media_type="dvd")
    away = _book()
    with get_db() as db:
        item_write.trash_item(db, trashed)
    _run("INSERT INTO households (id, name) VALUES (2, 'Second')")
    _run("UPDATE items SET household_id = 2 WHERE id = ?", (away,))
    for item in (trashed, film, away, 9999):
        _not_found(_send(client, item, [world["me"], world["mia"]], **bad))


def test_a_private_book_is_not_found_by_a_viewer(client, world):
    viewer = _create_user("vic", "password123", "Vic", "viewer")
    kit = _create_reader("Kit", guardians=(viewer["id"],))
    signed_in(client, viewer)
    _not_found(_send(client, _book(visibility="private"), [viewer["id"], kit]))


def test_a_book_trashed_halfway_is_not_found(client, world, monkeypatch):
    def trash():
        with get_db() as db:
            item_write.trash_item(db, world["book"])

    _between(monkeypatch, world["me"], trash)
    resp = _send(client, world["book"], [world["me"], world["mia"]])
    assert resp.status_code == 404 and _trigger(resp) == _toast("Not found", "error")


def test_a_book_trashed_before_the_reply_is_drawn_is_not_found(client, world, monkeypatch):
    real = finish_together.record

    def then_trash(item_id, *args, **kwargs):
        result = real(item_id, *args, **kwargs)
        with get_db() as db:
            item_write.trash_item(db, item_id)
        return result

    monkeypatch.setattr(finish_together, "record", then_trash)
    resp = _send(client, world["book"], [world["me"]])
    assert resp.status_code == 404 and _trigger(resp) == _toast("Not found", "error")


def test_a_deleted_account_is_signed_out(client, world, ghost_user):
    """Also on a private book, which their lost membership would hide."""
    book = _book(visibility="private")
    ghost_user(world["owner"])
    assert _send(client, book, [world["mia"]]).status_code == 401
    assert _written() == []


# --- where the panel is -----------------------------------------------------------


@pytest.mark.parametrize("nth", [1, 2, 3])
def test_an_account_deleted_between_two_reads_is_signed_out(client, world, monkeypatch, nth):
    """Its membership goes with it, which must not read as a missing book."""
    real, calls = finish_together._actor_name, []

    def name(db, user):
        found = real(db, user)
        calls.append(user)
        if len(calls) == nth:
            _run("DELETE FROM users WHERE id = ?", (user,))
        return found

    monkeypatch.setattr(finish_together, "_actor_name", name)
    resp = _send(client, world["book"], [world["me"]])
    assert resp.status_code == 401
    assert _trigger(resp) is None
    assert _written() == []


def test_all_three_renderers_draw_the_panel(client, world):
    item = world["book"]
    page = client.get(f"/item/{item}").text
    status = client.post(f"/api/items/{item}/reading-status", data={"status": "read"}).text
    added = client.post(f"/api/items/{item}/reads", data={"ended": "2025-01-01"}).text
    for text in (page, status, added):
        panel = _panel(text)
        assert panel["people"] == [world["me"], world["mia"], world["theo"]]
        assert (panel["open"], panel["error"], panel["focus"]) == (False, None, [])
        assert (panel["ticked"], panel["how"]) == ([world["me"]], ["together"])
        assert panel["ended"] == date.today().isoformat()
    section = page[page.index('id="reading-status-section"'):]
    assert "autofocus" not in section[:section.index('data-testid="finish-submit"')]


def test_there_is_no_panel_for_a_film_or_for_someone_with_no_reader(client, world):
    film = _book(media_type="dvd")
    assert _panel(client.get(f"/item/{film}").text) is None
    assert _panel(client.post(f"/api/items/{film}/reading-status",
                              data={"status": "read"}).text) is None
    signed_in(client, _create_user("ann", "password123", "Ann", "admin"))
    assert _panel(client.get(f"/item/{world['book']}").text) is None


def test_the_forms_own_attributes(client, world):
    page = client.get(f"/item/{world['book']}").text
    form = _tag(page, 'data-testid="finish-form"')
    assert f'hx-post="/api/items/{world["book"]}/finish"' in form
    assert 'hx-target="#reading-status-section"' in form and 'hx-swap="outerHTML"' in form
    assert " novalidate" in form
    # A second press would carry the new key and record twice (G188).
    assert "data-busy-keep-enabled" not in _tag(page, 'data-testid="finish-submit"')
    assert f'max="{(date.today() + timedelta(days=1)).isoformat()}"' in _tag(page, 'id="finish-ended-')


def test_the_form_posts_under_the_base_path(client, world, with_base_path):
    resp = _send(client, world["book"], [])
    assert (f'hx-post="/ingress/test/api/items/{world["book"]}/finish"'
            in _tag(resp.text, 'data-testid="finish-form"'))


def test_a_name_is_escaped_and_the_person_is_marked(client, world):
    _run("UPDATE users SET display_name = '<b>Ol</b>' WHERE id = ?", (world["me"],))
    _run("UPDATE users SET display_name = '<i>Mia</i>' WHERE id = ?", (world["mia"],))
    page = client.get(f"/item/{world['book']}").text
    form = page[page.index('data-testid="finish-form"'):]
    assert "&lt;b&gt;Ol&lt;/b&gt; (you)" in form and "&lt;i&gt;Mia&lt;/i&gt;" in form
    assert "<b>Ol" not in form and "<i>Mia" not in form
