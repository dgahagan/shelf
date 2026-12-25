"""One finish recorded for several people (app/services/finish_together.py).

The service opens its own connections, so every seed is committed first (G48)
and every result is read from the physical tables. `_as` runs a call as a
signed-in person, `_reading` as one who is reading as a reader.
"""

from datetime import date

import pytest

from app import household
from app.database import get_db
from app.live_user import UserGone
from app.services import finish_together, item_write, membership, reading
from app.services.finish_together import NoSuchBook, NotYours
from tests.conftest import _add_member, _create_reader, _create_user, _insert_item

DAY = "2026-03-10"
KEY = "k" * 22
KEY2 = "m" * 22


# --- helpers ------------------------------------------------------------------


def _raw(sql, args=()):
    with household.household_scope(None), get_db() as db:
        return [tuple(r) for r in db.execute(sql, args).fetchall()]


def _run(sql, args=()):
    with household.household_scope(None), get_db() as db:
        db.execute(sql, args)


def _reads(user, item):
    return _raw("SELECT started_at, ended_at, outcome, shared FROM user_reads "
                "WHERE user_id = ? AND item_id = ? ORDER BY id", (user, item))


def _summary(user, item):
    rows = _raw("SELECT reading_status, date_started, date_finished FROM user_item_state "
                "WHERE user_id = ? AND item_id = ?", (user, item))
    return rows[0] if rows else None


def _as(user, fn, *args, **kwargs):
    with household.user_scope(user):
        return fn(*args, **kwargs)


def _reading(reader, actor, fn, *args, **kwargs):
    with household.acting_scope(reader, actor):
        return fn(*args, **kwargs)


def _record(user, item, people, day=DAY, *, together=True, key=KEY):
    return _as(user, finish_together.record, item, people, day, together=together, key=key)


def _panel(item):
    with get_db() as db:
        return finish_together.panel(
            db, db.execute("SELECT * FROM items_live WHERE id = ?", (item,)).fetchone())


def _book(**kwargs):
    with get_db() as db:
        return _insert_item(db, **{"title": "Goose Diary", "isbn": None, **kwargs})


def _ids(people):
    return [p["id"] for p in people]


def _refused(error, user, item, people, *also):
    """`record` raises `error`, names nobody as recorded and writes no read."""
    before = _raw("SELECT * FROM user_reads ORDER BY id")
    with pytest.raises(error) as caught:
        _record(user, item, people)
    assert caught.value.recorded == []
    assert _raw("SELECT * FROM user_reads ORDER BY id") == before


@pytest.fixture
def parent():
    return _create_user("olive", "password123", "Olive", "admin")["id"]


@pytest.fixture
def mia(parent):
    return _create_reader("Mia", guardians=(parent,))


@pytest.fixture
def theo(parent, mia):
    return _create_reader("Theo", guardians=(parent,))


@pytest.fixture
def book(parent):
    return _book()


# --- what is recorded -----------------------------------------------------------


def test_two_people_together_get_one_shared_read_each(parent, mia, book):
    result = _record(parent, book, [parent, mia])
    assert (_ids(result.recorded), result.already) == ([mia, parent], [])
    assert [(p["name"], p["me"]) for p in result.recorded] == [("Mia", False), ("Olive", True)]
    for user in (parent, mia):
        assert _reads(user, book) == [(None, DAY, "finished", 1)]
        assert _summary(user, book) == ("read", None, DAY)


def test_the_same_key_again_writes_nothing_and_a_new_one_records_again(parent, mia, book):
    _record(parent, book, [parent, mia])
    again = _record(parent, book, [parent, mia])
    assert (again.recorded, _ids(again.already)) == ([], [mia, parent])
    assert len(_reads(parent, book)) == len(_reads(mia, book)) == 1

    second = _record(parent, book, [parent, mia], key=KEY2)
    assert (_ids(second.recorded), second.already) == ([mia, parent], [])
    for user in (parent, mia):
        assert _reads(user, book) == [(None, DAY, "finished", 1)] * 2


def test_readers_are_written_first_in_id_order_and_the_person_last(parent, mia, theo, book):
    result = _record(parent, book, [parent, theo, mia])
    assert _ids(result.recorded) == [mia, theo, parent]
    assert _raw("SELECT user_id FROM user_reads ORDER BY id") == [(mia,), (theo,), (parent,)]


