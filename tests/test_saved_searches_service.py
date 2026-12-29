"""`app/services/saved_searches.py` and the `saved_searches_live` view.

Every call enters its scopes *around* `get_db()`, because the scope is fixed
when the connection opens (G174), and every seed is committed before the
first read (G48).
"""

from contextlib import contextmanager
from urllib.parse import parse_qs, unquote

import pytest
from starlette.datastructures import QueryParams

from app import browse_filters, household, live_user
from app.auth import TOKEN_VERSION_HIGH_WATER
from app.database import get_db
from app.services import browse_query, membership, saved_searches
from app.services.saved_searches import Result
from tests.conftest import _add_member, _create_user


@pytest.fixture
def world():
    """Ann and Bob are both in libraries 1 and 2."""
    ann = _create_user("ann", "password123", "Ann", "viewer")["id"]
    bob = _create_user("bob", "password123", "Bob", "admin")["id"]
    with household.household_scope(None), get_db() as db:
        db.execute("INSERT INTO households (id, name) VALUES (2, 'Second')")
        for user in (ann, bob):
            _add_member(db, user, household_id=2, role="viewer")
    return {"ann": ann, "bob": bob}


@contextmanager
def _as(user_id, household_id=1):
    with household.household_scope(household_id), household.user_scope(user_id), \
            get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        yield db


def _values(query="q=moon"):
    return browse_query.read_values(QueryParams(query))


def _save(user_id, name, household_id=1, query="q=moon"):
    with _as(user_id, household_id) as db:
        return saved_searches.save(db, name, _values(query))


def _names(user_id, household_id=1):
    with _as(user_id, household_id) as db:
        return [r["name"] for r in saved_searches.panel(db)["rows"]]


def _physical():
    with household.household_scope(None), get_db() as db:
        return [tuple(r) for r in db.execute(
            "SELECT household_id, user_id, name, query FROM saved_searches ORDER BY id")]


# --- the view -----------------------------------------------------------------


def test_the_view_shows_a_reader_their_own_rows_in_this_library_only(world):
    with household.household_scope(None), get_db() as db:
        for hid, who in ((1, "ann"), (1, "bob"), (2, "ann"), (2, "bob")):
            db.execute(
                "INSERT INTO saved_searches (household_id, user_id, name, query) "
                "VALUES (?, ?, ?, 'q=a')", (hid, world[who], f"{who}{hid}"))
    other = _create_user("carol", "password123", "Carol", "admin")["id"]

    def read(household_id, user_id):
        with household.household_scope(household_id), household.user_scope(user_id), \
                get_db() as db:
            return [r[0] for r in db.execute("SELECT name FROM saved_searches_live")]

    assert len(_physical()) == 4
    for hid in (1, 2):
        for who in ("ann", "bob"):
            assert read(hid, world[who]) == [f"{who}{hid}"]
    assert read(1, other) == []
    assert read(3, world["ann"]) == []
    assert read(1, None) == []
    assert read(None, world["ann"]) == []
    assert read(None, None) == []


# --- canonical_query ------------------------------------------------------------


@pytest.mark.parametrize("params", [
    [("q", "a+b & c#d 100% \"quoted\" it's")],
    [("media_types_filter", "book"), ("media_types_filter", "dvd"), ("q", "moon")],
    [("sort", "title_asc")],
    [("tag", "sci-fi & more"), ("location_filter", "7"), ("sort", "rating")],
])
def test_a_canonical_query_reads_back_to_the_same_values(params):
    values = browse_query.read_values(QueryParams(params))
    assert browse_filters.type_selection_error(values) is None
    query = saved_searches.canonical_query(values)
    again = browse_filters.values_from(QueryParams(query))
    assert again == values
    for name, value in params:
        assert value in again[name]


def test_several_types_are_kept():
    values = browse_query.read_values(
        QueryParams([("media_types_filter", "book"), ("media_types_filter", "dvd")]))
    stored = parse_qs(saved_searches.canonical_query(values))["media_types_filter"]
    assert set(stored[0].split(",")) == {"book", "dvd"}


@pytest.mark.parametrize("query", ["q=moon", "q=moon&sort=newest", "q=moon&sort=invented"])
def test_the_default_sort_is_written(query):
    assert saved_searches.canonical_query(_values(query)) == "q=moon&sort=newest"


def test_another_sort_is_written_once():
    assert saved_searches.canonical_query(_values("q=moon&sort=oldest")) == "q=moon&sort=oldest"


