"""Finished Audiobookshelf listens on the Account page: the preview and the import.

`POST /api/account/audiobookshelf/finished` reads the caller's own account and
answers what an import would do. It writes nothing, and never names an item
the reader may not see. `POST /api/account/audiobookshelf/import` reads the
account again and writes the picked rows, one transaction each. Rows are seeded on an unscoped, committed connection
with `household_id` spelled out (G48, G200).
"""
import html
import json
import logging
import re
import sqlite3
import threading
import zipfile
from contextlib import contextmanager
from datetime import datetime

import httpx
import pytest
import respx

from app import household
from app.database import get_db, set_setting
from app.services import abs_finished, reading, user_settings
from tests.conftest import _add_member, _create_user, _insert_item, signed_in

ABS = "http://abs.example:13378"
KEY = "abs-personal-secret-0123456789"
ACCOUNT_TOKEN = "abs-account-own-token-9876543210"
CHECK = "/api/account/audiobookshelf/finished"
IMPORT = "/api/account/audiobookshelf/import"
DAY = "2026-03-14"


def _ms(day):
    return int(datetime.strptime(day, "%Y-%m-%d").replace(hour=12).timestamp() * 1000)


def _listen(item, day=DAY, start=None, progress=None, **over):
    return {"id": progress or f"p-{item}", "libraryItemId": item, "episodeId": None,
            "mediaItemType": "book", "isFinished": True,
            "startedAt": _ms(start or day), "finishedAt": _ms(day), **over}


def _me(*rows, **over):
    return httpx.Response(200, json={
        "id": "usr_1", "username": "listener", "token": ACCOUNT_TOKEN,
        "mediaProgress": list(rows), **over})


@pytest.fixture
def abs_server():
    with respx.mock(assert_all_called=False) as router:
        router.me = router.get(f"{ABS}/api/me").mock(return_value=_me())
        yield router


@pytest.fixture(autouse=True)
def server(monkeypatch, client):
    monkeypatch.delenv("ABS_URL", raising=False)
    monkeypatch.delenv("ABS_TOKEN", raising=False)
    with get_db() as db:
        set_setting(db, "abs_url", ABS)


@pytest.fixture
def me():
    user = _create_user("alice", "password123", "Alice", "editor")
    _save_key(user)
    return user


def _save_key(user):
    with get_db() as db:
        user_settings.put(db, user["id"], "abs_token", KEY)
        user_settings.put(db, user["id"], "abs_token_url", ABS)


def _unscoped():
    return household.household_scope(None)


def _library(user, hid=2, name="Second", role="member"):
    with _unscoped(), get_db() as db:
        db.execute("INSERT OR IGNORE INTO households (id, name) VALUES (?, ?)", (hid, name))
        _add_member(db, user["id"], household_id=hid, role=role)


def _item(abs_id, title="Book", hid=1, **fields):
    with _unscoped(), get_db() as db:
        return _insert_item(db, title=title, isbn=None, abs_id=abs_id, household_id=hid,
                            **{"media_type": "audiobook", **fields})


def _read(user, item_id, outcome="finished", ended=None, started=None, finish_id=None):
    with _unscoped(), get_db() as db:
        return db.execute(
            "INSERT INTO user_reads (user_id, item_id, started_at, ended_at, outcome, "
            "created_at, abs_finish_id) VALUES (?, ?, ?, ?, ?, '2026-01-01 00:00:00', ?) RETURNING id",
            (user["id"], item_id, started, ended, outcome, finish_id)).fetchone()[0]


def _dump():
    with _unscoped(), get_db() as db:
        return {t: [tuple(r) for r in db.execute(f"SELECT * FROM {t} ORDER BY 1, 2")]
                for t in ("user_reads", "user_item_state", "user_up_next", "items", "user_settings")}


def _check(client, user, router, *rows, **over):
    router.me.mock(return_value=_me(*rows, **over))
    resp = signed_in(client, user).post(CHECK)
    assert resp.status_code == 200
    return resp.text


def _rows(page):
    return re.findall(r'<li [^>]*data-testid="abs-finished-row".*?</li>', page, re.S)


def _text(fragment):
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", fragment)).split())


def _pick(row):
    return re.search(r'name="pick" value="([^"]*)"', row).group(1)


def _counts(page):
    m = re.search(r'data-testid="abs-finished-counts">(.*?)</ul>', page, re.S)
    return re.findall(r"<li>(.*?)</li>", m.group(1)) if m else []


# --- what each row says ----------------------------------------------------------

def test_each_kind_of_finish_is_listed_or_counted_and_nothing_is_written(client, me, abs_server):
    new = _item("li_new", "New One", reading_status="want_to_read", state_user=me["id"])
    closes = _item("li_open", "Open One", reading_status="reading", date_started="2026-03-01",
                   state_user=me["id"])
    maybe = _item("li_maybe", "Undated One")
    maybe_read = _read(me, maybe)
    _read(me, _item("li_had", "Had One"), ended="2026-03-13")
    _read(me, _item("li_done", "Done One"), ended="2020-01-01", finish_id=f"p-li_done:{_ms(DAY)}")
    before = _dump()

    page = _check(client, me, abs_server,
                  _listen("li_new", start="2026-03-02"), _listen("li_open", "2026-03-13"),
                  _listen("li_maybe", "2026-03-12"), _listen("li_had"), _listen("li_done"),
                  _listen("li_elsewhere"), _listen("li_new", progress="p-bad", finishedAt=None))

    assert _dump() == before
    assert "Finished books in listener's Audiobookshelf account" in html.unescape(page)
    assert 'name="account_id" value="usr_1"' in page
    first, second, third = _rows(page)  # newest finish first
    assert _pick(first) == f"5:{new}:0:p-li_new:{_ms(DAY)}"
    assert "Started: 2026-03-02 · Finished: 2026-03-14" in _text(first)
    assert "Adds a finished read." in _text(first) and "Want to Read → Read" in _text(first)
    open_read = [r[0] for r in before["user_reads"] if r[2] == closes][0]
    assert _pick(second) == f"4:{closes}:{open_read}:p-li_open:{_ms('2026-03-13')}"
    assert "Finishes your current read and keeps its start date, 2026-03-01." in _text(second)
    assert "Started:" not in second
    assert _pick(third) == f"3:{maybe}:{maybe_read}:p-li_maybe:{_ms('2026-03-12')}"
    assert "Your history has a finished read with no end date." in _text(third)
    assert [" checked" in r for r in (first, second, third)] == [True, True, False]
    assert _counts(page) == ["Already imported: 1", "Already in your history: 1",
                             "Not in Shelf: 1", "With no usable date: 1"]
    for title in ("Had One", "Done One"):
        assert title not in page


