"""The book-language list on every item surface (issue #169): edit, manual
add, bulk edit, detail, list view, Browse filter, and the Settings list that
stays the 16 search languages."""
import re
from html import unescape
from urllib.parse import parse_qs, urlsplit

import pytest

from app.browse_filters import build_where, values_from
from app.services.national import (
    BOOK_LANGS, MARC_TO_ISO639_1, SEARCH_LANGS,
    book_lang_key, book_lang_name, book_lang_options,
)
from tests.conftest import _insert_item, _insert_location
from tests.test_item_edit_asin import _rendered_form

FIVE = [
    ("ca", "Catalan"),
    ("ga", "Irish"),
    ("oc", "Occitan"),
    ("zh-Hant", "Chinese (Traditional)"),
    ("zh-Hans", "Chinese (Simplified)"),
]


def _stored(db, item_id):
    return db.execute("SELECT language FROM items WHERE id = ?", (item_id,)).fetchone()["language"]


def _options(html, select_id=None, select_name=None):
    """(value, text, selected) of each <option> in the first matching <select>."""
    if select_id:
        m = re.search(rf'<select[^>]*id="{select_id}".*?</select>', html, re.S)
    else:
        m = re.search(rf'<select[^>]*name="{select_name}".*?</select>', html, re.S)
    assert m, (select_id, select_name)
    return [
        (re.search(r'value="([^"]*)"', o).group(1), t.strip(), bool(re.search(r"\bselected\b", o)))
        for o, t in re.findall(r"<option([^>]*)>(.*?)</option>", m.group(0), re.S)
    ]


@pytest.mark.parametrize("code,name", FIVE)
def test_edit_saves_and_detail_names_each(admin_client, db, code, name):
    item_id = _insert_item(db, title="Edit Lang", isbn="9780000001001")
    db.commit()
    _, form = _rendered_form(admin_client, item_id)
    form["language"] = code
    assert admin_client.post(f"/api/items/{item_id}", data=form).status_code in (200, 303)
    assert _stored(db, item_id) == code
    assert f"</span> {name}</div>" in admin_client.get(f"/item/{item_id}").text


@pytest.mark.parametrize("code,name", FIVE)
def test_manual_add_saves_and_detail_names_each(admin_client, db, code, name):
    opts = _options(admin_client.get("/scan").text, select_name="language")
    assert [(v, t) for v, t, _ in opts] == [("", "Language (unknown)"), *book_lang_options()]
    assert code in [v for v, _, _ in opts]
    posted = next(v for v, _, _ in opts if v == code)
    resp = admin_client.post("/api/items/manual", data={"title": "Manual Lang", "language": posted})
    assert resp.status_code == 200
    row = db.execute("SELECT id, language FROM items WHERE title = 'Manual Lang'").fetchone()
    assert row["language"] == code
    assert f"</span> {name}</div>" in admin_client.get(f"/item/{row['id']}").text


@pytest.mark.parametrize("code,name", FIVE)
def test_bulk_edit_saves_and_detail_names_each(admin_client, db, code, name):
    item_id = _insert_item(db, title="Bulk Lang", isbn="9780000001002")
    db.commit()
    r = admin_client.post("/api/items/bulk-update", json={"item_ids": [item_id], "updates": {"language": code}})
    assert r.json()["ok"] is True
    assert _stored(db, item_id) == code
    assert f"</span> {name}</div>" in admin_client.get(f"/item/{item_id}").text


def test_out_of_list_value_survives_an_unrelated_edit(admin_client, db):
    item_id = _insert_item(db, title="Klingon Book", isbn="9780000001003", language="klingon")
    db.commit()
    html, form = _rendered_form(admin_client, item_id)
    assert form["language"] == "klingon"
    opts = _options(html, select_id="language")
    assert ("klingon", "klingon", True) in opts
    form["title"] = "Klingon Book, Revised"
    assert admin_client.post(f"/api/items/{item_id}", data=form).status_code in (200, 303)
    assert _stored(db, item_id) == "klingon"
    assert db.execute("SELECT title FROM items WHERE id = ?", (item_id,)).fetchone()["title"] == "Klingon Book, Revised"


def _list_cell(html, item_id):
    """Text of the language cell in the list-view row of `item_id`."""
    row = re.search(rf'<tr[^>]*data-item-id="{item_id}".*?</tr>', html, re.S)
    assert row, item_id
    cell = re.search(r'<td[^>]*data-col="language"[^>]*>(.*?)</td>', row.group(0), re.S)
    assert cell, item_id
    return cell.group(1).strip()


def _set_locale(client, locale):
    assert client.post("/api/account/language", data={"language": locale}).status_code in (200, 204, 303)


