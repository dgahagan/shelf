"""One definition of "finished" (app/services/finishes.py): a finished read
with an end date, counted per read.

The status changes go through the toggle route, so each test sees the reads
the app itself writes. The stats page and the wrap-up are pinned in
tests/test_stats_dashboard.py, tests/test_wrapups.py and
tests/test_wrapup_route.py.
"""
import re
from datetime import date

import pytest

from app import household
from app.database import get_db
from app.services import finishes, shared_reads
from tests.conftest import _add_member, _create_reader, _insert_item
from tests.test_item_write import APP_DIR, REPO_ROOT, _normalised_source

YEAR = date.today().year
THIS_YEAR = f"{YEAR}-01-01"
LAST_YEAR = f"{YEAR - 1}-06-15"
# An excluded finish sits in a month of its own: `periods` is a set of months, so
# one in the control book's month could leak and change nothing.
OTHER_MONTH = f"{YEAR}-07-09"


def _toggle(client, item_id, status):
    resp = client.post(f"/api/items/{item_id}/reading-status", data={"status": status})
    assert resp.status_code == 200, resp.text


def _finished(db, ended, title="Finished", **kw):
    """A committed item whose one read finished on `ended`."""
    item_id = _insert_item(db, title=title, isbn=None, reading_status="read",
                           date_finished=ended, **kw)
    db.commit()
    return item_id


def _count(user_id, year=YEAR, household_id=1):
    """`books_in_year` as this reader sees it, on a connection of its own."""
    with household.household_scope(household_id), household.user_scope(user_id), get_db() as db:
        return finishes.books_in_year(db, year)


def _everything(user_id, household_id=1):
    """Every function's answer for `YEAR` and all time."""
    key = str(YEAR)
    with household.household_scope(household_id), household.user_scope(user_id), get_db() as db:
        return {
            "by_year": [tuple(r) for r in finishes.by_year(db)],
            "books_by_month": finishes.books_by_month(db, f"{key}-01", f"{key}-12"),
            "books_in_year": finishes.books_in_year(db, YEAR),
            "by_type": finishes.by_type(db, key),
            "item_count": finishes.item_count(db, key),
            "authors": [tuple(r) for r in finishes.authors(db, key)],
            "items": [r["title"] for r in finishes.items(db, key, 24)],
            "latest_month": finishes.latest_month(db, f"{key}-12"),
            "periods": finishes.periods(db),
        }


NOTHING = {
    "by_year": [], "books_by_month": {}, "books_in_year": 0, "by_type": {},
    "item_count": 0, "authors": [], "items": [], "latest_month": None, "periods": set(),
}

# What `_everything` answers for one book by Ann Leckie finished on THIS_YEAR.
ONE_BOOK = {
    "by_year": [(str(YEAR), "book", 1)], "books_by_month": {f"{YEAR}-01": 1},
    "books_in_year": 1, "by_type": {"book": 1}, "item_count": 1,
    "authors": [("Ann Leckie", 1)], "items": ["Control"],
    "latest_month": f"{YEAR}-01", "periods": {f"{YEAR}-01"},
}


# --- a count never goes down because the reader picked a book up again -------------------

def test_read_again_keeps_this_years_count(admin_client, admin_user, db):
    item_id = _finished(db, THIS_YEAR)
    _toggle(admin_client, item_id, "reading")
    assert _count(admin_user["id"]) == 1


def test_a_reread_finished_this_year_keeps_last_years_count(admin_client, admin_user, db):
    item_id = _finished(db, LAST_YEAR)
    _toggle(admin_client, item_id, "reading")
    _toggle(admin_client, item_id, "read")
    assert _count(admin_user["id"], YEAR - 1) == 1
    assert _count(admin_user["id"]) == 1