@pytest.mark.parametrize("outcome, ended, sentence", [
    ("finished", "2026-03", "Your history has a finished read that ended 2026-03."),
    ("dnf", "2026-03-13", "Your history has a read you did not finish, which ended 2026-03-13."),
])
def test_a_possible_match_shows_the_read_it_found(client, me, abs_server, outcome, ended, sentence):
    _read(me, _item("li_1"), outcome, ended)
    [row] = _rows(_check(client, me, abs_server, _listen("li_1")))
    assert f"You may already have this one. {sentence} Importing adds another read." in _text(row)


def test_an_unchanged_status_is_not_shown(client, me, abs_server):
    item = _item("li_1", reading_status="read", date_finished="2026-05-01", state_user=me["id"])
    page = _check(client, me, abs_server, _listen("li_1"))
    assert _pick(_rows(page)[0]).startswith(f"5:{item}:")
    assert 'data-testid="abs-finished-status"' not in page


def test_another_readers_reads_and_status_do_not_count(client, me, abs_server):
    other = _create_user("bob", "password123", "Bob", "editor")
    item = _item("li_1", reading_status="read", date_finished=DAY, state_user=other["id"])
    [row] = _rows(_check(client, me, abs_server, _listen("li_1")))
    assert _pick(row).startswith(f"5:{item}:0:") and "No status → Read" in _text(row)


def test_only_a_book_type_is_matched(client, me, abs_server):
    _item("li_1", "A Disc", media_type="cd")
    page = _check(client, me, abs_server, _listen("li_1"))
    assert "A Disc" not in page and _counts(page) == ["Not in Shelf: 1"]


def test_an_account_with_no_finished_book_says_so(client, me, abs_server):
    page = _check(client, me, abs_server)
    assert "This account has no finished books yet." in page
    assert "<form" not in page and not _counts(page)


def test_with_everything_imported_it_says_there_is_nothing_new(client, me, abs_server):
    _read(me, _item("li_1"), ended=DAY)
    page = _check(client, me, abs_server, _listen("li_1"))
    assert "There is nothing new to import." in page and "<form" not in page


def test_500_rows_are_listed_and_the_rest_counted(client, me, abs_server):
    with _unscoped(), get_db() as db:
        for n in range(501):
            _insert_item(db, title=f"Book {n}", isbn=None, abs_id=f"li_{n}", household_id=1)
    # li_0 is the oldest.
    page = _check(client, me, abs_server, *[
        _listen(f"li_{n}", finishedAt=_ms(DAY) + n) for n in range(501)])
    rows = _rows(page)
    assert len(rows) == 500
    assert "Book 500" in rows[0] and "Book 1<" in rows[-1]
    assert "and 1 more." in page


def test_possible_duplicates_do_not_keep_an_older_new_finish_off_a_full_list(client, me, abs_server):
    """They are unticked, so importing would never move the list on."""
    with _unscoped(), get_db() as db:
        for n in range(501):
            item = _insert_item(db, title=f"Book {n}", isbn=None, abs_id=f"li_{n}", household_id=1)
            if n:  # all but the oldest have a finished read with no date
                db.execute("INSERT INTO user_reads (user_id, item_id, outcome, created_at) "
                           "VALUES (?, ?, 'finished', '2026-01-01 00:00:00')", (me["id"], item))
    page = _check(client, me, abs_server, *[
        _listen(f"li_{n}", finishedAt=_ms(DAY) + n) for n in range(501)])
    rows = _rows(page)
    assert len(rows) == 500 and "and 1 more." in page
    assert [n for n, row in enumerate(rows) if " checked" in row] == [499]
    assert "Book 0<" in rows[-1]
    # Still newest first; the oldest possible duplicate gave up its place.
    assert "Book 500<" in rows[0] and "Book 2<" in rows[-2] and "Book 1<" not in page


def test_titles_and_the_username_are_escaped_and_wrap(client, me, abs_server):
    _item("li_1", "<b>Bold</b>")
    page = _check(client, me, abs_server, _listen("li_1"), username="<script>x</script>")
    assert "<b>" not in page and "<script" not in page
    assert "&lt;b&gt;Bold" in page and "&lt;script&gt;x" in page
    assert re.search(r'<h3 [^>]*wrap-anywhere[^>]*tabindex="-1" autofocus', page)
    assert re.search(r'<a [^>]*wrap-anywhere[^>]*>&lt;b&gt;', page)


def test_a_username_no_browser_can_be_sent_does_not_break_the_page(client, me, abs_server):
    abs_server.me.mock(return_value=httpx.Response(
        200, content=b'{"id": "usr_1", "username": "a\\ud800b", "mediaProgress": []}'))
    resp = signed_in(client, me).post(CHECK)
    assert resp.status_code == 200 and "a?b" in resp.text


# --- which item, in which library ---------------------------------------------------

