import re
from urllib.parse import parse_qs

import pytest
from starlette.datastructures import QueryParams

from app import browse_filters as filters
from app.config import MEDIA_TYPES
from app.services import browse_counts, browse_query, item_write


@pytest.fixture
def library(db):
    ids = {}
    for kind in ("book", "dvd", "cd", "video_game", "ebook"):
        ids[kind] = item_write.insert_item(db, title="Multi same title", media_type=kind,
                                         source="manual", authors="Test Creator", language="eng", reading_status="read")
    ids["other"] = item_write.insert_item(db, title="Different title", media_type="book", source="other")
    for suffix in ("a", "b"):
        db.execute("INSERT INTO romm_records (romm_id, item_id, platform_id) VALUES (?, ?, ?)",
                   (suffix, ids["video_game"], "11"))
    tag = db.execute("INSERT INTO tags (name) VALUES ('Multi tag')").lastrowid
    for key in ("book", "dvd", "cd"):
        db.execute("INSERT INTO item_tags (item_id, tag_id) VALUES (?, ?)", (ids[key], tag))
    db.commit()
    return ids


def html_ids(html):
    return [int(value) for value in re.findall(r'<a\b[^>]*\bdata-item-id="(\d+)"', html)]


@pytest.mark.parametrize("raw", ["bad", "Book", "kids_book", "book,", ",book", "book,,dvd", "book,book", "book, dvd",
                               "book\ndvd", "book;dvd", "book/dvd", "book%2Cdvd", "x" * 513, "book," * 100])
def test_strict_csv_rejects_instead_of_dropping_values(raw):
    assert filters.selected_types(raw) is None
    values = browse_query.read_values({"media_types_filter": raw})
    assert filters.type_selection_error(values)
    assert filters.build_where(values) == ("WHERE 1 = 0", [])


def test_order_is_canonical_and_taxonomy_is_not_changed():
    assert filters.selected_types("") == ()
    assert filters.selected_types("dvd,book") == ("book", "dvd")
    assert filters.selected_types(",".join(reversed(MEDIA_TYPES))) == tuple(MEDIA_TYPES)
    assert filters.effective_type({"media_types_filter": "dvd"}) == "dvd"
    assert filters.effective_type({"media_types_filter": "book,dvd"}) == ""


@pytest.mark.parametrize("query,valid", [
    ("media_types_filter=dvd&media_types_filter=book", True),
    ("media_types_filter=book&media_types_filter=book", False),
    ("media_types_filter=book&media_types_filter=", False),
    ("media_types_filter=book,dvd&media_types_filter=cd", False),
    ("media_types_filter=book&media_types_filter=unknown", False),
    ("media_types_filter=", False),
    ("media_types_filter=book&media_type_filter=dvd", False),
    ("media_type_filter=dvd&media_type_filter=&media_types_filter=book", False),
])
def test_native_repeated_control_is_strict_and_transport_conflicts_fail(query, valid):
    values = browse_query.read_values(QueryParams(query))
    assert (filters.type_selection_error(values) is None) == valid
    if valid:
        assert values["media_types_filter"] == "book,dvd"


@pytest.mark.parametrize("path", ["/browse", "/api/search", "/api/v1/items"])
@pytest.mark.parametrize("query", ["media_types_filter=bad", "media_types_filter=book,book", "media_types_filter=book,",
                                  "media_types_filter=", "media_types_filter=book&media_type_filter=dvd"])
def test_all_readers_refuse_invalid_selections(viewer_client, library, path, query):
    response = viewer_client.get(path + "?" + query)
    assert response.status_code == 422
    assert "data-item-id" not in response.text
    if path.startswith("/api/v1"):
        assert response.json()["parameter"] == "media_types_filter"


@pytest.mark.parametrize("path", ["/browse", "/api/search"])
def test_native_repeats_are_html_only(viewer_client, library, path):
    query = "media_types_filter=book&media_types_filter=dvd&q=Multi&sort=title_asc"
    response = viewer_client.get(path + "?" + query)
    assert response.status_code == 200
    assert set(html_ids(response.text)) == {library["book"], library["dvd"]}
    api = viewer_client.get("/api/v1/items?" + query)
    assert api.status_code == 422 and api.json()["message"] == "Parameter given more than once: media_types_filter"


def test_union_then_intersection_counts_distinct_items_without_writes(db, library):
    before = db.total_changes
    values = browse_query.read_values({"media_types_filter": "book,dvd,video_game", "q": "Multi", "source_filter": "manual"})
    page = browse_query.page(db, values, page=1, per_page=50)
    assert {row["id"] for row in page.rows} == {library[k] for k in ("book", "dvd", "video_game")}
    counts = browse_counts.filter_counts(db, values, page.total)
    assert page.total == 3
    assert counts["type_counts"] == {kind: 1 for kind in ("book", "dvd", "cd", "video_game", "ebook")}
    assert counts["source_counts"] == {"manual": 3}
    assert counts["active_types"] == ("book", "dvd", "video_game")
    assert counts["active_type"] == "" and counts["active_single_type"] == ""
    values["romm_platform"] = "11"
    assert browse_query.page(db, values, page=1, per_page=50).total == 1
    values["romm_platform"] = ""
    values["tag"] = "Multi tag"
    assert browse_query.page(db, values, page=1, per_page=50).total == 2
    assert db.total_changes == before