def test_each_on_their_own_is_not_shared(parent, mia, book):
    _record(parent, book, [parent, mia], together=False)
    assert _reads(parent, book) == _reads(mia, book) == [(None, DAY, "finished", 0)]


@pytest.mark.parametrize("twice", [False, True])
def test_one_person_alone_is_not_shared(parent, mia, book, twice):
    _record(parent, book, [mia, mia] if twice else [mia])
    assert _reads(mia, book) == [(None, DAY, "finished", 0)]
    assert _reads(parent, book) == []


def test_nobody_is_an_error_of_the_caller(parent, mia, book):
    with pytest.raises(ValueError):
        _record(parent, book, [])


# --- beside the reads they have -------------------------------------------------


def test_an_open_read_is_closed_and_keeps_its_start_and_journal(parent, mia):
    book = _book(reading_status="reading", date_started="2026-03-01", state_user=mia)
    [(read_id,)] = _raw("SELECT id FROM user_reads WHERE user_id = ?", (mia,))
    _run("INSERT INTO reading_entries (read_id, entered_on, kind, body) "
         "VALUES (?, '2026-03-02', 'note', 'the goose')", (read_id,))
    _record(parent, book, [parent, mia])
    assert _reads(mia, book) == [("2026-03-01", DAY, "finished", 1)]
    assert _raw("SELECT read_id, body FROM reading_entries") == [(read_id, "the goose")]
    assert _summary(mia, book) == ("read", "2026-03-01", DAY)


def test_an_open_read_that_started_later_stays_open(parent, mia):
    book = _book(reading_status="reading", date_started="2026-03-11", state_user=mia)
    _record(parent, book, [parent, mia])
    assert _reads(mia, book) == [("2026-03-11", None, None, 0), (None, DAY, "finished", 1)]
    assert _summary(mia, book) == ("reading", "2026-03-11", None)


def test_a_finish_older_than_the_latest_leaves_the_summary_alone(parent, mia):
    book = _book(reading_status="read", date_started="2026-05-01", date_finished="2026-05-02",
                 state_user=mia)
    _record(parent, book, [parent, mia])
    assert _reads(mia, book) == [("2026-05-01", "2026-05-02", "finished", 0),
                                 (None, DAY, "finished", 1)]
    assert _summary(mia, book) == ("read", "2026-05-01", "2026-05-02")


def test_a_private_book_an_owner_sees_is_recorded_for_their_reader(parent, mia):
    book = _book(visibility="private")
    _record(parent, book, [mia])
    assert _reads(mia, book) == [(None, DAY, "finished", 0)]
    assert _summary(mia, book) == ("read", None, DAY)


# --- half-done submissions --------------------------------------------------------


def test_a_write_that_fails_halfway_is_completed_by_the_same_key(parent, mia, book, monkeypatch):
    real = reading.record_finish

    def fails_for_the_parent(db, user_id, *args, **kwargs):
        read_id = real(db, user_id, *args, **kwargs)
        if user_id == parent:
            raise RuntimeError("disk full")
        return read_id

    monkeypatch.setattr(reading, "record_finish", fails_for_the_parent)
    with pytest.raises(RuntimeError):
        _record(parent, book, [parent, mia])
    assert (len(_reads(mia, book)), _reads(parent, book)) == (1, [])

    monkeypatch.setattr(reading, "record_finish", real)
    result = _record(parent, book, [parent, mia])
    assert (_ids(result.recorded), _ids(result.already)) == ([parent], [mia])
    assert _reads(mia, book) == _reads(parent, book) == [(None, DAY, "finished", 1)]


def _between(monkeypatch, person, act):
    """Run `act()` after the first check, just before `person`'s transaction."""
    real = finish_together._record_one

    def then(item_id, person_id, *args):
        if person_id == person:
            act()
        return real(item_id, person_id, *args)

    monkeypatch.setattr(finish_together, "_record_one", then)


@pytest.mark.parametrize("sql", [
    "DELETE FROM reader_guardians WHERE reader_id = ?",
    "DELETE FROM users WHERE id = ?",
])
def test_a_reader_lost_after_the_first_check_is_refused_under_the_lock(
        parent, mia, theo, book, monkeypatch, sql):
    _between(monkeypatch, theo, lambda: _run(sql, (theo,)))
    with pytest.raises(NotYours) as caught:
        _record(parent, book, [parent, mia, theo])
    assert _ids(caught.value.recorded) == [mia]
    assert _raw("SELECT user_id FROM user_reads") == [(mia,)]