def test_the_first_library_and_the_first_item_take_the_finish(client, me, abs_server):
    _library(me)
    _item("li_1", "Second Library Copy", hid=2)
    first = _item("li_1", "First Copy")
    _item("li_1", "Later Copy", media_type="ebook")
    page = _check(client, me, abs_server, _listen("li_1"))
    [row] = _rows(page)
    assert _pick(row).split(":")[1] == str(first)
    assert "Second Library Copy" not in page and "Later Copy" not in page


def test_a_title_links_only_in_the_active_library(client, me, abs_server):
    _library(me)
    here = _item("li_1", "Here")
    _item("li_2", "There", hid=2)
    page = _check(client, me, abs_server, _listen("li_1"), _listen("li_2", "2026-03-13"))
    row_here, row_there = _rows(page)
    assert f'href="/item/{here}"' in row_here
    assert "There" in row_there and "<a " not in row_there
    assert "Second" in _text(row_there)
    assert 'wrap-anywhere" data-testid="abs-finished-library"' in row_there


def test_one_library_is_not_named(client, me, abs_server):
    _item("li_1")
    assert 'data-testid="abs-finished-library"' not in _check(client, me, abs_server, _listen("li_1"))


@pytest.mark.parametrize("why", ["trashed", "left", "never a member"])
def test_an_item_the_reader_cannot_see_is_counted_and_not_named(client, me, abs_server, why):
    other = _create_user("bob", "password123", "Bob", "editor")
    _library(other)
    if why == "trashed":
        _item("li_1", "Hidden Title", deleted_at="2026-01-01 00:00:00")
    else:
        _item("li_1", "Hidden Title", hid=2)
    if why == "left":
        _library(me)
        with _unscoped(), get_db() as db:
            db.execute("DELETE FROM household_members WHERE household_id = 2 AND user_id = ?", (me["id"],))
    page = _check(client, me, abs_server, _listen("li_1"))
    assert "Hidden Title" not in page and not _rows(page)
    assert _counts(page) == ["Not in Shelf: 1"]


def test_a_library_left_during_the_call_is_not_read(client, me, abs_server):
    _library(me)
    _item("li_1", "Hidden Title", hid=2)

    def answer(request):
        with _unscoped(), get_db() as db:
            db.execute("DELETE FROM household_members WHERE household_id = 2 AND user_id = ?", (me["id"],))
        return _me(_listen("li_1"))

    abs_server.me.mock(side_effect=answer)
    page = signed_in(client, me).post(CHECK).text
    assert "Hidden Title" not in page and _counts(page) == ["Not in Shelf: 1"]


@pytest.mark.parametrize("role", ["owner", "member", "viewer"])
def test_a_private_item_in_another_library_is_never_named(client, me, abs_server, role):
    """Whatever the role there. A later public copy takes the finish."""
    _library(me, role=role)
    _item("li_1", "Private Title", hid=2, visibility="private")
    page = _check(client, me, abs_server, _listen("li_1"))
    assert "Private Title" not in page and _counts(page) == ["Not in Shelf: 1"]

    public = _item("li_1", "Public Title", hid=2, media_type="ebook")
    page = _check(client, me, abs_server, _listen("li_1"))
    assert "Private Title" not in page
    [row] = _rows(page)
    assert "Public Title" in row and _pick(row).split(":")[1] == str(public)


@pytest.mark.parametrize("role, seen", [("admin", True), ("editor", True), ("viewer", False)])
def test_a_private_item_in_the_active_library_follows_the_role(client, abs_server, role, seen):
    user = _create_user("carol", "password123", "Carol", role)
    _save_key(user)
    _item("li_1", "Private Title", visibility="private")
    page = _check(client, user, abs_server, _listen("li_1"))
    assert ("Private Title" in page) is seen


# --- the Hardcover sentence -----------------------------------------------------------

def test_a_reader_with_hardcover_is_told_the_status_may_go_back(client, me, abs_server):
    from app.features import set_feature_enabled
    _item("li_1")
    sentence = "data-testid=\"abs-finished-hardcover\""
    assert sentence not in _check(client, me, abs_server, _listen("li_1"))
    with get_db() as db:
        user_settings.put(db, me["id"], "hardcover_token", "hc-secret")
    assert sentence in _check(client, me, abs_server, _listen("li_1"))
    with get_db() as db:
        set_feature_enabled(db, "hardcover", False)
    assert sentence not in _check(client, me, abs_server, _listen("li_1"))


# --- refusals -------------------------------------------------------------------------

REFUSED = ("Audiobookshelf refused this key. Use an API key: the token that the Audiobookshelf "
           "web app uses stops working after an hour.")


@pytest.mark.parametrize("answer, sentence", [
    ({"return_value": httpx.Response(401, text="Unauthorized")}, REFUSED),
    ({"side_effect": httpx.ConnectError("no route")}, "Could not reach Audiobookshelf"),
    ({"return_value": httpx.Response(200, text="<html>")}, "Audiobookshelf sent an unexpected reply"),
    ({"return_value": _me(id="x" * 101)}, "Audiobookshelf sent an unexpected reply"),
], ids=["refused", "unreachable", "unexpected", "long id"])
def test_a_failed_call_says_why_in_a_200(client, me, abs_server, answer, sentence):
    abs_server.me.mock(**answer)
    _assert_refused(signed_in(client, me).post(CHECK), sentence)


def _assert_refused(resp, sentence):
    assert resp.status_code == 200
    assert _text(resp.text) == sentence
    assert 'role="alert" tabindex="-1" autofocus' in resp.text