def test_two_finishes_in_one_year_count_twice(admin_client, admin_user, db):
    item_id = _finished(db, THIS_YEAR, authors="Ann Leckie")
    _toggle(admin_client, item_id, "reading")
    _toggle(admin_client, item_id, "read")
    seen = _everything(admin_user["id"])
    assert seen["books_in_year"] == 2
    assert seen["by_type"] == {"book": 2}
    assert seen["by_year"] == [(str(YEAR), "book", 2)]
    assert sum(seen["books_by_month"].values()) == 2
    # The item-level answers still hold it once.
    assert seen["item_count"] == 1
    assert seen["items"] == ["Finished"]
    assert seen["authors"] == [("Ann Leckie", 1)]


@pytest.mark.parametrize("status", ["want_to_read", "dnf", ""])
def test_moving_off_read_keeps_the_finished_read(admin_client, admin_user, db, status):
    """Closed reads are kept, so the count keeps them too. Deleting the read
    on the item page is how a reader corrects one."""
    item_id = _finished(db, THIS_YEAR)
    [finished_read] = [r[0] for r in db.execute(
        "SELECT id FROM user_reads WHERE item_id = ?", (item_id,))]

    _toggle(admin_client, item_id, status)
    assert _count(admin_user["id"]) == 1

    resp = admin_client.post(f"/api/items/{item_id}/reads/{finished_read}/delete")
    assert resp.status_code == 200
    assert _count(admin_user["id"]) == 0


# --- what never counts ------------------------------------------------------------------

def _dnf(client, db, admin, other):
    item_id = _insert_item(db, title="Stopped", isbn=None, authors="Ann Leckie")
    db.commit()
    _toggle(client, item_id, "reading")
    _toggle(client, item_id, "dnf")
    # It has an end date, so only the outcome keeps it out.
    assert tuple(db.execute("SELECT outcome, ended_at IS NOT NULL FROM user_reads "
                            "WHERE item_id = ?", (item_id,)).fetchone()) == ("dnf", 1)


def _open(client, db, admin, other):
    item_id = _insert_item(db, title="Open", isbn=None, authors="Ann Leckie")
    db.commit()
    _toggle(client, item_id, "reading")


def _undated(client, db, admin, other):
    _finished(db, None, title="Undated", authors="Ann Leckie")


def _trashed(client, db, admin, other):
    item_id = _finished(db, OTHER_MONTH, title="Trashed", authors="Ann Leckie")
    assert _count(admin) == 2
    assert client.delete(f"/api/items/{item_id}").status_code == 200


def _another_members(client, db, admin, other):
    _finished(db, OTHER_MONTH, title="Theirs", authors="Ann Leckie", state_user=other)
    assert _count(other) == 1


def _another_librarys(client, db, admin, other):
    db.execute("INSERT INTO households (id, name) VALUES (2, 'Second')")
    _add_member(db, admin, household_id=2)
    _finished(db, OTHER_MONTH, title="Elsewhere", authors="Ann Leckie",
              household_id=2, state_user=admin)
    assert _count(admin, household_id=2) == 1


@pytest.mark.parametrize("seed", [_dnf, _open, _undated, _trashed, _another_members,
                                  _another_librarys])
def test_never_counts(admin_client, admin_user, editor_user, db, seed):
    """Each function answers for the one control book and nothing else."""
    _finished(db, THIS_YEAR, title="Control", authors="Ann Leckie", state_user=admin_user["id"])
    seed(admin_client, db, admin_user["id"], editor_user["id"])
    assert _everything(admin_user["id"]) == ONE_BOOK


def test_no_reader_in_scope_counts_nothing(admin_user, db):
    _finished(db, THIS_YEAR, title="Control", authors="Ann Leckie")
    assert _everything(admin_user["id"]) == ONE_BOOK
    assert _everything(None) == NOTHING


# --- books, periods, dates ----------------------------------------------------------------

def test_a_film_is_in_by_year_and_not_in_the_books(admin_user, db):
    _finished(db, THIS_YEAR, media_type="dvd")
    seen = _everything(admin_user["id"])
    assert seen["by_year"] == [(str(YEAR), "dvd", 1)]
    assert seen["by_type"] == {"dvd": 1}
    assert seen["books_in_year"] == 0
    assert seen["books_by_month"] == {}


