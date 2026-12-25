"""Hardcover's reads brought in by both pulls (Hardcover sync v2, T6).

The scheduled sync (`hardcover.sync_reading_statuses`) and Import library
(`routers.hardcover._import_single_book_metadata`) merge an entry's reads
before they write its summary (design § 3; plan R2-R5, R11), so the status
hook makes no extra read. Every Hardcover call is faked: `get_user_id` (which
`bind_account` calls) and `get_user_books`. No test makes a request. Each pin
marked *Mutation* was broken by hand and went red.
"""

import asyncio
from contextlib import contextmanager
from unittest.mock import AsyncMock

import pytest

from app import household
from app.database import get_db
from app.routers import hardcover as hc_router
from app.services import finishes, provider_result, reading
from app.services import hardcover as hc
from tests.conftest import _create_user, _insert_item, hardcover_bound


@pytest.fixture
def me():
    return _create_user("puller", "password123", "Puller", "editor")["id"]


@contextmanager
def _as(user_id):
    with household.household_scope(1), household.user_scope(user_id), get_db() as db:
        yield db


def _item(user_id, title="Book", bid=1, with_read=True, **state):
    """A committed book linked to Hardcover book `bid`; `state` is the
    reader's summary, with the read behind it unless `with_read=False`."""
    with get_db() as db:
        item_id = _insert_item(db, title=title, isbn=None, hardcover_book_id=bid,
                               state_user=user_id, with_read=with_read, **state)
        db.commit()
    return item_id


def _seed_read(user_id, item_id, started=None, ended=None, outcome="finished", hc_id=None):
    """A raw read, committed. A test seed, not an app write."""
    with get_db() as db:
        read_id = db.execute(
            "INSERT INTO user_reads (user_id, item_id, started_at, ended_at, outcome, "
            "hardcover_read_id) VALUES (?, ?, ?, ?, ?, ?) RETURNING id",
            (user_id, item_id, started, ended, outcome, hc_id)).fetchone()[0]
        db.commit()
    return read_id


def _reads(user_id, item_id):
    """(started_at, ended_at, outcome, hardcover_read_id) per read, oldest id first."""
    with get_db() as db:
        return [tuple(r) for r in db.execute(
            "SELECT started_at, ended_at, outcome, hardcover_read_id FROM user_reads "
            "WHERE user_id = ? AND item_id = ? ORDER BY id", (user_id, item_id))]


def _summary(user_id, item_id):
    with get_db() as db:
        row = db.execute(
            "SELECT reading_status, date_started, date_finished FROM user_item_state "
            "WHERE user_id = ? AND item_id = ?", (user_id, item_id)).fetchone()
    return tuple(row) if row else (None, None, None)


def _all_state():
    """Every read row and every summary row, every column."""
    with get_db() as db:
        return ([tuple(r) for r in db.execute("SELECT * FROM user_reads ORDER BY id")],
                [tuple(r) for r in db.execute(
                    "SELECT * FROM user_item_state ORDER BY user_id, item_id")])


def _r(hc_id, finished=None, started=None, precision=None):
    return {"id": hc_id, "started_at": started, "finished_at": finished, "precision": precision}


def _book(status, reads, bid=1, **extra):
    book = {"hardcover_book_id": bid, "reading_status": status, "rating": None, **extra}
    if reads is not _ABSENT:
        book["reads"] = reads
    return book


_ABSENT = object()


def _sync(monkeypatch, user_id, books):
    monkeypatch.setattr(hc, "get_user_id", AsyncMock(return_value=1))
    monkeypatch.setattr(hc, "get_user_books",
                        books if callable(books) else AsyncMock(return_value=books))
    with household.household_scope(1), household.user_scope(user_id):
        return asyncio.run(hc.sync_reading_statuses("token"))


# --- the scheduled sync --------------------------------------------------------------

THREE_FINISHED = [_r(1, "2020-03-02", "2020-02-01"), _r(2, "2022-07-09"),
                  _r(3, "2024-05-17", "2024-05-01")]
TWO_FINISHED_THEN_STOPPED = [_r(1, "2020-03-02", "2020-02-01"), _r(2, "2022-07-09"),
                             _r(3, None, "2024-05-01")]