@pytest.mark.parametrize("url, saved, sentence", [
    ("", True, "Ask a server administrator to connect Audiobookshelf first"),
    ("http://moved.example", True, "The Audiobookshelf server address has changed since you saved "
                                   "your key. Enter your key again."),
    (ABS, False, "Save your Audiobookshelf key first"),
], ids=["no server", "moved", "no key"])
def test_without_a_usable_key_no_call_is_made(client, me, abs_server, url, saved, sentence):
    with get_db() as db:
        set_setting(db, "abs_url", url)
        if not saved:
            user_settings.clear(db, me["id"], "abs_token")
    _assert_refused(signed_in(client, me).post(CHECK), sentence)
    assert not abs_server.calls


def test_with_the_feature_off_it_is_refused_and_not_offered(client, me, abs_server):
    from app.features import set_feature_enabled
    with get_db() as db:
        set_feature_enabled(db, "abs_sync", False)
    assert signed_in(client, me).post(CHECK).status_code == 403
    assert not abs_server.calls
    assert "abs-finished-check" not in client.get("/account").text


# --- the key, the connection and the card ------------------------------------------------

def test_no_connection_is_open_during_the_call(client, me, abs_server, monkeypatch):
    from app.services import audiobookshelf
    seen = []
    real = user_settings.abs_key_for

    def watched(db, user_id):
        seen.append(db)
        return real(db, user_id)

    async def answer(url, key):
        [db] = seen
        with pytest.raises(sqlite3.ProgrammingError):  # closed
            db.execute("SELECT 1")
        return audiobookshelf.FinishedListens("usr_1", "listener", [], 0)

    monkeypatch.setattr(user_settings, "abs_key_for", watched)
    monkeypatch.setattr(audiobookshelf, "finished_listens", answer)
    assert "no finished books yet" in signed_in(client, me).post(CHECK).text


def test_neither_credential_is_in_a_body_or_a_log(client, me, abs_server, caplog):
    caplog.set_level(logging.DEBUG)
    _item("li_1")
    bodies = [_check(client, me, abs_server, _listen("li_1"))]
    abs_server.me.mock(return_value=httpx.Response(401, text=f"bad {KEY}"))
    bodies.append(client.post(CHECK).text)
    logged = "\n".join(caplog.handler.format(r) for r in caplog.records)
    assert logged
    for secret in (KEY, ACCOUNT_TOKEN):
        assert secret not in logged and not [b for b in bodies if secret in b]


def test_the_check_button_names_its_own_target_outside_the_form(client, me):
    page = signed_in(client, me).get("/account").text
    [button] = re.findall(r'<button[^>]*id="abs-finished-check"[^>]*>', page)
    assert f'hx-post="{CHECK}"' in button
    assert 'hx-target="#abs-finished-result" hx-swap="innerHTML"' in button
    section = page[page.index('data-testid="account-section-abs"'):]
    after_form = section[section.index("</form>"):section.index("</section>")]
    assert button in after_form and '<div id="abs-finished-result"' in after_form


def test_the_list_length_is_the_cap(client, me, abs_server, monkeypatch):
    monkeypatch.setattr(abs_finished, "ABS_FINISHED_MAX", 1)
    _item("li_1")
    _item("li_2")
    page = _check(client, me, abs_server, _listen("li_1"), _listen("li_2"))
    assert len(_rows(page)) == 1 and "and 1 more." in page


# --- the import ---------------------------------------------------------------------------

def _picks(page):
    return [html.unescape(_pick(row)) for row in _rows(page)]


def _import(client, picks, account="usr_1", **extra):
    resp = client.post(IMPORT, data={"account_id": account, "pick": picks, **extra})
    assert resp.status_code == 200
    return resp.text


def _import_all(client, user, router, *rows, **over):
    """Check, then import every row the preview lists."""
    return _import(client, _picks(_check(client, user, router, *rows, **over)),
                   over.get("id", "usr_1"))


def _done(page):
    """The result's lines, with the sentence below them when it is there."""
    m = re.search(r'data-testid="abs-finished-result-counts">(.*?)</ul>', page, re.S)
    assert m, page
    lines = re.findall(r"<li>(.*?)</li>", m.group(1))
    return lines + (["again"] if 'data-testid="abs-finished-again"' in page else [])


def _reads(user):
    with _unscoped(), get_db() as db:
        return [tuple(r) for r in db.execute(
            "SELECT item_id, started_at, ended_at, outcome, abs_finish_id FROM user_reads "
            "WHERE user_id = ? ORDER BY id", (user["id"],))]


def _status(user, item_id):
    with _unscoped(), get_db() as db:
        row = db.execute("SELECT reading_status, date_finished FROM user_item_state "
                         "WHERE user_id = ? AND item_id = ?", (user["id"], item_id)).fetchone()
        return tuple(row) if row else None


def _rival(sql, *params):
    """A committed write by somebody else, on its own connection (G223)."""
    with _unscoped(), get_db() as db:
        assert db.execute(sql, params).rowcount


def _after_first(monkeypatch, rival):
    """Run `rival` between the first finish's transaction and the second's."""
    real, calls = abs_finished._import_one, []

    def wrapped(*args):
        calls.append(args)
        if len(calls) == 2:
            rival()
        return real(*args)

    monkeypatch.setattr(abs_finished, "_import_one", wrapped)


STOPPED = ("Your Audiobookshelf account changed during the import. "
           "The books already imported are kept.")