def test_a_period_key_matches_on_its_own_length(reader, db):
    for ended in ("2025-03-01", "2025-03-31", "2025-04-01", "2024-03-05", "2025"):
        _finished(db, ended)
    assert finishes.by_type(db, "2025-03") == {"book": 2}
    assert finishes.by_type(db, "2025") == {"book": 4}
    assert finishes.item_count(db, "2025-03") == 2
    assert finishes.item_count(db, "2025") == 4


def test_latest_month_skips_the_future_and_dates_with_no_real_month(reader, db):
    for ended in ("2025-03-01", "2026", "2026-00-15", "2026-11-01"):
        _finished(db, ended)
    assert finishes.latest_month(db, "2026-03") == "2025-03"
    # Raw prefixes: the future and a month that does not exist are still stored.
    assert finishes.periods(db) == {"2025-03", "2026", "2026-00", "2026-11"}
    _finished(db, " c. 1999")
    assert finishes.periods(db) == {"2025-03", "2026", "2026-00", "2026-11"}


# --- the closer look: re-reads, stops, ratings and lengths -----------------------------

def _read(db, item_id, ended, outcome="finished", user_id=None, shared=0):
    """A committed read of `item_id`. Reads are numbered in the order they are
    made, which is how the code breaks a same-day tie."""
    if user_id is None:
        user_id = db.execute("SELECT MIN(id) FROM users").fetchone()[0]
    read_id = db.execute(
        "INSERT INTO user_reads (user_id, item_id, ended_at, outcome, shared) "
        "VALUES (?, ?, ?, ?, ?) RETURNING id",
        (user_id, item_id, ended, outcome, shared)).fetchone()[0]
    db.commit()
    return read_id


def _book(db, title="Book", **kw):
    item_id = _insert_item(db, title=title, isbn=None, **kw)
    db.commit()
    return item_id


def _again(db, key, expected):
    """`again` equals `expected`, and never exceeds the finished count."""
    assert finishes.again(db, key) == expected
    assert finishes.again(db, key) <= sum(finishes.by_type(db, key).values())


def test_a_first_finish_is_not_again(reader, db):
    _read(db, _book(db), "2025-03-01")
    _again(db, "2025", 0)


def test_a_second_finish_counts_in_the_later_year_only(reader, db):
    item = _book(db)
    _read(db, item, "2024-05-01")
    _read(db, item, "2025-05-01")
    _again(db, "2025", 1)
    _again(db, "2025-05", 1)
    _again(db, "2024", 0)


def test_two_and_three_finishes_in_one_period(reader, db):
    item = _book(db)
    _read(db, item, "2025-02-01")
    _read(db, item, "2025-03-01")
    _again(db, "2025", 1)
    _read(db, item, "2025-04-01")
    _again(db, "2025", 2)
    _again(db, "2025-03", 1)
    _again(db, "2025-02", 0)


def test_two_finishes_on_one_day_count_once(reader, db):
    item = _book(db)
    _read(db, item, "2025-02-01")
    _read(db, item, "2025-02-01")
    _again(db, "2025-02", 1)


def test_an_undated_finish_makes_the_dated_one_again(reader, db):
    item = _book(db)
    _read(db, item, None)
    _read(db, item, "2025-02-01")
    _again(db, "2025", 1)


@pytest.mark.parametrize("ends", [("2025-01-10", "2025"), ("2025", "2025-01-10")])
def test_a_year_only_finish_does_not_make_a_dated_one_again(reader, db, ends):
    """Nothing says which came first, so January makes no claim. The year does:
    the book was finished twice in it."""
    item = _book(db)
    for ended in ends:
        _read(db, item, ended)
    _again(db, "2025-01", 0)
    _again(db, "2025", 1)


def test_a_year_only_finish_in_an_earlier_year_does(reader, db):
    item = _book(db)
    _read(db, item, "2025-01-10")
    _read(db, item, "2024")
    _again(db, "2025-01", 1)