@pytest.mark.parametrize("locale,name", [("de", "Katalanisch"), ("it", "Catalano"), ("zh_Hans", "加泰罗尼亚语")])
def test_every_surface_names_catalan_in_the_users_language(admin_client, db, locale, name):
    item_id = _insert_item(db, title="Katalog", isbn="9780000001004", language="ca")
    db.commit()
    _set_locale(admin_client, locale)
    assert name in admin_client.get(f"/item/{item_id}").text
    assert name in admin_client.get(f"/item/{item_id}/edit").text
    browse = admin_client.get("/browse").text
    assert name in browse
    assert _list_cell(admin_client.get("/browse?view=list").text, item_id) == name
    if locale == "de":
        # filter, bulk select, edit select, list cell, detail
        assert (">" + name + "<") in browse
        assert (">" + name + "<") in re.search(r'id="bulk-language-select".*?</select>', browse, re.S).group(0)
        assert (">" + name + "<") in re.search(r'id="language-filter".*?</select>', browse, re.S).group(0)
        assert (">" + name + "<") in re.search(r'id="language".*?</select>', admin_client.get(f"/item/{item_id}/edit").text, re.S).group(0)


def test_edit_select_is_in_german_order_after_unbekannt(admin_client, db):
    item_id = _insert_item(db, title="Ordnung", isbn="9780000001005")
    db.commit()
    _set_locale(admin_client, "de")
    opts = _options(admin_client.get(f"/item/{item_id}/edit").text, select_id="language")
    assert opts[0] == ("", "Unbekannt", False)
    names = [t for _, t, _ in opts[1:]]
    assert len(names) > 16
    assert names == sorted(names, key=lambda n: n.casefold())
    # German order differs from English order: Deutsch sits near D, not G.
    assert names.index("Deutsch") < names.index("Englisch") < names.index("Katalanisch")


def test_filter_lists_zh_variants_separately_and_filters_each(admin_client, db):
    ids = {
        code: _insert_item(db, title=f"Book {code}", isbn=f"978000000200{i}", language=code)
        for i, code in enumerate(["zh", "zh-Hant", "zh-Hans"])
    }
    db.commit()
    opts = _options(admin_client.get("/browse").text, select_id="language-filter")
    values = [v for v, _, _ in opts]
    for code in ids:
        assert code in values
    page = admin_client.get("/browse", params={"language": "zh-Hant"}).text
    assert "Book zh-Hant" in page
    assert "Book zh-Hans" not in page
    assert "Book zh " not in page and ">Book zh<" not in page


def test_stored_three_letter_code_is_named_and_offered_under_its_key(admin_client, db):
    item_id = _insert_item(db, title="Gaeilge", isbn="9780000001006", language="gle")
    db.commit()
    assert "</span> Irish</div>" in admin_client.get(f"/item/{item_id}").text
    listing = admin_client.get("/browse?view=list").text
    assert _list_cell(listing, item_id) == "Irish"
    opts = _options(admin_client.get("/browse").text, select_id="language-filter")
    assert opts == [("", "All Languages", True), ("ga", "Irish", False)]


def _irish_pair(db):
    """One Irish book under each stored code, on one shelf, and a German one."""
    loc = _insert_location(db, "Irish Shelf")
    ids = {_insert_item(db, title=f"Leabhar {code}", isbn=f"978000000300{n}", language=code, location_id=loc)
           for n, code in enumerate(["ga", "gle"])}
    _insert_item(db, title="Buch", isbn="9780000003009", language="de", location_id=loc)
    db.commit()
    return ids


def _card_ids(html):
    return {int(v) for v in re.findall(r'data-item-id="(\d+)"', html)}


@pytest.mark.parametrize("asked", ["ga", "gle"])
def test_browse_lists_both_spellings_under_one_selected_option(admin_client, db, asked):
    ids = _irish_pair(db)
    html = admin_client.get("/browse", params={"language": asked}).text
    assert _options(html, select_id="language-filter") == [
        ("", "All Languages", False), ("de", "German", False), ("ga", "Irish", True)]
    assert _card_ids(html) == ids
    assert re.search(r'id="collection-count"[^>]*>\((\d+)\)', html).group(1) == "2"


def test_an_old_code_pages_and_counts_by_its_key(admin_client, db):
    ids = _irish_pair(db)
    html = admin_client.get("/api/search", params={"language": "gle", "per_page": 1}).text
    more = {unescape(u) for u in re.findall(r'hx-get="(/api/search\?[^"]+)"', html)}
    assert len(more) == 1
    url = more.pop()
    assert parse_qs(urlsplit(url).query)["language"] == ["ga"]
    assert "Irish Shelf (2)" in [t for _, t, _ in _options(html, select_id="location-filter")]
    # The URL leaves per_page out (the sentinel always uses the default).
    first, second = _card_ids(html), _card_ids(admin_client.get(url + "&per_page=1").text)
    assert len(first) == len(second) == 1 and first | second == ids