def test_the_picked_rows_are_imported_as_previewed(client, me, abs_server):
    new = _item("li_new", reading_status="want_to_read", state_user=me["id"])
    closes = _item("li_open", reading_status="reading", date_started="2026-03-01",
                   state_user=me["id"])
    left_out = _item("li_out")
    listens = (_listen("li_new", start="2026-03-02"), _listen("li_open", "2026-03-13"),
               _listen("li_out", "2026-03-12"))
    picks = _picks(_check(client, me, abs_server, *listens))
    page = _import(client, picks[:2])

    assert _done(page) == ["Imported: 2"]
    assert re.search(r'<h3 [^>]*tabindex="-1" autofocus[^>]*>Import finished</h3>', page)
    assert sorted(_reads(me)) == [
        (new, "2026-03-02", DAY, "finished", f"p-li_new:{_ms(DAY)}"),
        (closes, "2026-03-01", "2026-03-13", "finished", f"p-li_open:{_ms('2026-03-13')}")]
    assert _status(me, new) == ("read", DAY) and _status(me, closes) == ("read", "2026-03-13")
    assert _status(me, left_out) is None
    again = _check(client, me, abs_server, *listens)
    assert _picks(again) == picks[2:] and _counts(again) == ["Already imported: 2"]


def test_importing_twice_leaves_one_read(client, me, abs_server):
    _item("li_1")
    picks = _picks(_check(client, me, abs_server, _listen("li_1")))
    assert _done(_import(client, picks)) == ["Imported: 1"]
    assert _done(_import(client, picks)) == ["Already imported: 1"]
    assert len(_reads(me)) == 1


def test_an_imported_finish_is_skipped_even_when_its_item_is_gone(client, me, abs_server):
    """Already imported is asked before anything about the item."""
    item = _item("li_1")
    picks = _picks(_check(client, me, abs_server, _listen("li_1")))
    _import(client, picks)
    _rival("UPDATE items SET deleted_at = '2026-04-01 00:00:00' WHERE id = ?", item)
    assert _done(_import(client, picks)) == ["Already imported: 1"]


def test_a_second_listen_on_the_same_progress_adds_a_second_read(client, me, abs_server):
    item = _item("li_1")
    _import_all(client, me, abs_server, _listen("li_1", "2025-01-10", start="2025-01-01"))
    _import_all(client, me, abs_server, _listen("li_1", start="2025-01-01"))
    assert [r[:4] for r in _reads(me)] == [
        (item, "2025-01-01", "2025-01-10", "finished"),
        (item, None, DAY, "finished")]  # the start is the first listen's


def test_two_readers_import_from_their_own_accounts(client, me, abs_server):
    other = _create_user("bob", "password123", "Bob", "viewer")
    _save_key(other)
    item = _item("li_1")
    _import_all(client, me, abs_server, _listen("li_1"))
    assert _reads(other) == []
    _import_all(client, other, abs_server, _listen("li_1", "2026-02-02", progress="p-bob"), id="usr_2")
    assert [(r[0], r[2]) for r in _reads(me)] == [(item, DAY)]
    assert [(r[0], r[2]) for r in _reads(other)] == [(item, "2026-02-02")]
    assert _status(me, item) == ("read", DAY) and _status(other, item) == ("read", "2026-02-02")


def test_the_form_only_selects(client, me, abs_server):
    """A finish that the new reply does not hold is not written, whatever the
    form says about it, and a date added to the form is ignored."""
    item = _item("li_1")
    [pick] = _picks(_check(client, me, abs_server, _listen("li_1")))
    forged = f"5:{item}:0:p-li_1:{_ms('2020-01-01')}"
    assert _done(_import(client, [forged], day="2020-01-01")) == ["Changed since you checked: 1", "again"]
    assert _reads(me) == []
    _import(client, [pick], day="2020-01-01", finishedAt="1")
    assert [r[2] for r in _reads(me)] == [DAY]


@pytest.mark.parametrize("ended", [DAY, None], ids=["in history", "maybe"])
def test_a_rule_that_changed_since_the_check_writes_nothing(client, me, abs_server, ended):
    item = _item("li_1")
    picks = _picks(_check(client, me, abs_server, _listen("li_1")))
    _read(me, item, ended=ended)
    before = _dump()
    assert _done(_import(client, picks)) == ["Changed since you checked: 1", "again"]
    assert _dump() == before


def test_another_open_read_since_the_check_is_not_closed(client, me, abs_server):
    """Rule 4 still applies, but to a read the preview did not show."""
    item = _item("li_1")
    shown = _read(me, item, outcome=None, started="2026-03-01")
    _read(me, item, ended="2020-01-01")  # so the next read does not take the freed id
    picks = _picks(_check(client, me, abs_server, _listen("li_1")))
    assert picks[0].startswith(f"4:{item}:{shown}:")
    _rival("DELETE FROM user_reads WHERE id = ?", shown)
    assert _read(me, item, outcome=None, started="2026-03-05") != shown
    before = _dump()
    assert _done(_import(client, picks)) == ["Changed since you checked: 1", "again"]
    assert _dump() == before


def test_a_second_copy_does_not_take_a_trashed_ones_place(client, me, abs_server):
    """Rule 5 for both copies, so only the item id tells them apart."""
    first, second = _item("li_1", "First"), _item("li_1", "Second", media_type="ebook")
    picks = _picks(_check(client, me, abs_server, _listen("li_1")))
    assert picks[0].startswith(f"5:{first}:0:")
    _rival("UPDATE items SET deleted_at = '2026-04-01 00:00:00' WHERE id = ?", first)
    assert _done(_import(client, picks)) == ["Changed since you checked: 1", "again"]
    assert _reads(me) == [] and _status(me, second) is None


@pytest.mark.parametrize("role", ["owner", "member", "viewer"])
def test_a_private_item_in_another_library_is_never_written(client, me, abs_server, role):
    _library(me, role=role)
    private = _item("li_1", "Private", hid=2, visibility="private")
    abs_server.me.mock(return_value=_me(_listen("li_1")))
    signed_in(client, me)
    guess = f"5:{private}:0:p-li_1:{_ms(DAY)}"
    assert _done(_import(client, [guess])) == ["Changed since you checked: 1", "again"]
    public = _item("li_1", "Public", hid=2, media_type="ebook")
    assert _done(_import(client, [guess])) == ["Changed since you checked: 1", "again"]
    assert _reads(me) == []
    assert _done(_import_all(client, me, abs_server, _listen("li_1"))) == ["Imported: 1"]
    assert [r[0] for r in _reads(me)] == [public]