def test_an_earlier_stop_or_another_members_finish_is_not_a_re_read(reader, editor_user, db):
    stopped_item = _book(db, "Stopped")
    _read(db, stopped_item, "2024-01-01", outcome="dnf")
    _read(db, stopped_item, "2025-01-01")
    shared = _book(db, "Shared")
    _read(db, shared, "2024-01-01", user_id=editor_user["id"])
    _read(db, shared, "2025-01-01")
    _again(db, "2025", 0)


def test_stopped_counts_dated_stops_in_the_period(reader, db):
    item = _book(db)
    _read(db, item, "2025-03-10", outcome="dnf")
    _read(db, item, "2025-07-01", outcome="dnf")
    _read(db, _book(db, "Elsewhere"), "2024-03-10", outcome="dnf")
    _read(db, _book(db, "Undated"), None, outcome="dnf")
    _read(db, _book(db, "Done"), "2025-03-12")
    assert finishes.stopped(db, "2025") == 2
    assert finishes.stopped(db, "2025-03") == 1
    assert finishes.stopped(db, "2024") == 1
    assert finishes.stopped(db, "2023") == 0


def test_an_item_stopped_and_then_finished_is_one_of_each(reader, db):
    item = _book(db)
    _read(db, item, "2025-03-01", outcome="dnf")
    _read(db, item, "2025-04-01")
    assert finishes.stopped(db, "2025") == 1
    assert finishes.item_count(db, "2025") == 1
    assert finishes.by_type(db, "2025") == {"book": 1}


def test_stopped_periods(reader, db):
    assert finishes.stopped_periods(db) == set()
    _read(db, _book(db, "Undated"), None, outcome="dnf")
    _read(db, _book(db, "Done"), "2020-01-01")
    assert finishes.stopped_periods(db) == set()
    _read(db, _book(db, "Late"), "2024-06-01", outcome="dnf")
    _read(db, _book(db, "Early"), "2023-02-01", outcome="dnf")
    _read(db, _book(db, "Twin"), "2023-02-20", outcome="dnf")
    _read(db, _book(db, "Odd"), "n.d.", outcome="dnf")
    assert finishes.stopped_periods(db) == {"2024-06", "2023-02"}


def _titles(rows):
    return [(r["title"], r["rating"]) for r in rows]


def test_rated_takes_four_stars_and_up(reader, db):
    for title, rating in (("Seven", 7), ("Eight", 8)):
        _read(db, _book(db, title, rating=rating), "2025-03-01")
    assert _titles(finishes.rated(db, "2025", 8, 3)) == [("Eight", 8)]
    assert _titles(finishes.rated(db, "2025", 7, 3)) == [("Eight", 8), ("Seven", 7)]


def test_rated_orders_by_rating_then_latest_finish_and_caps(reader, db):
    for title, rating, ended in (("A", 9, "2025-01-01"), ("B", 10, "2025-01-01"),
                                 ("C", 9, "2025-05-01"), ("D", 8, "2025-06-01")):
        _read(db, _book(db, title, rating=rating), ended)
    assert _titles(finishes.rated(db, "2025", 8, 4)) == [
        ("B", 10), ("C", 9), ("A", 9), ("D", 8)]
    assert _titles(finishes.rated(db, "2025", 8, 2)) == [("B", 10), ("C", 9)]


def test_rated_holds_an_item_once_and_leaves_out_what_does_not_fit(reader, db):
    twice = _book(db, "Twice", rating=9)
    _read(db, twice, "2025-01-01")
    _read(db, twice, "2025-02-01")
    _read(db, _book(db, "Unrated"), "2025-01-01")
    _book(db, "Unfinished", rating=10)
    _read(db, _book(db, "Stopped", rating=10), "2025-01-01", outcome="dnf")
    _read(db, _book(db, "Last year", rating=10), "2024-01-01")
    _read(db, _book(db, "Film", rating=8, media_type="dvd"), "2025-01-01")
    assert _titles(finishes.rated(db, "2025", 8, 5)) == [("Twice", 9), ("Film", 8)]


def _extremes(db, key="2025"):
    seen = finishes.page_extremes(db, key)
    return None if seen is None else tuple((r["title"], r["page_count"]) for r in seen)