def test_the_series_sort_is_kept():
    assert saved_searches.canonical_query(_values("q=moon&sort=series")) == "q=moon&sort=series"


def test_what_is_not_a_filter_is_never_stored():
    stored = saved_searches.canonical_query(
        _values("q=moon&view=list&all_libraries=1&page=3&invented=x"))
    assert stored == "q=moon&sort=newest"


@pytest.mark.parametrize("query", ["", "sort=newest", "sort=invented", "view=list&page=2"])
def test_nothing_chosen_is_nothing_to_save(world, query):
    assert saved_searches.canonical_query(_values(query)) is None
    assert _save(world["ann"], "Bedtime", query=query) == Result(saved_searches.NOTHING_TO_SAVE)
    assert _physical() == []


# --- save -------------------------------------------------------------------------


def test_save_stores_the_clean_name_and_the_query(world):
    result = _save(world["ann"], "  Bedtime \n  books ", query="q=moon&sort=oldest")
    assert result.outcome == saved_searches.SAVED
    assert _physical() == [(1, world["ann"], "Bedtime books", "q=moon&sort=oldest")]
    with _as(world["ann"]) as db:
        assert saved_searches.panel(db) == {
            "household_id": 1,
            "rows": [{"id": result.id, "name": "Bedtime books", "query": "q=moon&sort=oldest"}],
        }


def test_the_panel_is_in_name_order_whatever_the_case(world):
    for name in ("cds", "Bedtime", "audio"):
        _save(world["ann"], name)
    assert _names(world["ann"]) == ["audio", "Bedtime", "cds"]


def test_a_name_is_taken_without_case_by_this_reader_in_this_library(world):
    ann, bob = world["ann"], world["bob"]
    assert _save(ann, "Bedtime").outcome == saved_searches.SAVED
    assert _save(ann, " bedtime ", query="q=other") == Result(saved_searches.NAME_TAKEN)
    assert _save(ann, "bedtime", household_id=2).outcome == saved_searches.SAVED
    assert _save(bob, "bedtime").outcome == saved_searches.SAVED
    assert [(h, u, n) for h, u, n, _ in _physical()] == [
        (1, ann, "Bedtime"), (2, ann, "bedtime"), (1, bob, "bedtime")]


def test_name_refusals(world):
    ann = world["ann"]
    assert _save(ann, " \t ") == Result(saved_searches.NAME_EMPTY)
    assert _save(ann, "x" * 61) == Result(saved_searches.NAME_TOO_LONG)
    assert _physical() == []
    # The limit is on the clean name.
    assert _save(ann, " " + "x" * 60 + " ").outcome == saved_searches.SAVED


def test_the_refusals_come_in_one_order(world):
    """Each call is wrong in every later way too."""
    ann = world["ann"]
    _save(ann, "Taken")
    long = "q=" + "\U0001F600" * 200
    assert _save(ann, "", query="").outcome == saved_searches.NAME_EMPTY
    assert _save(ann, "x" * 61, query="").outcome == saved_searches.NAME_TOO_LONG
    assert _save(ann, "taken", query="").outcome == saved_searches.NOTHING_TO_SAVE
    assert _save(ann, "taken", query=long).outcome == saved_searches.QUERY_TOO_LONG


def test_a_query_too_long_once_encoded_is_refused(world):
    values = _values("q=" + "\U0001F600" * 200)
    query = saved_searches.canonical_query(values)
    assert len(unquote(query)) < saved_searches.MAX_QUERY < len(query)
    with _as(world["ann"]) as db:
        assert saved_searches.save(db, "Faces", values) == Result(saved_searches.QUERY_TOO_LONG)
    assert _physical() == []


def test_the_fifty_first_save_is_refused_per_reader_and_library(world):
    ann = world["ann"]
    with _as(ann) as db:
        for n in range(50):
            assert saved_searches.save(db, f"S{n}", _values()).outcome == saved_searches.SAVED
    assert _save(ann, "One more") == Result(saved_searches.FULL)
    assert _save(ann, "s1") == Result(saved_searches.NAME_TAKEN)
    assert len(_physical()) == 50
    assert _save(ann, "One more", household_id=2).outcome == saved_searches.SAVED
    assert _save(world["bob"], "One more").outcome == saved_searches.SAVED


def test_a_deleted_reader_saves_nothing(world):
    with household.household_scope(None), get_db() as db:
        db.execute("DELETE FROM users WHERE id = ?", (world["ann"],))
    with pytest.raises(live_user.UserGone):
        _save(world["ann"], "Bedtime")
    assert _physical() == []


