"""Hardcover's reads merged into a reader's reads (Hardcover sync v2, T2).

`reading.merge_remote_reads` and its neighbours, called directly on the
caller's connection, as the pull will call them (T6). The rules are the
design's § 3 and § 4, with the impl plan's R2 (four adoption passes, the
undated read taken by the newest finish), R3 (a remote finish closes the open
read) and R4 (`remote_projection` projects the latest read that fits the
target status). Each pin marked *Mutation* was broken by hand and went red.
"""

from contextlib import contextmanager

import pytest

from app import household, live_user
from app.database import get_db
from app.services import finishes, item_write, reading
from tests.conftest import _create_user, _insert_item


@pytest.fixture
def users():
    a = _create_user("alice", "password123", "Alice", "editor")["id"]
    b = _create_user("bob", "password123", "Bob", "editor")["id"]
    return a, b


@contextmanager
def _as(user_id):
    with household.household_scope(1), household.user_scope(user_id), get_db() as db:
        yield db


def _item(title="Book", **state):
    """A committed item with no reads; `state` (with `state_user`) is a raw
    `user_item_state` seed."""
    with household.household_scope(None), get_db() as db:
        item_id = _insert_item(db, title=title, isbn=None, with_read=False, **state)
        db.commit()
    return item_id


def _seed_read(user_id, item_id, started=None, ended=None, outcome="finished", hc=None):
    """A raw read, committed. A test seed, not an app write."""
    with household.household_scope(None), get_db() as db:
        return db.execute(
            "INSERT INTO user_reads (user_id, item_id, started_at, ended_at, outcome, "
            "hardcover_read_id) VALUES (?, ?, ?, ?, ?, ?) RETURNING id",
            (user_id, item_id, started, ended, outcome, hc)).fetchone()[0]


def _reads(user_id, item_id):
    """(started_at, ended_at, outcome, hardcover_read_id) per read, oldest id first."""
    with household.household_scope(None), get_db() as db:
        return [tuple(r) for r in db.execute(
            "SELECT started_at, ended_at, outcome, hardcover_read_id FROM user_reads "
            "WHERE user_id = ? AND item_id = ? ORDER BY id", (user_id, item_id))]


def _all_state():
    with household.household_scope(None), get_db() as db:
        return ([tuple(r) for r in db.execute("SELECT * FROM user_reads ORDER BY id")],
                [tuple(r) for r in db.execute(
                    "SELECT * FROM user_item_state ORDER BY user_id, item_id")])


def _merge(user_id, item_id, remote, status):
    with _as(user_id) as db:
        return reading.merge_remote_reads(db, user_id, item_id, remote, status=status)


def _projection(user_id, item_id, status):
    with _as(user_id) as db:
        return reading.remote_projection(db, user_id, item_id, status)


def _r(hc_id, finished=None, started=None, precision=None):
    return {"id": hc_id, "started_at": started, "finished_at": finished,
            "precision": precision}


# --- remote_date -----------------------------------------------------------------

class TestRemoteDate:

    @pytest.mark.parametrize("precision, expected", [
        (1, "2024-05-17"), (None, "2024-05-17"), (2, "2024-05"), (3, "2024"),
        (9, "2024-05-17"),
    ])
    def test_precision(self, precision, expected):
        assert reading.remote_date("2024-05-17", precision) == expected

    @pytest.mark.parametrize("value", [
        None, "2024-05-17T10:00:00Z", "2024-05-17 10:00:00", "soon", "", "2024-05",
        20240517,
    ])
    def test_anything_but_a_day_is_none(self, value):
        assert reading.remote_date(value, 1) is None


# --- inserts and idempotence -------------------------------------------------------

def test_three_finished_reads_are_three_closed_reads(users):
    a, _ = users
    item = _item()
    remote = [_r(1, "2020-03-02", "2020-02-01"), _r(2, "2022-07-09"),
              _r(3, "2024-05-17", "2024-05-01")]
    assert _merge(a, item, remote, "read") is True
    assert _reads(a, item) == [
        ("2020-02-01", "2020-03-02", "finished", 1),
        (None, "2022-07-09", "finished", 2),
        ("2024-05-01", "2024-05-17", "finished", 3),
    ]
    assert _projection(a, item, "read") == {
        "reading_status": "read", "date_started": "2024-05-01", "date_finished": "2024-05-17"}