@pytest.mark.parametrize("role, written", [("admin", 1), ("viewer", 0)])
def test_a_private_item_in_the_active_library_is_written_by_role(client, abs_server, role, written):
    user = _create_user("carol", "password123", "Carol", role)
    _save_key(user)
    private = _item("li_1", visibility="private")
    abs_server.me.mock(return_value=_me(_listen("li_1")))
    _import(signed_in(client, user), [f"5:{private}:0:p-li_1:{_ms(DAY)}"])
    assert len(_reads(user)) == written


@pytest.mark.parametrize("visibility, done", [
    ("private", ["Changed since you checked: 1", "again"]),
    ("public", ["Imported: 1"]),
])
def test_a_reader_made_a_viewer_while_waiting_for_the_lock(
        client, me, abs_server, monkeypatch, visibility, done):
    """The connection was opened for a member, so its view still admits a private item."""
    item = _item("li_1", visibility=visibility)
    picks = _picks(_check(client, me, abs_server, _listen("li_1")))
    real_import, real_open, demoted = abs_finished._import_one, abs_finished.open_library, []

    @contextmanager
    def demote_after_open(user, household_id):
        with real_open(user, household_id) as db:
            _rival("UPDATE household_members SET role = 'viewer' "
                   "WHERE household_id = 1 AND user_id = ?", me["id"])
            demoted.append(True)
            assert db.execute("SELECT 1 FROM items_live WHERE id = ?", (item,)).fetchone()
            yield db

    def import_one(*args):
        # Only the writing connection: the match before it opens one too.
        monkeypatch.setattr(abs_finished, "open_library", demote_after_open)
        return real_import(*args)

    monkeypatch.setattr(abs_finished, "_import_one", import_one)
    assert _done(_import(client, picks)) == done
    assert demoted == [True]
    assert len(_reads(me)) == (visibility == "public")


def test_an_item_made_private_since_the_match_is_not_written(client, me, abs_server, monkeypatch):
    """The rule for other libraries holds on the writing connection too."""
    _library(me, role="owner")
    for n, day in ((1, "2026-03-10"), (2, "2026-03-12")):
        _item(f"li_{n}", hid=2)
    _after_first(monkeypatch, lambda: _rival(
        "UPDATE items SET visibility = 'private' WHERE abs_id = 'li_2'"))
    page = _import_all(client, me, abs_server, _listen("li_1", "2026-03-10"), _listen("li_2"))
    assert _done(page) == ["Imported: 1", "Changed since you checked: 1", "again"]


# --- the account or the reader changes mid-run ---------------------------------------------

def _replace_key(user):
    _save_key(user)  # the same key: every save encrypts anew


def _remove_key(user):
    with get_db() as db:
        user_settings.clear(db, user["id"], "abs_token")
        user_settings.clear(db, user["id"], "abs_token_url")


def _move_server(_user):
    with get_db() as db:
        set_setting(db, "abs_url", "http://moved.example")


@pytest.mark.parametrize("change", [_replace_key, _remove_key, _move_server])
def test_an_account_changed_between_two_writes_stops_the_run(
        client, me, abs_server, monkeypatch, change):
    first, *_ = [_item(f"li_{n}") for n in range(3)]
    _after_first(monkeypatch, lambda: change(me))
    page = _import_all(client, me, abs_server, _listen("li_0", "2026-03-01"),
                       _listen("li_1", "2026-03-05"), _listen("li_2", "2026-03-09"))
    assert STOPPED in _text(page) and "Import stopped" in page
    assert _done(page) == ["Imported: 1", "again"]
    assert [r[0] for r in _reads(me)] == [first]  # the oldest finish went first


@pytest.mark.parametrize("change", [_replace_key, _remove_key, _move_server])
def test_an_account_changed_during_the_call_writes_nothing(client, me, abs_server, change):
    _item("li_1")
    picks = _picks(_check(client, me, abs_server, _listen("li_1")))

    def answer(_request):
        change(me)
        return _me(_listen("li_1"))

    abs_server.me.mock(side_effect=answer)
    page = _import(client, picks)
    assert STOPPED in _text(page) and _done(page) == ["again"]
    assert _reads(me) == []


def test_another_account_writes_nothing(client, me, abs_server):
    _item("li_1")
    picks = _picks(_check(client, me, abs_server, _listen("li_1")))
    abs_server.me.mock(return_value=_me(_listen("li_1"), id="usr_2"))
    _assert_refused(client.post(IMPORT, data={"account_id": "usr_1", "pick": picks}),
                    "Your key now opens another Audiobookshelf account. Nothing was imported. "
                    "Check for finished books again.")
    assert _reads(me) == []


def test_a_reader_deleted_mid_run_answers_as_an_expired_session(
        client, me, abs_server, monkeypatch):
    for n in range(2):
        _item(f"li_{n}")
    _after_first(monkeypatch, lambda: _rival("DELETE FROM users WHERE id = ?", me["id"]))
    picks = _picks(_check(client, me, abs_server, _listen("li_0"), _listen("li_1")))
    resp = client.post(IMPORT, data={"account_id": "usr_1", "pick": picks})
    assert resp.status_code == 401 and resp.text == "Unauthorized"
    assert _reads(me) == []


