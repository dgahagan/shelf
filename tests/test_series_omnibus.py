"""An omnibus counts as every volume its number lists (#354).

`series_number.volumes` reads the list out of the typed label. These tests pin
the reading rule, each reader that counts with it, and that the text itself is
stored and carried unchanged.
"""

import html
import re

import pytest

from app.services import series_completeness, series_number as sn
from app.services.series_list import next_volume
from tests.conftest import _create_user, _insert_item, signed_in
from tests.test_api_v1_collections import SERIES, token  # noqa: F401  a fixture
from tests.test_csv_roundtrip import _export, _wipe_library
from tests.test_same_title_archive import _records, _zip
from tests.test_same_title_archive import _twice as _archive_twice
from tests.test_same_title_csv import _said, _seed, both_modes
from tests.test_same_title_csv import _twice as _csv_twice
from tests.test_series_completeness import _book, _local
from tests.test_series_next_volume import _pick, _vol
from tests.test_trip import _item, _status, _suggest, reader  # noqa: F401  a fixture


# --- 1. the list in the label -------------------------------------------------


@pytest.mark.parametrize("text, expected", [
    ("8, 15, 19", [8, 15, 19]),
    ("1-3", [1, 2, 3]),
    ("1 - 3", [1, 2, 3]),
    ("1–3", [1, 2, 3]),  # an en dash, which a phone types by itself
    ("8,15,19", [8, 15, 19]),
    ("3, 5", [3, 5]),
    ("3; 5", [3, 5]),
    ("3 & 5", [3, 5]),
    ("3+5", [3, 5]),
    ("1-3, 5", [1, 2, 3, 5]),
    ("1, 1.5, 2", [1, 1.5, 2]),
    ("15, 8, 8", [15, 8]),
    ("1-100", list(range(1, 101))),
])
def test_a_list_names_all_its_volumes(text, expected):
    assert sn.volumes(*sn.parse(text)) == expected


@pytest.mark.parametrize("text, first", [
    ("7", 7), ("2.5", 2.5), ("3.10", 3.1), ("44a", 44),
    ("3,5", 3),  # 3.5 in much of Europe
    ("1,5, 2,5", 1),
    ("1,5; 2", 1),
    ("3.6-8", 3.6), ("1-3.5", 1),
    ("2012-2199", 2012), ("1-101", 1), ("3-1", 3), ("3-3", 3),
    ("8, 15, ", 8), ("8, 15a", 8), ("8, 3-1", 8), ("1-2-3", 1),
    ("8 15 19", 8), ("1-3 (omnibus)", 1), ("-1, 2", -1),
])
def test_any_other_text_is_one_volume(text, first):
    assert sn.volumes(*sn.parse(text)) == [first]


def test_a_list_counts_only_while_it_matches_the_number():
    assert sn.volumes(12.0, "8, 15, 19") == [12]
    assert sn.volumes(8.0, None) == [8]
    assert sn.volumes(None, "8, 15, 19") == sn.volumes("1-3", "1-3") == []


def test_the_label_cannot_be_left_out():
    with pytest.raises(TypeError):
        sn.volumes(8.0)
    with pytest.raises(KeyError):
        next_volume([{"series_position": 8.0, "media_type": "book", "reading_status": "read"}])


# --- 2. the completeness check ------------------------------------------------


def _discworld(**fields):
    return _local(1, fields.pop("title", "A Discworld Omnibus"), 8, label="8, 15, 19", **fields)


BOOKS = [_book(100 + n, f"Discworld {n}", n) for n in (7, 8, 9, 15, 19, 20)]
THREE = ["missing", "owned", "missing", "owned", "owned", "missing"]


@pytest.mark.parametrize("fields", [{}, {"title": "Discworld 8"}, {"title": "Discworld 15"}, {"hc_id": 119}],
                         ids=["by number", "first by title", "second by title", "third by id"])
def test_an_owned_omnibus_owns_exactly_its_volumes(fields):
    assert series_completeness.classify(BOOKS, [_discworld(**fields)]) == THREE


def test_a_wishlisted_omnibus_reads_as_wishlist():
    got = series_completeness.classify(BOOKS, [_discworld(owned=0, wishlisted=1)])
    assert got == [s.replace("owned", "wishlist") for s in THREE]


def test_an_omnibus_fills_each_of_its_volumes_once():
    twice = [_book(1, "Sourcery", 8), _book(2, "Another eight", 8), _book(3, "Men at Arms", 15)]
    assert series_completeness.classify(twice, [_discworld()]) == ["owned", "missing", "owned"]
    # Beside a copy of one volume both are found.
    local = [_discworld(), _local(2, "Sourcery, translated", 8)]
    assert series_completeness.classify(twice, local) == ["owned"] * 3