def test_a_read_without_an_int_id_is_skipped(users):
    a, _ = users
    item = _item()
    assert _merge(a, item, [_r("7", "2024-05-17"), _r(None, "2024-05-17"),
                            _r(True, "2024-05-17")], "read") is False
    assert _reads(a, item) == []


def test_merging_twice_writes_nothing_the_second_time(users):
    """*Mutation:* dropping the "already linked" skip (every remote read
    pending) reds this: the second run stores a held id again."""
    a, _ = users
    item = _item(rating=8, state_user=a)
    remote = [_r(1, "2020-03-02", "2020-02-01"), _r(2, None, "2021-01-01"),
              _r(3, "2024-05", precision=2)]
    assert _merge(a, item, remote, "reading") is True
    was = _all_state()
    assert _merge(a, item, remote, "reading") is False
    assert _all_state() == was


# --- linked reads (codex-R2) -------------------------------------------------------

def test_a_linked_reads_own_dates_are_kept_and_missing_ones_filled(users):
    a, _ = users
    item = _item()
    _seed_read(a, item, started=None, ended="2024-05-20", hc=3)
    assert _merge(a, item, [_r(3, "2024-05-17", "2024-05-01")], "read") is True
    assert _reads(a, item) == [("2024-05-01", "2024-05-20", "finished", 3)]
    assert _merge(a, item, [_r(3, "2024-05-17", "2024-04-01")], "read") is False
    assert _reads(a, item) == [("2024-05-01", "2024-05-20", "finished", 3)]


def test_a_linked_open_read_closes_when_its_remote_read_finished(users):
    """*Mutation:* skipping linked reads entirely leaves the read open."""
    a, _ = users
    item = _item()
    _seed_read(a, item, started="2024-05-01", outcome=None, hc=4)
    assert _merge(a, item, [_r(4, "2024-06-02", "2024-04-30")], "read") is True
    assert _reads(a, item) == [("2024-05-01", "2024-06-02", "finished", 4)]
    was = _all_state()
    assert _merge(a, item, [_r(4, "2024-06-02", "2024-04-30")], "read") is False
    assert _all_state() == was


def test_a_linked_closed_read_is_never_reopened(users):
    a, _ = users
    item = _item()
    _seed_read(a, item, started="2024-05-01", ended="2024-06-02", hc=4)
    assert _merge(a, item, [_r(4, None, "2024-05-01")], "reading") is False
    assert _reads(a, item) == [("2024-05-01", "2024-06-02", "finished", 4)]


# --- the projection (R4, codex-R4) -------------------------------------------------

def test_a_read_target_projects_the_finish_not_a_later_unfinished_read(users):
    """codex-R4. The undated `dnf` read sorts first by `LATEST_ORDER`; the
    projection names the 2023 finish, and writing it back makes no read.
    *Mutation:* projecting the latest read overall reds this."""
    a, _ = users
    item = _item()
    remote = [_r(1, "2023-04-10", "2023-03-01"), _r(2, None, "2024-01-05")]
    assert _merge(a, item, remote, "read") is True
    assert _reads(a, item) == [
        ("2023-03-01", "2023-04-10", "finished", 1),
        ("2024-01-05", None, "dnf", 2),
    ]
    projection = _projection(a, item, "read")
    assert projection == {"reading_status": "read", "date_started": "2023-03-01",
                          "date_finished": "2023-04-10"}
    with _as(a) as db, reading.writing_back():
        item_write.update_item_fields(db, item, projection)
    assert len(_reads(a, item)) == 2
    assert _projection(a, item, "read") is None


def test_projection_is_none_for_no_fitting_read_and_non_projecting_status(users):
    a, _ = users
    item = _item()
    _merge(a, item, [_r(1, None, "2024-01-05")], "want_to_read")
    assert _projection(a, item, "read") is None
    assert _projection(a, item, "want_to_read") is None
    assert _projection(a, item, None) is None
    assert _projection(a, item, "dnf") == {"reading_status": "dnf",
                                           "date_started": "2024-01-05"}


def test_projection_of_an_open_read_keeps_paused(users):
    a, _ = users
    item = _item()
    _merge(a, item, [_r(1, None, "2024-01-05")], "paused")
    assert _reads(a, item) == [("2024-01-05", None, None, 1)]
    assert _projection(a, item, "paused") == {
        "reading_status": "paused", "date_started": "2024-01-05", "date_finished": None}


# --- adoption (R2, R3) ---------------------------------------------------------------

