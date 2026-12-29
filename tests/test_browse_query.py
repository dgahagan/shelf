"""The Browse query service (`app/services/browse_query.py`).

`/browse`, `/api/search` and `/api/v1/items` all page through this one
function. These tests pin its contract: the order and set it returns agree
with `/api/search`, ties break on `id`, and trashed rows never appear.
"""

import re

import pytest

from tests.conftest import _insert_item


def _ids_in_html(html: str) -> list[int]:
    seen: list[int] = []
    for m in re.finditer(r'data-item-id="(\d+)"', html):
        item_id = int(m.group(1))
        if item_id not in seen:
            seen.append(item_id)
    return seen


@pytest.fixture
def library(db):
    ids = [
        _insert_item(db, "Cherry", isbn="9780000000101", authors="Zed",
                     publish_year=1999, created_at="2026-01-03 10:00:00"),
        _insert_item(db, "apple", isbn="9780000000102", authors="Amy",
                     publish_year=2010, created_at="2026-01-01 10:00:00"),
        _insert_item(db, "Banana", isbn="9780000000103", authors="Bob",
                     created_at="2026-01-02 10:00:00"),
        _insert_item(db, "Date", isbn="9780000000104", authors="Amy",
                     publish_year=2010, created_at="2026-01-04 10:00:00"),
    ]
    db.commit()
    return ids


def _page(values_qs="", page=1, per_page=60):
    from starlette.datastructures import QueryParams

    from app.database import get_db
    from app.services import browse_query

    with get_db() as conn:
        values = browse_query.read_values(QueryParams(values_qs))
        return browse_query.page(conn, values, page=page, per_page=per_page)


@pytest.mark.parametrize("sort", ["best", "newest", "oldest", "title_asc", "title_desc",
                                  "author", "year_desc", "year_asc", "series"])
def test_page_matches_api_search_order(viewer_client, library, sort):
    from app.services.browse_query import SORT_OPTIONS
    assert sort in SORT_OPTIONS

    result = _page(f"sort={sort}")
    html = viewer_client.get(f"/api/search?sort={sort}&per_page=200").text
    assert [r["id"] for r in result.rows] == _ids_in_html(html)
    assert result.total == len(library)


def test_every_sort_key_is_covered():
    from app.services.browse_query import SORT_OPTIONS
    assert set(SORT_OPTIONS) == {"best", "newest", "oldest", "title_asc", "title_desc",
                                 "author", "year_desc", "year_asc", "rating",
                                 "series"}


@pytest.mark.parametrize("sort", ["newest", "oldest"])
def test_ties_on_created_at_break_by_id_ascending(db, sort):
    first = _insert_item(db, "Twin A", isbn="9780000000201", created_at="2026-02-01 09:00:00")
    second = _insert_item(db, "Twin B", isbn="9780000000202", created_at="2026-02-01 09:00:00")
    db.commit()

    assert [r["id"] for r in _page(f"sort={sort}").rows] == [first, second]
    page1 = [r["id"] for r in _page(f"sort={sort}", page=1, per_page=1).rows]
    page2 = [r["id"] for r in _page(f"sort={sort}", page=2, per_page=1).rows]
    assert page1 + page2 == [first, second]


def test_series_sort_orders_by_name_then_volume_across_pages(db):
    from app.database import get_db
    from app.services import series_number
    from app.services.series_list import series_list

    def add(title, name, number=None):
        position, label = series_number.parse(number)
        _insert_item(db, title, isbn=None, series_name=name,
                     series_position=position, series_label=label)

    # Titles run against the wanted order, so title order cannot pass for it.
    add("v1", "dune", "10")
    add("v2", "Dune", None)
    add("v3", "  Dune ", "3.10")
    add("v4", "Dune", "3.9")
    add("v5", "Dune", "44a")
    add("v6", "Dune", "44")
    add("v7", "dune", "1.5")
    add("v8", "Dune", "-1")
    add("v9", "Dune", "1")
    add("z1", "amber", "2")
    add("z2", "Amber", "1")
    # No series: title order, whatever number is left on the row.
    add("loose a", None)
    add("loose b", "", "1")
    add("loose c", "  ")
    db.commit()

    whole = _page("sort=series")
    assert [r["title"] for r in whole.rows] == [
        "z2", "z1",
        "v8", "v9", "v7", "v4", "v3", "v1", "v6", "v5", "v2",
        "loose a", "loose b", "loose c",
    ]
    paged = [r["id"] for n in range(1, 8) for r in _page("sort=series", page=n, per_page=2).rows]
    assert paged == [r["id"] for r in whole.rows]

    with get_db() as conn:
        dune = next(s for s in series_list(conn) if s["name"].lower() == "dune")
    ids = [i["id"] for i in dune["items"]]
    assert [r["id"] for r in whole.rows if r["id"] in ids] == ids