def test_page_extremes_names_the_longest_and_the_shortest(reader, db):
    for title, pages in (("Mid", 300), ("Long", 900), ("Short", 120)):
        _read(db, _book(db, title, page_count=pages), "2025-03-01")
    assert _extremes(db) == (("Long", 900), ("Short", 120))
    assert _extremes(db, "2025-04") is None


def test_page_extremes_needs_two_different_lengths(reader, db):
    _read(db, _book(db, "One", page_count=300), "2025-03-01")
    assert _extremes(db) is None
    _read(db, _book(db, "Same", page_count=300), "2025-03-02")
    assert _extremes(db) is None


def test_page_extremes_ignores_what_has_no_usable_length(reader, db):
    _read(db, _book(db, "Real", page_count=300), "2025-03-01")
    for title, pages, media in (("Null", None, "book"), ("Zero", 0, "book"),
                                ("Comic", 20, "comic"), ("Manga", 4000, "manga"),
                                ("Audio", 5, "audiobook")):
        _read(db, _book(db, title, page_count=pages, media_type=media), "2025-03-01")
    assert _extremes(db) is None
    _read(db, _book(db, "Ebook", page_count=500, media_type="ebook"), "2025-03-01")
    assert _extremes(db) == (("Ebook", 500), ("Real", 300))


def test_page_extremes_breaks_a_tie_by_latest_finish(reader, db):
    _read(db, _book(db, "Old long", page_count=900), "2025-01-01")
    _read(db, _book(db, "New long", page_count=900), "2025-06-01")
    _read(db, _book(db, "Old short", page_count=100), "2025-02-01")
    _read(db, _book(db, "New short", page_count=100), "2025-05-01")
    assert _extremes(db) == (("New long", 900), ("New short", 100))


def test_the_closer_look_with_no_reader_answers_empty(reader, db):
    item = _book(db, rating=9, page_count=200)
    _read(db, item, "2025-01-01", outcome="dnf")
    _read(db, item, "2025-02-01")
    _read(db, item, "2025-03-01")
    household.current_user.set(None)
    with household.user_scope(None), get_db() as bare:
        assert finishes.again(bare, "2025") == 0
        assert finishes.stopped(bare, "2025") == 0
        assert finishes.rated(bare, "2025", 8, 3) == []
        assert finishes.page_extremes(bare, "2025") is None
        assert finishes.stopped_periods(bare) == set()


# What a reader may see is all that the four functions answer from. Each case
# returns whom the foreign item answers for, and a step that hides it again.

KEY = str(YEAR)


def _closer(user_id, household_id=1):
    with household.household_scope(household_id), household.user_scope(user_id), get_db() as db:
        extremes = finishes.page_extremes(db, KEY)
        return {
            "again": finishes.again(db, KEY),
            "stopped": finishes.stopped(db, KEY),
            "rated": _titles(finishes.rated(db, KEY, 8, 3)),
            "extremes": None if extremes is None else tuple(r["title"] for r in extremes),
            "periods": finishes.periods(db),
            "stopped_periods": finishes.stopped_periods(db),
        }


def _foreign(db, user_id, household_id=1):
    """An item with the best rating, the longest book, two finishes and a stop
    in the period, all by `user_id`."""
    item = _insert_item(db, title="Foreign", isbn=None, rating=10, page_count=9999,
                        household_id=household_id, state_user=user_id)
    _read(db, item, f"{YEAR}-02-01", user_id=user_id)
    _read(db, item, f"{YEAR}-03-01", user_id=user_id)
    _read(db, item, f"{YEAR}-04-01", outcome="dnf", user_id=user_id)
    return item


def _trashed_item(db, viewer, editor):
    item = _foreign(db, viewer)
    return viewer, 1, lambda: db.execute(
        "UPDATE items SET deleted_at = datetime('now') WHERE id = ?", (item,))


def _companion(db, user_id, household_id=1):
    """A short book, so that the foreign one can be the longest of two."""
    item = _insert_item(db, title="Companion", isbn=None, page_count=50,
                        household_id=household_id)
    _read(db, item, f"{YEAR}-05-01", user_id=user_id)


