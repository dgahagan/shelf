"""An active Browse filter keeps its control, whatever the library holds.

A bookmark, a saved link or a hand-edited address may name a value nothing
matches (a type with no items, a deleted location, a tag nobody carries). The
control must still show it, or the page lists the whole library under a filter
that looks off. Each case is rendered twice: the full page, and the swap that
replaces the controls after a search.
"""
import re

import pytest

from tests.conftest import _insert_item, _insert_location
from tests.test_features_gate import off


def _strip_noscript(html):
    return re.sub(r"<noscript>.*?</noscript>", "", html, flags=re.S)


def _select(html, name):
    """The one `<select name=...>` outside the scriptless form, as (markup, options)."""
    found = re.findall(rf'<select\b[^>]*name="{name}"[^>]*>.*?</select>', _strip_noscript(html), re.S)
    assert len(found) == 1, (name, len(found))
    return found[0], _options(found[0])


def _options(select_html):
    out = []
    for m in re.finditer(r'<option([^>]*)>(.*?)</option>', select_html, re.S):
        attrs = m.group(1)
        value = re.search(r'value="([^"]*)"', attrs).group(1)
        out.append((value, bool(re.search(r"\bselected\b", attrs)), " ".join(m.group(2).split()), attrs))
    return out


def _scriptless_form(html):
    return next(b for b in re.findall(r"<noscript>.*?</noscript>", html, re.S) if "Apply filters" in b)


def _selected(html, name):
    _, options = _select(html, name)
    return [(v, text, attrs) for v, sel, text, attrs in options if sel]


@pytest.fixture
def one_book(db):
    _insert_item(db, title="Only Book", media_type="book")
    db.commit()


@pytest.mark.parametrize("name, value", [
    ("media_type_filter", "dvd"),
    ("location_filter", "999"),
    ("tag", "gone"),
    ("language", "fr"),
    ("lent_out", "1"),
])
def test_an_active_filter_keeps_its_control(admin_client, one_book, name, value):
    off("lending")
    page = admin_client.get("/browse", params={name: value})
    assert page.status_code == 200
    chosen = _selected(page.text, name)
    assert [v for v, _, _ in chosen] == [value]


@pytest.mark.parametrize("name, value", [
    ("media_type_filter", "dvd"),
    ("location_filter", "999"),
])
def test_the_swap_keeps_type_and_location_too(admin_client, one_book, name, value):
    swap = admin_client.get("/api/search", params={name: value})
    assert [v for v, _, _ in _selected(swap.text, name)] == [value]


def test_a_type_with_no_items_shows_a_zero_count(admin_client, one_book):
    page = admin_client.get("/browse?media_type_filter=dvd").text
    ((_, text, _),) = _selected(page, "media_type_filter")
    assert text.endswith("(0)")


def test_an_inactive_filter_with_nothing_to_offer_has_no_control(admin_client, one_book):
    off("lending")
    page = _strip_noscript(admin_client.get("/browse").text)
    for name in ("tag", "language", "lent_out"):
        assert f'name="{name}"' not in page


@pytest.mark.parametrize("path", ["/browse", "/api/search"])
def test_an_unknown_type_key_is_escaped_and_not_translated(admin_client, one_book, path):
    r = admin_client.get(path, params={"media_type_filter": "<b>%s</b>"})
    assert r.status_code == 200
    assert "<b>%s</b>" not in r.text
    assert "&lt;b&gt;%s&lt;/b&gt;" in r.text
    ((value, _, _),) = _selected(r.text, "media_type_filter")
    assert value == "&lt;b&gt;%s&lt;/b&gt;"


def test_a_tag_value_is_escaped(admin_client, one_book):
    r = admin_client.get("/browse", params={"tag": "<b>%s</b>"})
    assert r.status_code == 200
    assert "<b>%s</b>" not in _strip_noscript(r.text)
    assert "&lt;b&gt;%s&lt;/b&gt;" in r.text


@pytest.mark.parametrize("path", ["/browse", "/api/search"])
def test_a_missing_location_is_named_as_gone(admin_client, one_book, path):
    r = admin_client.get(path, params={"location_filter": "999"})
    ((value, text, attrs),) = _selected(r.text, "location_filter")
    assert (value, text) == ("999", "Location no longer exists")
    assert "data-gone" in attrs


@pytest.mark.parametrize("path", ["/browse", "/api/search"])
def test_a_zero_padded_location_id_selects_that_location(admin_client, db, path):
    loc = _insert_location(db, "Attic")
    _insert_item(db, title="Boxed", media_type="book", location_id=loc)
    db.commit()
    r = admin_client.get(path, params={"location_filter": f"{loc:02d}"})
    ((value, text, attrs),) = _selected(r.text, "location_filter")
    assert value == str(loc)
    assert text.startswith("Attic")
    assert "data-gone" not in attrs
    assert "no longer exists" not in r.text


def test_a_tag_is_found_without_regard_to_case(admin_client, db):
    item = _insert_item(db, title="Tagged", media_type="book")
    tag = db.execute("INSERT INTO tags (name, media_type) VALUES ('SciFi', NULL)").lastrowid
    db.execute("INSERT INTO item_tags (item_id, tag_id) VALUES (?, ?)", (item, tag))
    db.commit()
    r = admin_client.get("/browse", params={"tag": "SCIFI"})
    ((value, text, _),) = _selected(r.text, "tag")
    assert value == "SciFi"
    assert text == "SciFi (1)"


