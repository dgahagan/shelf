"""Browse filters owned discs and tapes by digitization, on /browse,
/api/search and /api/v1."""
import re

import pytest

from app import browse_filters
from app.services import browse_counts, browse_query, item_copies, locations, saved_searches
from tests.conftest import _insert_item
from tests.test_features_gate import off

OWNED = ("todo", "done", "verified", "skipped")


@pytest.fixture
def discs(db):
    shelf = locations.create_location(db, "Shelf")
    box = locations.create_location(db, "Box", parent_id=shelf)
    other = locations.create_location(db, "Other")
    ids = {
        "todo_cd": _insert_item(db, "Todo CD", isbn="9780000200011", media_type="cd",
                                location_id=shelf),
        "done_dvd": _insert_item(db, "Done DVD", isbn="9780000200028", media_type="dvd",
                                 digitization="done", location_id=box),
        "verified_vinyl": _insert_item(db, "Verified Vinyl", isbn="9780000200035",
                                       media_type="vinyl", digitization="verified"),
        "skipped_tape": _insert_item(db, "Skipped Tape", isbn="9780000200042",
                                     media_type="cassette", digitization="skipped"),
        # Two copies in two places: listed and counted once under each.
        "two_copies": _insert_item(db, "Two Copy CD", isbn="9780000200059", media_type="cd",
                                   digitization="done", location_id=shelf),
        # Dormant states on items that show none.
        "wish_cd": _insert_item(db, "Wish CD", isbn="9780000200066", media_type="cd",
                                owned=0, wishlisted=True, digitization="done"),
        "sold_cd": _insert_item(db, "Sold CD", isbn="9780000200073", media_type="cd",
                                owned=0, digitization="verified"),
        "book": _insert_item(db, "A Book", isbn="9780000200080", media_type="book",
                             digitization="skipped"),
        "album": _insert_item(db, "Digital Album", isbn="9780000200097",
                              media_type="digital_music", digitization="done"),
    }
    item_copies.add_copy(db, ids["two_copies"], {"location_id": shelf})
    item_copies.add_copy(db, ids["two_copies"], {"location_id": other})
    # Two cuts of one film: two items, each with its own state.
    ids["cut_a"] = _insert_item(db, "Film Theatrical", isbn="9780000200103", media_type="dvd")
    ids["cut_b"] = _insert_item(db, "Film Extended", isbn="9780000200110", media_type="dvd",
                                digitization="done")
    db.commit()
    ids.update(shelf=shelf, box=box, other=other)
    return ids


def _found(db, **values):
    return browse_query.page(db, browse_query.read_values(values), page=1, per_page=100)


def _titles(result):
    return sorted(r["title"] for r in result.rows)


EXPECTED = {
    "todo": ["Film Theatrical", "Todo CD"],
    "done": ["Done DVD", "Film Extended", "Two Copy CD"],
    "verified": ["Verified Vinyl"],
    "skipped": ["Skipped Tape"],
}


@pytest.mark.parametrize("value", [*EXPECTED, "laserdisc"])
def test_each_value_finds_exactly_its_items(db, discs, value):
    result = _found(db, digitization=value)
    assert _titles(result) == EXPECTED.get(value, [])
    assert result.total == len(EXPECTED.get(value, []))


def _counts(db, **values):
    result = _found(db, **values)
    counts = browse_counts.filter_counts(db, browse_query.read_values(values), result.total)
    return counts["digitization_counts"]


@pytest.mark.parametrize("extra", [
    {},
    {"location_filter": "shelf"},
    {"location_filter": "shelf", "include_sublocations": "1"},
    {"location_filter": "other"},
    {"media_type_filter": "cd"},
    {"q": "CD"},
])
def test_each_count_equals_what_choosing_it_gives(db, discs, extra):
    extra = {k: str(discs[v]) if k == "location_filter" else v for k, v in extra.items()}
    # Counts are taken with a filter chosen, so they must ignore it.
    for chosen in ("", "done", "laserdisc"):
        counts = _counts(db, digitization=chosen, **extra)
        for value in OWNED:
            assert counts[value] == _found(db, digitization=value, **extra).total, (chosen, value)
    counts = _counts(db, **extra)
    owned = _found(db, **extra)
    discs_and_tapes = [r for r in owned.rows if r["owned"] and
                       r["media_type"] in ("cassette", "cd", "dvd", "vinyl")]
    assert sum(counts[v] for v in OWNED) == len(discs_and_tapes)