@pytest.mark.parametrize("kind", ["book", "dvd", "cd", "video_game", "ebook"])
def test_existing_single_type_links_and_single_value_multi_are_equivalent(viewer_client, library, kind):
    one = viewer_client.get("/api/v1/items", params={"media_type_filter": kind}).json()
    many = viewer_client.get("/api/v1/items", params={"media_types_filter": kind}).json()
    assert one == many


@pytest.mark.parametrize("path", ["/browse", "/api/search"])
def test_initial_fragment_and_json_have_the_same_order(viewer_client, library, path):
    query = "media_types_filter=dvd,book&sort=title_asc&q=Multi&tag=Multi%20tag"
    html = viewer_client.get(path + "?" + query)
    api = viewer_client.get("/api/v1/items?" + query).json()
    assert html.status_code == 200 and api["total"] == 2
    assert html_ids(html.text) == [row["id"] for row in api["items"]]
    assert html.text.count('id="multi-type-filter"') == 1
    assert "book" in html.text and "dvd" in html.text


def test_load_more_csv_round_trip_and_api_pagination(viewer_client, library, monkeypatch):
    from app.routers import pages
    monkeypatch.setattr(pages, "DEFAULT_PAGE_SIZE", 1)
    query = "media_types_filter=book,dvd&sort=title_asc&q=Multi"
    response = viewer_client.get("/browse?" + query)
    assert response.status_code == 200
    assert "media_types_filter=book%2Cdvd" in response.text
    one = viewer_client.get("/api/v1/items?" + query + "&per_page=1").json()
    two = viewer_client.get("/api/v1/items?" + query + "&per_page=1&page=2").json()
    assert one["total"] == two["total"] == 2
    assert {row["id"] for row in one["items"] + two["items"]} == {library["book"], library["dvd"]}
    qs = filters.querystring(browse_query.read_values({"media_types_filter": "dvd,book"}))
    assert parse_qs(qs)["media_types_filter"] == ["book,dvd"]


def test_trash_zero_counts_single_creator_label_and_schema(db, viewer_client, library):
    item_write.trash_item(db, library["dvd"])
    db.commit()
    response = viewer_client.get("/api/search?media_types_filter=dvd")
    assert response.status_code == 200 and html_ids(response.text) == []
    assert re.search(r'value="dvd"\s+selected>.*?\(0\)', response.text)
    assert '>Director</option>' in response.text
    assert 'value="dvd" selected' not in response.text.split('id="type-filter"', 1)[1].split('</select>', 1)[0]
    params = viewer_client.get("/api/v1/openapi.json").json()["paths"]["/api/v1/items"]["get"]["parameters"]
    new = next(p for p in params if p["name"] == "media_types_filter")
    assert "comma-separated" in new["description"]


def test_base_path_native_form_and_other_filters_are_preserved(viewer_client, library, with_base_path):
    response = viewer_client.get("/browse?media_types_filter=book,dvd&tag=Multi%20tag&language=eng&sort=title_asc")
    assert response.status_code == 200
    assert f'action="{with_base_path}/browse"' in response.text
    assert f'hx-get="{with_base_path}/api/search"' in response.text
    form = response.text.split('<form method="GET"', 1)[1].split('</form>', 1)[0]
    assert 'name="tag" value="Multi tag"' in form and 'name="language" value="eng"' in form
    assert 'name="sort" value="title_asc"' in form
    assert 'name="media_type_filter"' not in form


def test_native_form_does_not_shadow_primary_author_and_romm_controls(db, viewer_client, library):
    from tests.test_features_gate import off
    author = db.execute("SELECT id FROM authors WHERE name = 'Test Creator'").fetchone()[0]
    off('romm')
    html = viewer_client.get(f'/browse?author_filter={author}&romm_platform=11&media_types_filter=book,dvd').text
    form_position = html.index('<form method="GET"')
    author_control = re.search(r'<input type="hidden" name="author_filter"[^>]*>', html).group(0)
    romm_control = re.search(r'<input type="hidden" name="romm_platform"[^>]*>', html).group(0)
    assert 'data-label="Test Creator"' in author_control
    assert 'hx-trigger="change"' in romm_control
    assert html.index(author_control) < form_position and html.index(romm_control) < form_position
    form = html[form_position:].split('</form>', 1)[0]
    assert f'name="author_filter" value="{author}"' in form
    assert 'name="romm_platform" value="11"' in form


def test_native_form_omits_empty_filters_with_features_off(viewer_client, library):
    from tests.test_features_gate import off
    off('lending', 'romm')
    html = viewer_client.get('/browse').text
    assert 'name="lent_out"' not in html
    form = html.split('<form method="GET"', 1)[1].split('</form>', 1)[0]
    for name in ('author_filter', 'romm_platform', 'tag', 'language', 'lent_out'):
        assert f'name="{name}"' not in form


def test_native_form_retains_active_lent_out_bookmark_even_when_lending_is_off(viewer_client, library):
    from tests.test_features_gate import off
    off('lending')
    html = viewer_client.get('/browse?lent_out=1&media_types_filter=book,dvd').text
    form = html.split('<form method="GET"', 1)[1].split('</form>', 1)[0]
    assert 'name="lent_out" value="1"' in form
    assert 'name="media_types_filter"' in form