@pytest.mark.parametrize("sql, by", [
    ("DELETE FROM household_members WHERE household_id = 2 AND user_id = ?", "reader"),
    ("UPDATE items SET deleted_at = '2026-04-01 00:00:00' WHERE id = ?", "item"),
], ids=["left the library", "trashed"])
def test_an_item_out_of_reach_mid_run_is_changed(client, me, abs_server, monkeypatch, sql, by):
    _library(me)
    first, second = _item("li_1", hid=2), _item("li_2", hid=2)
    _after_first(monkeypatch, lambda: _rival(sql, me["id"] if by == "reader" else second))
    page = _import_all(client, me, abs_server, _listen("li_1", "2026-03-10"), _listen("li_2"))
    assert _done(page) == ["Imported: 1", "Changed since you checked: 1", "again"]
    assert [r[0] for r in _reads(me)] == [first]


# --- one transaction per finish --------------------------------------------------------------

def test_a_finish_that_fails_is_undone_and_the_next_goes_on(
        client, me, abs_server, monkeypatch, caplog):
    first, second = _item("li_1"), _item("li_2")
    real = reading.summary_after_finish

    def fails_after_the_read(db, user_id, item_id, before):
        if item_id == first:
            assert db.execute("SELECT 1 FROM user_reads WHERE item_id = ?", (item_id,)).fetchone()
            raise RuntimeError("secret detail")
        return real(db, user_id, item_id, before)

    monkeypatch.setattr(reading, "summary_after_finish", fails_after_the_read)
    page = _import_all(client, me, abs_server, _listen("li_1", "2026-03-10"), _listen("li_2"))
    assert _done(page) == ["Imported: 1", "Failed: 1", "again"]
    assert [r[0] for r in _reads(me)] == [second]
    [record] = [r for r in caplog.records if r.name == "app.services.abs_finished"]
    assert record.getMessage() == f"Audiobookshelf finish for item {first} not imported: RuntimeError"
    with get_db() as db:  # written, so no lock was held when it was logged (G3)
        assert db.execute("SELECT COUNT(*) FROM log_entries WHERE message = ?",
                          (record.getMessage(),)).fetchone()[0] == 1


def test_everything_is_decided_under_the_write_lock(client, me, abs_server, monkeypatch):
    """A rival writer is locked out from the first read to the last."""
    _item("li_1")
    locked = []

    def probe():
        rival = sqlite3.connect(str(_db_path()), timeout=0)
        try:
            rival.execute("BEGIN IMMEDIATE")
            locked.append(False)
        except sqlite3.OperationalError:
            locked.append(True)
        finally:
            rival.close()

    picks = _picks(_check(client, me, abs_server, _listen("li_1")))
    for module, name in ((abs_finished.live_user, "require_live_user"),
                         (abs_finished, "_require_same_account"),
                         (abs_finished.membership, "role_of"),
                         (reading, "finish_held"), (reading, "finish_candidates"),
                         (abs_finished, "apply_finish")):
        real = getattr(module, name)

        def wrapped(*args, _real=real, **kwargs):
            probe()
            return _real(*args, **kwargs)

        monkeypatch.setattr(module, name, wrapped)
    assert _done(_import(client, picks)) == ["Imported: 1"]
    assert len(locked) >= 6 and all(locked)


def _db_path():
    from app import database
    return database.DATABASE_PATH


def test_the_writes_do_not_hold_up_the_server(client, me, abs_server, monkeypatch):
    """They run off the event loop's thread, where the call was answered."""
    _item("li_1")
    threads = {}

    def answer(_request):
        threads["loop"] = threading.get_ident()
        return _me(_listen("li_1"))

    picks = _picks(_check(client, me, abs_server, _listen("li_1")))
    abs_server.me.mock(side_effect=answer)
    real = abs_finished.run_import

    def run(*args):
        threads["run"] = threading.get_ident()
        return real(*args)

    monkeypatch.setattr(abs_finished, "run_import", run)
    _import(client, picks)
    assert threads["run"] != threads["loop"]


# --- what is sent and what is said -------------------------------------------------------------

def test_nothing_is_sent_to_hardcover(client, me, abs_server, monkeypatch):
    from app.services import hardcover, outbound
    calls = []

    async def record(*args, **kwargs):
        calls.append(args)

    monkeypatch.setattr(hardcover, "push_reading_state", record)
    monkeypatch.setattr(hardcover, "_graphql_outcome", record)
    real = outbound.fetch_capped

    async def fetch(client_, url, **kwargs):
        calls.append(url)
        return await real(client_, url, **kwargs)

    monkeypatch.setattr(outbound, "fetch_capped", fetch)
    with get_db() as db:
        user_settings.put(db, me["id"], "hardcover_token", "hc-secret")
    _item("li_1", hardcover_book_id=7)
    assert _done(_import_all(client, me, abs_server, _listen("li_1"))) == ["Imported: 1"]
    assert calls == [f"{ABS}/api/me"] * 2  # the check and the import
    assert {str(c.request.url) for c in abs_server.calls} == {f"{ABS}/api/me"}


def test_an_import_puts_neither_credential_in_a_body_or_a_log(
        client, me, abs_server, caplog, monkeypatch):
    caplog.set_level(logging.DEBUG)
    _item("li_1")
    _item("li_2")
    real = abs_finished.apply_finish

    def fails_once(db, user_id, item_id, finish, verdict):
        if finish.library_item_id == "li_1":
            raise RuntimeError(f"bad {KEY} {ACCOUNT_TOKEN}")
        return real(db, user_id, item_id, finish, verdict)

    monkeypatch.setattr(abs_finished, "apply_finish", fails_once)
    picks = _picks(_check(client, me, abs_server, _listen("li_1"), _listen("li_2")))
    bodies = [_import(client, picks)]
    assert _done(bodies[0]) == ["Imported: 1", "Failed: 1", "again"]
    abs_server.me.mock(return_value=httpx.Response(401, text=f"bad {KEY}"))
    bodies.append(_import(client, picks))
    logged = "\n".join(caplog.handler.format(r) for r in caplog.records)
    assert "RuntimeError" in logged
    for secret in (KEY, ACCOUNT_TOKEN):
        assert secret not in logged and not [b for b in bodies if secret in b]