def _members_item(db, viewer, editor):
    _foreign(db, editor)
    _companion(db, editor)
    return editor, 1, lambda: None


def _other_librarys_item(db, viewer, editor):
    db.execute("INSERT INTO households (id, name) VALUES (2, 'Second')")
    _add_member(db, viewer, household_id=2, role="viewer")
    _foreign(db, viewer, household_id=2)
    _companion(db, viewer, household_id=2)
    return viewer, 2, lambda: None


def _private_item(db, viewer, editor):
    item = _foreign(db, viewer)
    return viewer, 1, lambda: db.execute(
        "UPDATE items SET visibility = 'private' WHERE id = ?", (item,))


@pytest.mark.parametrize("seed", [_trashed_item, _members_item, _other_librarys_item,
                                  _private_item])
def test_the_closer_look_answers_only_from_what_the_reader_may_see(
        viewer_user, editor_user, db, seed):
    viewer = viewer_user["id"]
    for title, pages, rating, ended in (("Control short", 100, 8, f"{YEAR}-01-10"),
                                        ("Control long", 300, 9, f"{YEAR}-01-20")):
        item = _insert_item(db, title=title, isbn=None, page_count=pages, rating=rating,
                            state_user=viewer)
        _read(db, item, ended, user_id=viewer)
    _read(db, item, f"{YEAR}-01-25", user_id=viewer)
    _read(db, item, f"{YEAR}-01-26", outcome="dnf", user_id=viewer)
    control = _closer(viewer)
    assert control == {"again": 1, "stopped": 1,
                       "rated": [("Control long", 9), ("Control short", 8)],
                       "extremes": ("Control long", "Control short"),
                       "periods": {f"{YEAR}-01"}, "stopped_periods": {f"{YEAR}-01"}}

    whom, library, hide = seed(db, viewer, editor_user["id"])
    db.commit()
    # The foreign item answers for someone who may see it.
    seen = _closer(whom, library)
    assert ("Foreign", 10) in seen["rated"]
    assert seen["stopped"] >= 1 and seen["again"] >= 1
    assert seen["extremes"][0] == "Foreign"
    assert {f"{YEAR}-02", f"{YEAR}-03"} <= seen["periods"]
    assert f"{YEAR}-04" in seen["stopped_periods"]

    hide()
    db.commit()
    assert _closer(viewer) == control


# --- a shared read counts only for a reader who counts them ---------------------------------

def _all_answers(user_id):
    """Every function that counts finishes, under one reader."""
    closer = _closer(user_id)
    return _everything(user_id) | {k: closer[k] for k in ("again", "rated", "extremes")}


def _seed_shared(db, user_id):
    """Two ordinary finishes in January, and one shared finish in July of a book
    that is longer, better rated and by someone else."""
    for title, pages, rating in (("Short", 100, 8), ("Long", 300, 9)):
        item = _insert_item(db, title=title, isbn=None, authors="Ann Leckie",
                            page_count=pages, rating=rating, state_user=user_id)
        _read(db, item, THIS_YEAR, user_id=user_id)
    item = _insert_item(db, title="Together", isbn=None, authors="Julia Donaldson",
                        page_count=900, rating=10, state_user=user_id)
    _read(db, item, OTHER_MONTH, user_id=user_id, shared=1)


WITHOUT_SHARED = {
    "by_year": [(KEY, "book", 2)], "books_by_month": {f"{KEY}-01": 2},
    "books_in_year": 2, "by_type": {"book": 2}, "item_count": 2,
    "authors": [("Ann Leckie", 2)], "items": ["Long", "Short"],
    "latest_month": f"{KEY}-01", "periods": {f"{KEY}-01"}, "again": 0,
    "rated": [("Long", 9), ("Short", 8)], "extremes": ("Long", "Short"),
}
WITH_SHARED = {
    "by_year": [(KEY, "book", 3)], "books_by_month": {f"{KEY}-01": 2, f"{KEY}-07": 1},
    "books_in_year": 3, "by_type": {"book": 3}, "item_count": 3,
    "authors": [("Ann Leckie", 2), ("Julia Donaldson", 1)],
    "items": ["Together", "Long", "Short"],
    "latest_month": f"{KEY}-07", "periods": {f"{KEY}-01", f"{KEY}-07"}, "again": 0,
    "rated": [("Together", 10), ("Long", 9), ("Short", 8)], "extremes": ("Together", "Short"),
}