@pytest.mark.parametrize("status, remote, expected_reads, expected_summary", [
    ("read", THREE_FINISHED,
     [("2020-02-01", "2020-03-02", "finished", 1), (None, "2022-07-09", "finished", 2),
      ("2024-05-01", "2024-05-17", "finished", 3)],
     ("read", "2024-05-01", "2024-05-17")),
    ("dnf", TWO_FINISHED_THEN_STOPPED,
     [("2020-02-01", "2020-03-02", "finished", 1), (None, "2022-07-09", "finished", 2),
      ("2024-05-01", None, "dnf", 3)],
     ("dnf", "2024-05-01", None)),
], ids=["read", "dnf"])
def test_three_remote_reads_are_three_reads_and_a_second_sync_writes_nothing(
        me, monkeypatch, status, remote, expected_reads, expected_summary):
    """*Mutation:* writing the status before the merge reds the `dnf` case
    on a fourth read (the hook's closed `dnf` read). The `read` case reds
    too, but only on row order: R2's undated-read adoption absorbs the hook's
    read and the read set is the same (G108), so `dnf` is the pin."""
    item = _item(me)
    result = _sync(monkeypatch, me, [_book(status, remote)])
    assert result == {"updated": 1, "unchanged": 0, "total": 1}
    assert _reads(me, item) == expected_reads
    assert _summary(me, item) == expected_summary

    # Age the stamp, so a second write would show even within one second.
    with get_db() as db:
        db.execute("UPDATE user_item_state SET updated_at = '2000-01-01 00:00:00'")
        db.commit()
    before = _all_state()
    again = _sync(monkeypatch, me, [_book(status, remote)])
    assert again == {"updated": 0, "unchanged": 1, "total": 1}
    assert _all_state() == before


def test_a_readers_changed_date_survives_and_a_missing_start_is_filled(me, monkeypatch):
    item = _item(me, with_read=False, reading_status="read", date_finished="2024-05-20")
    # A linked read whose end the reader corrected, with no start.
    _seed_read(me, item, started=None, ended="2024-05-20", hc_id=9)
    result = _sync(monkeypatch, me, [_book("read", [_r(9, "2024-05-17", "2024-05-01")])])
    assert _reads(me, item) == [("2024-05-01", "2024-05-20", "finished", 9)]
    assert _summary(me, item) == ("read", "2024-05-01", "2024-05-20")
    assert result["updated"] == 1


def test_paused_to_read_closes_the_open_read_with_the_remote_date(me, monkeypatch):
    """R3. *Mutation:* dropping pass 3's adoption leaves the open read beside
    an inserted finish; the status write then closes it as a second read."""
    item = _item(me, reading_status="paused", date_started="2024-05-01")
    assert _reads(me, item) == [("2024-05-01", None, None, None)]
    _sync(monkeypatch, me, [_book("read", [_r(5, "2024-06-02", "2024-04-28")])])
    assert _reads(me, item) == [("2024-05-01", "2024-06-02", "finished", 5)]
    assert _summary(me, item) == ("read", "2024-05-01", "2024-06-02")


def test_an_undated_finished_read_and_three_remote_reads_are_three_reads(me, monkeypatch):
    """R2: the read today's status hook made is adopted by the newest finish."""
    item = _item(me, reading_status="read")
    assert _reads(me, item) == [(None, None, "finished", None)]
    _sync(monkeypatch, me, [_book("read", THREE_FINISHED)])
    assert sorted(_reads(me, item), key=lambda r: r[3]) == [
        ("2020-02-01", "2020-03-02", "finished", 1), (None, "2022-07-09", "finished", 2),
        ("2024-05-01", "2024-05-17", "finished", 3)]
    assert _summary(me, item) == ("read", "2024-05-01", "2024-05-17")


@pytest.mark.parametrize("reads", [_ABSENT, None, []], ids=["absent", "none", "empty"])
def test_no_reads_data_is_todays_path(me, monkeypatch, reads):
    """G87: a stub's dict has no `reads` key. The status write runs as before
    this plan, and its hook closes the open read with no end and no link."""
    item = _item(me, reading_status="reading", date_started="2024-05-01")
    result = _sync(monkeypatch, me, [_book("read", reads)])
    assert result == {"updated": 1, "unchanged": 0, "total": 1}
    assert _reads(me, item) == [("2024-05-01", None, "finished", None)]
    assert _summary(me, item) == ("read", "2024-05-01", None)


def test_a_linked_item_with_no_remote_entry_is_todays_path(me, monkeypatch):
    item = _item(me, reading_status="reading", date_started="2024-05-01")
    result = _sync(monkeypatch, me, [_book("read", [_r(1, "2024-06-01")], bid=99)])
    assert result == {"updated": 0, "unchanged": 1, "total": 1}
    assert _reads(me, item) == [("2024-05-01", None, None, None)]