def test_a_language_nothing_carries_is_named(admin_client, one_book):
    ((value, text, _),) = _selected(admin_client.get("/browse?language=fr").text, "language")
    assert (value, text) == ("fr", "French")


def test_an_author_that_is_gone_says_so(admin_client, one_book):
    r = admin_client.get("/browse?author_filter=999")
    hidden = re.search(r'<input type="hidden" name="author_filter"[^>]*>', r.text).group(0)
    assert 'data-label="Author no longer exists"' in hidden
    assert "data-gone" in hidden


def test_a_real_author_shows_the_name(admin_client, db):
    item = _insert_item(db, title="Written", media_type="book")
    author = db.execute("INSERT INTO authors (name, name_key) VALUES ('Ann Writer', 'ann writer')").lastrowid
    db.execute("INSERT INTO item_authors (item_id, author_id, position) VALUES (?, ?, 0)", (item, author))
    db.commit()
    hidden = re.search(
        r'<input type="hidden" name="author_filter"[^>]*>',
        admin_client.get("/browse", params={"author_filter": author}).text,
    ).group(0)
    assert 'data-label="Ann Writer"' in hidden
    assert "data-gone" not in hidden


# Board games and reading status ------------------------------------------------

@pytest.mark.parametrize("path", ["/browse", "/api/search"])
def test_an_unknown_play_time_keeps_its_control(admin_client, db, path):
    _insert_item(db, title="Catan", isbn=None, media_type="board_game",
                 min_players=3, max_players=4, duration_mins=90)
    db.commit()
    r = admin_client.get(path, params={"play_time": "forever"})
    assert [v for v, _, _ in _selected(r.text, "play_time")] == ["forever"]


@pytest.mark.parametrize("path", ["/browse", "/api/search"])
def test_a_zero_padded_player_count_selects_that_count(admin_client, db, path):
    _insert_item(db, title="Four Square", isbn=None, media_type="board_game",
                 min_players=4, max_players=4, duration_mins=30)
    db.commit()
    r = admin_client.get(path, params={"players": "04"})
    ((value, text, _),) = _selected(r.text, "players")
    assert value == "4"
    assert not text.endswith("(0)")


@pytest.mark.parametrize("path", ["/browse", "/api/search"])
def test_an_unknown_reading_status_keeps_its_control(admin_client, one_book, path):
    r = admin_client.get(path, params={"reading_status": "retired"})
    assert [v for v, _, _ in _selected(r.text, "reading_status")] == ["retired"]


# Scripting off ------------------------------------------------------------------

def test_the_scriptless_form_keeps_a_retired_type(admin_client, one_book):
    r = admin_client.get("/browse", params={"media_type_filter": "kids_book"})
    form = _scriptless_form(r.text)
    select = re.search(r'<select id="nojs-single-type" name="media_type_filter".*?</select>', form, re.S).group(0)
    assert 'value="kids_book" selected' in select
    assert 'name="media_types_filter"' not in form
    assert re.search(r'<label for="nojs-single-type">', form)


def test_the_scriptless_form_keeps_the_multiple_select_for_a_current_type(admin_client, one_book):
    r = admin_client.get("/browse", params={"media_type_filter": "book"})
    form = _scriptless_form(r.text)
    assert 'name="media_types_filter"' in form
    assert "nojs-single-type" not in form


@pytest.mark.parametrize("path", ["/browse", "/api/search"])
def test_an_unknown_disc_format_keeps_its_control(admin_client, one_book, path):
    r = admin_client.get(path, params={"disc_format": "laserdisc"})
    assert r.status_code == 200
    assert ' id="disc-format-control"' in r.text
    ((value, text, _),) = _selected(r.text, "disc_format")
    assert (value, text) == ("laserdisc", "laserdisc (0)")


@pytest.mark.parametrize("path", ["/browse", "/api/search"])
def test_an_unknown_digitization_keeps_its_control(admin_client, one_book, path):
    r = admin_client.get(path, params={"digitization": "laserdisc"})
    assert r.status_code == 200
    assert ' id="digitization-filter-control"' in r.text
    ((value, text, _),) = _selected(r.text, "digitization")
    assert (value, text) == ("laserdisc", "laserdisc (0)")


@pytest.mark.parametrize("path", ["/browse", "/api/search"])
def test_digitization_off_hides_the_select_unless_the_filter_is_in_use(admin_client, db, path):
    _insert_item(db, "Marked CD", isbn="9780000300018", media_type="cd", digitization="done")
    _insert_item(db, "Unmarked CD", isbn="9780000300025", media_type="cd")
    db.commit()
    off("digitization")
    r = admin_client.get(path)
    assert ' id="digitization-filter-control"' in r.text
    assert 'name="digitization"' not in r.text
    r = admin_client.get(path, params={"digitization": "done"})
    assert [t for _, t, _ in _selected(r.text, "digitization")] == ["Digitized (1)"]
    assert len(re.findall(r'<a\b[^>]*\bdata-item-id="', r.text)) == 1