def test_order_clause_ends_on_id_and_falls_back_to_newest():
    from app.services.browse_query import SORT_OPTIONS, order_clause

    for key, (_, clause) in SORT_OPTIONS.items():
        assert order_clause(key) == clause + ", i.id ASC"
    assert order_clause("no-such-sort") == order_clause("newest")


def test_total_ignores_pagination(library):
    result = _page(per_page=1, page=2)
    assert len(result.rows) == 1
    assert result.total == len(library)


def test_page_past_the_end_is_empty(library):
    result = _page(page=99, per_page=10)
    assert result.rows == []
    assert result.total == len(library)


def test_trashed_item_is_in_neither_rows_nor_total(db, library):
    from app.services import item_write

    item_write.trash_item(db, library[0])
    db.commit()
    result = _page()
    assert library[0] not in [r["id"] for r in result.rows]
    assert result.total == len(library) - 1


def test_row_by_id_reads_live_rows_only(db, library):
    from app.database import get_db
    from app.services import browse_query, item_write

    with get_db() as conn:
        row = browse_query.row_by_id(conn, library[1])
        assert row["title"] == "apple"
        assert "location_name" in row.keys() and "wishlisted" in row.keys()

    item_write.trash_item(db, library[1])
    db.commit()
    with get_db() as conn:
        assert browse_query.row_by_id(conn, library[1]) is None
        assert browse_query.row_by_id(conn, 999_999) is None


def test_read_values_caps_the_search_string():
    from starlette.datastructures import QueryParams

    from app.services import browse_query

    values = browse_query.read_values(QueryParams({"q": "x" * 500}))
    assert len(values["q"]) == browse_query.MAX_QUERY_LENGTH == 200


class TestOneSnapshot:
    """The count and the rows of one Browse reply describe one moment (G228)."""

    @pytest.fixture
    def rival(self, db, monkeypatch):
        """Adds a second matching book between the count and the rows."""
        from app.database import get_db
        from app.services import browse_query, item_write

        _insert_item(db, "Snapshot One", isbn="9780000000301")
        db.commit()
        real = browse_query._row_select
        calls = []

        def add_then_select():
            if not calls:
                with get_db() as writer:
                    item_write.insert_item(
                        writer, {"title": "Snapshot Two",
                                 "media_type": "book", "source": "test"})
            calls.append(1)
            return real()

        monkeypatch.setattr(browse_query, "_row_select", add_then_select)
        return calls

    @staticmethod
    def _html_agrees(html, expected):
        total = int(re.search(r'id="collection-count"[^>]*>\((\d+)\)', html).group(1))
        assert total == len(_ids_in_html(html)) == expected

    def test_browse_page(self, viewer_client, rival):
        self._html_agrees(viewer_client.get("/browse?q=Snapshot").text, 1)
        assert rival
        self._html_agrees(viewer_client.get("/browse?q=Snapshot").text, 2)

    def test_api_search(self, viewer_client, rival):
        self._html_agrees(viewer_client.get("/api/search?q=Snapshot").text, 1)
        assert rival
        self._html_agrees(viewer_client.get("/api/search?q=Snapshot").text, 2)

    def test_api_v1_items(self, client, viewer_user, db, rival):
        from tests.test_api_v1_items import _bearer

        headers = _bearer(db, viewer_user)
        client.cookies.clear()
        body = client.get("/api/v1/items?q=Snapshot", headers=headers).json()
        assert body["total"] == len(body["items"]) == 1
        assert rival
        body = client.get("/api/v1/items?q=Snapshot", headers=headers).json()
        assert body["total"] == len(body["items"]) == 2


def _values(qs=""):
    from starlette.datastructures import QueryParams

    from app.services import browse_query
    return browse_query.read_values(QueryParams(qs))


def test_random_id_no_filter_returns_a_live_id(db, library):
    from app.services import browse_query

    assert browse_query.random_id(db, _values()) in library


def test_random_id_no_match_is_none_and_one_match_is_that_id(db, library):
    from app.services import browse_query

    assert browse_query.random_id(db, _values("q=zzzznomatch")) is None
    assert browse_query.random_id(db, _values("q=Banana")) == library[2]


def test_random_id_draws_from_the_whole_result_not_page_one(db, library):
    from app.services import browse_query

    matching = {
        _insert_item(db, f"Quokka {n:03d}", isbn=f"97800001{n:05d}")
        for n in range(120)
    }
    db.commit()
    values = _values("q=Quokka")
    first_page = {r["id"] for r in browse_query.page(db, values, page=1, per_page=60).rows}
    draws = [browse_query.random_id(db, values) for _ in range(50)]
    assert all(d in matching for d in draws)
    assert any(d not in first_page for d in draws)


def test_random_id_skips_a_trashed_item(db):
    from app.services import browse_query, item_write

    only = _insert_item(db, "Lonely Quokka", isbn="9780000000301")
    db.commit()
    assert browse_query.random_id(db, _values("q=Lonely")) == only
    item_write.trash_item(db, only)
    db.commit()
    assert browse_query.random_id(db, _values("q=Lonely")) is None