def test_a_book_trashed_after_the_first_check_is_refused_under_the_lock(
        parent, mia, book, monkeypatch):
    def trash():
        with get_db() as db:
            item_write.trash_item(db, book)

    _between(monkeypatch, parent, trash)
    with pytest.raises(NoSuchBook) as caught:
        _record(parent, book, [parent, mia])
    assert _ids(caught.value.recorded) == [mia]
    assert _raw("SELECT user_id FROM user_reads") == [(mia,)]


@pytest.fixture
def owner():
    """Another owner, so that `parent` can leave the library."""
    return _create_user("ann", "password123", "Ann", "admin")["id"]


def _leave(user):
    """The real removal, which takes the person's guardian rows too."""
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        membership.remove_member(db, 1, user)


def test_a_person_removed_between_two_people_keeps_the_first(
        owner, parent, mia, theo, book, monkeypatch):
    """The membership row alone goes, so only the check of it can refuse."""
    _between(monkeypatch, theo, lambda: _run(
        "DELETE FROM household_members WHERE user_id = ?", (parent,)))
    with pytest.raises(NoSuchBook) as caught:
        _record(parent, book, [parent, mia, theo])
    assert _ids(caught.value.recorded) == [mia]
    assert _raw("SELECT user_id FROM user_reads") == [(mia,)]


def test_a_person_removed_before_the_first_check_is_not_told_about_readers(
        owner, parent, mia, book):
    """Their readers went with the membership, so without a check of it this
    would say that the people they can record for have changed."""
    _leave(parent)
    _refused(NoSuchBook, parent, book, [parent, mia])


def test_a_person_removed_between_the_two_first_reads_gets_the_same_answer(
        owner, parent, mia, book, monkeypatch):
    real = finish_together._people

    def then(db, actor_id):
        _leave(parent)
        return real(db, actor_id)

    monkeypatch.setattr(finish_together, "_people", then)
    _refused(NoSuchBook, parent, book, [parent, mia])


def test_a_key_saved_after_the_first_check_is_seen_under_the_lock(parent, mia, book, monkeypatch):
    real = finish_together._record_one
    _between(monkeypatch, parent, lambda: real(book, parent, parent, DAY, KEY, True))
    result = _record(parent, book, [parent, mia])
    assert (_ids(result.recorded), _ids(result.already)) == ([mia], [parent])
    assert len(_reads(parent, book)) == 1


# --- a deleted account ------------------------------------------------------------


@pytest.mark.parametrize("private", [False, True])
def test_a_person_deleted_before_the_first_check_is_gone(parent, mia, private):
    """Their guardian rows and membership went with them, so without a check
    of its own this would answer "not yours", or "not found" when private."""
    book = _book(visibility="private") if private else _book()
    _run("DELETE FROM users WHERE id = ?", (parent,))
    _refused_as_gone(parent, book, [mia])


def _refused_as_gone(user, book, people):
    with pytest.raises(UserGone) as caught:
        _record(user, book, people)
    assert caught.value.user_id == user
    assert _raw("SELECT * FROM user_reads") == []


def test_a_person_deleted_after_the_first_check_is_gone(parent, mia, book, monkeypatch):
    _between(monkeypatch, mia, lambda: _run("DELETE FROM users WHERE id = ?", (parent,)))
    _refused_as_gone(parent, book, [parent, mia])


# --- refused, with nothing written for anybody ------------------------------------


def test_another_adult_is_refused(parent, mia, book):
    other = _create_user("ann", "password123", "Ann", "editor")["id"]
    _refused(NotYours, parent, book, [parent, mia, other])
    _refused(NotYours, parent, book, [parent, mia, 9999])


def test_a_reader_no_longer_guarded_is_refused(parent, mia, theo, book):
    _run("DELETE FROM reader_guardians WHERE reader_id = ?", (theo,))
    _refused(NotYours, parent, book, [parent, mia, theo])


def test_another_librarys_reader_is_refused(parent, mia, book):
    """Even one the same person guards there."""
    _run("INSERT INTO households (id, name) VALUES (2, 'Second')")
    with household.household_scope(None), get_db() as db:
        _add_member(db, parent, household_id=2, role="owner")
    away = _create_reader("Ada", household_id=2, guardians=(parent,))
    _refused(NotYours, parent, book, [parent, mia, away])