# --- 3. the gaps, in every place ----------------------------------------------


def _set(db, *numbers, **fields):
    """Books of one series, each with its number as typed."""
    ids = []
    for text in numbers:
        position, label = sn.parse(text)
        ids.append(_insert_item(db, title=f"Vol {text}", isbn=None, series_name="Discworld",
                                series_position=position, series_label=label, **fields))
    db.commit()
    return ids


def _shown(page, testid=None):
    if testid:
        page = page.split(f'data-testid="{testid}"')[1].split("</div>")[0]
    text = html.unescape(re.sub(r"<[^>]+>", " ", page))
    return re.sub(r"\s+", " ", text).replace(" ,", ",")


def test_the_card_the_item_page_and_the_api_name_the_same_gaps(client, admin_user, token, db):  # noqa: F811
    ids = _set(db, "1-3", "5, 7")
    body = client.get(SERIES, headers=token).json()["series"][0]
    assert body["gaps"] == [4, 6]
    assert body["owned_positions"] == [1, 2, 3, 5, 7]
    assert body["item_count"] == body["owned_count"] == 2
    assert [(i["position"], i["label"]) for i in body["items"]] == [(1, "1-3"), (5, "5, 7")]
    signed_in(client, admin_user)
    for path in ("/series", "/series/Discworld"):
        assert "possibly missing #4, #6 " in _shown(client.get(path).text), path
    for item_id in ids:
        line = _shown(client.get(f"/item/{item_id}").text, "series-progress")
        assert "you own 5 of 1–7, missing #4, #6" in line


def test_the_positions_of_the_api_run_in_order(client, token, db):  # noqa: F811
    _set(db, "8, 15, 19", "9", "3.10", "3.9")
    assert client.get(SERIES, headers=token).json()["series"][0]["owned_positions"] == [
        3.9, 3.1, 8, 9, 15, 19]


def test_the_item_page_counts_volumes_and_not_rows(admin_client, db):
    [omnibus] = _set(db, "1-3")
    assert "you own 3 of 1–3" in _shown(admin_client.get(f"/item/{omnibus}").text)
    _set(db, "2", "2.5")  # a second edition of #2, and a novella
    _set(db, "4-5", owned=0, wishlisted=True)
    page = _shown(admin_client.get(f"/item/{omnibus}").text, "series-progress")
    assert "you own 3 of 1–5" in page and "missing" not in page


# --- 4. the next volume -------------------------------------------------------


@pytest.mark.parametrize("items, expected", [
    ([_vol(1, "read", "1-3"), _vol(4)], ("V4", False, None)),
    # 2 and 3 are held, so neither is named as missing.
    ([_vol(1, "read", "1-3"), _vol(5)], ("V5", False, 4)),
    ([_vol(1, "read", "1-3"), _vol(2), _vol(3), _vol(4)], ("V4", False, None)),
    # The reading place is the first number: 9 follows, not 20.
    ([_vol(8, "read", "8, 15, 19"), *(_vol(n) for n in (9, 14, 15, 16, 20))], ("V9", False, None)),
    ([_vol(8, "read", "8, 15, 19"), _vol(14, "read"), _vol(15), _vol(16)], ("V16", False, None)),
    ([_vol(8, "read", "8, 15, 19"), _vol(14, "read"), _vol(17)], ("V17", False, 16)),
    ([_vol(8, "read", "8, 15, 19")], None),
    # An unread one is offered for each volume in it.
    ([_vol(1, "read"), _vol(2, None, "2-3")], ("V2-3", False, None)),
    ([_vol(2, "read"), _vol(1, None, "1-3"), _vol(4)], ("V1-3", False, None)),
    ([_vol(14, "read"), _vol(8, None, "8, 15, 19"), _vol(16)], ("V8, 15, 19", False, None)),
    ([_vol(12, "read"), _vol(8, None, "8, 15, 19"), _vol(16)], ("V8, 15, 19", False, 13)),
    # A volume finished or paused in an omnibus is done with, or left behind.
    ([_vol(1, "read", "1-3"), _vol(2, "paused"), _vol(4)], ("V4", False, None)),
    ([_vol(1, "read"), _vol(2, "dnf", "2-3"), _vol(4)], ("V4", False, None)),
    ([_vol(8, "paused", "8, 15, 19"), _vol(14, "read"), _vol(20)], ("V8, 15, 19", False, None)),
])
def test_next_volume(items, expected):
    assert _pick(*items) == expected


