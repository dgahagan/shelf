"""Browse filters films by disc format, on /browse, /api/search and /api/v1."""
import re

import pytest

from app import browse_filters
from app.services import browse_counts, browse_query, item_copies, saved_searches
from tests.conftest import _insert_item


@pytest.fixture
def films(db):
    ids = {
        "none": _insert_item(db, "Unspecified Film", isbn="9780000100011", media_type="dvd"),
        "dvd": _insert_item(db, "DVD Film", isbn="9780000100028", media_type="dvd", disc_format="dvd"),
        "bluray": _insert_item(db, "Blu-ray Film", isbn="9780000100035", media_type="dvd",
                               disc_format="bluray"),
        "pack": _insert_item(db, "Pack Film", isbn="9780000100042", media_type="dvd",
                             disc_format="bluray,uhd"),
        "cd": _insert_item(db, "A Record", isbn="9780000100059", media_type="cd", disc_format="dvd"),
        "book": _insert_item(db, "A Book", isbn="9780000100066", media_type="book"),
    }
    for _ in range(3):
        item_copies.add_copy(db, ids["pack"], {})
    db.commit()
    return ids


def _found(db, **values):
    return browse_query.page(db, browse_query.read_values(values), page=1, per_page=50)


def _titles(result):
    return sorted(r["title"] for r in result.rows)


@pytest.mark.parametrize("value, expected", [
    ("bluray", ["Blu-ray Film", "Pack Film"]),
    ("uhd", ["Pack Film"]),
    ("dvd", ["DVD Film"]),
    ("none", ["Unspecified Film"]),
    ("laserdisc", []),
])
def test_each_value_finds_its_films(db, films, value, expected):
    result = _found(db, disc_format=value)
    assert _titles(result) == expected
    assert result.total == len(expected)


def test_a_pack_with_three_copies_counts_once(db, films):
    assert _found(db).total == 6
    values = browse_query.read_values({})
    counts = browse_counts.filter_counts(db, values, 6)
    assert counts["type_counts"]["dvd"] == 4
    assert counts["type_total"] == 6


def test_option_counts_and_total(db, films):
    result = _found(db, disc_format="bluray")
    counts = browse_counts.filter_counts(
        db, browse_query.read_values({"disc_format": "bluray"}), result.total)
    assert result.total == 2
    assert counts["disc_format_counts"] == {"dvd": 1, "bluray": 2, "uhd": 1, "none": 1}
    assert counts["has_disc_format_filter"] is True
    assert counts["active_disc_format"] == "bluray"


def test_counts_follow_another_active_filter(db, films):
    values = browse_query.read_values({"q": "Pack"})
    counts = browse_counts.filter_counts(db, values, 1)
    assert counts["disc_format_counts"] == {"dvd": 0, "bluray": 1, "uhd": 1, "none": 0}


def _options(html):
    select = re.search(r'<select\b[^>]*name="disc_format"[^>]*>.*?</select>', html, re.S)
    assert select, "no disc format select"
    return [
        (re.search(r'value="([^"]*)"', m.group(1)).group(1),
         " ".join(m.group(2).split()))
        for m in re.finditer(r"<option([^>]*)>(.*?)</option>", select.group(0), re.S)
    ]


@pytest.mark.parametrize("path", ["/browse", "/api/search"])
def test_browse_and_search_agree_on_options_and_rows(viewer_client, films, path):
    r = viewer_client.get(path, params={"disc_format": "bluray"})
    assert r.status_code == 200
    assert _options(r.text) == [
        ("", "Any disc format"), ("dvd", "DVD (1)"), ("bluray", "Blu-ray (2)"),
        ("uhd", "4K UHD (1)"), ("none", "Unspecified (1)"),
    ]
    ids = re.findall(r'<a\b[^>]*\bdata-item-id="(\d+)"', r.text)
    assert sorted(map(int, ids)) == sorted([films["bluray"], films["pack"]])


def test_the_wrapper_is_always_there(db, viewer_client, films):
    page = viewer_client.get("/browse").text
    assert page.count(' id="disc-format-control"') == 1
    assert 'hx-swap-oob' not in re.search(r'<span id="disc-format-control"[^>]*>', page).group(0)
    swap = viewer_client.get("/api/search").text
    assert re.search(r'<span id="disc-format-control" hx-swap-oob="true"', swap)


def test_no_select_without_a_format_but_the_wrapper_stays(db, viewer_client):
    _insert_item(db, "Plain Film", isbn="9780000100073", media_type="dvd")
    db.commit()
    for path in ("/browse", "/api/search"):
        text = viewer_client.get(path).text
        assert ' id="disc-format-control"' in text
        assert 'name="disc_format"' not in text


def test_the_select_stays_while_the_filter_is_in_use(db, viewer_client):
    _insert_item(db, "Plain Film", isbn="9780000100073", media_type="dvd")
    db.commit()
    text = viewer_client.get("/browse", params={"disc_format": "uhd"}).text
    assert dict(_options(text))["uhd"] == "4K UHD (0)"


def test_a_swap_narrowed_to_books_still_renders_the_select(viewer_client, films):
    r = viewer_client.get("/api/search", params={"media_type_filter": "book"})
    assert 'name="disc_format"' in r.text
    assert _options(r.text) == [("", "Any disc format")]


def test_a_saved_search_and_load_more_carry_the_filter(db, films):
    values = browse_query.read_values({"disc_format": "uhd"})
    assert "disc_format=uhd" in saved_searches.canonical_query(values).split("&")
    assert "disc_format=uhd" in browse_filters.querystring(values, extra=["page=2"])


def test_the_filter_is_the_only_place_it_is_declared():
    assert "disc_format" in browse_filters.FILTER_NAMES
    assert "disc_format" in browse_filters.filter_includes("q")


def test_the_label_helper_is_not_a_context_name(viewer_client, films):
    from app.main import templates
    assert "disc_format_label" not in templates.env.globals