def test_an_exported_read_does_not_carry_the_finish_id(client, admin_user, abs_server):
    """It names a row in one person's Audiobookshelf account."""
    from app.services import archive_export
    _save_key(admin_user)
    _item("li_1")
    assert _done(_import_all(client, admin_user, abs_server, _listen("li_1"))) == ["Imported: 1"]
    with household.household_scope(1), household.user_scope(admin_user["id"]), get_db() as db:
        path = archive_export.build_archive(db)
    with zipfile.ZipFile(path) as zf:
        [read] = json.loads(zf.read("library.json"))["reads"]
    assert read["ended_at"] == DAY and "abs_finish_id" not in read


# --- the form -----------------------------------------------------------------------------------

UNREADABLE = "That selection could not be read. Check for finished books again."
GOOD = f"5:1:0:p-li_1:{_ms(DAY)}"


@pytest.mark.parametrize("data", [
    {"account_id": "usr_1", "pick": [GOOD, "5:1:0"]},
    {"account_id": "usr_1", "pick": ["5:1:0", GOOD]},
    {"account_id": "usr_1", "pick": [GOOD, "2:1:0:p:1"]},
    {"account_id": "usr_1", "pick": ["5:x:0:p:1"]},
    {"account_id": "usr_1", "pick": ["5:\u0661:0:p:1"]},
    {"account_id": "usr_1", "pick": [f"5:{'9' * 5000}:0:p:1"]},
    {"account_id": "usr_1", "pick": [""]},
    {"account_id": "", "pick": [GOOD]},
    {"pick": [GOOD]},
], ids=["short", "short first", "rule", "item id", "digit", "long", "empty", "no account", "account missing"])
def test_a_malformed_form_is_refused_before_any_write_or_call(client, me, abs_server, data):
    _item("li_1")
    abs_server.me.mock(return_value=_me(_listen("li_1")))
    _assert_refused(signed_in(client, me).post(IMPORT, data=data), UNREADABLE)
    assert not abs_server.calls and _reads(me) == []


def test_nothing_ticked_says_so_inside_the_preview(client, me, abs_server):
    """The rows stay, so the reader can tick one."""
    _item("li_1")
    page = _check(client, me, abs_server, _listen("li_1"))
    resp = client.post(IMPORT, data={"account_id": "usr_1"})
    _assert_refused(resp, "No book is selected.")
    assert resp.headers["HX-Retarget"] == "#abs-finished-refusal"
    form = page[page.index("<form"):page.index("</form>")]
    assert '<div id="abs-finished-refusal"></div>' in form
    assert len(abs_server.calls) == 1 and _reads(me) == []


@pytest.mark.parametrize("over", [1, 50], ids=["counted", "not parsed"])
def test_more_than_the_cap_is_refused(client, me, abs_server, monkeypatch, over):
    monkeypatch.setattr(abs_finished, "ABS_FINISHED_MAX", 3)
    picks = [f"5:1:0:p-{n}:1" for n in range(3 + over)]
    _assert_refused(signed_in(client, me).post(IMPORT, data={"account_id": "usr_1", "pick": picks}),
                    "Select at most 3 books to import at once.")
    assert not abs_server.calls


def test_a_form_longer_than_the_parsers_default_is_read(client, me, abs_server, monkeypatch):
    """Starlette stops at 1000 fields unless it is told otherwise (G184)."""
    monkeypatch.setattr(abs_finished, "ABS_FINISHED_MAX", 1200)
    item = _item("li_1")
    picks = _picks(_check(client, me, abs_server, _listen("li_1")))
    picks += [f"5:{item}:0:p-{n}:1" for n in range(1099)]
    assert _done(_import(client, picks)) == ["Imported: 1", "Changed since you checked: 1099", "again"]


def test_after_a_cut_list_the_result_says_to_check_again(client, me, abs_server, monkeypatch):
    monkeypatch.setattr(abs_finished, "ABS_FINISHED_MAX", 1)
    _item("li_1")
    _item("li_2")
    listens = (_listen("li_1"), _listen("li_2", "2026-03-10"))
    page = _check(client, me, abs_server, *listens)
    assert '<input type="hidden" name="more" value="1">' in page
    assert _done(_import(client, _picks(page), more="1")) == ["Imported: 1", "again"]
    page = _check(client, me, abs_server, *listens)
    assert 'name="more"' not in page
    assert _done(_import(client, _picks(page))) == ["Imported: 1"]


def test_the_import_form_names_its_own_target(client, me, abs_server):
    _item("li_1")
    page = _check(client, me, abs_server, _listen("li_1"))
    [form] = re.findall(r"<form[^>]*>", page)
    assert f'hx-post="{IMPORT}"' in form
    assert 'hx-target="#abs-finished-result" hx-swap="innerHTML"' in form
    assert '<button type="submit"' in page


def test_with_the_feature_off_the_import_is_refused(client, me, abs_server):
    from app.features import set_feature_enabled
    with get_db() as db:
        set_feature_enabled(db, "abs_sync", False)
    assert signed_in(client, me).post(IMPORT, data={"account_id": "usr_1", "pick": [GOOD]}).status_code == 403
    assert not abs_server.calls


@pytest.mark.parametrize("answer, sentence", [
    ({"return_value": httpx.Response(401, text="Unauthorized")}, REFUSED),
    ({"side_effect": httpx.ConnectError("no route")}, "Could not reach Audiobookshelf"),
], ids=["refused", "unreachable"])
def test_an_import_whose_call_fails_says_why(client, me, abs_server, answer, sentence):
    abs_server.me.mock(**answer)
    _assert_refused(signed_in(client, me).post(IMPORT, data={"account_id": "usr_1", "pick": [GOOD]}),
                    sentence)