def test_a_binding_that_moves_during_the_fetch_writes_nothing(me, monkeypatch):
    """Another run binds another account while this one reads its library: the
    status, the rating and the reads it brings back are that old account's.
    *Mutation:* without the check under the lock, all three are written."""
    item = _item(me, reading_status="reading", date_started="2024-05-01")
    before = _all_state()

    async def books_then_rebind(token, hc_id, client=None):
        hardcover_bound(me, hc_id=99)
        return [_book("read", [_r(5, "2024-06-02")], rating=4.0)]

    result = _sync(monkeypatch, me, books_then_rebind)
    assert result == {"updated": 0, "unchanged": 0, "total": 0,
                      "error": "Hardcover account changed during the sync",
                      "account_changed": True}
    assert _all_state() == before
    assert _reads(me, item) == [("2024-05-01", None, None, None)]


def test_no_reader_in_scope_is_an_error_and_no_request(me, monkeypatch):
    get_id, get_books = AsyncMock(return_value=1), AsyncMock(return_value=[])
    monkeypatch.setattr(hc, "get_user_id", get_id)
    monkeypatch.setattr(hc, "get_user_books", get_books)
    monkeypatch.setattr(hc, "_graphql_outcome", AsyncMock())
    with household.household_scope(1), household.user_scope(None):
        result = asyncio.run(hc.sync_reading_statuses("token"))
    assert result == {"updated": 0, "unchanged": 0, "total": 0, "error": "No reader in scope"}
    get_id.assert_not_awaited()
    get_books.assert_not_awaited()
    hc._graphql_outcome.assert_not_awaited()


def test_an_open_reread_beside_an_old_finish_is_closed_not_left_open(me, monkeypatch):
    """Shelf shows a re-read in progress; Hardcover has only the old finish
    and says Read. The projection would say `read` beside the open read, so
    `remote_projection` answers None and the status write's hook closes the
    open read, as today's sync does. *Mutation:* dropping that guard in
    `remote_projection` leaves the open read open."""
    item = _item(me, reading_status="reading", date_started="2024-05-01")
    _seed_read(me, item, ended="2020-01-01")
    _sync(monkeypatch, me, [_book("read", [_r(7, "2020-01-01", "2019-12-01")])])
    reads = _reads(me, item)
    assert [r for r in reads if r[2] is None] == []
    assert sorted(reads, key=lambda r: r[0]) == [
        ("2019-12-01", "2020-01-01", "finished", 7),
        ("2024-05-01", None, "finished", None),
    ]
    assert _summary(me, item) == ("read", "2024-05-01", None)

    with get_db() as db:
        db.execute("UPDATE user_item_state SET updated_at = '2000-01-01 00:00:00'")
        db.commit()
    before = _all_state()
    again = _sync(monkeypatch, me, [_book("read", [_r(7, "2020-01-01", "2019-12-01")])])
    assert again["updated"] == 0
    assert _all_state() == before


@pytest.mark.parametrize("editions", [
    [], [{"id": 7, "isbn_13": None, "isbn_10": "0441013597", "pages": 412}],
], ids=["no edition", "an ISBN-10 edition"])
def test_a_sync_does_not_use_the_editions(me, monkeypatch, editions):
    """Through the client's own parsing: the status, the read and the rating
    arrive, and the item's ISBN and details stay as they are."""
    item = _item(me, bid=3)
    reply = {"user_books": [{
        "id": 11, "book_id": 3, "status_id": 3, "rating": 4.0, "edition_id": None,
        "user_book_reads": [{"id": 1, "started_at": "2024-05-01", "finished_at": "2024-05-17",
                             "finished_at_precision": None}],
        "book": {"id": 3, "title": "Dune", "editions": editions}}]}
    monkeypatch.setattr(hc, "_graphql_outcome",
                        AsyncMock(return_value=provider_result.found("hardcover", reply)))

    result = _sync(monkeypatch, me, hc.get_user_books)

    assert result == {"updated": 1, "unchanged": 0, "total": 1}
    assert _reads(me, item) == [("2024-05-01", "2024-05-17", "finished", 1)]
    assert _summary(me, item) == ("read", "2024-05-01", "2024-05-17")
    with get_db() as db:
        assert tuple(db.execute(
            "SELECT isbn, isbn10, page_count, publisher, hardcover_edition_id "
            "FROM items WHERE id = ?", (item,)).fetchone()) == (None,) * 5
        assert db.execute("SELECT rating FROM user_item_state WHERE item_id = ?",
                          (item,)).fetchone()[0] == 8


# --- Import library ------------------------------------------------------------------