def test_adoption_by_exact_day(users):
    a, _ = users
    item = _item()
    _seed_read(a, item, started="2024-05-01", ended="2024-05-17")
    assert _merge(a, item, [_r(9, "2024-05-17", "2024-04-01")], "read") is True
    assert _reads(a, item) == [("2024-05-01", "2024-05-17", "finished", 9)]


def test_adoption_by_month_keeps_shelfs_day(users):
    a, _ = users
    item = _item()
    _seed_read(a, item, ended="2024-05-17")
    _merge(a, item, [_r(9, "2024-05-30", "2024-05-02", precision=2)], "read")
    assert _reads(a, item) == [("2024-05-02", "2024-05-17", "finished", 9)]


@pytest.mark.parametrize("month_first", [True, False], ids=["month-first", "day-first"])
def test_an_exact_day_is_adopted_before_a_month_can_take_it(users, month_first):
    """Pass 1 adopts days before months, whatever the remote ids. *Mutation:*
    walking pass 1 in id order lets the month (id 1) take May 10, and the day
    is inserted as a third finish that counts in 2024."""
    a, _ = users
    item = _item()
    _seed_read(a, item, ended="2024-05-10")
    _seed_read(a, item, ended="2024-05-20")
    month_id, day_id = (1, 2) if month_first else (2, 1)
    remote = [_r(month_id, "2024-05-01", precision=2), _r(day_id, "2024-05-10")]
    assert _merge(a, item, remote, "read") is True
    assert _reads(a, item) == [(None, "2024-05-10", "finished", day_id),
                               (None, "2024-05-20", "finished", month_id)]
    with _as(a) as db:
        assert finishes.books_in_year(db, 2024) == 2
    before = _all_state()
    assert _merge(a, item, remote, "read") is False
    assert _all_state() == before


def test_a_year_a_month_and_a_day_each_take_their_own_finish(users):
    """*Mutation:* id order lets the year take May 10 and the month May 20,
    and the day becomes a fourth finish."""
    a, _ = users
    item = _item()
    _seed_read(a, item, ended="2024-05-10")
    _seed_read(a, item, ended="2024-05-20")
    _seed_read(a, item, ended="2024-11-03")
    remote = [_r(1, "2024-01-01", precision=3), _r(2, "2024-05-01", precision=2),
              _r(3, "2024-05-10")]
    _merge(a, item, remote, "read")
    assert _reads(a, item) == [(None, "2024-05-10", "finished", 3),
                               (None, "2024-05-20", "finished", 2),
                               (None, "2024-11-03", "finished", 1)]
    with _as(a) as db:
        assert finishes.books_in_year(db, 2024) == 3
    assert _merge(a, item, remote, "read") is False


def test_two_reads_on_the_same_day_link_one_to_one(users):
    a, _ = users
    item = _item()
    _seed_read(a, item, ended="2024-05-10")
    _seed_read(a, item, ended="2024-05-10")
    remote = [_r(7, "2024-05-10"), _r(8, "2024-05-10")]
    _merge(a, item, remote, "read")
    assert _reads(a, item) == [(None, "2024-05-10", "finished", 7),
                               (None, "2024-05-10", "finished", 8)]
    assert _merge(a, item, remote, "read") is False


def test_a_different_day_is_not_adopted(users):
    a, _ = users
    item = _item()
    _seed_read(a, item, ended="2024-05-18")
    _merge(a, item, [_r(9, "2024-05-17")], "read")
    assert _reads(a, item) == [(None, "2024-05-18", "finished", None),
                               (None, "2024-05-17", "finished", 9)]


def test_an_undated_read_is_adopted_by_the_newest_finish(users):
    """R2: the undated read the status hook made is almost always the newest.
    *Mutation:* adopting in remote order gives it the 2020 finish."""
    a, _ = users
    item = _item()
    _seed_read(a, item)
    _merge(a, item, [_r(10, "2020-01-01"), _r(11, "2024-05-17")], "read")
    assert _reads(a, item) == [(None, "2024-05-17", "finished", 11),
                               (None, "2020-01-01", "finished", 10)]


def test_an_adopted_reads_missing_start_is_filled_and_a_present_one_kept(users):
    a, _ = users
    item = _item()
    _seed_read(a, item, started=None, ended="2020-01-01")
    _seed_read(a, item, started="2024-05-03", ended="2024-05-17")
    _merge(a, item, [_r(1, "2020-01-01", "2019-12-01"), _r(2, "2024-05-17", "2024-05-01")],
           "read")
    assert _reads(a, item) == [("2019-12-01", "2020-01-01", "finished", 1),
                               ("2024-05-03", "2024-05-17", "finished", 2)]