def test_chinese_scripts_and_an_unknown_code_stay_four_options(admin_client, db):
    codes = ["zh", "zh-Hans", "zh-Hant", "klingon"]
    ids = {code: _insert_item(db, title=f"Vier {n}", isbn=f"978000000400{n}", language=code)
           for n, code in enumerate(codes)}
    db.commit()
    opts = _options(admin_client.get("/browse").text, select_id="language-filter")
    assert sorted(v for v, _, _ in opts[1:]) == sorted(codes)
    for code, item_id in ids.items():
        assert _card_ids(admin_client.get("/browse", params={"language": code}).text) == {item_id}


def test_edit_names_a_stored_three_letter_code_and_an_untouched_save_keeps_it(admin_client, db):
    item_id = _insert_item(db, title="Gaeilge", isbn="9780000001007", language="gle")
    db.commit()
    html, form = _rendered_form(admin_client, item_id)
    assert ("gle", "Irish", True) in _options(html, select_id="language")
    assert form["language"] == "gle"
    assert admin_client.post(f"/api/items/{item_id}", data=form).status_code in (200, 303)
    assert _stored(db, item_id) == "gle"


def _stored_spellings():
    """Every form a language column can hold, over both whole tables."""
    marc = [v for code in MARC_TO_ISO639_1 for v in (code, code.upper(), f"  {code} ", f"/languages/{code}")]
    keys = [v for key in BOOK_LANGS
            for v in (key, key.upper(), *([] if "-" in key else [f"/languages/{key}"]))]
    return [*marc, *keys, "klingon", "Klingon", "de-DE"]


def test_filtering_by_its_key_finds_every_stored_value(db):
    stored = _stored_spellings()
    ids = {v: _insert_item(db, title=f"Spelling {n}", isbn=None, language=v) for n, v in enumerate(stored)}
    assert len(ids) == len(stored)  # no form is listed twice
    by_key = {}
    for v in stored:
        by_key.setdefault(book_lang_key(v), set()).add(ids[v])
    for v in stored:
        # Asked for by its key, and raw by a caller that skips values_from.
        for values in (values_from({"language": book_lang_key(v)}), {"language": v}):
            where, params = build_where(values)
            found = {r["id"] for r in db.execute(f"SELECT i.id FROM items_live i {where}", params)}
            assert found == by_key[book_lang_key(v)], v


def test_two_codes_share_a_key_exactly_when_they_share_a_name():
    pairs = {(book_lang_key(v), book_lang_name(v)) for v in _stored_spellings()}
    assert len({key for key, _ in pairs}) == len(pairs) == len({name for _, name in pairs})
    assert len(pairs) == len(BOOK_LANGS) + 3


def test_book_lang_key_groups_every_spelling():
    assert [book_lang_key(v) for v in (None, "", "gle", "EN", "zh-hant", " Klingon ", "de-DE")] == [
        "", "", "ga", "en", "zh-Hant", " Klingon ", "de-DE"]


# Each spelling is listed under the entry the menu gives it, and that entry
# finds it. The upper-case prefix is no code Shelf can name, so it is its own
# entry and `de` does not find it.
@pytest.mark.parametrize("stored,entry", [
    ("ger\t", "de"),
    ("\nger", "de"),
    ("\u00a0ger", "de"),
    ("/LANGUAGES/GER", "/LANGUAGES/GER"),
])
def test_menu_entry_and_filter_agree_on_a_malformed_spelling(admin_client, db, client, admin_user, stored, entry):
    from tests.test_api_v1_items import _bearer

    item_id = _insert_item(db, title="Deutsch", isbn="9780000002001", language=stored)
    _insert_item(db, title="Kein Wort", isbn="9780000002002", language=None)
    _insert_item(db, title="Leer", isbn="9780000002003", language="")
    db.commit()
    offered = [v for v, _, _ in _options(admin_client.get("/browse").text, select_id="language-filter")[1:]]
    assert offered == [entry]
    assert _card_ids(admin_client.get("/api/search", params={"language": entry}).text) == {item_id}
    if entry != "de":
        assert _card_ids(admin_client.get("/api/search", params={"language": "de"}).text) == set()
    headers = _bearer(db, admin_user)
    client.cookies.clear()
    body = client.get("/api/v1/items", params={"language": entry}, headers=headers).json()
    assert [row["id"] for row in body["items"]] == [item_id]


def test_settings_search_language_select_still_offers_sixteen(admin_client):
    codes = [v for v, _, _ in _options(admin_client.get("/settings").text, select_id="metadata_search_lang")]
    assert len(codes) == 16
    assert codes == list(SEARCH_LANGS)