def test_another_librarys_book_is_refused(parent, mia, book):
    _run("INSERT INTO households (id, name) VALUES (2, 'Second')")
    _run("UPDATE items SET household_id = 2 WHERE id = ?", (book,))
    _refused(NoSuchBook, parent, book, [parent, mia])


def test_a_trashed_missing_or_other_item_is_refused(parent, mia, book):
    with get_db() as db:
        item_write.trash_item(db, book)
    _refused(NoSuchBook, parent, book, [parent, mia])
    _refused(NoSuchBook, parent, 9999, [parent, mia])
    _refused(NoSuchBook, parent, _book(media_type="dvd"), [parent, mia])


def test_a_private_book_is_refused_to_a_viewer(parent):
    viewer = _create_user("vic", "password123", "Vic", "viewer")["id"]
    kid = _create_reader("Kit", guardians=(viewer,))
    _refused(NoSuchBook, viewer, _book(visibility="private"), [viewer, kid])
    # The same two people may record a book they can see.
    assert len(_record(viewer, _book(), [viewer, kid]).recorded) == 2


def test_the_first_check_alone_refuses_the_item(parent, mia):
    """The route asks it before it judges the form."""
    def check(item):
        with get_db() as db:
            return finish_together.check_item(db, item)

    private = _book(visibility="private")
    assert _as(parent, check, private) == parent
    assert _reading(mia, parent, check, private) == parent
    for item in (9999, _book(media_type="dvd")):
        with pytest.raises(NoSuchBook):
            _as(parent, check, item)


# --- the panel ----------------------------------------------------------------------


def test_the_panel_offers_the_person_and_their_only_reader_ticked(parent, mia, book):
    panel = _as(parent, _panel, book)
    assert panel["people"] == [
        {"id": parent, "name": "Olive", "me": True, "ticked": True},
        {"id": mia, "name": "Mia", "me": False, "ticked": True}]
    assert panel["today"] == date.today().isoformat()
    assert finish_together.is_key(panel["key"])
    assert _as(parent, _panel, book)["key"] != panel["key"]


def test_with_two_readers_only_the_person_starts_ticked(parent, mia, theo, book):
    people = _as(parent, _panel, book)["people"]
    assert [(p["id"], p["ticked"]) for p in people] == [
        (parent, True), (mia, False), (theo, False)]


def test_there_is_no_panel_without_a_reader_or_for_a_film(parent, mia, book):
    other = _create_user("ann", "password123", "Ann", "admin")["id"]
    assert _as(other, _panel, book) is None
    assert _as(None, _panel, book) is None
    assert _as(parent, _panel, _book(media_type="dvd")) is None
    assert _as(parent, _panel, _book(media_type="audiobook")) is not None


def test_the_reader_being_read_as_starts_ticked_too(parent, mia, theo, book):
    people = _reading(theo, parent, _panel, book)["people"]
    assert [(p["id"], p["ticked"]) for p in people] == [
        (parent, True), (mia, False), (theo, True)]


def test_reading_as_the_reader_changes_neither_the_panel_nor_the_result(parent, mia, book):
    mine, theirs = _as(parent, _panel, book), _reading(mia, parent, _panel, book)
    assert mine.pop("key") != theirs.pop("key")
    assert mine == theirs

    result = _reading(mia, parent, finish_together.record, book, [parent, mia], DAY,
                      together=True, key=KEY)
    assert _ids(result.recorded) == [mia, parent]
    for user in (parent, mia):
        assert _reads(user, book) == [(None, DAY, "finished", 1)]
        assert _summary(user, book) == ("read", None, DAY)


def test_reading_as_the_reader_sees_what_the_person_sees(parent, mia):
    book = _book(visibility="private")
    assert _reading(mia, parent, finish_together.record, book, [mia], DAY,
                    together=True, key=KEY).recorded


# --- the key ------------------------------------------------------------------------


@pytest.mark.parametrize("value, good", [
    (KEY, True), ("Az09_-" + "x" * 16, True), ("", False), ("k" * 21, False),
    ("k" * 23, False), ("k" * 21 + "\n", False), (KEY + "\n", False), ("k" * 21 + "é", False),
])
def test_the_shape_of_a_key(value, good):
    assert finish_together.is_key(value) is good


def test_a_new_key_has_that_shape():
    assert finish_together.is_key(finish_together.new_key())