def test_r3_a_remote_finish_closes_the_open_read(users):
    a, _ = users
    item = _item(reading_status="reading", date_started="2024-05-01", state_user=a)
    with household.household_scope(None), get_db() as db:
        reading.fit_to_summary(db, a, item)
    assert _reads(a, item) == [("2024-05-01", None, None, None)]
    _merge(a, item, [_r(5, "2024-06-02", "2024-04-28")], "read")
    assert _reads(a, item) == [("2024-05-01", "2024-06-02", "finished", 5)]
    assert _projection(a, item, "read") == {
        "reading_status": "read", "date_started": "2024-05-01", "date_finished": "2024-06-02"}


def test_r3_a_dnf_target_closes_the_open_read_with_no_end(users):
    a, _ = users
    item = _item()
    _seed_read(a, item, started="2024-05-01", outcome=None)
    _merge(a, item, [_r(5, None, "2024-04-28")], "dnf")
    assert _reads(a, item) == [("2024-05-01", None, "dnf", 5)]


def test_an_unfinished_latest_read_adopts_the_open_read_under_reading(users):
    a, _ = users
    item = _item()
    _seed_read(a, item, started=None, outcome=None)
    _merge(a, item, [_r(1, "2020-01-01"), _r(2, None, "2024-05-01")], "reading")
    assert _reads(a, item) == [("2024-05-01", None, None, 2),
                               (None, "2020-01-01", "finished", 1)]


def test_an_unfinished_read_under_want_to_read_is_a_dnf_with_no_end(users):
    a, _ = users
    item = _item()
    _merge(a, item, [_r(2, None, "2024-05-01")], "want_to_read")
    assert _reads(a, item) == [("2024-05-01", None, "dnf", 2)]


def test_an_unfinished_latest_read_with_an_open_read_held_is_a_dnf(users):
    """The user's open read is linked to another remote read, so the latest
    unfinished remote read cannot be the open read (one open read per item)."""
    a, _ = users
    item = _item()
    _seed_read(a, item, started="2023-01-01", outcome=None, hc=1)
    _merge(a, item, [_r(1, None, "2023-01-01"), _r(2, None, "2024-05-01")], "reading")
    assert _reads(a, item) == [("2023-01-01", None, None, 1),
                               ("2024-05-01", None, "dnf", 2)]


# --- the per-user unique index -------------------------------------------------------

def test_an_id_held_by_another_items_read_is_not_stored_twice(users):
    a, _ = users
    other, item = _item("Other"), _item()
    _seed_read(a, other, ended="2024-05-17", hc=5)
    was = _reads(a, other)
    assert _merge(a, item, [_r(5, "2024-05-17", "2024-05-01")], "read") is False
    assert _reads(a, item) == []
    assert _reads(a, other) == was


def test_the_same_id_for_another_user_is_no_collision(users):
    a, b = users
    item = _item()
    _seed_read(b, item, ended="2024-05-17", hc=5)
    assert _merge(a, item, [_r(5, "2024-05-17")], "read") is True
    assert _reads(a, item) == [(None, "2024-05-17", "finished", 5)]


# --- the push's helpers ---------------------------------------------------------------

def test_summary_read_link(users):
    a, _ = users
    item = _item(reading_status="read", date_started="2024-05-01",
                 date_finished="2024-05-17", state_user=a)
    with _as(a) as db:
        assert reading.summary_read_link(db, a, item) is None
    read = _seed_read(a, item, started="2024-05-01", ended="2024-05-17", hc=7)
    with _as(a) as db:
        assert reading.summary_read_link(db, a, item) == {
            "id": read, "started_at": "2024-05-01", "ended_at": "2024-05-17",
            "hardcover_read_id": 7, "shared": False}
    with get_db() as db:
        db.execute("UPDATE user_reads SET shared = 1 WHERE id = ?", (read,))
    with _as(a) as db:
        assert reading.summary_read_link(db, a, item)["shared"] is True