@pytest.mark.parametrize("status", ["reading", "paused"])
def test_an_omnibus_is_never_the_book_after_itself(status):
    now, sixteen = _vol(8, status, "8, 15, 19"), _vol(16)
    items = [now, _vol(15), sixteen]
    if status == "reading":
        items.append(_vol(14, "read"))
        assert next_volume(items) == {"current": now, "following": [sixteen], "missing": None, "at": 16}
    else:
        assert next_volume(items) == {"current": now, "following": [sixteen], "missing": 9, "at": 16}


def test_the_card_carries_the_place_the_omnibus_is_offered_for(admin_client, db):
    """`seriesCard` compares an added volume with it: #12 comes before #15."""
    _set(db, "10", reading_status="read")
    _set(db, "8, 15, 19")
    page = admin_client.get("/series/Discworld").text
    assert "#8, 15, 19 Vol 8, 15, 19" in page
    assert 'data-next-position="15.0"' in page


def test_the_trip_list_follows_the_same_rule(db, reader):  # noqa: F811
    omnibus = _item(db, "Omnibus", series_name="Saga", series_position=8, series_label="8, 10")
    for n in (9, 10, 11):
        _item(db, f"Saga {n}", series_name="Saga", series_position=n)
    db.commit()
    _status(omnibus, reader, "read")
    assert _suggest(reader)["next"] == ["Saga 9"]
    nine = db.execute("SELECT id FROM items WHERE title = 'Saga 9'").fetchone()[0]
    _status(nine, reader, "read")
    assert _suggest(reader)["next"] == ["Saga 11"]


# --- 5. the text is kept ------------------------------------------------------


@pytest.mark.parametrize("text", ["8, 15, 19", "1–3"])
def test_the_edit_form_sends_back_what_it_shows(editor_client, db, text):
    [item_id] = _set(db, text)
    page = editor_client.get(f"/item/{item_id}/edit").text
    tag = re.search(r'<input[^>]*name="series_position"[^>]*>', page)[0]
    shown = html.unescape(re.search(r'value="([^"]*)"', tag)[1])
    assert shown == text
    resp = editor_client.post(f"/api/items/{item_id}", data={"series_position": shown}, follow_redirects=False)
    assert "error" not in resp.headers["location"]
    row = db.execute("SELECT series_position, series_label FROM items WHERE id = ?", (item_id,)).fetchone()
    assert tuple(row) == sn.parse(text)


def test_the_edit_form_says_how_to_list_the_volumes(editor_client, db):
    [item_id] = _set(db, "1")
    page = editor_client.get(f"/item/{item_id}/edit").text
    assert 'aria-describedby="series_position-help"' in page
    assert re.search(r'id="series_position-help"[^>]*>For an omnibus, list its volumes: 8, 15, 19 or 1-3<', page)


TWINS = [{"series_name": "S", "series_position": 8.0, "series_label": label, "source": "manual"}
         for label in ("8, 15, 19", None)]
KEPT = [(8.0, "8, 15, 19", False), (8.0, None, False)]


@both_modes
class TestTheListTravels:
    """Two items with one title, one of them the omnibus (G232)."""

    def test_csv(self, admin_client, db, mode):
        _seed(db, *TWINS)
        content = _export(admin_client)
        _csv_twice(admin_client, db, content, mode)
        assert _said(db, "series_position", "series_label") == KEPT
        _wipe_library(db)
        assert _csv_twice(admin_client, db, content, mode)["imported"] == 2
        assert _said(db, "series_position", "series_label") == KEPT

    def test_archive(self, db, tmp_path, mode):
        path = _zip(tmp_path, _records(*TWINS))
        for _ in range(2):  # into an empty library, then over its own items
            _archive_twice(db, path, mode)
            assert _said(db, "series_position", "series_label") == KEPT


# --- 6. a private omnibus -----------------------------------------------------


def test_a_private_omnibus_is_missing_to_those_who_cannot_see_it(client, db):
    people = [(_create_user("owner", "password123", "Owner", "admin"), "you own 4 of 1–4"),
              (_create_user("viewer", "password123", "Viewer", "viewer"), "you own 1 of 1–4, missing #1, #2, #3")]
    _set(db, "1-3", visibility="private")
    [four] = _set(db, "4")
    books = '[{"hardcover_book_id": %d, "title": "Discworld %d", "series_position": %d}]'
    db.execute("INSERT INTO series_meta (name, hc_total, hc_missing, hc_books) VALUES ('Discworld', 1, 0, ?)",
               (books % (902, 2, 2),))
    db.commit()
    for (user, line), status in zip(people, ("owned", "missing")):
        signed_in(client, user)
        assert line in _shown(client.get(f"/item/{four}").text)
        page = client.get("/series/Discworld").text
        assert f'"status": "{status}"' in html.unescape(page)
        assert ("possibly missing #1, #2, #3" in _shown(page)) == (status == "missing")