def _import(user_id, book, overwrite):
    with household.household_scope(1), household.user_scope(user_id):
        return hc_router._import_single_book_metadata(
            {"title": "Book", **book}, overwrite=overwrite, title_index={},
            **hardcover_bound(user_id))


@pytest.mark.parametrize("overwrite", [False, True])
def test_import_brings_reads_onto_an_existing_book_and_keeps_a_present_date(me, overwrite):
    item = _item(me, reading_status="read", date_started="2024-05-03",
                 date_finished="2024-05-17")
    result, _ = _import(me, _book("read", [_r(1, "2020-01-01"),
                                           _r(2, "2024-05-17", "2024-05-01")]), overwrite)
    assert result == "updated"
    assert _reads(me, item) == [("2024-05-03", "2024-05-17", "finished", 2),
                                (None, "2020-01-01", "finished", 1)]
    assert _summary(me, item) == ("read", "2024-05-03", "2024-05-17")


def test_import_without_overwrite_keeps_shelfs_status_as_the_target(me):
    """Fill rule: Shelf's `reading` is the target, so the remote finish is
    inserted and the open read stays open."""
    item = _item(me, reading_status="reading", date_started="2024-05-01")
    result, _ = _import(me, _book("read", [_r(1, "2020-01-01")]), False)
    assert result == "updated"
    assert _reads(me, item) == [("2024-05-01", None, None, None),
                                (None, "2020-01-01", "finished", 1)]
    assert _summary(me, item) == ("reading", "2024-05-01", None)


def test_import_with_overwrite_takes_the_books_status(me):
    item = _item(me, reading_status="reading", date_started="2024-05-01")
    _import(me, _book("read", [_r(1, "2024-06-01", "2024-04-30")]), True)
    assert _reads(me, item) == [("2024-05-01", "2024-06-01", "finished", 1)]
    assert _summary(me, item) == ("read", "2024-05-01", "2024-06-01")


@pytest.mark.parametrize("overwrite", [False, True])
@pytest.mark.parametrize("status, remote, expected", [
    ("read", [_r(1, "2020-01-01"), _r(2, "2022-07-09")],
     [(None, "2020-01-01", "finished", 1), (None, "2022-07-09", "finished", 2)]),
    ("dnf", [_r(1, "2020-01-01"), _r(2, None, "2024-05-01")],
     [(None, "2020-01-01", "finished", 1), ("2024-05-01", None, "dnf", 2)]),
], ids=["read", "dnf"])
def test_a_new_book_with_two_reads_gets_two_reads(me, overwrite, status, remote, expected):
    """R5: inserted without a status, merged, then projected. *Mutation:*
    inserted with its status, the hook's `dnf` read is a third read. Under
    `read` the case reds only on row order: R2's undated-read adoption
    absorbs the hook's read (G108), so `dnf` is the pin."""
    result, _ = _import(me, _book(status, remote, isbn="9780000000101"), overwrite)
    assert result == "added"
    with get_db() as db:
        item = db.execute("SELECT id FROM items WHERE hardcover_book_id = 1").fetchone()["id"]
    assert _reads(me, item) == expected
    assert _summary(me, item)[0] == status


def test_import_not_bound_raises_and_writes_nothing(me, monkeypatch):
    item = _item(me, reading_status="reading", date_started="2024-05-01")
    before = _all_state()
    monkeypatch.setattr(hc, "ids_still_bound", lambda db, uid, hc_id: False)
    with pytest.raises(hc_router.AccountChanged):
        _import(me, _book("read", [_r(1, "2024-06-01")], rating=4.0), True)
    assert _all_state() == before
    assert _reads(me, item) == [("2024-05-01", None, None, None)]


@pytest.mark.parametrize("overwrite", [False, True])
@pytest.mark.parametrize("state", [{}, {"reading_status": "want_to_read"}], ids=["none", "want"])
def test_import_writes_no_reader_state_to_a_retyped_disc(me, overwrite, state):
    """codex-B5: the scheduled sync's book-family rule. A disc that keeps a
    Hardcover work id takes no reads, status or rating from Import; its
    metadata merge still runs, so it reports as any matched item does.
    *Mutation:* dropping the media-type check installs the read, the Read
    summary and the rating on the disc."""
    item = _item(me, media_type="dvd", **state)
    before = _summary(me, item)
    result, _ = _import(me, _book("read", [_r(71, "2024-06-02", "2024-05-01")], rating=4.0),
                        overwrite)
    assert result == "updated"  # the Hardcover ids are always rewritten
    assert _reads(me, item) == []
    assert _summary(me, item) == before
    with get_db() as db:
        assert db.execute("SELECT rating FROM user_item_state WHERE item_id = ? "
                          "AND rating IS NOT NULL", (item,)).fetchone() is None