# --- rename and delete ---------------------------------------------------------------


def test_rename(world):
    ann = world["ann"]
    one, two = _save(ann, "Bedtime").id, _save(ann, "CDs").id
    for name, expected in [
        ("BEDTIME", Result(saved_searches.SAVED, one)),
        ("cds", Result(saved_searches.NAME_TAKEN, one)),
        ("  ", Result(saved_searches.NAME_EMPTY, one)),
        ("x" * 61, Result(saved_searches.NAME_TOO_LONG, one)),
        (" Late  night ", Result(saved_searches.SAVED, one)),
    ]:
        with _as(ann) as db:
            assert saved_searches.rename(db, one, name) == expected
    with _as(ann) as db:
        assert saved_searches.panel(db)["rows"] == [
            {"id": two, "name": "CDs", "query": "q=moon&sort=newest"},
            {"id": one, "name": "Late night", "query": "q=moon&sort=newest"},
        ]


def test_a_full_library_can_still_rename(world):
    with _as(world["ann"]) as db:
        for n in range(50):
            last = saved_searches.save(db, f"S{n}", _values()).id
        assert saved_searches.rename(db, last, "New").outcome == saved_searches.SAVED


def test_delete_removes_one_row(world):
    ann = world["ann"]
    one = _save(ann, "Bedtime").id
    _save(ann, "CDs")
    with _as(ann) as db:
        assert saved_searches.delete(db, one) == Result(saved_searches.DELETED)
    assert _names(ann) == ["CDs"]


def test_an_id_this_reader_cannot_see_here_is_gone(world):
    """Another reader's, another library's, a deleted one and no such id get
    one answer, whatever the name, and write nothing."""
    ann = world["ann"]
    foreign = _save(world["bob"], "Bob's").id
    elsewhere = _save(ann, "Elsewhere", household_id=2).id
    deleted = _save(ann, "Deleted").id
    with _as(ann) as db:
        saved_searches.delete(db, deleted)
    before = _physical()
    assert len(before) == 2
    for search_id in (foreign, elsewhere, deleted, 999):
        with _as(ann) as db:
            for name in ("New", ""):
                assert saved_searches.rename(db, search_id, name) == Result(saved_searches.GONE)
            assert saved_searches.delete(db, search_id) == Result(saved_searches.GONE)
    assert _physical() == before


# --- whose rows go, and when --------------------------------------------------------------


def test_deleting_the_user_removes_their_rows(world):
    for who in ("ann", "bob"):
        _save(world[who], who)
    with household.household_scope(None), get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        membership.delete_user(db, world["ann"], high_water_key=TOKEN_VERSION_HIGH_WATER)
    assert [row[2] for row in _physical()] == ["bob"]


def test_deleting_the_library_removes_its_rows(world):
    ann = world["ann"]
    _save(ann, "Here")
    _save(ann, "There", household_id=2)
    with household.household_scope(2), get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("DELETE FROM household_members WHERE household_id = 2")
        membership.delete_household(db, 2)
    assert [row[2] for row in _physical()] == ["Here"]


def test_a_removed_member_finds_their_searches_on_return(world):
    ann = world["ann"]
    _save(ann, "There", household_id=2)
    with household.household_scope(None), get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        membership.remove_member(db, 2, ann)
    assert [row[2] for row in _physical()] == ["There"]
    with household.household_scope(None), get_db() as db:
        _add_member(db, ann, household_id=2, role="viewer")
    assert _names(ann, household_id=2) == ["There"]


# --- the read's plan ----------------------------------------------------------------------


def test_the_panel_read_uses_the_unique_key_once_analyzed(world):
    with household.household_scope(None), get_db() as db:
        db.executemany(
            "INSERT INTO saved_searches (household_id, user_id, name, query) "
            "VALUES (?, ?, ?, 'q=a')",
            [(hid, user, f"S{n}") for hid in (1, 2) for user in world.values() for n in range(50)],
        )
        db.commit()
        db.execute("ANALYZE")
    with _as(world["ann"]) as db:
        plan = [r[3] for r in db.execute(f"EXPLAIN QUERY PLAN {saved_searches._PANEL_SQL}")]
        assert len(saved_searches.panel(db)["rows"]) == 50
    assert any(
        "sqlite_autoindex_saved_searches_1 (user_id=? AND household_id=?)" in line
        for line in plan
    ), plan
    assert not any("TEMP B-TREE" in line for line in plan), plan