def test_a_cd_in_two_places_is_listed_and_counted_once_under_each(db, discs):
    for place in ("shelf", "other"):
        found = _found(db, digitization="done", location_filter=str(discs[place]))
        assert _titles(found).count("Two Copy CD") == 1
        assert _counts(db, location_filter=str(discs[place]))["done"] == found.total


def _select(html):
    found = re.search(r'<select\b[^>]*name="digitization"[^>]*>.*?</select>', html, re.S)
    return found.group(0) if found else None


def _options(html):
    select = _select(html)
    assert select, "no digitization select"
    return [
        (re.search(r'value="([^"]*)"', m.group(1)).group(1), " ".join(m.group(2).split()))
        for m in re.finditer(r"<option([^>]*)>(.*?)</option>", select, re.S)
    ]


@pytest.mark.parametrize("path", ["/browse", "/api/search"])
def test_browse_and_search_agree_on_options_and_rows(viewer_client, discs, path):
    r = viewer_client.get(path, params={"digitization": "done"})
    assert r.status_code == 200
    assert _options(r.text) == [
        ("", "Any digitization"), ("todo", "Not digitized (2)"), ("done", "Digitized (3)"),
        ("verified", "Digitized and checked (1)"), ("skipped", "Skipped (1)"),
    ]
    ids = re.findall(r'<a\b[^>]*\bdata-item-id="(\d+)"', r.text)
    assert sorted(map(int, ids)) == sorted(
        [discs["done_dvd"], discs["cut_b"], discs["two_copies"]])


def test_a_zero_count_hides_but_not_digitized_stays(db, viewer_client):
    _insert_item(db, "Only CD", isbn="9780000200127", media_type="cd", digitization="done")
    db.commit()
    assert _options(viewer_client.get("/browse").text) == [
        ("", "Any digitization"), ("todo", "Not digitized (0)"), ("done", "Digitized (1)"),
    ]


def test_the_wrapper_is_always_there(db, viewer_client, discs):
    page = viewer_client.get("/browse").text
    assert page.count(' id="digitization-filter-control"') == 1
    assert "hx-swap-oob" not in re.search(
        r'<span id="digitization-filter-control"[^>]*>', page).group(0)
    swap = viewer_client.get("/api/search").text
    assert re.search(r'<span id="digitization-filter-control" hx-swap-oob="true"', swap)


def test_one_unmarked_cd_is_enough_for_the_select(db, viewer_client):
    _insert_item(db, "Plain CD", isbn="9780000200134", media_type="cd")
    db.commit()
    for path in ("/browse", "/api/search"):
        text = viewer_client.get(path).text
        assert dict(_options(text))["todo"] == "Not digitized (1)"


def test_no_select_in_a_library_of_books(db, viewer_client):
    _insert_item(db, "Only Book", isbn="9780000200141", media_type="book")
    db.commit()
    for path in ("/browse", "/api/search"):
        text = viewer_client.get(path).text
        assert ' id="digitization-filter-control"' in text
        assert 'name="digitization"' not in text


def test_a_swap_narrowed_to_books_still_renders_the_select(viewer_client, discs):
    r = viewer_client.get("/api/search", params={"media_type_filter": "book"})
    assert _select(r.text)
    assert _options(r.text)[1] == ("todo", "Not digitized (0)")


def test_a_saved_search_and_load_more_carry_the_filter(db, discs):
    values = browse_query.read_values({"digitization": "todo"})
    assert "digitization=todo" in saved_searches.canonical_query(values).split("&")
    assert "digitization=todo" in browse_filters.querystring(values, extra=["page=2"])


def test_the_filter_is_declared_once(viewer_client, discs):
    assert "digitization" in browse_filters.FILTER_NAMES
    assert "digitization" in browse_filters.filter_includes("q")
    assert "digitization" not in browse_filters.filter_includes("digitization")


def test_feature_off_runs_neither_query_but_filters_still_apply(db, viewer_client, discs):
    off("digitization")
    statements = []
    db.set_trace_callback(statements.append)
    values = browse_query.read_values({})
    try:
        counts = browse_counts.filter_counts(db, values, 10)
    finally:
        db.set_trace_callback(None)
    assert counts["has_digitization_filter"] is False
    assert counts["digitization_counts"] == {}
    assert not [s for s in statements if "digitization" in s]
    assert _titles(_found(db, digitization="verified")) == ["Verified Vinyl"]