# --- a month-precise finish ----------------------------------------------------------

def test_a_month_precise_finish_is_kept_at_its_month_and_counts_in_may(me, monkeypatch):
    item = _item(me)
    _sync(monkeypatch, me, [_book("read", [_r(1, "2024-05-30", precision=2)])])
    with _as(me) as db:
        history = reading.history(db, item)
        assert [(r["ended_at"], r["outcome"]) for r in history["reads"]] == [
            ("2024-05", "finished")]
        assert history["years"] == ["2024"]
        assert finishes.books_by_month(db, "2024-05", "2024-05") == {"2024-05": 1}
    assert _summary(me, item) == ("read", None, "2024-05")


def test_an_exact_day_and_a_month_keep_two_finishes_across_two_syncs(me, monkeypatch):
    """Pass 1 adopts the day before the month, through the scheduled sync.
    *Mutation:* id order leaves three finishes after both syncs."""
    item = _item(me, with_read=False, reading_status="read", date_finished="2024-05-20")
    _seed_read(me, item, ended="2024-05-10")
    _seed_read(me, item, ended="2024-05-20")
    remote = [_r(1, "2024-05-01", precision=2), _r(2, "2024-05-10")]
    assert _sync(monkeypatch, me, [_book("read", remote)]) == {
        "updated": 1, "unchanged": 0, "total": 1}
    again = _sync(monkeypatch, me, [_book("read", remote)])
    assert again == {"updated": 0, "unchanged": 1, "total": 1}
    assert _reads(me, item) == [(None, "2024-05-10", "finished", 2),
                                (None, "2024-05-20", "finished", 1)]
    with _as(me) as db:
        assert finishes.books_in_year(db, 2024) == 2


# --- a remote finish of a read stored as an inferred DNF (codex-B1) -------------------

def test_a_remote_finish_completes_the_dnf_a_fill_only_import_inferred(me, monkeypatch):
    """Import (Overwrite off, Shelf at Want to Read) stores Hardcover's
    unfinished read as a `dnf` with no end. When Hardcover later finishes
    that read, the sync makes the same row finished with the remote end and
    keeps its start; a second sync writes nothing. *Mutation:* advancing only
    an open linked read leaves the false DNF beside an undated finish."""
    item = _item(me, reading_status="want_to_read")
    result, _ = _import(me, _book("reading", [_r(71, started="2024-05-01")]), False)
    assert result == "updated"
    assert _reads(me, item) == [("2024-05-01", None, "dnf", 71)]

    finished = [_book("read", [_r(71, "2024-06-02", "2024-04-30")])]
    assert _sync(monkeypatch, me, finished) == {"updated": 1, "unchanged": 0, "total": 1}
    assert _reads(me, item) == [("2024-05-01", "2024-06-02", "finished", 71)]
    assert _summary(me, item) == ("read", "2024-05-01", "2024-06-02")
    with _as(me) as db:
        assert finishes.books_in_year(db, 2024) == 1

    with get_db() as db:
        db.execute("UPDATE user_item_state SET updated_at = '2000-01-01 00:00:00'")
        db.commit()
    before = _all_state()
    assert _sync(monkeypatch, me, finished) == {"updated": 0, "unchanged": 1, "total": 1}
    assert _all_state() == before


def test_a_month_precise_remote_finish_completes_the_inferred_dnf_at_its_month(me, monkeypatch):
    item = _item(me, with_read=False)
    _seed_read(me, item, started="2024-05-01", outcome="dnf", hc_id=71)
    _sync(monkeypatch, me, [_book("read", [_r(71, "2024-06-15", precision=2)])])
    assert _reads(me, item) == [("2024-05-01", "2024-06", "finished", 71)]


def test_a_readers_dnf_with_a_stop_day_is_never_overwritten(me, monkeypatch):
    """Fill, never overwrite: a linked `dnf` read with an end is the
    reader's stop day, so a remote finish of the same id leaves it."""
    item = _item(me, with_read=False, reading_status="dnf", date_started="2024-05-01")
    _seed_read(me, item, started="2024-05-01", ended="2024-05-20", outcome="dnf", hc_id=71)
    _sync(monkeypatch, me, [_book("dnf", [_r(71, "2024-06-02", "2024-04-30")])])
    assert _reads(me, item) == [("2024-05-01", "2024-05-20", "dnf", 71)]