def _choose(user_id, on):
    with household.household_scope(1), household.user_scope(user_id), get_db() as db:
        shared_reads.set_counts(db, on)


def test_an_adults_shared_read_is_left_out_of_every_count(editor_user, db):
    _seed_shared(db, editor_user["id"])
    assert _all_answers(editor_user["id"]) == WITHOUT_SHARED
    _choose(editor_user["id"], True)
    assert _all_answers(editor_user["id"]) == WITH_SHARED


def test_a_managed_readers_shared_read_is_in_every_count(editor_user, db):
    child = _create_reader("Mia", guardians=(editor_user["id"],))
    _seed_shared(db, child)
    assert _all_answers(child) == WITH_SHARED
    _choose(child, False)
    assert _all_answers(child) == WITHOUT_SHARED


def test_an_uncounted_shared_read_is_not_the_earlier_one(reader, db):
    item = _book(db)
    _read(db, item, "2024-05-01", shared=1)
    _read(db, item, "2025-05-01")
    _again(db, "2025", 0)
    shared_reads.set_counts(db, True)
    db.commit()
    _again(db, "2025", 1)


# --- the predicate is spelled once ------------------------------------------------------------

# A quote may carry a backslash: in a single-quoted Python string it is escaped.
_PREDICATE = re.compile(
    r"\breading_status\s*=\s*\\?'read\\?'|\boutcome\s*=\s*\\?'finished\\?'", re.I)

# Compared by path, never by file name (G88). database.py holds migration 119,
# which copies summaries into reads once and calls no service.
_MAY_SPELL_IT = {"app/services/finishes.py", "app/database.py"}


def _spellings(app_dir, root):
    return sorted(
        str(path.relative_to(root)) for path in app_dir.rglob("*.py")
        if str(path.relative_to(root)) not in _MAY_SPELL_IT
        and _PREDICATE.search(_normalised_source(path)[0])
    )


def test_only_finishes_spells_the_predicate():
    assert _PREDICATE.search(_normalised_source(APP_DIR / "services" / "finishes.py")[0])
    assert _spellings(APP_DIR, REPO_ROOT) == []


@pytest.mark.parametrize("name, source", [
    ("app/routers/finishes.py", "SQL = \"WHERE outcome = 'finished'\"\n"),
    ("app/routers/stats.py", "SQL = (\n    \"WHERE i.reading_status \"\n    \"= 'read'\"\n)\n"),
    ("app/routers/stats.py", "SQL = 'WHERE outcome = \\'finished\\''\n"),
])
def test_the_pin_sees_a_namesake_a_split_and_an_escaped_literal(tmp_path, name, source):
    path = tmp_path / name
    path.parent.mkdir(parents=True)
    path.write_text(source)
    assert _spellings(tmp_path / "app", tmp_path) == [name]


def test_a_month_precise_finish_counts_in_its_month_and_its_year(reader, db):
    # A read Hardcover ended "2024-05" has month precision (Hardcover reads, § 3).
    _read(db, _book(db), "2024-05")
    assert finishes.by_type(db, "2024-05") == {"book": 1}
    assert finishes.by_type(db, "2024") == {"book": 1}
    assert finishes.by_type(db, "2024-06") == {}
    assert finishes.books_by_month(db, "2024-01", "2024-12") == {"2024-05": 1}
    assert finishes.books_in_year(db, 2024) == 1


def test_a_year_precise_finish_counts_in_its_year_and_in_no_month(reader, db):
    _read(db, _book(db), "2024")
    assert finishes.by_type(db, "2024") == {"book": 1}
    assert finishes.books_in_year(db, 2024) == 1
    for month in range(1, 13):
        assert finishes.by_type(db, f"2024-{month:02d}") == {}
