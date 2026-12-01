"""Each Audiobookshelf library syncs into one household (Households 2c, T1).

`abs_library_households` maps an ABS library id to a household id. A library
absent from the map goes to the lowest household id; one mapped to a
household that does not exist is not fetched and counts one error. `sync()`
scopes each library itself, so the caller's household scope does not decide
where items land, and auto-link runs once inside each target household.
"""

import asyncio
import json

import httpx
import pytest
import respx

from app import household
from app.database import get_db
from app.services import audiobookshelf
from app.services.audiobookshelf import get_library_households, library_targets, sync

ABS = "http://abs.example:13378"
LOGGER = "app.services.audiobookshelf"


def _set_setting(key, value):
    with get_db() as db:
        db.execute(
            "INSERT INTO settings (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (key, value))


def _map(mapping):
    _set_setting("abs_library_households", json.dumps(mapping))


@pytest.fixture
def two_households():
    with get_db() as db:
        db.execute("INSERT INTO households (id, name) VALUES (2, 'Second')")


def _ebook(abs_id, title, isbn=None):
    metadata = {"title": title}
    if isbn:
        metadata["isbn"] = isbn
    return {"id": abs_id, "media": {"metadata": metadata, "ebookFormat": "pdf", "numAudioFiles": 0}}


def _audiobook(abs_id, title, isbn=None):
    metadata = {"title": title}
    if isbn:
        metadata["isbn"] = isbn
    return {"id": abs_id, "media": {"metadata": metadata, "numAudioFiles": 1, "duration": 600}}


def _mock_abs(router, libraries):
    """`libraries`: {lib_id: [item, ...]} in ABS listing order. Returns the item routes."""
    router.get(f"{ABS}/api/libraries").mock(return_value=httpx.Response(200, json={
        "libraries": [{"id": lib_id, "name": "Books", "mediaType": "book"} for lib_id in libraries]}))
    routes = {}
    for lib_id, items in libraries.items():
        routes[lib_id] = router.get(f"{ABS}/api/libraries/{lib_id}/items").mock(
            return_value=httpx.Response(200, json={"results": items}))
    router.get(url__regex=rf"{ABS}/api/items/.+/cover").mock(return_value=httpx.Response(404))
    return routes


TWO_LIBS = {"lib_a": [_ebook("la_1", "Alpha One"), _ebook("la_2", "Alpha Two")],
            "lib_b": [_ebook("lb_1", "Beta One")]}


def _abs_rows():
    with household.household_scope(None), get_db() as db:
        return [tuple(r) for r in db.execute(
            "SELECT abs_id, household_id, abs_library_id FROM items "
            "WHERE abs_id IS NOT NULL ORDER BY abs_id")]


def _all_rows():
    with household.household_scope(None), get_db() as db:
        return [tuple(r) for r in db.execute("SELECT * FROM items ORDER BY id")]


def _run(scope="ambient"):
    if scope == "ambient":
        return asyncio.run(sync(ABS, "token"))
    with household.household_scope(scope):
        return asyncio.run(sync(ABS, "token"))


MAPPED = [("la_1", 1, "lib_a"), ("la_2", 1, "lib_a"), ("lb_1", 2, "lib_b")]


class TestOneLibraryOneHousehold:
    def test_each_library_lands_only_in_its_household_and_a_second_pass_changes_nothing(
            self, two_households):
        _map({"lib_a": 1, "lib_b": 2})
        with respx.mock(assert_all_called=False) as router:
            _mock_abs(router, TWO_LIBS)
            first = _run()
            assert first == {"added": 3, "updated": 0, "unchanged": 0, "skipped": 0, "errors": 0}
            assert _abs_rows() == MAPPED
            before = _all_rows()
            second = _run()
        assert second == {"added": 0, "updated": 0, "unchanged": 3, "skipped": 0, "errors": 0}
        assert _all_rows() == before

    @pytest.mark.parametrize("scope", [1, 2, None])
    def test_the_callers_scope_does_not_decide(self, two_households, scope):
        _map({"lib_a": 1, "lib_b": 2})
        with respx.mock(assert_all_called=False) as router:
            _mock_abs(router, TWO_LIBS)
            stats = _run(scope)
        assert stats["added"] == 3 and stats["errors"] == 0
        assert _abs_rows() == MAPPED


class TestDefault:
    def test_unmapped_libraries_go_to_the_lowest_household_only(self, two_households):
        with respx.mock(assert_all_called=False) as router:
            _mock_abs(router, TWO_LIBS)
            _run(2)
        assert _abs_rows() == [("la_1", 1, "lib_a"), ("la_2", 1, "lib_a"), ("lb_1", 1, "lib_b")]

    def test_one_household_with_no_map_syncs_as_before(self):
        with respx.mock(assert_all_called=False) as router:
            _mock_abs(router, TWO_LIBS)
            stats = _run()
        assert stats == {"added": 3, "updated": 0, "unchanged": 0, "skipped": 0, "errors": 0}
        assert _abs_rows() == [("la_1", 1, "lib_a"), ("la_2", 1, "lib_a"), ("lb_1", 1, "lib_b")]


class TestStaleTarget:
    def test_a_library_mapped_to_a_missing_household_is_not_fetched(self, caplog):
        _map({"lib_b": 9})
        with respx.mock(assert_all_called=False) as router:
            routes = _mock_abs(router, TWO_LIBS)
            with caplog.at_level("WARNING", logger=LOGGER):
                stats = _run()
        assert routes["lib_b"].called is False
        assert stats["errors"] == 1
        assert stats["added"] == 2
        assert _abs_rows() == [("la_1", 1, "lib_a"), ("la_2", 1, "lib_a")]
        assert any("lib_b" in r.getMessage() and "9" in r.getMessage()
                   for r in caplog.records if r.levelname == "WARNING")

    def test_an_excluded_library_with_a_stale_entry_is_not_an_error(self, caplog):
        _map({"lib_b": 9})
        _set_setting("abs_excluded_libraries", json.dumps(["lib_b"]))
        with respx.mock(assert_all_called=False) as router:
            routes = _mock_abs(router, TWO_LIBS)
            with caplog.at_level("WARNING", logger=LOGGER):
                stats = _run()
        assert routes["lib_b"].called is False
        assert stats == {"added": 2, "updated": 0, "unchanged": 0, "skipped": 0, "errors": 0}
        assert not any("lib_b" in r.getMessage() for r in caplog.records)


class TestLinksStayInOneHousehold:
    def test_every_link_joins_two_items_of_one_household(self, two_households):
        isbn = "9789000600045"
        with household.household_scope(None), get_db() as db:
            for hid in (1, 2):
                db.execute(
                    "INSERT INTO items (title, isbn, media_type, household_id) "
                    "VALUES ('Shared Work', ?, 'book', ?)", (isbn, hid))
        _map({"lib_a": 1, "lib_b": 2})
        with respx.mock(assert_all_called=False) as router:
            _mock_abs(router, {"lib_a": [_audiobook("la_1", "Shared Work", isbn)],
                               "lib_b": [_audiobook("lb_1", "Shared Work", isbn)]})
            _run()
        with household.household_scope(None), get_db() as db:
            links = db.execute(
                "SELECT a.household_id AS ha, b.household_id AS hb FROM item_links l "
                "JOIN items a ON a.id = l.item_a_id JOIN items b ON b.id = l.item_b_id"
            ).fetchall()
        assert sorted((r["ha"], r["hb"]) for r in links) == [(1, 1), (2, 2)]


class TestAutoLinkScope:
    @pytest.fixture
    def recorder(self, monkeypatch):
        seen = []

        def record():
            with get_db() as db:
                row = db.execute("SELECT household_id FROM temp._scope").fetchone()
            seen.append(row[0] if row else None)

        monkeypatch.setattr(audiobookshelf, "_auto_link_items", record)
        return seen

    def test_once_inside_each_target_household(self, two_households, recorder):
        _map({"lib_a": 2, "lib_b": 1})
        with respx.mock(assert_all_called=False) as router:
            _mock_abs(router, TWO_LIBS)
            _run(None)
        assert recorder == [1, 2]

    def test_once_with_one_household(self, recorder):
        with respx.mock(assert_all_called=False) as router:
            _mock_abs(router, TWO_LIBS)
            _run(None)
        assert recorder == [1]


class TestParser:
    def test_missing_row_is_empty(self):
        assert get_library_households() == {}

    @pytest.mark.parametrize("value", ["not json", "[1, 2]", '"lib_a"', "3"])
    def test_a_value_that_is_not_an_object_reads_as_empty(self, value, caplog):
        _set_setting("abs_library_households", value)
        with caplog.at_level("WARNING", logger=LOGGER):
            assert get_library_households() == {}
        assert "malformed" in caplog.text

    def test_bad_entries_read_as_absent_and_good_ones_survive(self, caplog):
        _set_setting("abs_library_households", json.dumps(
            {"lib_a": 2, "lib_str": "2", "lib_true": True, "lib_float": 2.0, "lib_null": None}))
        with caplog.at_level("WARNING", logger=LOGGER):
            assert get_library_households() == {"lib_a": 2}
        assert "Ignored 4 malformed entries" in caplog.text

    def test_a_clean_map_logs_nothing(self, caplog):
        _map({"lib_a": 1})
        with caplog.at_level("WARNING", logger=LOGGER):
            assert get_library_households() == {"lib_a": 1}
        assert "malformed" not in caplog.text


class TestLibraryTargets:
    def test_the_rule(self):
        assert library_targets(["a", "b", "c"], {"b": 3, "c": 9}, [3, 1]) == {
            "a": 1, "b": 3, "c": None}

    def test_no_households_means_nothing_syncs(self):
        assert library_targets(["a", "b"], {"b": 1}, []) == {"a": None, "b": None}

    def test_a_non_string_key_reads_as_absent(self):
        # JSON object keys are always strings, so the parser cannot produce
        # this; the rule still never matches an int key to a library id.
        assert library_targets(["1"], {1: 2}, [1, 2]) == {"1": 1}

    def test_a_bool_is_not_a_household_id(self):
        # True == 1 in Python; a library mapped to `true` must not land in 1.
        assert library_targets(["a"], {"a": True}, [1, 2]) == {"a": None}