class TestLinkHardcoverRead:

    def test_links_an_unlinked_read(self, users):
        a, _ = users
        item = _item()
        read = _seed_read(a, item, ended="2024-05-17")
        with _as(a) as db:
            assert reading.link_hardcover_read(db, a, read, 7) is True
        assert _reads(a, item) == [(None, "2024-05-17", "finished", 7)]

    def test_refuses_another_users_read(self, users):
        a, b = users
        item = _item()
        read = _seed_read(b, item, ended="2024-05-17")
        with _as(a) as db:
            assert reading.link_hardcover_read(db, a, read, 7) is False
        assert _reads(b, item) == [(None, "2024-05-17", "finished", None)]

    def test_refuses_an_already_linked_read(self, users):
        a, _ = users
        item = _item()
        read = _seed_read(a, item, ended="2024-05-17", hc=6)
        with _as(a) as db:
            assert reading.link_hardcover_read(db, a, read, 7) is False
        assert _reads(a, item) == [(None, "2024-05-17", "finished", 6)]

    def test_refuses_an_id_held_elsewhere(self, users):
        a, _ = users
        other, item = _item("Other"), _item()
        _seed_read(a, other, ended="2020-01-01", hc=7)
        read = _seed_read(a, item, ended="2024-05-17")
        with _as(a) as db:
            assert reading.link_hardcover_read(db, a, read, 7) is False
        assert _reads(a, item) == [(None, "2024-05-17", "finished", None)]


def test_clear_hardcover_read_ids_in_every_household_and_no_other_user(users):
    a, b = users
    with household.household_scope(None), get_db() as db:
        db.execute("INSERT INTO households (id, name) VALUES (2, 'Second')")
        one = _insert_item(db, title="One", isbn=None, household_id=1)
        two = _insert_item(db, title="Two", isbn=None, household_id=2)
    _seed_read(a, one, ended="2024-05-17", hc=1)
    _seed_read(a, two, ended="2024-05-18", hc=2)
    _seed_read(a, two, ended="2024-05-19")
    _seed_read(b, one, ended="2024-05-17", hc=1)
    with _as(a) as db:
        assert reading.clear_hardcover_read_ids(db, a) == 2
    assert [r[3] for r in _reads(a, one) + _reads(a, two)] == [None, None, None]
    assert _reads(b, one) == [(None, "2024-05-17", "finished", 1)]


def test_a_user_deleted_mid_call_is_refused_and_nothing_written(users):
    """G209. *Mutation:* dropping `require_live_user` reds this (a foreign
    key error on the insert instead of `UserGone`)."""
    _, b = users
    item = _item()
    with household.household_scope(None), get_db() as db:
        db.execute("DELETE FROM users WHERE id = ?", (b,))
    with household.household_scope(1), get_db() as db:
        with pytest.raises(live_user.UserGone):
            reading.merge_remote_reads(db, b, item, [_r(1, "2024-05-17")], status="read")
    assert _all_state()[0] == []


# --- a finish in the future ----------------------------------------------------

@pytest.mark.parametrize("status, expected", [
    ("read", [("2024-05-01", None, "finished", 7)]),
    ("reading", [("2024-05-01", None, None, 7)]),
    ("dnf", [("2024-05-01", None, "dnf", 7)]),
])
@pytest.mark.parametrize("precision", [1, 3])
def test_a_finish_in_the_future_comes_in_without_its_date(users, status, expected, precision):
    a, _ = users
    item = _item()
    remote = [_r(7, "2099-05-17", "2024-05-01", precision)]
    assert _merge(a, item, remote, status) is True
    assert _reads(a, item) == expected
    assert _merge(a, item, remote, status) is False


def test_an_earlier_read_with_a_finish_in_the_future_stays_finished(users):
    a, _ = users
    item = _item()
    _merge(a, item, [_r(1, "2099-05-17"), _r(2, None, "2024-06-01")], "reading")
    assert _reads(a, item) == [(None, None, "finished", 1), ("2024-06-01", None, None, 2)]


def test_a_finish_in_the_future_closes_the_open_read_and_keeps_a_good_date(users):
    a, _ = users
    item, other = _item(), _item("Other")
    _seed_read(a, item, started="2024-05-01", outcome=None)
    _merge(a, item, [_r(3, "2099-05-17")], "read")
    assert _reads(a, item) == [("2024-05-01", None, "finished", 3)]
    _seed_read(a, other, ended="2024-05-20", hc=4)
    assert _merge(a, other, [_r(4, "2099-05-17")], "read") is False
    assert _reads(a, other) == [(None, "2024-05-20", "finished", 4)]
